import { useState } from 'react';
import { updateInventoryLot } from '../data/api';

export default function EditLotModal({ lot, onClose, onSaved }) {
  const [form, setForm] = useState({
    sku_id: lot.sku_id || '',
    batch_code: lot.batch_code || '',
    qty_remaining: String(lot.qty_remaining ?? 0),
    quarantined_qty: String(lot.quarantined_qty ?? 0),
    zone_id: lot.zone_id || '',
    rack_id: lot.rack_id || '',
    bin_code: lot.bin_code || '',
    expiry_date: lot.expiry_date ? String(lot.expiry_date).slice(0, 10) : '',
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const update = (key, value) => setForm((prev) => ({ ...prev, [key]: value }));

  const handleSubmit = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      await updateInventoryLot(lot.lot_id, {
        sku_id: form.sku_id.trim(),
        batch_code: form.batch_code.trim(),
        qty_remaining: Number(form.qty_remaining),
        quarantined_qty: Number(form.quarantined_qty || 0),
        zone_id: form.zone_id.trim(),
        rack_id: form.rack_id.trim(),
        bin_code: form.bin_code.trim(),
        expiry_date: form.expiry_date || '',
      });
      onSaved?.();
      onClose();
    } catch (err) {
      setError(err.message || 'Could not update batch.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[120] flex items-center justify-center bg-black/50 p-4"
      role="presentation"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="edit-lot-title"
        className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl"
      >
        <div className="flex items-center justify-between border-b border-surface-100 pb-3">
          <h3 id="edit-lot-title" className="text-base font-bold text-surface-900">Edit Batch</h3>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="text-xl text-surface-400 hover:text-surface-700"
          >
            ×
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3 text-xs">
          <label className="block font-medium text-surface-700">
            Product / SKU
            <input
              required
              value={form.sku_id}
              onChange={(e) => update('sku_id', e.target.value)}
              className="input-field mt-1 w-full text-sm"
            />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block font-medium text-surface-700">
              Batch Code
              <input
                required
                value={form.batch_code}
                onChange={(e) => update('batch_code', e.target.value)}
                className="input-field mt-1 w-full text-sm"
              />
            </label>
            <label className="block font-medium text-surface-700">
              Expiry Date
              <input
                type="date"
                value={form.expiry_date}
                onChange={(e) => update('expiry_date', e.target.value)}
                className="input-field mt-1 w-full text-sm"
              />
            </label>
            <label className="block font-medium text-surface-700">
              Available Qty
              <input
                required
                type="number"
                min="0"
                step="any"
                value={form.qty_remaining}
                onChange={(e) => update('qty_remaining', e.target.value)}
                className="input-field mt-1 w-full text-sm"
              />
            </label>
            <label className="block font-medium text-surface-700">
              Quarantined Qty
              <input
                type="number"
                min="0"
                step="any"
                value={form.quarantined_qty}
                onChange={(e) => update('quarantined_qty', e.target.value)}
                className="input-field mt-1 w-full text-sm"
              />
            </label>
            <label className="block font-medium text-surface-700">
              Zone
              <input
                required
                value={form.zone_id}
                onChange={(e) => update('zone_id', e.target.value)}
                className="input-field mt-1 w-full text-sm"
              />
            </label>
            <label className="block font-medium text-surface-700">
              Rack
              <input
                required
                value={form.rack_id}
                onChange={(e) => update('rack_id', e.target.value)}
                className="input-field mt-1 w-full text-sm"
              />
            </label>
          </div>
          <label className="block font-medium text-surface-700">
            Bin Code
            <input
              required
              value={form.bin_code}
              onChange={(e) => update('bin_code', e.target.value)}
              className="input-field mt-1 w-full text-sm"
            />
          </label>
          {error && <p role="alert" className="rounded-lg bg-danger-50 p-2 text-danger-700">{error}</p>}
          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={onClose} className="btn-secondary">Cancel</button>
            <button type="submit" disabled={busy} className="btn-primary disabled:opacity-60">
              {busy ? 'Saving…' : 'Save Changes'}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
