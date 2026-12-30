import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { fetchMandiDashboardFeed, saveBusinessLocation } from '../data/api';

const LOCATION_STORAGE_KEY = 'sanchay.shop_location';
const QUICK_CITIES = [
  { label: 'Jaipur', lat: 26.9124, lon: 75.7873 },
  { label: 'Delhi', lat: 28.7041, lon: 77.1025 },
  { label: 'Mumbai', lat: 19.076, lon: 72.8777 },
  { label: 'Indore', lat: 22.7196, lon: 75.8577 },
  { label: 'Ahmedabad', lat: 23.0225, lon: 72.5714 },
  { label: 'Lucknow', lat: 26.8467, lon: 80.9462 },
];

const signalStyles = {
  GREEN: 'bg-green-100 text-green-800',
  YELLOW: 'bg-amber-100 text-amber-900',
  RED: 'bg-red-100 text-red-800',
};
const speechLanguages = { en: 'en-IN', hi: 'hi-IN', hinglish: 'hi-IN' };

function readSavedLocation() {
  try {
    const raw = localStorage.getItem(LOCATION_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (Number.isFinite(Number(parsed?.latitude)) && Number.isFinite(Number(parsed?.longitude))) {
      return {
        latitude: Number(parsed.latitude),
        longitude: Number(parsed.longitude),
        location_label: String(parsed.location_label || '').trim(),
      };
    }
  } catch {
    return null;
  }
  return null;
}

function spokenMessage(item, language) {
  if (language === 'hi' || language === 'hinglish') return item.tts_message;
  return `${item.commodity_label}: ${item.best_mandi_name} ₹${Number(item.modal_price).toLocaleString('en-IN')}/qtl`;
}

export default function MandiFeed({ dark = false }) {
  const { session, loadAccount } = useAuth();
  const [feed, setFeed] = useState(null);
  const [error, setError] = useState('');
  const [editingLoc, setEditingLoc] = useState(false);
  const [locBusy, setLocBusy] = useState(false);
  const [label, setLabel] = useState(session?.profile?.location_label || '');
  const canEdit = session?.user?.role === 'OWNER';

  const refresh = useCallback(async () => {
    setError('');
    try {
      const data = await fetchMandiDashboardFeed(5);
      setFeed(data);
      if (data?.home_location?.latitude != null) {
        localStorage.setItem(LOCATION_STORAGE_KEY, JSON.stringify(data.home_location));
        setLabel(data.home_location.location_label || '');
      }
    } catch (requestError) {
      setError(requestError.message || 'Could not load mandi rates.');
    }
  }, []);

  // Auto-restore saved location from localStorage if backend profile doesn't have one yet
  useEffect(() => {
    const hasBackendLoc = session?.profile?.latitude != null && session?.profile?.longitude != null;
    if (hasBackendLoc) {
      localStorage.setItem(LOCATION_STORAGE_KEY, JSON.stringify({
        latitude: Number(session.profile.latitude),
        longitude: Number(session.profile.longitude),
        location_label: session.profile.location_label || '',
      }));
      return;
    }
    if (!canEdit) return;
    const cached = readSavedLocation();
    if (!cached) return;
    saveBusinessLocation(cached.latitude, cached.longitude, cached.location_label)
      .then(() => loadAccount())
      .then(() => refresh())
      .catch(() => {});
  }, [canEdit, loadAccount, refresh, session?.profile?.latitude, session?.profile?.longitude, session?.profile?.location_label]);

  useEffect(() => {
    refresh();
    window.addEventListener('sanchay:event-delta', refresh);
    return () => window.removeEventListener('sanchay:event-delta', refresh);
  }, [refresh]);

  const persistLocation = async (lat, lon, locLabel) => {
    setLocBusy(true);
    setError('');
    try {
      await saveBusinessLocation(lat, lon, locLabel);
      localStorage.setItem(LOCATION_STORAGE_KEY, JSON.stringify({
        latitude: lat,
        longitude: lon,
        location_label: locLabel,
      }));
      await loadAccount();
      setEditingLoc(false);
      await refresh();
    } catch (err) {
      setError(err.message || 'Could not save location.');
    } finally {
      setLocBusy(false);
    }
  };

  const useGps = () => {
    if (!navigator.geolocation) {
      setError('GPS unavailable. Pick a city below.');
      return;
    }
    setLocBusy(true);
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => persistLocation(coords.latitude, coords.longitude, label.trim() || 'My Shop'),
      () => {
        setLocBusy(false);
        setError('Location denied. Pick a city below.');
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 },
    );
  };

  const speak = (item) => {
    if (!('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(
      spokenMessage(item, session?.user?.preferred_language || 'en'),
    );
    utterance.lang = speechLanguages[session?.user?.preferred_language] || 'en-IN';
    window.speechSynthesis.speak(utterance);
  };

  const savedLoc = feed?.home_location || (
    session?.profile?.latitude != null
      ? {
        latitude: session.profile.latitude,
        longitude: session.profile.longitude,
        location_label: session.profile.location_label || '',
      }
      : null
  );

  const cardBg = dark
    ? 'border-[#34363F] bg-[#202329] text-zinc-100'
    : 'border-surface-200 bg-white text-surface-900';
  const muted = dark ? 'text-zinc-400' : 'text-surface-500';
  const chipBg = dark ? 'bg-[#17191E] border-[#34363F]' : 'bg-surface-50 border-surface-200';

  return (
    <section
      className={`rounded-2xl border p-4 sm:p-5 space-y-3 ${cardBg}`}
      aria-label="Mandi prices"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-bold">Mandi Map</h2>
          {savedLoc && (
            <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
              dark ? 'bg-emerald-500/15 text-emerald-300' : 'bg-brand-50 text-brand-700'
            }`}>
              📍 {savedLoc.location_label || `${Number(savedLoc.latitude).toFixed(2)}, ${Number(savedLoc.longitude).toFixed(2)}`}
            </span>
          )}
          <span className={`rounded-full px-2 py-0.5 text-[10px] ${
            dark ? 'bg-amber-400/10 text-amber-300' : 'bg-amber-50 text-amber-700'
          }`}>
            Demo
          </span>
        </div>
        <div className="flex items-center gap-3 text-xs font-semibold">
          {canEdit && (
            <button
              type="button"
              onClick={() => setEditingLoc((v) => !v)}
              className={dark ? 'text-zinc-300 hover:text-white' : 'text-surface-600 hover:text-surface-900'}
            >
              {editingLoc ? 'Close' : savedLoc ? 'Change' : 'Set location'}
            </button>
          )}
          <Link to="/mandi-map" className={dark ? 'text-emerald-300 hover:text-emerald-200' : 'text-brand-700 hover:text-brand-900'}>
            Map →
          </Link>
        </div>
      </div>

      {error && (
        <p role="alert" className="rounded-lg bg-red-500/10 p-2 text-xs text-red-400">{error}</p>
      )}

      {(editingLoc || (feed?.location_required && canEdit)) && (
        <div className={`rounded-xl border p-3 space-y-2 ${chipBg}`}>
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="Shop name / city"
              className={`min-h-9 rounded-lg border px-3 text-xs ${
                dark ? 'border-[#41444E] bg-[#202329] text-zinc-100' : 'border-surface-200 bg-white text-surface-900'
              }`}
            />
            <button
              type="button"
              disabled={locBusy}
              onClick={useGps}
              className="rounded-lg bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-[#111318] hover:bg-emerald-400 disabled:opacity-60"
            >
              {locBusy ? 'Saving…' : 'Use GPS'}
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {QUICK_CITIES.map((city) => (
              <button
                key={city.label}
                type="button"
                disabled={locBusy}
                onClick={() => persistLocation(city.lat, city.lon, label.trim() || city.label)}
                className={`rounded-full border px-2.5 py-1 text-[11px] font-medium ${
                  dark
                    ? 'border-[#41444E] bg-[#202329] text-zinc-200 hover:border-emerald-500'
                    : 'border-surface-200 bg-white text-surface-700 hover:border-brand-400'
                }`}
              >
                {city.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {feed?.facts?.length > 0 && (
        <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
          {feed.facts.map((fact) => (
            <div key={fact.key} className={`rounded-xl border p-3 ${chipBg}`}>
              <div className={`text-[10px] font-medium uppercase tracking-wide ${muted}`}>{fact.label}</div>
              <div className="mt-1 truncate text-sm font-bold">{fact.value}</div>
              <div className={`mt-0.5 truncate text-[11px] ${muted}`}>{fact.meta}</div>
            </div>
          ))}
        </div>
      )}

      {!error && feed && !feed.location_required && (!feed.items || feed.items.length === 0) && (
        <div className={`rounded-xl border p-3 text-xs ${chipBg} ${muted}`}>
          No mandi commodity matches your current inventory
          {feed.inventory_skus?.length ? ` (${feed.inventory_skus.slice(0, 4).join(', ')})` : ''}.
          {' '}Mandi updates appear automatically when you stock wheat, rice, mustard, pulses, onion, or tomato.
        </div>
      )}

      {feed?.items?.length > 0 && (
        <div className="flex snap-x gap-2.5 overflow-x-auto pb-1">
          {feed.items.map((item) => (
            <article
              key={item.sku_id}
              className={`flex min-w-[230px] snap-start items-center gap-2.5 rounded-xl border p-3 ${chipBg}`}
            >
              <Link
                to={`/mandi-map?commodity=${encodeURIComponent(item.sku_id)}`}
                className="min-w-0 flex-1"
              >
                <div className="flex items-center gap-1.5">
                  <span className={`rounded-full px-1.5 py-0.5 text-[9px] font-bold ${signalStyles[item.signal_color] || signalStyles.YELLOW}`}>
                    {item.signal_color}
                  </span>
                  <span className="truncate text-xs font-bold">{item.commodity_label}</span>
                </div>
                <p className={`mt-1 truncate text-xs ${muted}`}>
                  {item.best_mandi_name} · ₹{Number(item.modal_price).toLocaleString('en-IN')}/qtl
                </p>
              </Link>
              <button
                type="button"
                onClick={() => speak(item)}
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm ${
                  dark ? 'bg-[#292C33] text-emerald-300' : 'bg-brand-50 text-brand-700'
                }`}
                aria-label={`Speak price for ${item.commodity_label}`}
              >
                🔊
              </button>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
