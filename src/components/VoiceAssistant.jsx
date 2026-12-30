import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  askAssistant,
  deleteInventoryLot,
  fetchExpiryAlerts,
  scanInventoryItem,
  updateInventoryLot,
} from '../data/api';
import { parseVoiceCommand } from '../utils/commandParser';

const MIC_LANGUAGES = [
  { code: 'hi-IN', label: 'HI' },
  { code: 'en-IN', label: 'EN' },
  { code: 'gu-IN', label: 'GU' },
  { code: 'mr-IN', label: 'MR' },
  { code: 'pa-IN', label: 'PA' },
  { code: 'bn-IN', label: 'BN' },
  { code: 'ta-IN', label: 'TA' },
  { code: 'te-IN', label: 'TE' },
];

export default function VoiceAssistant() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [lang, setLang] = useState('en-IN');
  const [input, setInput] = useState('');
  const [interim, setInterim] = useState('');
  const [listening, setListening] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [messages, setMessages] = useState([]);
  const [error, setError] = useState('');
  const [pendingAction, setPendingAction] = useState(null);
  const [busy, setBusy] = useState(false);
  const recRef = useRef(null);
  const endRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, thinking]);

  useEffect(() => () => {
    try { recRef.current?.abort(); } catch { /* noop */ }
  }, []);

  const speak = (text) => {
    if (!('speechSynthesis' in window) || !text) return;
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.lang = lang;
      window.speechSynthesis.speak(u);
    } catch {
      // ignore TTS failures
    }
  };

  const pushMsg = (role, text, meta = {}) => {
    setMessages((prev) => [...prev.slice(-14), { role, text, ...meta }]);
  };

  const handleInput = async (rawText) => {
    const clean = String(rawText || '').trim();
    if (!clean) return;
    setError('');
    setInput('');
    setOpen(true);
    pushMsg('user', clean);

    // Check if this is an explicit mutation command (add/edit/delete) or explicit dispatch/open command
    const cmd = parseVoiceCommand(clean);
    const isQuestion = /\?|tell\s+me|what|how|why|which|when|where|who|kya|kitna|kitne|kaun|kaise|ketlu|kiti|batao|bataye|bataiye|batavo|sanga|explain|summary|insight|analysis|dikhao|dikhaye|compare|status|check|list|total|should\s+i/i.test(clean);

    if (cmd && cmd.needsConfirm && !isQuestion) {
      setPendingAction(cmd);
      const promptText = `Please confirm: ${cmd.label}`;
      pushMsg('assistant', promptText);
      speak(promptText);
      return;
    }

    if (cmd && cmd.intent === 'DISPATCH' && !isQuestion) {
      pushMsg('assistant', `Opening Dispatch: ${cmd.label}`, { route: cmd.route });
      speak(cmd.label);
      navigate(cmd.route);
      return;
    }

    if (cmd && cmd.intent === 'BILL_SEARCH' && !isQuestion) {
      pushMsg('assistant', `Showing: ${cmd.label}`, { route: cmd.route });
      speak(cmd.label);
      navigate(cmd.route);
      return;
    }

    // For EVERY question / ML insights / general speech in ANY language: think & answer using real live DB!
    setThinking(true);
    try {
      const historyPayload = messages.slice(-6).map((m) => ({ role: m.role, text: m.text }));
      const res = await askAssistant(clean, lang, historyPayload);
      const answer = res.answer || 'I could not find an answer.';
      pushMsg('assistant', answer, { route: res.suggested_route, engine: res.engine });
      speak(answer);
    } catch (err) {
      setError(err.message || 'Could not reach assistant.');
    } finally {
      setThinking(false);
    }
  };

  const executeConfirmed = async () => {
    if (!pendingAction) return;
    setBusy(true);
    setError('');
    try {
      if (pendingAction.intent === 'ADD_STOCK') {
        const sku = pendingAction.item.trim().toUpperCase();
        await scanInventoryItem(sku, 'add', pendingAction.quantity, { unit: pendingAction.unit || undefined });
        const msg = `Added ${pendingAction.quantity} ${pendingAction.item} to stock.`;
        pushMsg('assistant', msg);
        speak(msg);
        window.dispatchEvent(new CustomEvent('sanchay:event-delta', { detail: { sku_id: sku } }));
      } else if (pendingAction.intent === 'DELETE_STOCK') {
        const res = await fetchExpiryAlerts(3650, true, true);
        const target = pendingAction.item.toLowerCase();
        const match = (res.lots || []).find(
          (l) => l.sku_id?.toLowerCase().includes(target) || l.batch_code?.toLowerCase().includes(target),
        );
        if (!match) throw new Error(`No batch found matching "${pendingAction.item}".`);
        await deleteInventoryLot(match.lot_id);
        const msg = `Deleted batch ${match.batch_code} (${match.sku_id}).`;
        pushMsg('assistant', msg);
        speak(msg);
      } else if (pendingAction.intent === 'EDIT_STOCK') {
        if (pendingAction.field === 'price') {
          const msg = `Opening Inventory to update price for "${pendingAction.item}".`;
          pushMsg('assistant', msg);
          navigate('/inventory');
        } else {
          const res = await fetchExpiryAlerts(3650, true, true);
          const target = pendingAction.item.toLowerCase();
          const match = (res.lots || []).find(
            (l) => l.sku_id?.toLowerCase().includes(target) || l.batch_code?.toLowerCase().includes(target),
          );
          if (!match) throw new Error(`No batch found matching "${pendingAction.item}".`);
          await updateInventoryLot(match.lot_id, { qty_remaining: pendingAction.value });
          const msg = `Updated ${match.sku_id} (${match.batch_code}) to ${pendingAction.value}.`;
          pushMsg('assistant', msg);
          speak(msg);
        }
      }
      setPendingAction(null);
    } catch (err) {
      setError(err.message || 'Action failed.');
    } finally {
      setBusy(false);
    }
  };

  const toggleMic = () => {
    setError('');
    setInterim('');
    setOpen(true);

    if (listening) {
      try { recRef.current?.stop(); } catch { /* noop */ }
      setListening(false);
      return;
    }

    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      setError('Voice mic is not supported in this browser. Type your question below.');
      return;
    }

    const recognition = new Recognition();
    recognition.lang = lang;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;

    recognition.onresult = (event) => {
      let liveText = '';
      let finalText = '';
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const transcript = event.results[i][0].transcript;
        if (event.results[i].isFinal) finalText += transcript;
        else liveText += transcript;
      }
      setInterim(liveText);
      if (finalText.trim()) {
        setInterim('');
        handleInput(finalText.trim());
      }
    };

    recognition.onerror = (event) => {
      setListening(false);
      if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
        setError('Mic permission denied. Allow microphone access or type below.');
      } else if (event.error === 'no-speech') {
        setError('Nothing heard. Tap mic and speak clearly.');
      } else {
        setError('Mic error. Please try again or type below.');
      }
    };

    recognition.onend = () => setListening(false);
    recRef.current = recognition;
    setListening(true);
    try {
      recognition.start();
    } catch {
      setListening(false);
      setError('Could not start mic. Please try again.');
    }
  };

  return (
    <>
      {/* Floating One-Thumb Mic Button */}
      <button
        type="button"
        onClick={toggleMic}
        aria-label={listening ? 'Stop listening' : 'Ask Sanchay AI'}
        className={`fixed bottom-24 right-4 z-50 flex h-16 w-16 items-center justify-center rounded-full shadow-xl transition-transform active:scale-95 md:bottom-6 md:right-6 ${
          listening
            ? 'animate-pulse bg-danger-600 text-white ring-4 ring-danger-200'
            : 'bg-brand-600 text-white hover:bg-brand-700'
        }`}
      >
        <svg className="h-8 w-8" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.2}>
          <path strokeLinecap="round" strokeLinejoin="round" d="M12 1a3 3 0 00-3 3v8a3 3 0 006 0V4a3 3 0 00-3-3z" />
          <path strokeLinecap="round" strokeLinejoin="round" d="M19 10v2a7 7 0 01-14 0v-2M12 19v4m-4 0h8" />
        </svg>
      </button>

      {/* Expandable Multilingual AI Panel */}
      {open && (
        <div
          role="dialog"
          aria-label="Sanchay AI Voice Assistant"
          className="fixed bottom-44 left-3 right-3 z-50 flex max-h-[68vh] flex-col rounded-2xl border border-surface-200 bg-white p-4 shadow-2xl md:bottom-24 md:left-auto md:right-6 md:w-[440px]"
        >
          <div className="mb-2 flex items-center justify-between gap-2 border-b border-surface-100 pb-2">
            <div className="flex items-center gap-2">
              <span className="text-base font-bold text-surface-900">
                {listening ? '🎙️ Listening…' : 'Sanchay AI'}
              </span>
              <select
                value={lang}
                onChange={(e) => setLang(e.target.value)}
                aria-label="Voice language"
                className="rounded-full border border-surface-200 bg-surface-100 px-2.5 py-1 text-xs font-bold text-surface-700"
              >
                {MIC_LANGUAGES.map((l) => (
                  <option key={l.code} value={l.code}>{l.label}</option>
                ))}
              </select>
            </div>
            <button
              type="button"
              onClick={() => { setOpen(false); setPendingAction(null); }}
              aria-label="Close voice assistant"
              className="flex h-9 w-9 items-center justify-center rounded-full text-2xl text-surface-500 hover:bg-surface-100"
            >
              ×
            </button>
          </div>

          {/* Conversation History */}
          <div className="flex-1 space-y-2 overflow-y-auto py-2 pr-1">
            {messages.length === 0 && !thinking && (
              <p className="py-3 text-center text-xs text-surface-500">
                Ask anything in any language — Hindi, English, Hinglish, Gujarati, Marathi…
              </p>
            )}
            {messages.map((m, idx) => (
              <div key={idx} className={`flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                <div
                  className={`max-w-[88%] rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed ${
                    m.role === 'user'
                      ? 'bg-brand-600 text-white'
                      : 'bg-surface-100 text-surface-900'
                  }`}
                >
                  <p>{m.text}</p>
                  {m.role === 'assistant' && (
                    <div className="mt-1.5 flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => speak(m.text)}
                        className="rounded-full bg-white px-2.5 py-0.5 text-[11px] font-semibold text-brand-700 border border-surface-200"
                      >
                        🔊 Speak
                      </button>
                      {m.route && (
                        <button
                          type="button"
                          onClick={() => { setOpen(false); navigate(m.route); }}
                          className="rounded-full bg-brand-600 px-2.5 py-0.5 text-[11px] font-semibold text-white"
                        >
                          Open Page →
                        </button>
                      )}
                    </div>
                  )}
                </div>
              </div>
            ))}
            {thinking && (
              <div className="flex justify-start">
                <div className="rounded-2xl bg-surface-100 px-3.5 py-2 text-sm text-surface-600 animate-pulse">
                  Thinking…
                </div>
              </div>
            )}
            {interim && (
              <p className="rounded-lg bg-brand-50 px-3 py-2 text-xs text-brand-700">“{interim}”</p>
            )}
            <div ref={endRef} />
          </div>

          {/* Big Confirmation Card for Add / Edit / Delete */}
          {pendingAction && (
            <div className="my-2 rounded-xl border-2 border-amber-400 bg-amber-50 p-3">
              <p className="text-sm font-bold text-amber-950">{pendingAction.label}</p>
              <div className="mt-2 grid grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={executeConfirmed}
                  className="btn-primary bg-emerald-600 text-sm hover:bg-emerald-700"
                >
                  ✅ Confirm
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setPendingAction(null)}
                  className="btn-danger text-sm"
                >
                  ❌ Cancel
                </button>
              </div>
            </div>
          )}

          {error && <p role="alert" className="mb-2 rounded-lg bg-danger-50 p-2 text-xs text-danger-700">{error}</p>}

          {/* Input Bar */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleInput(input);
            }}
            className="mt-1 flex gap-2"
          >
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask anything or speak…"
              className="input-field min-w-0 flex-1 text-sm"
            />
            <button type="submit" disabled={thinking || !input.trim()} className="btn-primary px-4 disabled:opacity-50">
              Ask
            </button>
          </form>

          {/* Quick 1-Tap Question Chips */}
          <div className="mt-2 flex flex-wrap gap-1.5">
            {[
              { label: 'ML Insights', cmd: 'Tell me my ML insights' },
              { label: 'Stock Summary', cmd: 'Mera total stock kitna hai?' },
              { label: 'Alerts', cmd: 'Any urgent alerts or expiry?' },
              { label: 'Trucks', cmd: 'Any late trucks?' },
            ].map((chip) => (
              <button
                key={chip.label}
                type="button"
                onClick={() => handleInput(chip.cmd)}
                className="rounded-full border border-surface-200 bg-surface-50 px-2.5 py-1 text-[11px] font-semibold text-surface-700 hover:border-brand-400"
              >
                {chip.label}
              </button>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
