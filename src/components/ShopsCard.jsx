import { useCallback, useEffect, useState } from 'react';
import { createShop, deleteShop, fetchShops, updateShop } from '../data/api';
import { useAuth } from '../context/AuthContext';

const TYPE_OPTIONS = [
  { value: 'SHOP', label: 'Shop', icon: '🏪' },
  { value: 'GODOWN', label: 'Godown', icon: '🏬' },
  { value: 'WAREHOUSE', label: 'Warehouse', icon: '🏭' },
];

const emptyForm = { name: '', shop_type: 'SHOP', city: '', zone_id: '' };

export default function ShopsCard({ dark = false }) {
  const { session } = useAuth();
  const canManage = ['OWNER', 'ANALYST'].includes(session?.user?.role);
  const [shops, setShops] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState(null);
  const [form, setForm] = useState(emptyForm);
  const [busy, setBusy] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState(null);

  const loadShops = useCallback(async () => {
    setError('');
    try {
      setShops(await fetchShops());
    } catch (err) {
      setError(err.message || 'Could not load shops.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadShops();
  }, [loadShops]);

  const openAdd = () => {
    setEditingId(null);
    setForm(emptyForm);
    setError('');
    setFormOpen((v) => (editingId ? true : !v));
  };

  const openEdit = (shop) => {
    setEditingId(shop.shop_id);
    setForm({
      name: shop.name || '',
      shop_type: shop.shop_type || 'SHOP',
      city: shop.city || '',
      zone_id: shop.zone_id || '',
    });
    setError('');
    setFormOpen(true);
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!form.name.trim()) return;
    setBusy(true);
    setError('');
    try {
      if (editingId) {
        await updateShop(editingId, form);
      } else {
        await createShop(form);
      }
      setForm(emptyForm);
      setEditingId(null);
      setFormOpen(false);
      await loadShops();
    } catch (err) {
      setError(err.message || 'Could not save shop.');
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (shopId) => {
    setError('');
    try {
      await deleteShop(shopId);
      setConfirmDeleteId(null);
      await loadShops();
    } catch (err) {
      setError(err.message || 'Could not delete shop.');
    }
  };

  const cardBg = dark
    ? 'border-[#34363F] bg-[#202329] text-zinc-100'
    : 'border-surface-200 bg-white text-surface-900';
  const tileBg = dark
    ? 'border-[#34363F] bg-[#17191E]'
    : 'border-surface-200 bg-surface-50';
  const inputBg = dark
    ? 'border-[#41444E] bg-[#17191E] text-zinc-100 placeholder:text-zinc-500'
    : 'border-surface-200 bg-white text-surface-900';
  const muted = dark ? 'text-zinc-400' : 'text-surface-500';

  return (
    <section
      className={`rounded-2xl border p-4 sm:p-5 space-y-3 ${cardBg}`}
      aria-label="Shops and godowns"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-bold">Shops &amp; Godowns</h2>
          <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
            dark ? 'bg-emerald-500/15 text-emerald-300' : 'bg-brand-50 text-brand-700'
          }`}>
            {shops.length}
          </span>
        </div>
        {canManage && (
          <button
            type="button"
            onClick={openAdd}
            className="rounded-lg bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-[#111318] hover:bg-emerald-400"
          >
            {formOpen && !editingId ? 'Close' : '+ Add'}
          </button>
        )}
      </div>

      {error && <p role="alert" className="rounded-lg bg-red-500/10 p-2 text-xs text-red-400">{error}</p>}

      {formOpen && canManage && (
        <form onSubmit={handleSubmit} className={`grid gap-2 rounded-xl border p-3 sm:grid-cols-5 ${tileBg}`}>
          <input
            required
            value={form.name}
            onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
            placeholder="Name (e.g. Main Godown)"
            aria-label="Shop or godown name"
            className={`min-h-9 rounded-lg border px-2.5 text-xs sm:col-span-2 ${inputBg}`}
          />
          <select
            value={form.shop_type}
            onChange={(e) => setForm((f) => ({ ...f, shop_type: e.target.value }))}
            aria-label="Type"
            className={`min-h-9 rounded-lg border px-2.5 text-xs ${inputBg}`}
          >
            {TYPE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </select>
          <input
            value={form.city}
            onChange={(e) => setForm((f) => ({ ...f, city: e.target.value }))}
            placeholder="City (optional)"
            aria-label="City"
            className={`min-h-9 rounded-lg border px-2.5 text-xs ${inputBg}`}
          />
          <div className="flex gap-1.5">
            <button
              type="submit"
              disabled={busy}
              className="flex-1 rounded-lg bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-[#111318] hover:bg-emerald-400 disabled:opacity-60"
            >
              {busy ? '…' : editingId ? 'Save' : 'Add'}
            </button>
            {editingId && (
              <button
                type="button"
                onClick={() => { setFormOpen(false); setEditingId(null); setForm(emptyForm); }}
                className={`rounded-lg border px-2.5 py-1.5 text-xs ${inputBg}`}
              >
                Cancel
              </button>
            )}
          </div>
        </form>
      )}

      {!loading && shops.length === 0 ? (
        <p className={`text-xs ${muted}`}>No extra shops or godowns added yet.</p>
      ) : (
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {shops.map((shop) => {
            const meta = TYPE_OPTIONS.find((o) => o.value === shop.shop_type) || TYPE_OPTIONS[0];
            return (
              <article
                key={shop.shop_id}
                className={`flex items-center justify-between gap-2 rounded-xl border px-3 py-2.5 ${tileBg}`}
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <span aria-hidden="true" className="text-lg">{meta.icon}</span>
                  <div className="min-w-0">
                    <div className="truncate text-xs font-bold">{shop.name}</div>
                    <div className={`truncate text-[10px] ${muted}`}>
                      {meta.label}{shop.city ? ` · ${shop.city}` : ''}{shop.zone_id ? ` · ${shop.zone_id}` : ''}
                    </div>
                  </div>
                </div>
                {canManage && (
                  confirmDeleteId === shop.shop_id ? (
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => handleDelete(shop.shop_id)}
                        className="rounded bg-red-600 px-2 py-1 text-[10px] font-semibold text-white"
                      >
                        Yes
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteId(null)}
                        className={`rounded border px-1.5 py-1 text-[10px] ${inputBg}`}
                      >
                        No
                      </button>
                    </div>
                  ) : (
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => openEdit(shop)}
                        aria-label={`Edit ${shop.name}`}
                        className={`rounded border px-2 py-1 text-[10px] font-medium ${inputBg}`}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteId(shop.shop_id)}
                        aria-label={`Delete ${shop.name}`}
                        className="rounded border border-red-400/40 px-2 py-1 text-[10px] font-medium text-red-400 hover:bg-red-500/10"
                      >
                        Del
                      </button>
                    </div>
                  )
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
