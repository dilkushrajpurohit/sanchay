import { useCallback, useEffect, useState } from 'react';
import { MapContainer, Marker, Polyline, Popup, TileLayer } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import L from 'leaflet';
import BillOutPlanner from '../components/BillOutPlanner';
import { fetchWmsOrders, fetchWmsTrucks, updateWmsOrderStatus } from '../data/api';

delete L.Icon.Default.prototype._getIconUrl;
L.Icon.Default.mergeOptions({
  iconRetinaUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon-2x.png',
  iconUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon.png',
  shadowUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-shadow.png',
});

export default function LogisticsPage() {
  const [activeTab, setActiveTab] = useState('billout');
  const [trucks, setTrucks] = useState([]);
  const [orders, setOrders] = useState([]);
  const [error, setError] = useState('');

  const loadFleet = useCallback(() => {
    Promise.all([fetchWmsTrucks(), fetchWmsOrders(30)])
      .then(([t, o]) => {
        setTrucks(t || []);
        setOrders(o || []);
      })
      .catch((err) => setError(err.message || 'Could not load fleet data.'));
  }, []);

  useEffect(() => {
    loadFleet();
    window.addEventListener('sanchay:event-delta', loadFleet);
    return () => window.removeEventListener('sanchay:event-delta', loadFleet);
  }, [loadFleet]);

  const markStatus = async (orderId, status) => {
    try {
      await updateWmsOrderStatus(orderId, status);
      loadFleet();
    } catch (err) {
      setError(err.message);
    }
  };

  const activeOrders = orders.filter((o) => o.status !== 'DELIVERED');

  return (
    <div className="w-full p-4 md:p-8 space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-surface-900 md:text-2xl">Send / Trucks &amp; Bill Out</h2>
          <p className="text-xs text-surface-500 mt-0.5">Smart godown selection, load planning &amp; real fleet orders</p>
        </div>
        <div className="flex gap-1 rounded-xl bg-surface-200/70 p-1">
          <button
            type="button"
            onClick={() => setActiveTab('billout')}
            className={`min-h-[42px] rounded-lg px-4 text-sm font-semibold ${
              activeTab === 'billout' ? 'bg-white text-surface-900 shadow-sm' : 'text-surface-600'
            }`}
          >
            Smart Bill Out
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('fleet')}
            className={`min-h-[42px] rounded-lg px-4 text-sm font-semibold ${
              activeTab === 'fleet' ? 'bg-white text-surface-900 shadow-sm' : 'text-surface-600'
            }`}
          >
            Fleet Map ({activeOrders.length})
          </button>
        </div>
      </div>

      {error && <p role="alert" className="rounded-xl bg-danger-50 p-3 text-sm text-danger-700">{error}</p>}

      {activeTab === 'billout' ? (
        <BillOutPlanner />
      ) : (
        <div className="space-y-5">
          <div className="panel overflow-hidden p-0">
            <div className="flex items-center justify-between border-b border-surface-200 px-4 py-3">
              <span className="text-sm font-bold text-surface-900">Live Fleet &amp; Active Routes</span>
              <span className="text-xs text-surface-500">
                {trucks.filter((t) => t.status === 'Available').length} Available · {activeOrders.length} Active Orders
              </span>
            </div>
            <div style={{ height: '380px' }}>
              <MapContainer center={[22.9, 79.0]} zoom={5} style={{ height: '100%', width: '100%' }}>
                <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap" />
                {trucks.map((t) => (
                  <Marker key={t.truck_id} position={[Number(t.current_lat), Number(t.current_lng)]}>
                    <Popup>
                      <b>{t.vehicle_number}</b> ({t.capacity_tons}T)<br />
                      Driver: {t.driver_name}<br />
                      Status: {t.status}
                    </Popup>
                  </Marker>
                ))}
                {activeOrders.flatMap((o) => (o.route || []).map((r, idx) => (
                  <div key={`${o.order_id}-${idx}`}>
                    {r.destination && (
                      <Marker position={r.destination}>
                        <Popup><b>{o.order_id}</b> · {o.customer_name}<br />{o.delivery_address}</Popup>
                      </Marker>
                    )}
                    {r.polyline && (
                      <Polyline positions={r.polyline} pathOptions={{ color: '#2563eb', weight: 4, opacity: 0.8 }} />
                    )}
                  </div>
                )))}
              </MapContainer>
            </div>
          </div>

          <section className="panel space-y-3">
            <h3 className="text-base font-bold text-surface-900">Active Dispatch Orders ({activeOrders.length})</h3>
            {activeOrders.length === 0 ? (
              <p className="py-8 text-center text-sm text-surface-400">No active dispatches yet. Create one in Smart Bill Out.</p>
            ) : (
              <div className="grid gap-3 md:grid-cols-2">
                {activeOrders.map((o) => (
                  <article key={o.order_id} className="rounded-xl border border-surface-200 bg-surface-50 p-3.5 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-surface-900">{o.order_id} · {o.customer_name}</span>
                      <span className="badge-info">{o.status.replaceAll('_', ' ')}</span>
                    </div>
                    <p className="text-xs text-surface-600">→ {o.delivery_address} · {o.total_weight_tons}T · ETA {o.eta?.formatted || '—'}</p>
                    <div className="flex flex-wrap gap-2 pt-1">
                      {o.status !== 'OUT_FOR_DELIVERY' && (
                        <button type="button" onClick={() => markStatus(o.order_id, 'OUT_FOR_DELIVERY')} className="min-h-[42px] rounded-xl bg-info-600 px-3 text-xs font-bold text-white">
                          🚚 Out for Delivery
                        </button>
                      )}
                      <button type="button" onClick={() => markStatus(o.order_id, 'DELIVERED')} className="min-h-[42px] rounded-xl bg-emerald-600 px-3 text-xs font-bold text-white">
                        ✅ Mark Delivered
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
