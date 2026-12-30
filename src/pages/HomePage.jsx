import { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { fetchKPIs, fetchGrowthForecast } from '../data/api';
import WorkerHome from '../components/WorkerHome';
import { useAuth } from '../context/AuthContext';
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend } from 'recharts';
import DashboardScanTools from '../components/DashboardScanTools';
import ExpirySummary from '../components/ExpirySummary';
import ImportMovementChart from '../components/ImportMovementChart';
import MandiFeed from '../components/MandiFeed';
import ShopsCard from '../components/ShopsCard';
import GrowthForecastCard from '../components/GrowthForecastCard';

const globalPages = [
  { title: 'Home', path: '/', tags: ['dashboard', 'kpi', 'overview', 'quick access'] },
  { title: 'Alerts', path: '/alerts', tags: ['notifications', 'warnings', 'stockout', 'recent alerts'] },
  { title: 'Inventory', path: '/inventory', tags: ['stock', 'items', 'products', 'search', 'map', 'inventory & predictions', 'warehouse locations', 'demand predictor'] },
  { title: 'Expiry & Batches', path: '/expiry', tags: ['expiry', 'expiring today', 'batch dates', 'shelf life', 'warehouse lots'] },
  { title: 'Mandi Map', path: '/mandi-map', tags: ['mandi', 'market prices', 'bhav', 'wheat', 'rice', 'local market intelligence'] },
  { title: 'Events Ledger', path: '/events', tags: ['event history', 'csv import', 'tally import', 'source filter', 'stock changes'] },
  { title: 'QR Scan', path: '/scan', tags: ['barcode', 'scanner', 'camera', 'check-in', 'scan item', 'scan new item', 'return', 'returns'] },
  { title: 'Analytics', path: '/analytics', tags: ['charts', 'graphs', 'revenue', 'sku comparison', 'heatmap', 'supply chain kpis', 'warehouse comparison', 'top products by revenue', 'stock health overview', 'units sold vs inventory'] },
  { title: 'Live Feed', path: '/live-feed', tags: ['camera', 'vision', 'engine', 'detection', 'live computer vision', 'recent scan log'] },
  { title: 'ML Insights', path: '/ml-insights', tags: ['predictions', 'demand forecasting', 'risk', 'machine learning demand predictor', 'top stockout risk products'] },
  { title: 'Logistics', path: '/logistics', tags: ['trucks', 'shipments', 'fleet', 'routes', 'fleet tracking overview', 'active map'] },
];

function AnalystDashboard() {
  const [kpis, setKpis] = useState(null);
  const [chartData, setChartData] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState([]);
  const navigate = useNavigate();

  const refreshDashboard = useCallback(() => {
    fetchKPIs().then(setKpis).catch(() => {});
    fetchGrowthForecast('en', 30)
      .then((fc) => setChartData((fc?.items || []).map((item) => ({
        product_id: item.sku_id,
        inventory: item.current_stock,
        reorder_point: Math.round(item.reorder_point),
      }))))
      .catch(() => setChartData([]));
  }, []);

  useEffect(() => {
    refreshDashboard();
    window.addEventListener('sanchay:event-delta', refreshDashboard);
    return () => window.removeEventListener('sanchay:event-delta', refreshDashboard);
  }, [refreshDashboard]);

  const handleSearch = (val) => {
    setSearchQuery(val);
    if (!val.trim()) {
      setSearchResults([]);
      return;
    }
    const q = val.toLowerCase();
    const matches = globalPages.filter(p => 
      p.title.toLowerCase().includes(q) || 
      p.tags.some(t => t.toLowerCase().includes(q))
    );
    setSearchResults(matches);
  };

  const metrics = kpis ? [
    { label: 'Active SKUs', value: kpis.active_skus?.toLocaleString(), change: 'In inventory', up: true, color: 'text-brand-600' },
    { label: 'Stockout Events', value: kpis.stockout_events, change: kpis.stockout_events > 0 ? 'Needs attention' : '0', up: false, color: 'text-danger-500' },
    { label: 'Avg Inventory Level', value: kpis.average_inventory_level?.toLocaleString(), change: 'Stable', up: true, color: 'text-info-500' },
    {
      label: 'Stock Value (estimated)',
      value: kpis.total_stock_value == null
        ? '—'
        : `₹${Number(kpis.total_stock_value).toLocaleString('en-IN')}`,
      change: `${kpis.valued_skus || 0} priced SKUs`,
      up: true,
      color: 'text-brand-600',
    },
    { label: 'Imported Units Moved', value: Number(kpis.units_moved || 0).toLocaleString('en-IN'), change: 'IN + OUT history', up: true, color: 'text-info-500' },
    { label: 'Expiry Risk Batches', value: kpis.expiry_risk_count || 0, change: 'Expired / next 30 days', up: false, color: 'text-amber-600' },
  ] : [];

  const quickLinks = [
    { label: '+ Bill', path: '/scan', icon: '🧾', bg: 'bg-emerald-600 hover:bg-emerald-500 text-white' },
    { label: 'Stock', path: '/inventory', icon: '📦', bg: 'bg-blue-600 hover:bg-blue-500 text-white' },
    { label: 'Send', path: '/logistics', icon: '🚚', bg: 'bg-orange-500 hover:bg-orange-400 text-white' },
    { label: 'Mandi', path: '/mandi-map', icon: '🗺️', bg: 'bg-purple-600 hover:bg-purple-500 text-white' },
    { label: 'Hisaab', path: '/analytics', icon: '📊', bg: 'bg-teal-600 hover:bg-teal-500 text-white' },
    { label: 'Alerts', path: '/alerts', icon: '🔔', bg: 'bg-red-600 hover:bg-red-500 text-white' },
  ];

  return (
    <div className="w-full p-4 md:p-8 space-y-6 animate-fade-in">
      {/* Welcome Header */}
      <div className="flex flex-col md:flex-row items-start md:items-center justify-between z-50 gap-3">
        <h1 className="text-xl font-bold text-surface-900">Dashboard</h1>
        <div className="relative w-full md:w-80 z-50">
          <svg className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-surface-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
          </svg>
          <input
            type="text"
            value={searchQuery}
            placeholder="Search for pages & features (e.g. Demand Predictor)..."
            onChange={(e) => handleSearch(e.target.value)}
            className="input-field w-full pl-10"
          />
          {searchQuery && (
            <button onClick={() => handleSearch('')}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-surface-400 hover:text-surface-600 text-sm">✕</button>
          )}
          {searchQuery && (
            <div className="absolute left-0 right-0 top-full mt-2 bg-white rounded-xl border border-surface-200 shadow-elevated overflow-hidden z-[60]">
              <div className="max-h-60 overflow-y-auto">
                {searchResults.length === 0 ? (
                  <div className="p-4 text-center text-sm text-surface-500">No matching pages</div>
                ) : (
                  searchResults.map((r, i) => (
                    <div key={i} className="px-4 py-3 hover:bg-surface-50 cursor-pointer border-b border-surface-100 last:border-0"
                      onClick={() => { handleSearch(''); navigate(r.path); }}>
                      <div className="font-medium text-surface-800 text-sm">{r.title}</div>
                      <div className="text-[10px] text-surface-400 mt-0.5">{r.tags.join(', ')}</div>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* KPI Cards */}
      {kpis && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6 gap-4">
          {metrics.map((m, i) => (
            <div key={i} className="panel">
              <div className="text-xs text-surface-500 font-medium mb-1">{m.label}</div>
              <div className="flex items-end gap-3">
                <span className={`text-3xl font-bold ${m.color}`}>{m.value}</span>
                <span className={`text-xs font-medium mb-1 ${m.up ? 'text-brand-600' : 'text-danger-500'}`}>
                  {m.up ? '↑' : '↓'} {m.change}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Quick Links */}
      <div className="grid grid-cols-2 gap-3.5 md:grid-cols-3 md:gap-5 xl:grid-cols-6">
        {quickLinks.map((link) => (
          <button
            key={link.path}
            onClick={() => navigate(link.path)}
            className={`flex min-h-[116px] flex-col items-center justify-center gap-2 rounded-2xl p-4 shadow-md transition active:scale-95 ${link.bg}`}
          >
            <span className="text-4xl">{link.icon}</span>
            <span className="text-lg font-bold">{link.label}</span>
          </button>
        ))}
      </div>

      {/* Demand Bar Chart */}
      {chartData && (
        <div className="panel">
          <div className="panel-header mb-4">Inventory vs Reorder Point (Top 10 by Demand)</div>
          <ResponsiveContainer width="100%" height={280}>
            <BarChart data={chartData} margin={{ top: 8, right: 16, bottom: 0, left: -8 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
              <XAxis dataKey="product_id" tick={{ fontSize: 9, fill: '#9ca3af' }} interval={0} height={40} />
              <YAxis tick={{ fontSize: 9, fill: '#9ca3af' }} />
              <Tooltip cursor={{ fill: 'transparent' }} contentStyle={{ borderRadius: '8px', border: '1px solid #e5e7eb', fontSize: '11px', boxShadow: '0 4px 12px rgba(0,0,0,0.08)' }} />
              <Legend wrapperStyle={{ fontSize: '10px' }} />
              <Bar dataKey="inventory" name="Inventory" fill="#3b82f6" radius={[4, 4, 0, 0]} />
              <Bar dataKey="reorder_point" name="Reorder Point" fill="#ef4444" radius={[4, 4, 0, 0]} opacity={0.7} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}

      {/* System Status */}
      <div className="panel">
        <div className="panel-header">System Status</div>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mt-2">
          <StatusItem label="Backend API" status="online" />
          <StatusItem label="ML Model" status="trained" />
          <StatusItem label="Vision Engine" status="standby" />
          <StatusItem label="Fleet Tracking" status="active" />
        </div>
      </div>
    </div>
  );
}

function StatusItem({ label, status }) {
  const styles = {
    online: 'bg-brand-500',
    trained: 'bg-brand-500',
    active: 'bg-brand-500',
    standby: 'bg-warning-400',
    offline: 'bg-danger-500',
  };
  return (
    <div className="flex items-center gap-2">
      <div className={`w-2 h-2 rounded-full ${styles[status] || 'bg-surface-400'} ${status !== 'standby' ? 'animate-pulse' : ''}`} />
      <div>
        <div className="text-xs font-medium text-surface-700">{label}</div>
        <div className="text-[10px] text-surface-400 capitalize">{status}</div>
      </div>
    </div>
  );
}

export default function HomePage() {
  const [mode, setMode] = useState('worker');
  const { session } = useAuth();

  if (session?.user?.role === 'WORKER') {
    return <WorkerHome />;
  }
  const canUseAnalystMode = session?.user?.role === 'ANALYST'
    || session?.adaptive_config?.analyst_mode;
  if (!canUseAnalystMode) {
    return <WorkerHome />;
  }

  return (
    <div>
      <div className="flex items-center justify-between border-b border-[#34363F] bg-[#202329] px-4 py-3 text-zinc-100 sm:px-8">
        <span className="text-sm font-semibold text-zinc-200">
          {mode === 'worker' ? 'Worker mode' : 'Analyst mode'}
        </span>
        <div className="flex rounded-lg bg-[#17191E] p-1" role="group" aria-label="Dashboard mode">
          <button
            type="button"
            aria-pressed={mode === 'worker'}
            onClick={() => setMode('worker')}
            className={`rounded-md px-4 py-2 text-sm font-medium ${
              mode === 'worker' ? 'bg-emerald-500 text-[#111318] shadow-sm' : 'text-zinc-300'
            }`}
          >
            Worker
          </button>
          <button
            type="button"
            aria-pressed={mode === 'analyst'}
            onClick={() => setMode('analyst')}
            className={`rounded-md px-4 py-2 text-sm font-medium ${
              mode === 'analyst' ? 'bg-emerald-500 text-[#111318] shadow-sm' : 'text-zinc-300'
            }`}
          >
            Analyst
          </button>
        </div>
      </div>
      {mode === 'worker' ? <WorkerHome /> : <AnalystDashboard />}
      {mode === 'analyst' && (
        <div className="space-y-4 bg-[#17191E] px-4 py-5 sm:px-8">
          <GrowthForecastCard dark />
          <MandiFeed dark />
          <ShopsCard dark />
          <ExpirySummary dark />
          <DashboardScanTools dark />
          <ImportMovementChart dark />
        </div>
      )}
    </div>
  );
}
