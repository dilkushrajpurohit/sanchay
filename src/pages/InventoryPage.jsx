import { useState, useEffect, useCallback } from 'react';
import {
  deleteInventoryLot,
  fetchExpiryAlerts,
  fetchInventory,
} from '../data/api';
import EditLotModal from '../components/EditLotModal';
import WarehousePitchMap from '../components/WarehousePitchMap';
import GrowthForecastCard from '../components/GrowthForecastCard';

export default function InventoryPage() {
  const [allData, setAllData] = useState([]);
  const [lots, setLots] = useState([]);
  const [batchFilter, setBatchFilter] = useState('');
  const [editingLot, setEditingLot] = useState(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState(null);
  const [batchError, setBatchError] = useState('');
  const [filter, setFilter] = useState('');
  const [loading, setLoading] = useState(true);

  const refreshInventory = useCallback(() => {
    fetchInventory(10000).then((res) => {
      setAllData(res.data || []);
      setLoading(false);
    }).catch(() => setLoading(false));
    fetchExpiryAlerts(3650, true, true)
      .then((res) => setLots(res.lots || []))
      .catch(() => {});
  }, []);

  const handleDeleteLot = async (lotId) => {
    setBatchError('');
    try {
      await deleteInventoryLot(lotId);
      setConfirmDeleteId(null);
      refreshInventory();
    } catch (err) {
      setBatchError(err.message || 'Could not delete batch.');
    }
  };

  useEffect(() => {
    refreshInventory();
    window.addEventListener('sanchay:event-delta', refreshInventory);
    return () => window.removeEventListener('sanchay:event-delta', refreshInventory);
  }, [refreshInventory]);

  // Filter data by search term
  const q = filter.toLowerCase().trim();
  const filtered = q
    ? allData.filter((r) =>
        String(r.Product_ID || '').toLowerCase().includes(q) ||
        String(r.SKU_ID || '').toLowerCase().includes(q) ||
        String(r.Warehouse_ID || '').toLowerCase().includes(q) ||
        String(r.Product_Name || '').toLowerCase().includes(q)
      )
    : allData;

  return (
    <div className="w-full p-4 md:p-8 space-y-5 animate-fade-in">
      <div>
        <h2 className="text-xl font-bold text-surface-900">Inventory & Predictions</h2>
        <p className="text-sm text-surface-500 mt-0.5">Master list, warehouse map, and demand predictor</p>
      </div>

      {/* Master Inventory Table with Search */}
      <div className="panel">
        <div className="flex items-center justify-between mb-4">
          <div className="panel-header">Master Inventory List</div>
          <div className="relative w-72">
            <svg className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-surface-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
            </svg>
            <input
              type="text"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter by product, SKU, warehouse..."
              className="input-field w-full pl-10 text-sm"
            />
            {filter && (
              <button onClick={() => setFilter('')}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-surface-400 hover:text-surface-600 text-sm">✕</button>
            )}
          </div>
        </div>

        {loading ? (
          <div className="text-center py-12 text-surface-400 text-sm animate-pulse">Loading inventory...</div>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-surface-200" style={{ maxHeight: '400px', overflowY: 'auto' }}>
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-surface-50 z-10">
                <tr>
                  <th className="px-3 py-2.5 text-left text-surface-500 font-semibold text-[10px] uppercase tracking-wider">Product ID</th>
                  <th className="px-3 py-2.5 text-left text-surface-500 font-semibold text-[10px] uppercase tracking-wider">SKU</th>
                  <th className="px-3 py-2.5 text-left text-surface-500 font-semibold text-[10px] uppercase tracking-wider">Warehouse</th>
                  <th className="px-3 py-2.5 text-right text-surface-500 font-semibold text-[10px] uppercase tracking-wider">Stock</th>
                  <th className="px-3 py-2.5 text-right text-surface-500 font-semibold text-[10px] uppercase tracking-wider">Reorder Pt</th>
                  <th className="px-3 py-2.5 text-right text-surface-500 font-semibold text-[10px] uppercase tracking-wider">Units Sold</th>
                  <th className="px-3 py-2.5 text-right text-surface-500 font-semibold text-[10px] uppercase tracking-wider">Unit Cost</th>
                  <th className="px-3 py-2.5 text-center text-surface-500 font-semibold text-[10px] uppercase tracking-wider">Status</th>
                </tr>
              </thead>
              <tbody>
                {filtered.length === 0 ? (
                  <tr><td colSpan={8} className="text-center py-8 text-surface-400">No results found</td></tr>
                ) : filtered.map((r, i) => {
                  const stock = Number(r.Inventory_Level || 0);
                  const reorder = Number(r.Reorder_Point || 0);
                  const isLow = stock < reorder;
                  return (
                    <tr key={i} className={`border-t border-surface-100 hover:bg-surface-50 transition-colors ${isLow ? 'bg-danger-50/30' : ''}`}>
                      <td className="px-3 py-2 font-medium text-surface-800">{r.Product_ID}</td>
                      <td className="px-3 py-2 text-surface-600">{r.SKU_ID}</td>
                      <td className="px-3 py-2 text-surface-600">{r.Warehouse_ID}</td>
                      <td className={`px-3 py-2 text-right font-semibold ${isLow ? 'text-danger-600' : 'text-surface-800'}`}>{stock}</td>
                      <td className="px-3 py-2 text-right text-surface-600">{reorder}</td>
                      <td className="px-3 py-2 text-right text-surface-600">{r.Units_Sold}</td>
                      <td className="px-3 py-2 text-right text-surface-600">₹{r.Unit_Cost}</td>
                      <td className="px-3 py-2 text-center">
                        <span className={`inline-block text-[9px] font-semibold px-2 py-0.5 rounded-full ${
                          isLow ? 'bg-danger-100 text-danger-700' : 'bg-brand-50 text-brand-700'
                        }`}>
                          {isLow ? 'LOW' : 'OK'}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <div className="mt-2 text-[10px] text-surface-400 text-right">
          Showing {filtered.length} results
        </div>
      </div>

      {/* Batches & Lots Table with Edit / Delete */}
      <div className="panel">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="panel-header mb-0">Batches &amp; Lots ({lots.length})</div>
          <input
            type="text"
            value={batchFilter}
            onChange={(e) => setBatchFilter(e.target.value)}
            placeholder="Search batch, SKU, bin…"
            className="input-field w-full text-xs sm:w-64"
          />
        </div>
        {batchError && <p role="alert" className="mb-2 rounded-lg bg-danger-50 p-2 text-xs text-danger-700">{batchError}</p>}
        {/* Mobile visual cards (zero horizontal overflow) */}
        <div className="space-y-2.5 md:hidden">
          {lots
            .filter((lot) => {
              const bq = batchFilter.trim().toLowerCase();
              if (!bq) return true;
              return [lot.sku_id, lot.batch_code, lot.zone_id, lot.rack_id, lot.bin_code]
                .some((v) => String(v || '').toLowerCase().includes(bq));
            })
            .map((lot) => (
              <article key={lot.lot_id} className="rounded-2xl border border-surface-200 bg-surface-50 p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2.5">
                    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-100 text-xl">📦</span>
                    <div className="min-w-0">
                      <div className="truncate text-base font-bold text-surface-900">{lot.sku_id}</div>
                      <div className="truncate text-xs text-surface-500">
                        {lot.batch_code || lot.lot_id} · {lot.expiry_date ? String(lot.expiry_date).slice(0, 10) : 'No expiry'}
                      </div>
                    </div>
                  </div>
                  <div className="shrink-0 text-right">
                    <div className="text-xl font-bold text-brand-700">{Number(lot.qty_remaining || 0).toLocaleString()}</div>
                    <div className="text-[10px] text-surface-500">{lot.zone_id}</div>
                  </div>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setEditingLot(lot)}
                    className="min-h-[48px] rounded-xl border border-surface-300 bg-white text-sm font-bold text-surface-800"
                  >
                    ✏️ Edit
                  </button>
                  {confirmDeleteId === lot.lot_id ? (
                    <button
                      type="button"
                      onClick={() => handleDeleteLot(lot.lot_id)}
                      className="min-h-[48px] rounded-xl bg-danger-600 text-sm font-bold text-white"
                    >
                      Confirm
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteId(lot.lot_id)}
                      className="min-h-[48px] rounded-xl border border-danger-200 bg-danger-50 text-sm font-bold text-danger-700"
                    >
                      🗑️ Delete
                    </button>
                  )}
                </div>
              </article>
            ))}
          {!lots.length && <p className="py-6 text-center text-sm text-surface-400">No batches found</p>}
        </div>

        {/* Desktop full-width table */}
        <div className="hidden md:block overflow-x-auto rounded-lg border border-surface-200" style={{ maxHeight: '380px', overflowY: 'auto' }}>
          <table className="w-full min-w-[700px] text-xs">
            <thead className="sticky top-0 z-10 bg-surface-50 text-[10px] uppercase tracking-wider text-surface-500">
              <tr>
                <th className="px-3 py-2.5 text-left">Product / SKU</th>
                <th className="px-3 py-2.5 text-left">Batch</th>
                <th className="px-3 py-2.5 text-left">Location</th>
                <th className="px-3 py-2.5 text-right">Qty</th>
                <th className="px-3 py-2.5 text-left">Expiry</th>
                <th className="px-3 py-2.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-surface-100">
              {lots
                .filter((lot) => {
                  const bq = batchFilter.trim().toLowerCase();
                  if (!bq) return true;
                  return [lot.sku_id, lot.batch_code, lot.zone_id, lot.rack_id, lot.bin_code]
                    .some((v) => String(v || '').toLowerCase().includes(bq));
                })
                .map((lot) => (
                  <tr key={lot.lot_id} className="hover:bg-surface-50">
                    <td className="px-3 py-2 font-semibold text-surface-800">{lot.sku_id}</td>
                    <td className="px-3 py-2 text-surface-600">{lot.batch_code || lot.lot_id}</td>
                    <td className="px-3 py-2 text-surface-500">{lot.zone_id} · {lot.rack_id}/{lot.bin_code}</td>
                    <td className="px-3 py-2 text-right font-semibold text-surface-800">
                      {Number(lot.qty_remaining || 0).toLocaleString()}
                      {Number(lot.quarantined_qty || 0) > 0 && (
                        <span className="ml-1 text-[10px] text-amber-600">({Number(lot.quarantined_qty).toLocaleString()} Q)</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-surface-600">
                      {lot.expiry_date ? String(lot.expiry_date).slice(0, 10) : '—'}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 text-right">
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
                  </tr>
                ))}
              {!lots.length && (
                <tr><td colSpan={6} className="px-3 py-8 text-center text-surface-400">No batches found</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {editingLot && (
        <EditLotModal
          lot={editingLot}
          onClose={() => setEditingLot(null)}
          onSaved={refreshInventory}
        />
      )}

      {/* Two column: Map + Live Growth Forecast */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 relative z-0">
        {/* Warehouse Map + Pitch Me Warehouse */}
        <WarehousePitchMap />

        {/* Real Database Forecast */}
        <GrowthForecastCard />
      </div>
    </div>
  );
}
