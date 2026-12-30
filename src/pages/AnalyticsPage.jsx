import { useCallback, useEffect, useState } from 'react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend,
  PieChart, Pie, Cell,
} from 'recharts';
import { fetchExpiryAlerts, fetchGrowthForecast, fetchImportMovements, fetchWarehouseStats } from '../data/api';

const COLORS = ['#10b981', '#f59e0b', '#ef4444', '#6b7280'];

export default function AnalyticsPage() {
  const [forecast, setForecast] = useState(null);
  const [movements, setMovements] = useState([]);
  const [zones, setZones] = useState([]);
  const [lots, setLots] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    setError('');
    try {
      const [fc, mv, wh, ex] = await Promise.all([
        fetchGrowthForecast('en', 30).catch(() => null),
        fetchImportMovements().catch(() => []),
        fetchWarehouseStats().catch(() => ({ zone_states: [] })),
        fetchExpiryAlerts(3650, true, true).catch(() => ({ lots: [] })),
      ]);
      setForecast(fc);
      setMovements(mv || []);
      setZones(wh?.zone_states || []);
      setLots(ex?.lots || []);
    } catch (err) {
      setError(err.message || 'Could not load analytics.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    window.addEventListener('sanchay:event-delta', refresh);
    return () => window.removeEventListener('sanchay:event-delta', refresh);
  }, [refresh]);

  if (loading) {
    return <div className="p-8 text-center text-surface-500 animate-pulse">Loading real analytics…</div>;
  }

  const items = forecast?.items || [];
  const totalUnits = items.reduce((s, x) => s + Number(x.current_stock || 0), 0);
  const totalValue = items.reduce((s, x) => s + Number(x.inv_value_inr || 0), 0);
  const totalInbound = movements.reduce((s, d) => s + Number(d.inbound || 0), 0);
  const totalOutbound = movements.reduce((s, d) => s + Number(d.outbound || 0), 0);

  const expiryBreakdown = [
    { name: 'Safe', value: lots.filter((l) => l.expiry_status === 'SAFE').length },
    { name: 'Expiring Soon', value: lots.filter((l) => l.expiry_status === 'EXPIRING_SOON').length },
    { name: 'Expired / Critical', value: lots.filter((l) => ['EXPIRED', 'CRITICAL'].includes(l.expiry_status)).length },
    { name: 'No Date', value: lots.filter((l) => l.expiry_status === 'UNKNOWN').length },
  ].filter((d) => d.value > 0);

  return (
    <div className="w-full p-4 md:p-8 space-y-5 animate-fade-in">
      <div>
        <h2 className="text-xl font-bold text-surface-900 md:text-2xl">Hisaab &amp; Analytics</h2>
        <p className="text-xs text-surface-500 mt-0.5">100% real data from your uploaded bills, scans &amp; imports</p>
      </div>

      {error && <p role="alert" className="rounded-xl bg-danger-50 p-3 text-sm text-danger-700">{error}</p>}

      {/* KPI Cards */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4 md:gap-4">
        <div className="panel">
          <div className="text-xs text-surface-500">Total Stock Units</div>
          <div className="mt-1 text-2xl font-bold text-brand-600 md:text-3xl">{totalUnits.toLocaleString('en-IN')}</div>
        </div>
        <div className="panel">
          <div className="text-xs text-surface-500">Stock Value (Est.)</div>
          <div className="mt-1 text-2xl font-bold text-surface-900 md:text-3xl">₹{Math.round(totalValue).toLocaleString('en-IN')}</div>
        </div>
        <div className="panel">
          <div className="text-xs text-surface-500">Total IN Moved</div>
          <div className="mt-1 text-2xl font-bold text-emerald-600 md:text-3xl">{totalInbound.toLocaleString('en-IN')}</div>
        </div>
        <div className="panel">
          <div className="text-xs text-surface-500">Total OUT Moved</div>
          <div className="mt-1 text-2xl font-bold text-amber-600 md:text-3xl">{totalOutbound.toLocaleString('en-IN')}</div>
        </div>
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        {/* Stock by Product */}
        <div className="panel">
          <div className="panel-header">Current Stock by Product</div>
          {items.length === 0 ? (
            <p className="py-12 text-center text-sm text-surface-400">No inventory yet. Scan or add products.</p>
          ) : (
            <ResponsiveContainer width="100%" height={280}>
              <BarChart data={items} margin={{ top: 8, right: 16, bottom: 0, left: -8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
                <XAxis dataKey="sku_id" tick={{ fontSize: 10, fill: '#6b7280' }} />
                <YAxis tick={{ fontSize: 10, fill: '#6b7280' }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: '11px' }} />
                <Bar dataKey="current_stock" name="Stock" fill="#10b981" radius={[6, 6, 0, 0]} />
                <Bar dataKey="forecast_monthly_units" name="30d Forecast" fill="#3b82f6" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>

        {/* Batch Health Pie */}
        <div className="panel">
          <div className="panel-header">Batch Expiry Health</div>
          {expiryBreakdown.length === 0 ? (
            <p className="py-12 text-center text-sm text-surface-400">No tracked batches yet.</p>
          ) : (
            <>
              <ResponsiveContainer width="100%" height={230}>
                <PieChart>
                  <Pie data={expiryBreakdown} cx="50%" cy="50%" innerRadius={55} outerRadius={85} paddingAngle={4} dataKey="value">
                    {expiryBreakdown.map((entry, idx) => (
                      <Cell key={entry.name} fill={COLORS[idx % COLORS.length]} />
                    ))}
                  </Pie>
                  <Tooltip />
                </PieChart>
              </ResponsiveContainer>
              <div className="flex flex-wrap justify-center gap-4 text-xs text-surface-700">
                {expiryBreakdown.map((entry, idx) => (
                  <span key={entry.name} className="flex items-center gap-1.5 font-medium">
                    <i className="h-2.5 w-2.5 rounded-full" style={{ background: COLORS[idx % COLORS.length] }} />
                    {entry.name} ({entry.value})
                  </span>
                ))}
              </div>
            </>
          )}
        </div>
      </div>

      {/* Daily IN vs OUT */}
      <div className="panel">
        <div className="panel-header">Daily Stock Movement (IN vs OUT)</div>
        {movements.length === 0 ? (
          <p className="py-10 text-center text-sm text-surface-400">No imported or logged daily movements yet.</p>
        ) : (
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={movements.slice(-30)} margin={{ top: 8, right: 16, bottom: 0, left: -8 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
              <XAxis dataKey="date" tick={{ fontSize: 10, fill: '#6b7280' }} />
              <YAxis tick={{ fontSize: 10, fill: '#6b7280' }} />
              <Tooltip />
              <Legend wrapperStyle={{ fontSize: '11px' }} />
              <Bar dataKey="inbound" name="Stock IN" fill="#10b981" radius={[4, 4, 0, 0]} />
              <Bar dataKey="outbound" name="Stock OUT" fill="#f59e0b" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        )}
      </div>

      {/* Zone Occupancy */}
      {zones.length > 0 && (
        <div className="panel">
          <div className="panel-header">Active Warehouse Zones</div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {zones.map((z) => {
              const pct = Math.round(Number(z.occupancy_ratio || 0) * 100);
              return (
                <div key={z.zone_id} className="rounded-xl border border-surface-200 bg-surface-50 p-3.5">
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-bold text-surface-900">{z.zone_id}</span>
                    <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                      z.color_state === 'RED' ? 'bg-danger-100 text-danger-700' : z.color_state === 'YELLOW' ? 'bg-amber-100 text-amber-800' : 'bg-emerald-100 text-emerald-800'
                    }`}>
                      {pct}%
                    </span>
                  </div>
                  <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-surface-200">
                    <div
                      className={`h-full rounded-full ${z.color_state === 'RED' ? 'bg-danger-500' : z.color_state === 'YELLOW' ? 'bg-amber-500' : 'bg-emerald-500'}`}
                      style={{ width: `${Math.min(100, pct)}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
