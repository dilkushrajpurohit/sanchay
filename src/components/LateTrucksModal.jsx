import { useState } from 'react';
import { Link } from 'react-router-dom';
import { MapContainer, Marker, Polyline, Popup, TileLayer } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import { updateWmsOrderStatus } from '../data/api';

export default function LateTrucksModal({ trucks = [], onClose, onUpdated }) {
  const [busyId, setBusyId] = useState(null);
  const [selected, setSelected] = useState(trucks[0] || null);
  const [error, setError] = useState('');

  const setStatus = async (orderId, nextStatus) => {
    setBusyId(orderId);
    setError('');
    try {
      await updateWmsOrderStatus(orderId, nextStatus);
      onUpdated?.();
    } catch (err) {
      setError(err.message || 'Could not update delivery status.');
    } finally {
      setBusyId(null);
    }
  };

  const activeRoute = selected?.routes?.[0];
  const center = activeRoute?.destination || [22.9, 79.0];

  return (
    <div
      className="fixed inset-0 z-[120] flex items-end justify-center bg-black/55 p-0 md:items-center md:p-6"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Trucks and active deliveries"
        className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-t-3xl bg-white shadow-2xl md:rounded-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-surface-200 px-5 py-4">
          <h2 className="text-lg font-bold text-surface-900">🚚 Trucks &amp; Deliveries ({trucks.length})</h2>
          <button
            type="button"
            onClick={onClose}
            className="flex h-10 w-10 items-center justify-center rounded-full bg-surface-100 text-2xl text-surface-600"
          >
            ×
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-4 md:p-5">
          {error && <p role="alert" className="rounded-lg bg-danger-50 p-2.5 text-sm text-danger-700">{error}</p>}

          {trucks.length === 0 ? (
            <div className="py-10 text-center space-y-2">
              <div className="text-4xl">✅</div>
              <p className="text-base font-semibold text-surface-700">No late trucks right now</p>
              <Link to="/logistics" onClick={onClose} className="btn-secondary mt-2">Open Dispatch / Bill Out</Link>
            </div>
          ) : (
            <div className="grid gap-4 lg:grid-cols-2">
              <div className="space-y-2.5">
                {trucks.map((order) => (
                  <article
                    key={order.order_id}
                    onClick={() => setSelected(order)}
                    className={`cursor-pointer rounded-2xl border p-3.5 transition ${
                      selected?.order_id === order.order_id
                        ? 'border-brand-500 bg-brand-50/40'
                        : 'border-surface-200 bg-surface-50'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-bold text-surface-900">{order.order_id} · {order.customer_name}</span>
                      <span className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                        order.is_late ? 'bg-danger-100 text-danger-700' : order.status === 'OUT_FOR_DELIVERY' ? 'bg-info-100 text-info-700' : 'bg-amber-100 text-amber-800'
                      }`}>
                        {order.is_late ? 'LATE' : order.status.replaceAll('_', ' ')}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-surface-600">→ {order.delivery_address} · ETA {order.eta?.formatted || '—'}</p>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {(order.items || []).map((it, idx) => (
                        <span key={idx} className="rounded bg-white px-2 py-0.5 text-[11px] font-semibold text-surface-700 border border-surface-200">
                          {it.qty_allocated} × {it.sku_id} ({it.batch_no})
                        </span>
                      ))}
                    </div>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {order.status !== 'OUT_FOR_DELIVERY' && (
                        <button
                          type="button"
                          disabled={busyId === order.order_id}
                          onClick={(e) => { e.stopPropagation(); setStatus(order.order_id, 'OUT_FOR_DELIVERY'); }}
                          className="min-h-[42px] rounded-xl bg-info-600 px-3 text-xs font-bold text-white hover:bg-info-700"
                        >
                          🚚 Out for Delivery
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={busyId === order.order_id}
                        onClick={(e) => { e.stopPropagation(); setStatus(order.order_id, 'DELIVERED'); }}
                        className="min-h-[42px] rounded-xl bg-emerald-600 px-3 text-xs font-bold text-white hover:bg-emerald-700"
                      >
                        ✅ Mark Delivered
                      </button>
                    </div>
                  </article>
                ))}
              </div>

              <div className="space-y-3">
                <div className="overflow-hidden rounded-2xl border border-surface-200" style={{ height: '280px' }}>
                  <MapContainer center={center} zoom={5} style={{ height: '100%', width: '100%' }}>
                    <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap" />
                    {(selected?.routes || []).map((r, i) => (
                      <div key={i}>
                        {r.origin && <Marker position={r.origin}><Popup>{r.godown_name}</Popup></Marker>}
                        {r.destination && <Marker position={r.destination}><Popup>{selected.delivery_address}</Popup></Marker>}
                        {r.polyline && <Polyline positions={r.polyline} pathOptions={{ color: '#2563eb', weight: 4 }} />}
                      </div>
                    ))}
                  </MapContainer>
                </div>
                <div className="flex flex-wrap gap-2">
                  {activeRoute?.google_maps_url && (
                    <a
                      href={activeRoute.google_maps_url}
                      target="_blank"
                      rel="noreferrer"
                      className="btn-primary flex-1 text-sm"
                    >
                      Live Route ↗
                    </a>
                  )}
                  <Link to="/expiry" onClick={onClose} className="btn-secondary flex-1 text-sm">
                    3D Warehouse Map
                  </Link>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
