import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import L from 'leaflet';
import {
  addWmsTruck,
  classifyDocumentText,
  fetchExpiryAlerts,
  fetchWmsOrders,
  fetchWmsTrucks,
  runWmsBillOut,
  updateWmsTruckStatus,
} from '../data/api';
import { recognizeImage } from '../data/scanRecognition';

const CITY_PRESETS = ['Jaipur', 'Delhi', 'Mumbai', 'Pune', 'Ahmedabad', 'Indore', 'Bangalore', 'Chennai', 'Kolkata', 'Lucknow'];
const ROUTE_COLORS = ['#10b981', '#3b82f6', '#f59e0b', '#8b5cf6'];

function FitRoute({ routes, dest }) {
  const map = useMap();
  useEffect(() => {
    const pts = [];
    (routes || []).forEach((r) => {
      if (r.origin) pts.push(r.origin);
      if (r.destination) pts.push(r.destination);
    });
    if (dest) pts.push(dest);
    if (pts.length >= 2) {
      map.fitBounds(L.latLngBounds(pts), { padding: [36, 36], maxZoom: 10 });
    }
  }, [routes, dest, map]);
  return null;
}

const makePin = (emoji) => L.divIcon({
  className: '',
  html: `<div style="font-size:22px;line-height:1;filter:drop-shadow(0 2px 4px rgba(0,0,0,0.4))">${emoji}</div>`,
  iconSize: [24, 24],
  iconAnchor: [12, 20],
});

export default function BillOutPlanner() {
  const [searchParams] = useSearchParams();
  const [skus, setSkus] = useState([]);
  const [trucks, setTrucks] = useState([]);
  const [orders, setOrders] = useState([]);
  const [customerName, setCustomerName] = useState('');
  const [address, setAddress] = useState('Jaipur');
  const [strategy, setStrategy] = useState('balanced');
  const [items, setItems] = useState(() => {
    const qItem = searchParams.get('item') || '';
    const qQty = searchParams.get('qty') || '10';
    return [{ sku_id: qItem, quantity: qQty, unit_weight_kg: '20' }];
  });
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [ocrProgress, setOcrProgress] = useState(null);
  const [ocrPreview, setOcrPreview] = useState('');
  const [ocrNote, setOcrNote] = useState('');
  const [newTruckOpen, setNewTruckOpen] = useState(false);
  const [truckForm, setTruckForm] = useState({ vehicle_number: '', driver_name: '', driver_phone: '', capacity_tons: '10' });

  useEffect(() => () => {
    if (ocrPreview) URL.revokeObjectURL(ocrPreview);
  }, [ocrPreview]);

  const handleBillPhoto = async (event) => {
    const image = event.target.files?.[0];
    if (!image) return;
    setError('');
    setOcrNote('');
    const previewUrl = URL.createObjectURL(image);
    setOcrPreview((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return previewUrl;
    });
    setOcrProgress({ status: 'Reading bill photo', progress: 0 });
    setBusy(true);
    try {
      const recognition = await recognizeImage(image, setOcrProgress);
      if (!recognition.text || recognition.text.trim().length < 10) {
        throw new Error('Could not read enough text. Try a clearer, well-lit bill photo.');
      }
      const parsed = await classifyDocumentText(recognition.text);
      const detectedBuyer = (parsed.customer_name || parsed.supplier_name || '').trim();
      if (detectedBuyer) setCustomerName(detectedBuyer);

      // Detect delivery city from OCR text if it matches known Indian cities
      const lowerText = recognition.text.toLowerCase();
      const matchedCity = CITY_PRESETS.find((city) => lowerText.includes(city.toLowerCase()));
      if (matchedCity) setAddress(matchedCity);

      const detectedItems = (parsed.items || [])
        .filter((it) => it && (it.sku_code || it.name))
        .map((it) => ({
          sku_id: (it.sku_code || it.name || '').trim(),
          quantity: String(it.quantity && Number(it.quantity) > 0 ? it.quantity : 1),
          unit_weight_kg: '20',
        }));

      if (detectedItems.length > 0) {
        setItems(detectedItems);
      }
      setOcrNote(
        `Autofilled from bill (${Math.round(recognition.confidence * 100)}% OCR): `
        + `${detectedBuyer || 'buyer not found'} · ${detectedItems.length} item(s)`
        + (matchedCity ? ` · ${matchedCity}` : '')
        + '. Review & confirm below.',
      );
    } catch (err) {
      setError(err.message || 'Could not scan bill photo.');
    } finally {
      setOcrProgress(null);
      setBusy(false);
      event.target.value = '';
    }
  };

  const loadData = useCallback(() => {
    fetchExpiryAlerts(3650, true, true)
      .then((res) => {
        const uniq = [...new Set((res.lots || []).filter((l) => Number(l.qty_remaining || 0) > 0).map((l) => l.sku_id))];
        setSkus(uniq);
        setItems((prev) => prev.map((it, idx) => (idx === 0 && !it.sku_id && uniq[0] ? { ...it, sku_id: uniq[0] } : it)));
      })
      .catch(() => {});
    fetchWmsTrucks().then(setTrucks).catch(() => {});
    fetchWmsOrders(10).then(setOrders).catch(() => {});
  }, []);

  useEffect(() => {
    loadData();
    window.addEventListener('sanchay:event-delta', loadData);
    return () => window.removeEventListener('sanchay:event-delta', loadData);
  }, [loadData]);

  const skuOptions = useMemo(() => skus, [skus]);

  const updateItem = (idx, key, value) => {
    setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, [key]: value } : it)));
  };

  const runBillOut = async (commit) => {
    setError('');
    if (!customerName.trim() || !address.trim()) {
      setError('Enter customer name and delivery city/address.');
      return;
    }
    const cleanItems = items
      .filter((it) => it.sku_id.trim() && Number(it.quantity) > 0)
      .map((it) => ({
        sku_id: it.sku_id.trim(),
        quantity: Number(it.quantity),
        unit_weight_kg: Number(it.unit_weight_kg || 20),
      }));
    if (!cleanItems.length) {
      setError('Add at least one item with a valid quantity.');
      return;
    }
    setBusy(true);
    try {
      const res = await runWmsBillOut({
        customer_name: customerName.trim(),
        delivery_address: address.trim(),
        strategy,
        items: cleanItems,
        commit,
      });
      setResult(res);
      if (commit && res.order_id) {
        loadData();
      }
    } catch (err) {
      setError(err.message || 'Could not process Bill Out.');
    } finally {
      setBusy(false);
    }
  };

  const handleAddTruck = async (e) => {
    e.preventDefault();
    try {
      await addWmsTruck({
        vehicle_number: truckForm.vehicle_number,
        driver_name: truckForm.driver_name,
        driver_phone: truckForm.driver_phone,
        capacity_tons: Number(truckForm.capacity_tons || 10),
      });
      setTruckForm({ vehicle_number: '', driver_name: '', driver_phone: '', capacity_tons: '10' });
      setNewTruckOpen(false);
      loadData();
    } catch (err) {
      setError(err.message);
    }
  };

  const toggleTruckStatus = async (truck) => {
    const next = truck.status === 'Available' ? 'On-Trip' : 'Available';
    try {
      await updateWmsTruckStatus(truck.truck_id, next);
      loadData();
    } catch (err) {
      setError(err.message);
    }
  };

  const printSlip = () => window.print();

  return (
    <div className="space-y-5">
      {/* Bill Out Order Form */}
      <section className="panel space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-base font-bold text-surface-900">Smart Bill Out &amp; Dispatch Planner</h3>
            <p className="text-xs text-surface-500">FEFO + Proximity godown selection, truck load planning, route &amp; ETA</p>
          </div>
          <select
            value={strategy}
            onChange={(e) => setStrategy(e.target.value)}
            className="input-field text-xs"
            aria-label="Selection strategy"
          >
            <option value="balanced">Balanced (FEFO + Nearest)</option>
            <option value="fefo_first">FEFO First (Nearest Expiry)</option>
            <option value="proximity_first">Proximity First (Nearest Godown)</option>
          </select>
        </div>

        {/* Bill Photo OCR Auto-Fill */}
        <div className="rounded-xl border-2 border-dashed border-brand-300 bg-brand-50/40 p-3 space-y-2">
          <div className="flex flex-wrap items-center gap-3">
            <label className="btn-primary cursor-pointer min-h-[48px] text-sm px-4">
              {ocrProgress ? `${ocrProgress.status}… ${Math.round(ocrProgress.progress * 100)}%` : '📷 Upload / Snap Bill Photo (Auto-fill)'}
              <input
                type="file"
                accept="image/*"
                capture="environment"
                className="sr-only"
                onChange={handleBillPhoto}
                disabled={busy}
              />
            </label>
            {ocrPreview && (
              <img
                src={ocrPreview}
                alt="Scanned bill preview"
                className="h-14 w-14 rounded-lg border border-surface-200 object-cover bg-white"
              />
            )}
          </div>
          {ocrProgress && (
            <progress className="h-2 w-full" value={ocrProgress.progress} max="1" aria-label="OCR progress" />
          )}
          {ocrNote && (
            <p role="status" className="text-xs font-medium text-brand-800">{ocrNote}</p>
          )}
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          <label className="text-xs font-medium text-surface-700">
            Customer / Buyer
            <input
              value={customerName}
              onChange={(e) => setCustomerName(e.target.value)}
              placeholder="e.g. Sharma Wholesale"
              className="input-field mt-1 w-full text-sm"
            />
          </label>
          <label className="text-xs font-medium text-surface-700">
            Delivery Address / City
            <input
              list="wms-city-presets"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder="City or full address"
              className="input-field mt-1 w-full text-sm"
            />
            <datalist id="wms-city-presets">
              {CITY_PRESETS.map((c) => <option key={c} value={c} />)}
            </datalist>
          </label>
        </div>

        <div className="space-y-2">
          <div className="text-xs font-semibold text-surface-700">Order Items</div>
          {items.map((item, idx) => (
            <div key={idx} className="grid grid-cols-[1fr_6rem_7rem_auto] gap-2">
              <input
                list="wms-sku-list"
                value={item.sku_id}
                onChange={(e) => updateItem(idx, 'sku_id', e.target.value)}
                placeholder="Product / SKU"
                className="input-field text-xs"
              />
              <input
                type="number"
                min="0.01"
                step="any"
                value={item.quantity}
                onChange={(e) => updateItem(idx, 'quantity', e.target.value)}
                placeholder="Qty"
                className="input-field text-xs"
              />
              <input
                type="number"
                min="0.1"
                step="any"
                value={item.unit_weight_kg}
                onChange={(e) => updateItem(idx, 'unit_weight_kg', e.target.value)}
                placeholder="kg/unit"
                title="Unit weight in kg"
                className="input-field text-xs"
              />
              <button
                type="button"
                onClick={() => setItems((prev) => prev.filter((_, i) => i !== idx))}
                disabled={items.length === 1}
                className="rounded-lg border border-surface-200 px-2.5 text-xs text-surface-500 hover:text-danger-600 disabled:opacity-40"
              >
                ×
              </button>
            </div>
          ))}
          <datalist id="wms-sku-list">
            {skuOptions.map((s) => <option key={s} value={s} />)}
          </datalist>
          <button
            type="button"
            onClick={() => setItems((prev) => [...prev, { sku_id: '', quantity: '1', unit_weight_kg: '20' }])}
            className="btn-secondary text-xs"
          >
            + Add Item
          </button>
        </div>

        {error && <p role="alert" className="rounded-lg bg-danger-50 p-2.5 text-xs text-danger-700">{error}</p>}

        <div className="flex flex-wrap gap-2">
          <button type="button" disabled={busy} onClick={() => runBillOut(false)} className="btn-secondary">
            {busy ? 'Calculating…' : 'Preview Plan & Route'}
          </button>
          <button type="button" disabled={busy} onClick={() => runBillOut(true)} className="btn-primary">
            {busy ? 'Dispatching…' : 'Confirm Bill Out & Dispatch'}
          </button>
        </div>
      </section>

      {/* Plan / Dispatch Output */}
      {result && (
        <div className="space-y-4">
          {result.status === 'DISPATCHED' && (
            <div className="rounded-xl border border-brand-200 bg-brand-50 p-3 text-sm font-semibold text-brand-800">
              ✅ Dispatched · Order {result.order_id} · Inventory deducted &amp; truck(s) assigned.
            </div>
          )}
          {result.status === 'PARTIAL_DISPATCH' && (
            <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm font-semibold text-amber-900">
              ⚠️ Partial Dispatch · Order {result.order_id} · Shortfall: {result.shortfall_qty} units.
            </div>
          )}

          {/* KPI Strip */}
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <div className="panel">
              <div className="text-[10px] uppercase tracking-wide text-surface-400">Total Weight</div>
              <div className="mt-1 text-xl font-bold text-surface-900">{result.total_weight_tons} Tons</div>
              <div className="text-[11px] text-surface-500">{result.total_volume_cbm} CBM</div>
            </div>
            <div className="panel">
              <div className="text-[10px] uppercase tracking-wide text-surface-400">Godowns Used</div>
              <div className="mt-1 text-xl font-bold text-brand-600">{result.allocated_godowns?.length || 0}</div>
              <div className="truncate text-[11px] text-surface-500">
                {result.FEFO_compliant ? 'FEFO Compliant' : 'Proximity Optimized'}
              </div>
            </div>
            <div className="panel">
              <div className="text-[10px] uppercase tracking-wide text-surface-400">Trucks Assigned</div>
              <div className="mt-1 text-xl font-bold text-info-600">{result.truck_plan?.trucks?.length || 0}</div>
              <div className="text-[11px] text-surface-500">{result.truck_plan?.total_capacity_tons || 0}T capacity</div>
            </div>
            <div className="panel">
              <div className="text-[10px] uppercase tracking-wide text-surface-400">Estimated ETA</div>
              <div className="mt-1 text-xl font-bold text-surface-900">{result.eta?.formatted || '—'}</div>
              <div className="text-[11px] text-surface-500">
                Drive {result.eta?.travel_hours}h · Load {result.eta?.loading_unloading_hours}h · Rest {result.eta?.driver_rest_hours}h
              </div>
            </div>
          </div>

          {result.warnings?.length > 0 && (
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
              <ul className="list-disc space-y-1 pl-4">
                {result.warnings.map((w, i) => <li key={i}>{w}</li>)}
              </ul>
            </div>
          )}

          <div className="grid gap-4 lg:grid-cols-2">
            {/* Route Map */}
            <div className="panel overflow-hidden p-0">
              <div className="flex items-center justify-between border-b border-surface-200 px-4 py-3">
                <span className="text-sm font-bold text-surface-900">Optimal Route Map</span>
                <span className="text-[10px] text-surface-500">
                  {result.routes?.[0]?.source === 'OSRM_LIVE' ? 'OSRM Live' : 'Estimated Road'}
                </span>
              </div>
              <div style={{ height: '310px' }}>
                <MapContainer center={[result.delivery_lat, result.delivery_lng]} zoom={5} style={{ height: '100%', width: '100%' }}>
                  <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap" />
                  <FitRoute routes={result.routes} dest={[result.delivery_lat, result.delivery_lng]} />
                  <Marker position={[result.delivery_lat, result.delivery_lng]} icon={makePin('📍')}>
                    <Popup><b>{result.customer_name}</b><br />{result.delivery_address}</Popup>
                  </Marker>
                  {(result.routes || []).map((r, i) => (
                    <div key={r.godown_id}>
                      <Marker position={r.origin} icon={makePin('🏭')}>
                        <Popup><b>{r.godown_name}</b><br />{r.distance_km} km · Toll ~₹{r.toll_estimate_inr}</Popup>
                      </Marker>
                      <Polyline
                        positions={r.polyline}
                        pathOptions={{ color: ROUTE_COLORS[i % ROUTE_COLORS.length], weight: 4, opacity: 0.85 }}
                      />
                    </div>
                  ))}
                </MapContainer>
              </div>
              <div className="space-y-2 p-3 text-xs">
                {(result.routes || []).map((r) => (
                  <div key={r.godown_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-surface-50 p-2">
                    <div>
                      <div className="font-semibold text-surface-800">{r.godown_name} → {result.delivery_address}</div>
                      <div className="text-[11px] text-surface-500">
                        {r.distance_km} km · Traffic: {r.traffic_level} · Toll ~₹{r.toll_estimate_inr}
                      </div>
                    </div>
                    <a
                      href={r.google_maps_url}
                      target="_blank"
                      rel="noreferrer"
                      className="rounded-lg bg-brand-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-brand-700"
                    >
                      Driver Route ↗
                    </a>
                  </div>
                ))}
              </div>
            </div>

            {/* Truck Allocation + Printable Loading Slip */}
            <div className="space-y-4">
              <div className="panel space-y-2.5">
                <div className="panel-header mb-0">Truck Allocation (Load Plan)</div>
                <p className="text-xs font-medium text-surface-700">{result.truck_plan?.summary}</p>
                {(result.truck_plan?.trucks || []).map((t) => (
                  <div key={t.truck_id} className="rounded-lg border border-surface-200 bg-surface-50 p-2.5 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-surface-900">{t.vehicle_number}</span>
                      <span className="badge-info">{t.capacity_tons}T ({t.utilization_pct}% full)</span>
                    </div>
                    <div className="mt-1 text-surface-600">
                      Driver: {t.driver_name} {t.driver_phone ? `· ${t.driver_phone}` : ''}
                    </div>
                    <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-surface-200">
                      <div className="h-full rounded-full bg-brand-500" style={{ width: `${t.utilization_pct}%` }} />
                    </div>
                  </div>
                ))}
              </div>

              <div className="panel space-y-2.5">
                <div className="flex items-center justify-between">
                  <div className="panel-header mb-0">Godown Loading Slip</div>
                  <button type="button" onClick={printSlip} className="btn-secondary text-xs py-1">
                    Print Slip
                  </button>
                </div>
                {(result.loading_slip?.godown_picklists || []).map((g) => (
                  <div key={g.godown_name} className="rounded-lg border border-surface-200 p-2.5 text-xs">
                    <div className="flex justify-between font-bold text-surface-800">
                      <span>{g.godown_name}</span>
                      <span>{g.weight_tons}T</span>
                    </div>
                    <ul className="mt-1.5 space-y-1">
                      {g.batches.map((b) => (
                        <li key={`${b.lot_id}-${b.batch_no}`} className="flex flex-wrap justify-between gap-1 text-[11px] text-surface-600">
                          <span><b>{b.qty_allocated}</b> × {b.sku_id} · Batch <b>{b.batch_no}</b> ({b.bin_code})</span>
                          <span>Exp {b.expiry_date} ({b.days_left}d)</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Fleet Trucks Manager */}
      <section className="panel space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-bold text-surface-900">Fleet Database ({trucks.length})</h3>
          <button type="button" onClick={() => setNewTruckOpen((v) => !v)} className="btn-secondary text-xs py-1.5">
            {newTruckOpen ? 'Close' : '+ Add Truck'}
          </button>
        </div>
        {newTruckOpen && (
          <form onSubmit={handleAddTruck} className="grid gap-2 rounded-lg bg-surface-50 p-3 sm:grid-cols-5">
            <input required placeholder="Vehicle No." value={truckForm.vehicle_number} onChange={(e) => setTruckForm((f) => ({ ...f, vehicle_number: e.target.value }))} className="input-field text-xs" />
            <input required placeholder="Driver Name" value={truckForm.driver_name} onChange={(e) => setTruckForm((f) => ({ ...f, driver_name: e.target.value }))} className="input-field text-xs" />
            <input placeholder="Phone" value={truckForm.driver_phone} onChange={(e) => setTruckForm((f) => ({ ...f, driver_phone: e.target.value }))} className="input-field text-xs" />
            <input required type="number" min="0.5" step="0.5" placeholder="Capacity (T)" value={truckForm.capacity_tons} onChange={(e) => setTruckForm((f) => ({ ...f, capacity_tons: e.target.value }))} className="input-field text-xs" />
            <button type="submit" className="btn-primary text-xs">Save</button>
          </form>
        )}
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {trucks.map((t) => (
            <div key={t.truck_id} className="flex items-center justify-between rounded-lg border border-surface-200 px-3 py-2 text-xs">
              <div className="min-w-0">
                <div className="truncate font-bold text-surface-800">{t.vehicle_number} · {t.capacity_tons}T</div>
                <div className="truncate text-[11px] text-surface-500">{t.driver_name}</div>
              </div>
              <button
                type="button"
                onClick={() => toggleTruckStatus(t)}
                className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                  t.status === 'Available' ? 'bg-green-100 text-green-800' : 'bg-amber-100 text-amber-800'
                }`}
              >
                {t.status}
              </button>
            </div>
          ))}
        </div>
      </section>

      {/* Recent Dispatch History */}
      {orders.length > 0 && (
        <section className="panel space-y-2">
          <h3 className="text-sm font-bold text-surface-900">Recent Bill Outs ({orders.length})</h3>
          <div className="space-y-1.5 text-xs">
            {orders.map((o) => (
              <div key={o.order_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-surface-100 px-3 py-2">
                <span><b>{o.order_id}</b> · {o.customer_name} → {o.delivery_address}</span>
                <span className="text-surface-500">
                  {o.total_weight_tons}T · {o.assigned_trucks?.trucks?.length || 0} truck(s) · ETA {o.eta?.formatted || '—'} ·{' '}
                  <span className={o.fefo_compliant ? 'text-brand-600 font-semibold' : 'text-amber-700 font-semibold'}>
                    {o.fefo_compliant ? 'FEFO' : 'PROX'}
                  </span>
                </span>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
