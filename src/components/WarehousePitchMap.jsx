import { useCallback, useEffect, useState } from 'react';
import { MapContainer, Marker, Popup, TileLayer, useMap, useMapEvents } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import L from 'leaflet';
import { createShop, deleteShop, fetchShops, pitchWarehouseLocation, saveBusinessLocation } from '../data/api';
import { useAuth } from '../context/AuthContext';

function FitPoints({ points }) {
  const map = useMap();
  useEffect(() => {
    if (points.length === 1) {
      map.setView(points[0], 11);
    } else if (points.length > 1) {
      map.fitBounds(L.latLngBounds(points), { padding: [36, 36], maxZoom: 11 });
    }
  }, [points, map]);
  return null;
}

function ClickPicker({ enabled, onPick }) {
  useMapEvents({
    click(e) {
      if (enabled) onPick(e.latlng);
    },
  });
  return null;
}

const makePin = (emoji, ring = '#10b981') => L.divIcon({
  className: '',
  html: `<div style="display:flex;align-items:center;justify-content:center;width:32px;height:32px;background:#fff;border:3px solid ${ring};border-radius:50%;font-size:16px;box-shadow:0 3px 10px rgba(0,0,0,0.3)">${emoji}</div>`,
  iconSize: [32, 32],
  iconAnchor: [16, 16],
});

export default function WarehousePitchMap() {
  const { session, loadAccount } = useAuth();
  const [shops, setShops] = useState([]);
  const [currentLoc, setCurrentLoc] = useState(() => {
    if (session?.profile?.latitude != null && session?.profile?.longitude != null) {
      return [Number(session.profile.latitude), Number(session.profile.longitude)];
    }
    return null;
  });
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: '', city: '', shop_type: 'WAREHOUSE', latitude: '', longitude: '' });
  const [pitch, setPitch] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadShops = useCallback(() => {
    fetchShops().then(setShops).catch(() => {});
  }, []);

  useEffect(() => {
    loadShops();
  }, [loadShops]);

  // Auto-detect current GPS location if no saved business location yet
  useEffect(() => {
    if (currentLoc || !navigator.geolocation) return;
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        const pair = [Number(coords.latitude.toFixed(5)), Number(coords.longitude.toFixed(5))];
        setCurrentLoc(pair);
        setForm((f) => ({ ...f, latitude: String(pair[0]), longitude: String(pair[1]) }));
      },
      () => {},
      { enableHighAccuracy: false, timeout: 8000, maximumAge: 300000 },
    );
  }, [currentLoc]);

  const useGps = () => {
    setError('');
    if (!navigator.geolocation) {
      setError('GPS not available in this browser. Click on the map or enter coordinates.');
      return;
    }
    navigator.geolocation.getCurrentPosition(
      async ({ coords }) => {
        const lat = Number(coords.latitude.toFixed(5));
        const lng = Number(coords.longitude.toFixed(5));
        setCurrentLoc([lat, lng]);
        setForm((f) => ({ ...f, latitude: String(lat), longitude: String(lng) }));
        if (session?.user?.role === 'OWNER') {
          try {
            await saveBusinessLocation(lat, lng, form.city || 'My Location');
            await loadAccount();
          } catch { /* ignore */ }
        }
      },
      () => setError('Location permission denied. Tap on the map to pick a point.'),
      { enableHighAccuracy: false, timeout: 10000 },
    );
  };

  const handleSaveWarehouse = async (e) => {
    e.preventDefault();
    if (!form.name.trim()) return;
    setBusy(true);
    setError('');
    try {
      await createShop({
        name: form.name.trim(),
        shop_type: form.shop_type,
        city: form.city.trim(),
        latitude: form.latitude ? Number(form.latitude) : currentLoc?.[0] ?? null,
        longitude: form.longitude ? Number(form.longitude) : currentLoc?.[1] ?? null,
      });
      setForm({ name: '', city: '', shop_type: 'WAREHOUSE', latitude: '', longitude: '' });
      setAdding(false);
      loadShops();
    } catch (err) {
      setError(err.message || 'Could not add warehouse.');
    } finally {
      setBusy(false);
    }
  };

  const handlePitch = async () => {
    setBusy(true);
    setError('');
    try {
      const res = await pitchWarehouseLocation({
        current_lat: currentLoc?.[0],
        current_lng: currentLoc?.[1],
      });
      setPitch(res);
    } catch (err) {
      setError(err.message || 'Could not compute warehouse suggestions.');
    } finally {
      setBusy(false);
    }
  };

  const addSuggestedSite = async (site) => {
    setBusy(true);
    setError('');
    try {
      await createShop({
        name: site.name,
        shop_type: 'WAREHOUSE',
        city: site.city,
        latitude: site.latitude,
        longitude: site.longitude,
      });
      loadShops();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const mapPoints = [
    ...(currentLoc ? [currentLoc] : []),
    ...shops.filter((s) => s.latitude != null && s.longitude != null).map((s) => [Number(s.latitude), Number(s.longitude)]),
    ...(pitch?.suggestions || []).map((s) => [Number(s.latitude), Number(s.longitude)]),
  ];

  const center = currentLoc || [22.9, 79.0];

  return (
    <div className="panel space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="panel-header mb-0">📍 Warehouse Locations</div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={useGps} className="btn-secondary py-2 px-3 min-h-[42px] text-xs">
            📡 My GPS
          </button>
          <button type="button" onClick={() => setAdding((v) => !v)} className="btn-secondary py-2 px-3 min-h-[42px] text-xs">
            {adding ? 'Close' : '+ Add Location'}
          </button>
          <button type="button" disabled={busy} onClick={handlePitch} className="btn-primary py-2 px-3.5 min-h-[42px] text-xs bg-purple-600 hover:bg-purple-700">
            {busy ? 'Analyzing…' : '💡 Pitch Me Warehouse'}
          </button>
        </div>
      </div>

      {error && <p role="alert" className="rounded-lg bg-danger-50 p-2 text-xs text-danger-700">{error}</p>}

      {adding && (
        <form onSubmit={handleSaveWarehouse} className="grid gap-2 rounded-xl border border-surface-200 bg-surface-50 p-3 sm:grid-cols-5">
          <input required value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} placeholder="Warehouse / Shop name" className="input-field min-h-[42px] text-xs sm:col-span-2" />
          <input value={form.city} onChange={(e) => setForm((f) => ({ ...f, city: e.target.value }))} placeholder="City" className="input-field min-h-[42px] text-xs" />
          <select value={form.shop_type} onChange={(e) => setForm((f) => ({ ...f, shop_type: e.target.value }))} className="input-field min-h-[42px] text-xs">
            <option value="WAREHOUSE">Warehouse</option>
            <option value="GODOWN">Godown</option>
            <option value="SHOP">Shop</option>
          </select>
          <button type="submit" disabled={busy} className="btn-primary min-h-[42px] text-xs">Save</button>
          <input value={form.latitude} onChange={(e) => setForm((f) => ({ ...f, latitude: e.target.value }))} placeholder="Lat (or tap map)" className="input-field min-h-[40px] text-xs sm:col-span-2" />
          <input value={form.longitude} onChange={(e) => setForm((f) => ({ ...f, longitude: e.target.value }))} placeholder="Lng (or tap map)" className="input-field min-h-[40px] text-xs sm:col-span-2" />
          <span className="self-center text-[10px] text-surface-500">Tap map to pin</span>
        </form>
      )}

      <div className="overflow-hidden rounded-xl border border-surface-200" style={{ height: '320px' }}>
        <MapContainer center={center} zoom={currentLoc ? 10 : 5} style={{ height: '100%', width: '100%' }}>
          <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap" />
          <FitPoints points={mapPoints} />
          <ClickPicker
            enabled={adding}
            onPick={({ lat, lng }) => setForm((f) => ({ ...f, latitude: lat.toFixed(5), longitude: lng.toFixed(5) }))}
          />
          {currentLoc && (
            <Marker position={currentLoc} icon={makePin('🏠', '#2563eb')}>
              <Popup><b>Your Current Location</b></Popup>
            </Marker>
          )}
          {shops.filter((s) => s.latitude != null && s.longitude != null).map((s) => (
            <Marker key={s.shop_id} position={[Number(s.latitude), Number(s.longitude)]} icon={makePin('🏬', '#10b981')}>
              <Popup>
                <b>{s.name}</b><br />{s.shop_type}{s.city ? ` · ${s.city}` : ''}
                <br />
                <button
                  type="button"
                  onClick={() => deleteShop(s.shop_id).then(loadShops)}
                  className="mt-1 text-xs font-semibold text-red-600 underline"
                >
                  Remove
                </button>
              </Popup>
            </Marker>
          ))}
          {(pitch?.suggestions || []).map((site, idx) => (
            <Marker key={site.name} position={[site.latitude, site.longitude]} icon={makePin(`${idx + 1}`, '#9333ea')}>
              <Popup>
                <div className="space-y-1 text-xs">
                  <b>#{idx + 1} {site.name}</b>
                  <div>Score: <b>{site.score}/100</b></div>
                  <div>Import Access: {site.import_access_score} · Material Fit: {site.material_fit_score}</div>
                  <div>{site.reason}</div>
                  <button
                    type="button"
                    onClick={() => addSuggestedSite(site)}
                    className="mt-1 rounded bg-purple-600 px-2 py-1 font-semibold text-white"
                  >
                    + Add Location
                  </button>
                </div>
              </Popup>
            </Marker>
          ))}
        </MapContainer>
      </div>

      {/* Pitch Results Cards */}
      {pitch?.suggestions?.length > 0 && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between text-xs text-surface-600">
            <span className="font-bold text-purple-800">ML &amp; Math Top 3 Warehouse Suggestions</span>
            <span>{pitch.method}</span>
          </div>
          <div className="grid gap-2 sm:grid-cols-3">
            {pitch.suggestions.map((site, idx) => (
              <div key={site.name} className="rounded-xl border border-purple-200 bg-purple-50/60 p-3 text-xs space-y-1.5">
                <div className="flex items-start justify-between gap-2">
                  <span className="font-bold text-purple-950">#{idx + 1} {site.name}</span>
                  <span className="shrink-0 rounded-full bg-purple-600 px-2 py-0.5 text-[10px] font-bold text-white">{site.score}</span>
                </div>
                <p className="text-[11px] text-purple-900/80">{site.reason}</p>
                <div className="text-[10px] text-purple-800">
                  Import {site.import_access_score} · Material {site.material_fit_score} · {site.distance_from_you_km} km away
                  {site.est_freight_savings_pct > 0 ? ` · ~${site.est_freight_savings_pct}% savings` : ''}
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => addSuggestedSite(site)}
                  className="w-full min-h-[38px] rounded-lg bg-purple-600 text-[11px] font-bold text-white hover:bg-purple-700"
                >
                  + Add This Location
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
