import { useCallback, useEffect, useRef, useState } from 'react';
import { Scanner } from '@yudiel/react-qr-scanner';
import { useAuth } from '../context/AuthContext';
import { fetchExpiryAlerts } from '../data/api';
import { parseProductLabel, parseQrPayload, recognizeImage } from '../data/scanRecognition';

const speechLanguage = { en: 'en-IN', hi: 'hi-IN', hinglish: 'hi-IN' };

function playFeedback(type, text, language) {
  const AudioContextType = window.AudioContext || window.webkitAudioContext;
  if (AudioContextType && type !== 'info') {
    try {
      const audio = new AudioContextType();
      const oscillator = audio.createOscillator();
      const gain = audio.createGain();
      oscillator.frequency.value = type === 'success' ? 880 : 220;
      gain.gain.value = 0.08;
      oscillator.connect(gain);
      gain.connect(audio.destination);
      if (audio.state === 'suspended') {
        audio.resume().catch((error) => console.warn('Scan beep could not start:', error));
      }
      oscillator.start();
      oscillator.stop(audio.currentTime + 0.12);
      oscillator.onended = () => audio.close();
    } catch (error) {
      console.warn('Scan beep could not play:', error);
    }
  }
  if ('speechSynthesis' in window && 'SpeechSynthesisUtterance' in window) {
    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = speechLanguage[language] || speechLanguage.en;
      window.speechSynthesis.speak(utterance);
    } catch (error) {
      console.warn('Scan voice feedback could not play:', error);
    }
  }
}

export default function ScanStation({ onScan }) {
  const { session } = useAuth();
  const language = session?.user?.preferred_language || 'en';
  const [inputValue, setInputValue] = useState('');
  const [quantity, setQuantity] = useState('1');
  const [scanMetadata, setScanMetadata] = useState({});
  const [mode, setMode] = useState('add');
  const [feedback, setFeedback] = useState(null);
  const [useCamera, setUseCamera] = useState(false);
  const [busy, setBusy] = useState(false);
  const [photoProgress, setPhotoProgress] = useState(null);
  const [photoPreview, setPhotoPreview] = useState('');
  const [availableLots, setAvailableLots] = useState([]);
  const [selectedLots, setSelectedLots] = useState({});
  const [batchFilter, setBatchFilter] = useState('');
  const [scanOutTab, setScanOutTab] = useState('code');
  const processingRef = useRef(false);
  const lastQrRef = useRef({ value: '', time: 0 });

  const loadLots = useCallback(() => {
    fetchExpiryAlerts(3650, true, true)
      .then((res) => setAvailableLots((res.lots || []).filter((l) => Number(l.qty_remaining || 0) > 0)))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (mode === 'remove') loadLots();
    const handleDelta = () => { if (mode === 'remove') loadLots(); };
    window.addEventListener('sanchay:event-delta', handleDelta);
    return () => window.removeEventListener('sanchay:event-delta', handleDelta);
  }, [mode, loadLots]);

  const toggleLot = (lot) => {
    setSelectedLots((prev) => {
      if (prev[lot.lot_id]) {
        const next = { ...prev };
        delete next[lot.lot_id];
        return next;
      }
      return { ...prev, [lot.lot_id]: String(Math.min(1, Number(lot.qty_remaining || 1))) };
    });
  };

  const setLotQty = (lotId, qty, maxQty) => {
    const num = qty === '' ? '' : Math.max(0, Math.min(Number(maxQty || 0), Number(qty)));
    setSelectedLots((prev) => ({ ...prev, [lotId]: num === '' ? '' : String(num) }));
  };

  const handleBatchScanOut = async () => {
    const entries = Object.entries(selectedLots)
      .map(([lotId, qtyRaw]) => ({
        lot: availableLots.find((l) => l.lot_id === lotId),
        qty: Number(qtyRaw),
      }))
      .filter((entry) => entry.lot && Number.isFinite(entry.qty) && entry.qty > 0);
    if (!entries.length) {
      setFeedback({ type: 'error', message: 'Select at least one batch and enter a quantity.' });
      return;
    }
    setBusy(true);
    setFeedback({ type: 'info', message: `Scanning out ${entries.length} batch(es)…` });
    const summary = [];
    const errors = [];
    for (const { lot, qty } of entries) {
      try {
        await onScan(
          {
            id: lot.sku_id,
            quantity: qty,
            lot_id: lot.lot_id,
            batch_id: lot.batch_code,
            zone_id: lot.zone_id,
            rack_id: lot.rack_id,
            bin_code: lot.bin_code,
          },
          'remove',
          qty,
          {
            lot_id: lot.lot_id,
            batch_id: lot.batch_code,
            zone_id: lot.zone_id,
            rack_id: lot.rack_id,
            bin_code: lot.bin_code,
          },
        );
        summary.push(`${qty} × ${lot.batch_code}`);
      } catch (err) {
        errors.push(`${lot.batch_code}: ${err.message || 'failed'}`);
      }
    }
    setBusy(false);
    setSelectedLots({});
    loadLots();
    if (errors.length) {
      setFeedback({ type: 'error', message: `Errors: ${errors.join('; ')}` });
      playFeedback('error', 'Some batches could not be scanned out.', language);
    } else {
      const msg = `Scanned out ${summary.join(', ')}`;
      setFeedback({ type: 'success', message: msg });
      playFeedback('success', msg, language);
    }
  };

  useEffect(() => () => {
    if (photoPreview) URL.revokeObjectURL(photoPreview);
  }, [photoPreview]);

  const submitScan = async (item) => {
    if (processingRef.current) return;
    const requestedQuantity = Number(item.quantity || quantity);
    if (!item.id?.trim()) {
      setFeedback({ type: 'error', message: 'Enter or scan a product code.' });
      return;
    }
    if (!Number.isFinite(requestedQuantity) || requestedQuantity <= 0) {
      setFeedback({ type: 'error', message: 'Quantity must be greater than zero.' });
      return;
    }

    processingRef.current = true;
    setBusy(true);
    setFeedback({ type: 'info', message: 'Saving scan to the inventory ledger…' });
    try {
      const result = await onScan(
        { ...item, quantity: requestedQuantity },
        mode,
        requestedQuantity,
        { ...scanMetadata, ...item },
      );
      if (result?.queued) {
        setFeedback({ type: 'info', message: result.message });
        playFeedback('info', 'Scan saved. It will sync when the connection returns.', language);
      } else {
        const applied = Number(result?.applied_quantity ?? requestedQuantity);
        const hasWarning = (result?.warnings || []).length > 0 || applied < requestedQuantity;
        const type = hasWarning ? 'error' : 'success';
        const action = mode === 'remove' ? 'removed' : mode === 'return' ? 'returned' : 'added';
        const message = hasWarning
          ? (result.warnings || []).join(' ')
            || `Only ${applied} of ${requestedQuantity} requested units were applied.`
          : `${action} ${applied} ${item.unit || 'unit(s)'} of ${item.id}.`;
        setFeedback({ type, message });
        playFeedback(type, message, language);
      }
      if (!result?.queued) {
        setInputValue('');
        setQuantity('1');
        setScanMetadata({});
      }
    } catch (error) {
      setFeedback({ type: 'error', message: error.message || 'Scan failed. Check the code and try again.' });
      playFeedback('error', error.message || 'Scan failed.', language);
    } finally {
      processingRef.current = false;
      setBusy(false);
    }
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    submitScan({ id: inputValue.trim(), quantity: Number(quantity), ...scanMetadata });
  };

  const handleQrScan = (results) => {
    const rawValue = results?.[0]?.rawValue;
    if (!rawValue || processingRef.current) return;
    const now = Date.now();
    if (lastQrRef.current.value === rawValue && now - lastQrRef.current.time < 1200) return;
    lastQrRef.current = { value: rawValue, time: now };
    try {
      submitScan(parseQrPayload(rawValue));
    } catch (error) {
      setFeedback({ type: 'error', message: error.message });
      playFeedback('error', error.message, language);
    }
  };

  const handleProductPhoto = async (event) => {
    const image = event.target.files?.[0];
    if (!image) return;
    const preview = URL.createObjectURL(image);
    setPhotoPreview((previous) => {
      if (previous) URL.revokeObjectURL(previous);
      return preview;
    });
    setPhotoProgress({ status: 'Preparing OCR', progress: 0 });
    setFeedback({ type: 'info', message: 'Reading the product label on this device…' });
    try {
      const result = await recognizeImage(image, (progress) => setPhotoProgress(progress));
      const fields = parseProductLabel(result.text);
      if (!fields.id) throw new Error('No SKU or product code was recognized. Enter it manually.');
      setInputValue(fields.id);
      setQuantity(String(fields.quantity));
      setScanMetadata(fields);
      setFeedback({
        type: 'info',
        message: `Label read (${Math.round(result.confidence * 100)}% OCR confidence). Review the code and quantity, then scan.`,
      });
    } catch (error) {
      setFeedback({ type: 'error', message: error.message || 'Could not read this product label.' });
      playFeedback('error', error.message || 'Could not read the product label.', language);
    } finally {
      setPhotoProgress(null);
      event.target.value = '';
    }
  };

  const modeConfig = {
    add: { label: '📥 Scan In', btnClass: 'btn-primary', btnText: '+ Add' },
    remove: { label: '📤 Scan Out', btnClass: 'btn-danger', btnText: '− Remove' },
    return: { label: '📦 Return', btnClass: '', btnText: '↩ Return' },
  };

  return (
    <div className="panel flex flex-col">
      <div className="panel-header">
        <svg className="w-4 h-4 text-brand-500" fill="none" viewBox="0 0 24 24" stroke="currentColor">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2}
            d="M12 4v1m6 11h2m-6 0h-2v4m0-11v3m0 0h.01M12 12h4.01M16 20h2M4 12h4m12 0h.01M5 8h2a1 1 0 001-1V5a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1zm12 0h2a1 1 0 001-1V5a1 1 0 00-1-1h-2a1 1 0 00-1 1v2a1 1 0 001 1zM5 20h2a1 1 0 001-1v-2a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1z" />
        </svg>
        Scan Item
      </div>

      <div className="flex gap-1 mb-4 bg-surface-100 rounded-lg p-1">
        {Object.entries(modeConfig).map(([key, config]) => (
          <button
            key={key}
            type="button"
            onClick={() => setMode(key)}
            className={`flex-1 px-3 py-2 rounded-md text-xs font-medium transition-all ${
              mode === key ? 'bg-brand-500 text-white shadow-sm' : 'text-surface-600 hover:bg-surface-200'
            }`}
          >
            {config.label}
          </button>
        ))}
      </div>

      {mode === 'remove' && (
        <div className="mb-3 flex gap-1 rounded-lg bg-surface-100 p-1">
          <button
            type="button"
            onClick={() => setScanOutTab('code')}
            className={`flex-1 rounded-md px-3 py-1.5 text-xs font-medium ${
              scanOutTab === 'code' ? 'bg-white text-surface-900 shadow-sm' : 'text-surface-600'
            }`}
          >
            Code / QR
          </button>
          <button
            type="button"
            onClick={() => setScanOutTab('batches')}
            className={`flex-1 rounded-md px-3 py-1.5 text-xs font-medium ${
              scanOutTab === 'batches' ? 'bg-white text-surface-900 shadow-sm' : 'text-surface-600'
            }`}
          >
            Select Batches ({availableLots.length})
          </button>
        </div>
      )}

      {mode === 'remove' && scanOutTab === 'batches' ? (
        <div className="mb-4 space-y-2">
          <input
            type="text"
            value={batchFilter}
            onChange={(e) => setBatchFilter(e.target.value)}
            placeholder="Search batch or product…"
            className="input-field w-full text-xs"
          />
          <div className="max-h-60 space-y-1.5 overflow-y-auto pr-1">
            {availableLots
              .filter((lot) => {
                const q = batchFilter.trim().toLowerCase();
                if (!q) return true;
                return [lot.sku_id, lot.batch_code, lot.zone_id, lot.bin_code]
                  .some((v) => String(v || '').toLowerCase().includes(q));
              })
              .map((lot) => {
                const checked = Object.prototype.hasOwnProperty.call(selectedLots, lot.lot_id);
                return (
                  <div
                    key={lot.lot_id}
                    className={`flex items-center gap-2 rounded-lg border p-2 text-xs ${
                      checked ? 'border-danger-300 bg-danger-50/40' : 'border-surface-200 bg-surface-50'
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleLot(lot)}
                      aria-label={`Select batch ${lot.batch_code}`}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-semibold text-surface-800">{lot.sku_id}</div>
                      <div className="truncate text-[10px] text-surface-500">
                        {lot.batch_code} · {lot.zone_id} · Avl {Number(lot.qty_remaining).toLocaleString()}
                        {lot.expiry_date ? ` · Exp ${String(lot.expiry_date).slice(0, 10)}` : ''}
                      </div>
                    </div>
                    {checked && (
                      <input
                        type="number"
                        min="0.01"
                        max={Number(lot.qty_remaining)}
                        step="any"
                        value={selectedLots[lot.lot_id]}
                        onChange={(e) => setLotQty(lot.lot_id, e.target.value, lot.qty_remaining)}
                        className="input-field w-20 text-right text-xs"
                        aria-label={`Quantity for ${lot.batch_code}`}
                      />
                    )}
                  </div>
                );
              })}
            {!availableLots.length && (
              <p className="py-4 text-center text-xs text-surface-400">No batches in stock</p>
            )}
          </div>
          <button
            type="button"
            disabled={busy || !Object.keys(selectedLots).length}
            onClick={handleBatchScanOut}
            className="btn-danger w-full disabled:opacity-50"
          >
            {busy ? 'Scanning out…' : `− Scan Out Selected (${Object.keys(selectedLots).length})`}
          </button>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="mb-4 grid grid-cols-[1fr_6rem_auto] gap-2">
          <input
            type="text"
            value={inputValue}
            onChange={(event) => setInputValue(event.target.value)}
            placeholder="Product code or QR..."
            aria-label="Product code"
            className="input-field min-w-0"
          />
          <input
            type="number"
            min="0.01"
            step="any"
            value={quantity}
            onChange={(event) => setQuantity(event.target.value)}
            aria-label="Quantity"
            className="input-field"
          />
          <button type="submit" disabled={busy} className={modeConfig[mode].btnClass || 'btn-primary'}>
            {busy ? '…' : modeConfig[mode].btnText}
          </button>
        </form>
      )}

      <label className="btn-secondary mb-3 flex cursor-pointer items-center justify-center gap-2">
        <span>📷 Scan product label photo</span>
        <input
          type="file"
          accept="image/*"
          capture="environment"
          className="sr-only"
          onChange={handleProductPhoto}
          disabled={busy || photoProgress !== null}
        />
      </label>
      {photoProgress !== null && (
        <>
          <p role="status" className="mb-1 text-xs text-surface-500">
            {photoProgress.status}: {Math.round(photoProgress.progress * 100)}%
          </p>
          <progress className="mb-3 h-2 w-full" value={photoProgress.progress} max="1" aria-label="OCR progress" />
        </>
      )}
      {photoPreview && (
        <img src={photoPreview} alt="Captured product label preview" className="mb-3 max-h-40 self-center rounded-lg object-contain" />
      )}

      <button type="button" onClick={() => setUseCamera(!useCamera)} className="btn-secondary mb-3 w-full">
        {useCamera ? '⏹ Close Camera' : '📷 Open Barcode / QR Scanner'}
      </button>
      {useCamera && (
        <div className="relative mb-3 min-h-[350px] w-full overflow-hidden rounded-lg border border-surface-200">
          <Scanner onScan={handleQrScan} />
        </div>
      )}

      {feedback && (
        <div
          role="status"
          className={`animate-alert-slide rounded-lg border px-4 py-3 text-sm font-medium ${
            feedback.type === 'success'
              ? 'border-brand-200 bg-brand-50 text-brand-700'
              : feedback.type === 'error'
                ? 'border-danger-100 bg-danger-50 text-danger-700'
                : 'border-surface-200 bg-surface-50 text-surface-700'
          }`}
        >
          {feedback.type === 'success' ? '✅' : feedback.type === 'error' ? '⚠️' : 'ℹ️'} {feedback.message}
        </div>
      )}
    </div>
  );
}
