import { useCallback, useEffect, useMemo, useState } from 'react';
import { deleteInventoryLot, fetchExpiryAlerts } from '../data/api';
import { useAuth } from '../context/AuthContext';
import EditLotModal from '../components/EditLotModal';

const filters = [
  { value: 'ALL', label: 'All batches' },
  { value: 'TODAY', label: 'Expiring today' },
  { value: 'SOON', label: 'Next 30 days' },
  { value: 'EXPIRED', label: 'Expired' },
  { value: 'UNKNOWN', label: 'No expiry date' },
];

function formatDate(value) {
  if (!value) return 'No date recorded';
  const parsed = new Date(`${String(value).slice(0, 10)}T00:00:00`);
  return Number.isNaN(parsed.getTime())
    ? 'Invalid date'
    : new Intl.DateTimeFormat('en-IN', {
      day: '2-digit',
      month: 'short',
      year: 'numeric',
    }).format(parsed);
}

function statusLabel(lot) {
  if (lot.expiry_status === 'UNKNOWN') return 'Date missing';
  if (lot.days_to_expiry < 0) return `Expired ${Math.abs(lot.days_to_expiry)}d ago`;
  if (lot.days_to_expiry === 0) return 'Expires today';
  return `${lot.days_to_expiry} days left`;
}

function statusClass(lot) {
  if (lot.days_to_expiry == null) return 'bg-surface-100 text-surface-600';
  if (lot.days_to_expiry <= 1) return 'bg-danger-50 text-danger-700';
  if (lot.expiry_status === 'EXPIRING_SOON') return 'bg-amber-50 text-amber-800';
  return 'bg-brand-50 text-brand-700';
}

export default function ExpiryPage() {
  const { session } = useAuth();
  const canEditLots = ['OWNER', 'ANALYST'].includes(session?.user?.role);
  const [lots, setLots] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('ALL');
  const [search, setSearch] = useState('');
  const [editingLot, setEditingLot] = useState(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState(null);

  const handleDeleteLot = async (lotId) => {
    setError('');
    try {
      await deleteInventoryLot(lotId);
      setConfirmDeleteId(null);
      refresh();
    } catch (requestError) {
      setError(requestError.message || 'Could not delete batch.');
    }
  };

  const refresh = useCallback(async () => {
    setError('');
    try {
      const result = await fetchExpiryAlerts(3650, true);
      setLots(result.lots || []);
    } catch (requestError) {
      setError(requestError.message || 'Could not load expiry batches.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    window.addEventListener('sanchay:event-delta', refresh);
    return () => window.removeEventListener('sanchay:event-delta', refresh);
  }, [refresh]);

  useEffect(() => {
    document.querySelector('iframe[title="3D warehouse with batch expiry locations"]')
      ?.contentWindow?.handleExpiryLots?.(lots);
  }, [lots]);

  const todayLots = lots.filter((lot) => lot.days_to_expiry === 0);
  const expiredLots = lots.filter((lot) => lot.days_to_expiry < 0);
  const soonLots = lots.filter((lot) => lot.days_to_expiry > 0 && lot.days_to_expiry <= 30);
  const totalUnits = lots.reduce(
    (sum, lot) => sum + Number(lot.qty_remaining || 0) + Number(lot.quarantined_qty || 0),
    0,
  );

  const visibleLots = useMemo(() => {
    const query = search.trim().toLowerCase();
    return lots.filter((lot) => {
      const matchesFilter = filter === 'ALL'
        || (filter === 'TODAY' && lot.days_to_expiry === 0)
        || (filter === 'SOON' && lot.days_to_expiry > 0 && lot.days_to_expiry <= 30)
        || (filter === 'EXPIRED' && lot.days_to_expiry < 0)
        || (filter === 'UNKNOWN' && lot.days_to_expiry == null);
      const matchesSearch = !query || [
        lot.sku_id,
        lot.batch_code,
        lot.zone_id,
        lot.rack_id,
        lot.bin_code,
      ].some((value) => String(value || '').toLowerCase().includes(query));
      return matchesFilter && matchesSearch;
    });
  }, [filter, lots, search]);

  const metricCards = [
    { label: 'Tracked products', value: new Set(lots.map((lot) => lot.sku_id)).size, tone: 'text-brand-700' },
    { label: 'Batches with stock', value: lots.length, tone: 'text-surface-900' },
    { label: 'Units in tracked batches', value: totalUnits.toLocaleString(), tone: 'text-surface-900' },
    { label: 'Batches expiring today', value: todayLots.length, detail: `${todayLots.reduce((sum, lot) => sum + Number(lot.qty_remaining || 0) + Number(lot.quarantined_qty || 0), 0).toLocaleString()} units`, tone: 'text-amber-700' },
    { label: 'Expired batches', value: expiredLots.length, tone: 'text-danger-700' },
    { label: 'Expiring in 30 days', value: soonLots.length, tone: 'text-amber-700' },
  ];

  return (
    <div className="w-full space-y-5 p-4 md:p-8 animate-fade-in">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-surface-900">Expiry & Batch Tracker</h1>
          <p className="mt-1 text-sm text-surface-500">
            Stock totals, batch dates and exact rack/bin locations, synced with the 3D warehouse.
          </p>
        </div>
        <button type="button" onClick={refresh} className="btn-secondary min-h-10">
          Refresh batches
        </button>
      </header>

      {error && <p role="alert" className="rounded-lg bg-danger-50 p-3 text-sm text-danger-700">{error}</p>}

      <section className="grid grid-cols-2 gap-3 xl:grid-cols-3">
        {metricCards.map((card) => (
          <article key={card.label} className="panel">
            <p className="text-xs font-medium text-surface-500">{card.label}</p>
            <p className={`mt-1 text-2xl font-bold ${card.tone}`}>{loading ? '—' : card.value}</p>
            {card.detail && <p className="mt-1 text-xs text-surface-500">{card.detail}</p>}
          </article>
        ))}
      </section>

      <section className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <article className="panel overflow-hidden p-0 xl:col-span-2">
          <div className="border-b border-surface-200 p-4">
            <h2 className="font-semibold text-surface-900">3D warehouse · batch expiry locations</h2>
            <p className="mt-1 text-xs text-surface-500">
              Hover or tap a marked shelf for its batch and expiry date. Dates are listed beside the model.
            </p>
          </div>
          <iframe
            src="/3d/index.html"
            title="3D warehouse with batch expiry locations"
            className="h-[480px] w-full border-0"
            onLoad={(event) => event.currentTarget.contentWindow?.handleExpiryLots?.(lots)}
          />
        </article>

        <article className="panel flex min-h-0 flex-col">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="font-semibold text-surface-900">Batch dates & locations</h2>
            <span className="text-xs text-surface-500">{lots.length} batches</span>
          </div>
          <div className="max-h-[480px] space-y-2 overflow-y-auto pr-1">
            {loading && <p className="py-6 text-center text-sm text-surface-400">Loading batch dates…</p>}
            {!loading && lots.length === 0 && !error && (
              <p className="py-6 text-center text-sm text-surface-500">No tracked stock batches yet.</p>
            )}
            {lots.map((lot) => (
              <div key={lot.lot_id} className="rounded-lg border border-surface-200 p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-surface-900">{lot.sku_id}</p>
                    <p className="truncate text-xs text-surface-500">Batch {lot.batch_code || lot.lot_id}</p>
                  </div>
                  <span className={`shrink-0 rounded-full px-2 py-1 text-[10px] font-semibold ${statusClass(lot)}`}>
                    {statusLabel(lot)}
                  </span>
                </div>
                <div className="mt-2 flex flex-wrap justify-between gap-1 text-xs">
                  <span className="font-medium text-surface-700">Expiry: {formatDate(lot.expiry_date)}</span>
                  <span className="text-surface-500">
                    {Number(lot.qty_remaining || 0).toLocaleString()} available
                    {Number(lot.quarantined_qty || 0) > 0
                      ? ` · ${Number(lot.quarantined_qty).toLocaleString()} quarantined`
                      : ''}
                  </span>
                </div>
                <p className="mt-1 text-[11px] text-surface-500">
                  {lot.zone_id} · {lot.rack_id} · {lot.bin_code}
                </p>
              </div>
            ))}
          </div>
        </article>
      </section>

      <section className="panel">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-semibold text-surface-900">All products & batches</h2>
            <p className="mt-1 text-xs text-surface-500">Batch-level on-hand quantity and printed expiry date.</p>
          </div>
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search product, batch, rack…"
            className="input-field w-full sm:max-w-xs"
            aria-label="Search expiry batches"
          />
        </div>
        <div className="mb-4 flex flex-wrap gap-2">
          {filters.map((option) => (
            <button
              key={option.value}
              type="button"
              onClick={() => setFilter(option.value)}
              className={`rounded-full px-3 py-1.5 text-xs font-medium ${
                filter === option.value
                  ? 'bg-brand-600 text-white'
                  : 'border border-surface-200 bg-white text-surface-600 hover:bg-surface-50'
              }`}
            >
              {option.label}
            </button>
          ))}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-left text-xs">
            <thead className="bg-surface-50 uppercase tracking-wide text-surface-500">
              <tr>
                <th className="px-3 py-3">Product / SKU</th>
                <th className="px-3 py-3">Batch</th>
                <th className="px-3 py-3 text-right">Available / quarantined</th>
                <th className="px-3 py-3">Expiry date</th>
                <th className="px-3 py-3">Status</th>
                <th className="px-3 py-3">Warehouse location</th>
                {canEditLots && <th className="px-3 py-3 text-right">Actions</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-surface-100">
              {!loading && visibleLots.length === 0 && (
                <tr>
                  <td colSpan={canEditLots ? 7 : 6} className="px-3 py-10 text-center text-surface-500">
                    No batches match this view.
                  </td>
                </tr>
              )}
              {visibleLots.map((lot) => (
                <tr key={lot.lot_id} className="hover:bg-surface-50">
                  <td className="px-3 py-3 font-semibold text-surface-800">{lot.sku_id}</td>
                  <td className="px-3 py-3 text-surface-600">{lot.batch_code || lot.lot_id}</td>
                  <td className="px-3 py-3 text-right font-medium text-surface-800">
                    {Number(lot.qty_remaining || 0).toLocaleString()}
                    {Number(lot.quarantined_qty || 0) > 0
                      ? ` / ${Number(lot.quarantined_qty).toLocaleString()}`
                      : ''}
                  </td>
                  <td className="px-3 py-3 font-medium text-surface-800">{formatDate(lot.expiry_date)}</td>
                  <td className="px-3 py-3">
                    <span className={`rounded-full px-2 py-1 font-semibold ${statusClass(lot)}`}>
                      {statusLabel(lot)}
                    </span>
                  </td>
                  <td className="px-3 py-3 text-surface-600">
                    {lot.zone_id} · {lot.rack_id}/{lot.bin_code}
                  </td>
                  {canEditLots && (
                    <td className="whitespace-nowrap px-3 py-3 text-right">
                      {confirmDeleteId === lot.lot_id ? (
                        <span className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => handleDeleteLot(lot.lot_id)}
                            className="rounded bg-danger-600 px-2 py-1 text-[11px] font-semibold text-white hover:bg-danger-700"
                          >
                            Confirm
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(null)}
                            className="rounded bg-surface-100 px-2 py-1 text-[11px] font-medium text-surface-600"
                          >
                            Cancel
                          </button>
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => setEditingLot(lot)}
                            className="rounded border border-surface-200 bg-white px-2.5 py-1 text-[11px] font-medium text-surface-700 hover:border-brand-300 hover:text-brand-700"
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(lot.lot_id)}
                            className="rounded border border-danger-200 bg-danger-50 px-2.5 py-1 text-[11px] font-medium text-danger-700 hover:bg-danger-100"
                          >
                            Delete
                          </button>
                        </span>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      {editingLot && (
        <EditLotModal
          lot={editingLot}
          onClose={() => setEditingLot(null)}
          onSaved={refresh}
        />
      )}
    </div>
  );
}
