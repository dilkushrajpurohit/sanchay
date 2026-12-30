import { useCallback, useEffect, useRef, useState } from 'react';
import { createCustomAlert, deleteCustomAlert, fetchLiveAlerts, updateWmsOrderStatus } from '../data/api';
import LateTrucksModal from '../components/LateTrucksModal';

const FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'expiry', label: 'Expiry' },
  { key: 'fleet', label: 'Trucks' },
  { key: 'capacity', label: 'Full' },
  { key: 'stock', label: 'Low Stock' },
  { key: 'custom', label: 'Custom' },
];

export default function AlertsPage() {
  const [alerts, setAlerts] = useState([]);
  const [lateTrucks, setLateTrucks] = useState([]);
  const [filter, setFilter] = useState('all');
  const [showCreate, setShowCreate] = useState(false);
  const [showTruckModal, setShowTruckModal] = useState(false);
  const [form, setForm] = useState({ title: '', detail: '', severity: 'warning', alert_type: 'custom' });
  const [listening, setListening] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const recRef = useRef(null);

  const load = useCallback(() => {
    setError('');
    fetchLiveAlerts()
      .then((res) => {
        setAlerts(res.alerts || []);
        setLateTrucks(res.late_trucks || []);
      })
      .catch((err) => setError(err.message || 'Could not load alerts.'));
  }, []);

  useEffect(() => {
    load();
    window.addEventListener('sanchay:event-delta', load);
    return () => window.removeEventListener('sanchay:event-delta', load);
  }, [load]);

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!form.title.trim()) return;
    setBusy(true);
    setError('');
    try {
      await createCustomAlert({ ...form, source: 'TEXT' });
      setForm({ title: '', detail: '', severity: 'warning', alert_type: 'custom' });
      setShowCreate(false);
      load();
    } catch (err) {
      setError(err.message || 'Could not create alert.');
    } finally {
      setBusy(false);
    }
  };

  const handleVoiceAlert = () => {
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      setError('Voice mic not supported in this browser. Type your alert instead.');
      return;
    }
    if (listening) {
      recRef.current?.stop();
      setListening(false);
      return;
    }
    const rec = new Recognition();
    rec.lang = 'hi-IN';
    rec.interimResults = false;
    rec.onresult = async (ev) => {
      const transcript = ev.results[0][0].transcript;
      setShowCreate(true);
      setForm((f) => ({ ...f, title: transcript }));
      try {
        await createCustomAlert({
          title: transcript,
          detail: 'Created by voice alert',
          severity: /urgent|full|expired|late/i.test(transcript) ? 'critical' : 'warning',
          alert_type: /full|bhar/i.test(transcript) ? 'capacity' : /truck|late/i.test(transcript) ? 'fleet' : 'custom',
          source: 'VOICE',
        });
        setShowCreate(false);
        setForm({ title: '', detail: '', severity: 'warning', alert_type: 'custom' });
        load();
      } catch (err) {
        setError(err.message);
      }
    };
    rec.onerror = () => { setListening(false); setError('Mic error. Please try again.'); };
    rec.onend = () => setListening(false);
    recRef.current = rec;
    setListening(true);
    rec.start();
  };

  const markOutForDelivery = async (orderId) => {
    try {
      await updateWmsOrderStatus(orderId, 'OUT_FOR_DELIVERY');
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleDelete = async (id) => {
    try {
      await deleteCustomAlert(id);
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const filtered = filter === 'all' ? alerts : alerts.filter((a) => a.type === filter);

  const severityStyle = {
    critical: 'border-l-4 border-l-danger-500 bg-danger-50/40',
    warning: 'border-l-4 border-l-warning-500 bg-warning-50/40',
    low: 'border-l-4 border-l-info-500 bg-info-50/40',
  };

  return (
    <div className="w-full p-4 md:p-8 space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-surface-900 md:text-2xl">Alerts</h2>
          <p className="text-xs text-surface-500">Live business alerts only — no demo noise</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={handleVoiceAlert}
            className={`btn-secondary min-h-[46px] text-sm ${listening ? 'border-danger-500 bg-danger-50 text-danger-700 animate-pulse' : ''}`}
          >
            {listening ? '■ Listening…' : '🎙️ Voice Alert'}
          </button>
          <button type="button" onClick={() => setShowCreate((v) => !v)} className="btn-primary min-h-[46px] text-sm">
            {showCreate ? 'Close' : '+ New Alert'}
          </button>
        </div>
      </div>

      {error && <p role="alert" className="rounded-xl bg-danger-50 p-3 text-sm text-danger-700">{error}</p>}

      {showCreate && (
        <form onSubmit={handleCreate} className="panel grid gap-3 sm:grid-cols-4">
          <input
            required
            value={form.title}
            onChange={(e) => setForm((f) => ({ ...f, title: e.target.value }))}
            placeholder="Alert title (e.g. Godown 1 is full)"
            className="input-field sm:col-span-2"
          />
          <select value={form.alert_type} onChange={(e) => setForm((f) => ({ ...f, alert_type: e.target.value }))} className="input-field">
            <option value="custom">Custom</option>
            <option value="capacity">Inventory Full</option>
            <option value="expiry">Expiry</option>
            <option value="fleet">Late Truck</option>
            <option value="stock">Low Stock</option>
          </select>
          <select value={form.severity} onChange={(e) => setForm((f) => ({ ...f, severity: e.target.value }))} className="input-field">
            <option value="critical">Critical</option>
            <option value="warning">Warning</option>
            <option value="low">Info</option>
          </select>
          <input
            value={form.detail}
            onChange={(e) => setForm((f) => ({ ...f, detail: e.target.value }))}
            placeholder="Details (optional)"
            className="input-field sm:col-span-3"
          />
          <button type="submit" disabled={busy} className="btn-primary">
            {busy ? 'Saving…' : 'Create Alert'}
          </button>
        </form>
      )}

      {/* Filter Pills */}
      <div className="flex flex-wrap gap-2">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            onClick={() => setFilter(f.key)}
            className={`min-h-[42px] rounded-full px-4 text-sm font-semibold transition ${
              filter === f.key
                ? 'bg-brand-600 text-white'
                : 'border border-surface-200 bg-white text-surface-700 hover:bg-surface-50'
            }`}
          >
            {f.label} ({f.key === 'all' ? alerts.length : alerts.filter((a) => a.type === f.key).length})
          </button>
        ))}
      </div>

      {/* Alert Cards */}
      <div className="space-y-3">
        {filtered.length === 0 ? (
          <div className="panel py-12 text-center">
            <div className="text-4xl mb-2">✅</div>
            <p className="text-base font-semibold text-surface-700">All clear — no alerts right now</p>
          </div>
        ) : (
          filtered.map((alert) => (
            <article
              key={alert.id}
              className={`panel flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between ${severityStyle[alert.severity] || severityStyle.low}`}
            >
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-base font-bold text-surface-900">{alert.title}</span>
                  <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                    alert.severity === 'critical' ? 'bg-danger-100 text-danger-700' : alert.severity === 'warning' ? 'bg-amber-100 text-amber-800' : 'bg-info-100 text-info-700'
                  }`}>
                    {alert.tag}
                  </span>
                </div>
                {alert.detail && <p className="mt-1 text-sm text-surface-600">{alert.detail}</p>}
              </div>
              <div className="flex flex-wrap shrink-0 gap-2">
                {alert.type === 'fleet' && alert.order_id && (
                  <>
                    {alert.status !== 'OUT_FOR_DELIVERY' && (
                      <button
                        type="button"
                        onClick={() => markOutForDelivery(alert.order_id)}
                        className="min-h-[44px] rounded-xl bg-info-600 px-3.5 text-xs font-bold text-white hover:bg-info-700"
                      >
                        🚚 Out for Delivery
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setShowTruckModal(true)}
                      className="btn-secondary min-h-[44px] py-2 px-3 text-xs"
                    >
                      Route Map
                    </button>
                  </>
                )}
                {alert.can_delete && (
                  <button
                    type="button"
                    onClick={() => handleDelete(alert.id)}
                    className="min-h-[44px] rounded-xl border border-danger-200 bg-danger-50 px-3 text-xs font-bold text-danger-700"
                  >
                    Resolve
                  </button>
                )}
              </div>
            </article>
          ))
        )}
      </div>

      {showTruckModal && (
        <LateTrucksModal
          trucks={lateTrucks}
          onClose={() => setShowTruckModal(false)}
          onUpdated={load}
        />
      )}
    </div>
  );
}
