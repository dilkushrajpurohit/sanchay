import { useEffect, useState } from 'react';
import { confirmBusinessEvent, listenForEventDeltas } from '../data/api';
import { useAuth } from '../context/AuthContext';

const speechLanguages = { en: 'en-IN', hi: 'hi-IN', hinglish: 'hi-IN' };

export default function EventStreamNotifications() {
  const { session } = useAuth();
  const [pendingEvent, setPendingEvent] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const language = session?.user?.preferred_language || 'en';

  useEffect(() => {
    const handleConfirmation = (event) => setPendingEvent(event.detail);
    window.addEventListener('sanchay:event-confirmation', handleConfirmation);
    return () => window.removeEventListener('sanchay:event-confirmation', handleConfirmation);
  }, []);

  useEffect(() => {
    if (!session?.user?.business_id) return undefined;
    const controller = new AbortController();
    const listen = async () => {
      let delay = 1000;
      while (!controller.signal.aborted) {
        try {
          await listenForEventDeltas((delta) => {
            window.dispatchEvent(new CustomEvent('sanchay:event-delta', { detail: delta }));
            if (delta.confirmation_required) setPendingEvent(delta);
            if (delta.urgent && delta.tts_message && 'speechSynthesis' in window) {
              window.speechSynthesis.cancel();
              const utterance = new SpeechSynthesisUtterance(delta.tts_message);
              utterance.lang = speechLanguages[language];
              window.speechSynthesis.speak(utterance);
            }
          }, controller.signal);
          delay = 1000;
        } catch (streamError) {
          if (controller.signal.aborted) return;
          setError(streamError.message);
        }
        await new Promise((resolve) => window.setTimeout(resolve, delay));
        delay = Math.min(delay * 2, 10000);
      }
    };
    listen();
    return () => controller.abort();
  }, [session?.user?.business_id, language]);

  const confirm = async (value) => {
    if (!pendingEvent?.event_id || busy) return;
    setBusy(true);
    setError('');
    try {
      await confirmBusinessEvent(pendingEvent.event_id, value);
      setPendingEvent(null);
    } catch (confirmError) {
      setError(confirmError.message);
    } finally {
      setBusy(false);
    }
  };

  if (!pendingEvent) {
    return error
      ? <p role="status" className="fixed bottom-3 right-3 z-[100] rounded-lg bg-surface-900 px-3 py-2 text-xs text-white">{error}</p>
      : null;
  }

  const canConfirm = ['OWNER', 'ANALYST'].includes(session?.user?.role);
  return (
    <aside
      role="alertdialog"
      aria-labelledby="event-confirmation-title"
      className="fixed bottom-4 right-4 z-[100] w-[min(26rem,calc(100vw-2rem))] rounded-2xl border border-amber-300 bg-amber-50 p-4 shadow-xl"
    >
      <h2 id="event-confirmation-title" className="font-semibold text-amber-950">
        {language === 'en' ? 'Please confirm this event' : 'Is event ko confirm karein'}
      </h2>
      <p className="mt-1 text-sm text-amber-900">
        {pendingEvent.confirmation_reason || 'An unusual quantity or new supplier needs review.'}
      </p>
      {error && <p role="alert" className="mt-2 text-sm text-red-700">{error}</p>}
      {canConfirm ? (
        <div className="mt-3 flex gap-2">
          <button type="button" className="btn-primary min-h-11" disabled={busy} onClick={() => confirm(true)}>
            Haan / Confirm
          </button>
          <button type="button" className="btn-secondary min-h-11" disabled={busy} onClick={() => confirm(false)}>
            Nahi / Reject
          </button>
        </div>
      ) : (
        <p className="mt-3 text-sm text-amber-900">Owner confirmation is pending.</p>
      )}
    </aside>
  );
}
