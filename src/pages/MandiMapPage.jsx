import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  MapContainer,
  Marker,
  Polyline,
  Popup,
  TileLayer,
  useMapEvents,
  Tooltip as MapTooltip,
} from 'react-leaflet';
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceDot,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { useAuth } from '../context/AuthContext';
import {
  fetchMandiDashboardFeed,
  fetchMandiDetails,
  fetchMandiMap,
  saveBusinessLocation,
} from '../data/api';

const INDIA_CENTER = [22.9, 79.0];
const COMMODITIES = [
  { value: 'all', label: 'Sabhi' },
  { value: 'wheat', label: 'Gehu / Atta' },
  { value: 'rice', label: 'Chawal' },
  { value: 'mustard', label: 'Sarso' },
  { value: 'pulses', label: 'Daal' },
  { value: 'onion', label: 'Pyaz' },
  { value: 'tomato', label: 'Tamatar' },
];
const RADII = [
  { value: '50', label: '50 km' },
  { value: '150', label: '150 km' },
  { value: 'STATE', label: 'State' },
  { value: 'ALL', label: 'All India' },
];
const SIGNAL_COLORS = {
  GREEN: '#16a34a',
  YELLOW: '#eab308',
  RED: '#dc2626',
};
const TTS_LANGUAGES = { en: 'en-IN', hi: 'hi-IN', hinglish: 'hi-IN' };

function validCoordinate(value, minimum, maximum) {
  if (value == null || value === '') return false;
  const numeric = Number(value);
  return Number.isFinite(numeric) && numeric >= minimum && numeric <= maximum;
}

function marketIcon(color) {
  const fill = SIGNAL_COLORS[color] || SIGNAL_COLORS.YELLOW;
  return L.divIcon({
    className: 'mandi-price-pin',
    html: `<span style="display:block;width:24px;height:24px;border:3px solid white;border-radius:50%;background:${fill};box-shadow:0 1px 5px #333"></span>`,
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  });
}

function formatPrice(value) {
  if (value == null) return '—';
  return `₹${Number(value).toLocaleString('en-IN')}`;
}

function formatDelta(value) {
  if (value == null) return 'Last rate unavailable';
  if (value < 0) return `${formatPrice(Math.abs(value))} sasta`;
  if (value > 0) return `${formatPrice(value)} mehenga`;
  return 'Same as last rate';
}

function MapClickPicker({ enabled, onPick }) {
  useMapEvents({
    click(event) {
      if (enabled) onPick(event.latlng);
    },
  });
  return null;
}

function LocationMarker({ position, label, icon }) {
  if (!position) return null;
  return (
    <Marker position={position} icon={icon}>
      <Popup>{label}</Popup>
    </Marker>
  );
}

export default function MandiMapPage() {
  const [searchParams] = useSearchParams();
  const { session, loadAccount } = useAuth();
  const [commodity, setCommodity] = useState(searchParams.get('commodity') || 'wheat');
  const [radius, setRadius] = useState('ALL');
  const [mapData, setMapData] = useState(null);
  const [mapError, setMapError] = useState('');
  const [selectedMandi, setSelectedMandi] = useState(null);
  const [selectedMandiCommodity, setSelectedMandiCommodity] = useState(null);
  const [details, setDetails] = useState(null);
  const [detailsError, setDetailsError] = useState('');
  const [analystMode, setAnalystMode] = useState(false);
  const [loading, setLoading] = useState(false);
  const [locationError, setLocationError] = useState('');
  const [locationBusy, setLocationBusy] = useState(false);
  const [latitude, setLatitude] = useState(session?.profile?.latitude ?? '');
  const [longitude, setLongitude] = useState(session?.profile?.longitude ?? '');
  const [locationLabel, setLocationLabel] = useState(session?.profile?.location_label || '');
  const [draftQuantity, setDraftQuantity] = useState('1');
  const [draftText, setDraftText] = useState('');
  const [draftMessage, setDraftMessage] = useState('');
  const [matchedCommodities, setMatchedCommodities] = useState([]);
  const [inventorySkus, setInventorySkus] = useState([]);
  const [showAllCommodities, setShowAllCommodities] = useState(false);
  const canSetLocation = session?.user?.role === 'OWNER';
  const canUseAnalystMode = ['OWNER', 'ANALYST'].includes(session?.user?.role);

  useEffect(() => {
    fetchMandiDashboardFeed(5)
      .then((res) => {
        const matched = res.matched_commodities || [];
        setMatchedCommodities(matched);
        setInventorySkus(res.inventory_skus || []);
        if (!searchParams.get('commodity') && matched.length > 0) {
          setCommodity(matched[0]);
        }
      })
      .catch(() => {});
  }, [searchParams]);

  useEffect(() => {
    const requestedCommodity = searchParams.get('commodity');
    if (requestedCommodity) setCommodity(requestedCommodity);
  }, [searchParams]);

  const homeLocation = useMemo(() => {
    if (
      !validCoordinate(session?.profile?.latitude, -90, 90)
      || !validCoordinate(session?.profile?.longitude, -180, 180)
    ) return null;
    return [Number(session.profile.latitude), Number(session.profile.longitude)];
  }, [session?.profile?.latitude, session?.profile?.longitude]);

  const refreshMap = useCallback(async () => {
    setLoading(true);
    setMapError('');
    try {
      const request = { commodity };
      if (homeLocation) {
        request.latitude = homeLocation[0];
        request.longitude = homeLocation[1];
      }
      if (radius === '50' || radius === '150') request.radiusKm = Number(radius);
      if (radius === 'STATE') request.state = 'home';
      if (radius === 'ALL') request.radiusKm = 20050;
      const result = await fetchMandiMap(request);
      setMapData(result);
      const features = result.features || [];
      const current = features[0]?.properties || null;
      setSelectedMandi(current);
      setSelectedMandiCommodity(current?.prices?.[0]?.commodity || result.commodity);
    } catch (requestError) {
      setMapError(requestError.message || 'Could not load mandi map.');
      setMapData(null);
    } finally {
      setLoading(false);
    }
  }, [commodity, homeLocation, radius]);

  useEffect(() => {
    refreshMap();
  }, [refreshMap]);

  useEffect(() => {
    if (!selectedMandi) {
      setDetails(null);
      setDetailsError('');
      return undefined;
    }
    let active = true;
    fetchMandiDetails(
      selectedMandi.mandi_id,
      selectedMandiCommodity || mapData?.commodity || commodity,
    )
      .then((result) => {
        if (active) {
          setDetails(result);
          setDetailsError('');
        }
      })
      .catch((requestError) => {
        if (active) setDetailsError(requestError.message || 'Could not load mandi details.');
      });
    return () => { active = false; };
  }, [commodity, mapData?.commodity, selectedMandi, selectedMandiCommodity]);

  const points = mapData?.features?.map((feature) => feature.properties) || [];
  const selectedPoint = selectedMandi
    ? points.find((point) => point.mandi_id === selectedMandi.mandi_id) || selectedMandi
    : null;
  const selectedDetails = selectedPoint?.prices
    ? {
      ...selectedPoint,
      ...(selectedPoint.prices.find(
        (price) => price.commodity === selectedMandiCommodity,
      ) || selectedPoint.prices[0]),
    }
    : selectedPoint;
  const center = homeLocation || INDIA_CENTER;
  const pendingLocation = (
    validCoordinate(latitude, -90, 90) && validCoordinate(longitude, -180, 180)
  ) ? [Number(latitude), Number(longitude)] : null;

  const useCurrentLocation = () => {
    setLocationError('');
    if (!navigator.geolocation) {
      setLocationError('This browser does not support location access. Click the map or enter coordinates.');
      return;
    }
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        setLatitude(coords.latitude.toFixed(5));
        setLongitude(coords.longitude.toFixed(5));
      },
      (error) => {
        setLocationError(
          error.code === error.PERMISSION_DENIED
            ? 'Location permission was denied. Click the map or enter coordinates.'
            : 'Could not get your location. Click the map or enter coordinates.',
        );
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 },
    );
  };

  const saveLocation = async () => {
    if (!validCoordinate(latitude, -90, 90) || !validCoordinate(longitude, -180, 180)) {
      setLocationError('Choose a valid point on the map or enter valid latitude and longitude.');
      return;
    }
    setLocationBusy(true);
    setLocationError('');
    try {
      await saveBusinessLocation(Number(latitude), Number(longitude), locationLabel);
      localStorage.setItem('sanchay.shop_location', JSON.stringify({
        latitude: Number(latitude),
        longitude: Number(longitude),
        location_label: locationLabel.trim(),
      }));
      await loadAccount();
    } catch (error) {
      setLocationError(error.message || 'Could not save your business location.');
    } finally {
      setLocationBusy(false);
    }
  };

  const readTopMandis = async () => {
    try {
      const readPoints = points.map((point) => ({
       point,
       price: point.prices?.find((row) => row.commodity === selectedMandiCommodity)
         || point.prices?.[0]
         || point,
      })).sort((left, right) => (
        (left.price.landed_price ?? left.price.modal_price)
        - (right.price.landed_price ?? right.price.modal_price)
      ));
      const message = readPoints.slice(0, 3).map(({ point, price }) => {
       return `${point.mandi_name}, ${Number(price.modal_price).toLocaleString('en-IN')} rupees per quintal`;
      }).join('. ');
      if (!message) {
       setMapError('No mandi prices are available for this commodity and radius.');
        return;
      }
      if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) {
        setMapError('Speech playback is not supported in this browser.');
        return;
      }
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(message);
      utterance.lang = TTS_LANGUAGES[session?.user?.preferred_language] || 'en-IN';
      window.speechSynthesis.speak(utterance);
    } catch (error) {
      setMapError(error.message || 'Could not prepare the mandi voice report.');
    }
  };

  const createDraft = () => {
    const quantity = Number(draftQuantity);
    if (!selectedDetails || !Number.isFinite(quantity) || quantity <= 0) {
      setDraftMessage('Enter a positive quantity to make a purchase draft.');
      return;
    }
    const landed = selectedDetails.landed_price;
    setDraftText(
      `PURCHASE DRAFT (not sent)\nCommodity: ${mapData?.commodity || commodity}\nMandi: ${
        selectedDetails.mandi_name
      }\nQuantity: ${quantity} quintal\nModal rate: ₹${
        Number(selectedDetails.modal_price).toLocaleString('en-IN')
      }/quintal\nEstimated landed rate: ${
        landed == null ? 'Set the shop location to calculate freight.' : `₹${Number(landed).toLocaleString('en-IN')}/quintal`
      }`,
    );
    setDraftMessage('Draft ready. Review it before sharing; no order has been placed.');
  };

  const copyDraft = async () => {
    try {
      await navigator.clipboard.writeText(draftText);
      setDraftMessage('Draft copied. No order has been placed.');
    } catch {
      setDraftMessage('Copy was blocked by the browser. Select and copy the draft text.');
    }
  };

  const radiusButtonsDisabled = !homeLocation;

  return (
    <div className="space-y-5 p-4 pb-20 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-surface-900">Local Mandi & India Price Map</h1>
          <p className="mt-1 text-sm text-surface-500">
            Compare modal bhav, estimated freight and nearby mandi arrivals.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded-full bg-amber-100 px-3 py-1.5 text-xs font-semibold text-amber-900">
            Demo rates · not live Agmarknet data
          </span>
          <button type="button" onClick={readTopMandis} className="btn-secondary min-h-11">
            🔊 Read top 3
          </button>
        </div>
      </header>

      <section className="panel space-y-4">
        <div>
          <div className="mb-2 flex items-center justify-between gap-2">
            <div className="text-xs font-semibold uppercase tracking-wide text-surface-500">
              {showAllCommodities ? 'All Commodities' : 'Your Inventory Commodities'}
            </div>
            <button
              type="button"
              onClick={() => setShowAllCommodities((v) => !v)}
              className="text-xs font-semibold text-brand-700 hover:underline"
            >
              {showAllCommodities ? 'Only my stock' : 'Show all'}
            </button>
          </div>
          {(() => {
            const visibleCommodities = showAllCommodities
              ? COMMODITIES
              : matchedCommodities.length > 0
                ? COMMODITIES.filter((c) => c.value === 'all' || matchedCommodities.includes(c.value))
                : [];
            if (!visibleCommodities.length) {
              return (
                <p className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                  No mandi commodities match your current inventory
                  {inventorySkus.length ? ` (${inventorySkus.slice(0, 4).join(', ')})` : ''}.
                  {' '}Tap <b>Show all</b> above to browse market rates.
                </p>
              );
            }
            return (
              <div className="flex flex-wrap gap-2">
                {visibleCommodities.map((option) => (
                  <button
                    type="button"
                    key={option.value}
                    onClick={() => {
                      setCommodity(option.value);
                      setSelectedMandi(null);
                      setSelectedMandiCommodity(option.value === 'all' ? null : option.value);
                    }}
                    className={`min-h-11 rounded-full px-4 text-sm font-semibold ${
                      (mapData?.commodity || commodity) === option.value
                        ? 'bg-brand-600 text-white'
                        : 'border border-surface-200 bg-white text-surface-700 hover:bg-surface-50'
                    }`}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            );
          })()}
        </div>
        <div>
          <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-surface-500">Compare within</div>
          <div className="flex flex-wrap gap-2">
            {RADII.map((option) => (
              <button
                type="button"
                key={option.value}
                disabled={radiusButtonsDisabled && option.value !== 'ALL'}
                onClick={() => setRadius(option.value)}
                className={`min-h-10 rounded-lg px-4 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-40 ${
                  radius === option.value
                    ? 'bg-surface-800 text-white'
                    : 'border border-surface-200 bg-white text-surface-700 hover:bg-surface-50'
                }`}
              >
                {option.label}
              </button>
            ))}
          </div>
        </div>
      </section>

      {canSetLocation && (
        <section className="panel">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="font-semibold text-surface-900">Your shop / godown location</h2>
              <p className="mt-1 text-xs text-surface-500">
                Use your device location, click a point on the map, or enter coordinates. This is used to calculate distances.
              </p>
            </div>
            <button type="button" onClick={useCurrentLocation} className="btn-secondary min-h-10">
              Use current location
            </button>
          </div>
          <div className="mt-3 grid gap-3 sm:grid-cols-4">
            <label className="text-xs font-medium text-surface-600">
              Place name
              <input value={locationLabel} onChange={(event) => setLocationLabel(event.target.value)} className="input-field mt-1 w-full" placeholder="Shop or city" />
            </label>
            <label className="text-xs font-medium text-surface-600">
              Latitude
              <input value={latitude} onChange={(event) => setLatitude(event.target.value)} className="input-field mt-1 w-full" inputMode="decimal" placeholder="26.9124" />
            </label>
            <label className="text-xs font-medium text-surface-600">
              Longitude
              <input value={longitude} onChange={(event) => setLongitude(event.target.value)} className="input-field mt-1 w-full" inputMode="decimal" placeholder="75.7873" />
            </label>
            <button type="button" onClick={saveLocation} disabled={locationBusy} className="btn-primary min-h-11 self-end disabled:opacity-60">
              {locationBusy ? 'Saving…' : 'Save shop location'}
            </button>
          </div>
          {locationError && <p role="alert" className="mt-2 text-sm text-danger-700">{locationError}</p>}
        </section>
      )}

      {mapError && <p role="alert" className="rounded-lg bg-danger-50 p-3 text-sm text-danger-700">{mapError}</p>}

      <section className="grid gap-4 xl:grid-cols-3">
        <article className="panel overflow-hidden p-0 xl:col-span-2">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surface-200 p-4">
            <div>
              <h2 className="font-semibold text-surface-900">India mandi map</h2>
              <p className="mt-1 text-xs text-surface-500">
                {loading ? 'Updating prices…' : `${points.length} mandis · rates in ₹/quintal`}
                {mapData?.home_location?.state ? ` · ${mapData.home_location.state}` : ''}
              </p>
            </div>
            <div className="flex gap-3 text-[10px] font-semibold text-surface-600">
              {Object.entries(SIGNAL_COLORS).map(([signal, color]) => (
                <span key={signal} className="flex items-center gap-1">
                  <i className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: color }} />
                  {signal}
                </span>
              ))}
            </div>
          </div>
          <MapContainer
            center={center}
            zoom={homeLocation ? 6 : 5}
            scrollWheelZoom
            style={{ height: 480, width: '100%' }}
          >
            <TileLayer
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
              url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            />
            <MapClickPicker
              enabled={canSetLocation}
              onPick={({ lat: nextLat, lng: nextLon }) => {
                setLatitude(nextLat.toFixed(5));
                setLongitude(nextLon.toFixed(5));
              }}
            />
            {homeLocation && (
              <Marker
                position={homeLocation}
                icon={L.divIcon({
                  className: 'home-location-pin',
                  html: '<span style="font-size:24px">🏠</span>',
                  iconSize: [28, 28],
                  iconAnchor: [14, 24],
                })}
              >
                <Popup>{session?.profile?.location_label || 'Your shop / godown'}</Popup>
              </Marker>
            )}
            {canSetLocation && pendingLocation && (
              <LocationMarker
                position={pendingLocation}
                label="Selected business location — save to apply"
                icon={L.divIcon({
                  className: 'home-location-pin',
                  html: '<span style="font-size:24px">🏠</span>',
                  iconSize: [28, 28],
                  iconAnchor: [14, 24],
                })}
              />
            )}
            {mapData?.features?.map((feature) => {
              const point = feature.properties;
              return (
                <Marker
                  key={point.mandi_id}
                  position={[feature.geometry.coordinates[1], feature.geometry.coordinates[0]]}
                  icon={marketIcon(point.signal_color)}
                  eventHandlers={{
                    click: () => {
                      setSelectedMandi(point);
                      setSelectedMandiCommodity(
                        point.prices?.[0]?.commodity || point.commodity,
                      );
                    },
                  }}
                >
                  <Popup>
                    <strong>{point.mandi_name}</strong>
                    <br />
                  {point.state}
                  {point.prices
                    ? point.prices.map((price) => (
                      <div key={price.commodity}>
                        {COMMODITIES.find((item) => item.value === price.commodity)?.label || price.commodity}
                        {' · '}{formatPrice(price.modal_price)}/qtl · {price.signal_color}
                      </div>
                    ))
                    : <> · {formatPrice(point.modal_price)}/qtl</>}
                  <br />
                    Signal: {point.signal_color}
                    <br />
                    {point.distance_km == null ? 'Set shop location for distance' : `${point.distance_km} km away`}
                  </Popup>
                </Marker>
              );
            })}
            {analystMode && details?.hub && selectedDetails && (
              <Polyline
                positions={[
                  [details.hub.latitude, details.hub.longitude],
                  [selectedDetails.latitude, selectedDetails.longitude],
                ]}
                pathOptions={{ color: '#7c3aed', weight: 3, dashArray: '7 7' }}
              >
                <MapTooltip sticky>
                  {details.hub.name} → {selectedDetails.mandi_name} · lag{' '}
                  {details.lead_lag?.lag_days ?? '—'} days
                </MapTooltip>
              </Polyline>
            )}
          </MapContainer>
        </article>

        <aside className="panel flex min-h-0 flex-col">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="font-semibold text-surface-900">Nearby price comparison</h2>
            <span className="text-xs text-surface-500">{points.length} mandis</span>
          </div>
          <div className="max-h-[480px] space-y-2 overflow-y-auto pr-1">
            {points.length === 0 && !loading && (
              <p className="py-6 text-center text-sm text-surface-500">No mandis match this radius.</p>
            )}
            {points.map((point) => (
              <button
                type="button"
                key={point.mandi_id}
                onClick={() => {
                  setSelectedMandi(point);
                  setSelectedMandiCommodity(
                    point.prices?.[0]?.commodity || point.commodity,
                  );
                }}
                className={`w-full rounded-lg border p-3 text-left ${
                  selectedMandi?.mandi_id === point.mandi_id
                    ? 'border-brand-400 bg-brand-50'
                    : 'border-surface-200 hover:bg-surface-50'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="text-sm font-semibold text-surface-900">{point.mandi_name}</span>
                  <span className="text-xs font-bold" style={{ color: SIGNAL_COLORS[point.signal_color] }}>
                    {point.signal_color}
                  </span>
                </div>
                <div className="mt-2 grid grid-cols-2 gap-1 text-[11px] text-surface-600">
                  {point.prices ? (
                    <>
                      <span className="col-span-2">
                        {point.distance_km == null ? 'Distance —' : `${point.distance_km} km`}
                      </span>
                      {point.prices.map((price) => (
                        <span
                          key={price.commodity}
                          className="col-span-2 flex justify-between rounded bg-surface-50 px-2 py-1"
                        >
                          <span>
                            {COMMODITIES.find((item) => item.value === price.commodity)?.label || price.commodity}
                            {' · '}{formatPrice(price.modal_price)}/qtl
                          </span>
                          <span>{price.landed_price == null ? 'Location needed' : `${formatPrice(price.landed_price)} landed`}</span>
                        </span>
                      ))}
                    </>
                  ) : (
                    <>
                      <span>{point.distance_km == null ? 'Distance —' : `${point.distance_km} km`}</span>
                      <span className="text-right font-semibold text-surface-900">
                        {formatPrice(point.modal_price)}/qtl
                      </span>
                      <span>Arrival {Number(point.arrival_qty).toLocaleString('en-IN')} qtl</span>
                      <span className="text-right">{formatPrice(point.landed_price)} landed</span>
                      {mapData?.sku_id && (
                        <span className="col-span-2">{formatDelta(point.delta_vs_last_buy)} vs last rate</span>
                      )}
                    </>
                  )}
                </div>
              </button>
            ))}
          </div>
        </aside>
      </section>

      {selectedDetails && (
        <section className="panel space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="font-semibold text-surface-900">
                {selectedDetails.mandi_name} · {mapData?.commodity || commodity}
              </h2>
              <p className="mt-1 text-xs text-surface-500">
                {selectedDetails.district}, {selectedDetails.state} · {selectedDetails.distance_km == null
                  ? 'Set shop location to estimate travel'
                  : `${selectedDetails.distance_km} km from your location`}
              </p>
            </div>
            <span className={`rounded-full px-3 py-1.5 text-xs font-bold ${
              selectedDetails.signal_color === 'GREEN' ? 'bg-green-100 text-green-800'
                : selectedDetails.signal_color === 'RED' ? 'bg-red-100 text-red-800'
                  : 'bg-amber-100 text-amber-900'
            }`}>
              {selectedDetails.signal_color} · {selectedDetails.reason_code?.replaceAll('_', ' ').toLowerCase()}
            </span>
          </div>

          <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-lg bg-surface-50 p-3">
              <p className="text-xs text-surface-500">Modal price</p>
              <p className="mt-1 text-lg font-bold text-surface-900">{formatPrice(selectedDetails.modal_price)}/qtl</p>
            </div>
            <div className="rounded-lg bg-surface-50 p-3">
              <p className="text-xs text-surface-500">Estimated freight</p>
              <p className="mt-1 text-lg font-bold text-surface-900">
                {selectedDetails.estimated_freight == null ? 'Set location' : `${formatPrice(selectedDetails.estimated_freight)}/qtl`}
              </p>
            </div>
            <div className="rounded-lg bg-surface-50 p-3">
              <p className="text-xs text-surface-500">Estimated landed price</p>
              <p className="mt-1 text-lg font-bold text-surface-900">
                {selectedDetails.landed_price == null ? '—' : `${formatPrice(selectedDetails.landed_price)}/qtl`}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-end gap-3">
            <label className="text-xs font-medium text-surface-600">
              Draft quantity (quintal)
              <input
                type="number"
                min="0.1"
                step="0.1"
                value={draftQuantity}
                onChange={(event) => setDraftQuantity(event.target.value)}
                className="input-field mt-1 w-40"
              />
            </label>
            <button type="button" onClick={createDraft} className="btn-primary min-h-11">
              Is Mandi Se Order Draft Banao
            </button>
          </div>
          {draftText && (
            <div className="rounded-lg border border-brand-200 bg-brand-50 p-3">
              <pre className="whitespace-pre-wrap text-xs text-surface-800">{draftText}</pre>
              <button type="button" onClick={copyDraft} className="btn-secondary mt-3 min-h-10">
                Copy draft
              </button>
            </div>
          )}
          {draftMessage && <p role="status" className="text-xs text-surface-600">{draftMessage}</p>}

          {canUseAnalystMode && (
            <div className="border-t border-surface-200 pt-4">
              <label className="flex cursor-pointer items-center gap-2 text-sm font-semibold text-surface-700">
                <input
                  type="checkbox"
                  checked={analystMode}
                  onChange={(event) => setAnalystMode(event.target.checked)}
                />
                Analyst diagnostics
              </label>
              {analystMode && (
                <div className="mt-4 grid gap-4 lg:grid-cols-2">
                  <div className="rounded-xl border border-surface-200 p-3">
                    <h3 className="mb-2 text-sm font-semibold text-surface-800">30-day modal price & shift markers</h3>
                    {detailsError && <p role="alert" className="mb-2 text-xs text-danger-700">{detailsError}</p>}
                    <ResponsiveContainer width="100%" height={240}>
                      <LineChart data={details?.history || []}>
                        <CartesianGrid strokeDasharray="3 3" />
                        <XAxis dataKey="date" tick={{ fontSize: 9 }} tickFormatter={(value) => value.slice(5)} />
                        <YAxis width={55} tick={{ fontSize: 9 }} />
                        <Tooltip formatter={(value) => `${formatPrice(value)}/qtl`} />
                        <Line
                          type="monotone"
                          dataKey="modal_price"
                          name="Modal price"
                          stroke="#2563eb"
                          strokeWidth={2}
                          dot={(props) => props.payload?.change_point
                            ? <circle cx={props.cx} cy={props.cy} r={4} fill="#dc2626" stroke="white" />
                            : null}
                        />
                        {(details?.history || []).filter((row) => row.change_point).map((row) => (
                          <ReferenceDot
                            key={row.date}
                            x={row.date}
                            y={row.modal_price}
                            r={4}
                            fill="#dc2626"
                            stroke="white"
                          />
                        ))}
                      </LineChart>
                    </ResponsiveContainer>
                    <p className="text-[10px] text-surface-500">
                      Red points are heuristic 5% price-shift markers, not a BOCPD forecast.
                    </p>
                  </div>
                  <div className="space-y-3 rounded-xl border border-surface-200 p-4 text-sm">
                    <h3 className="font-semibold text-surface-800">Landed cost & market movement</h3>
                    <p className="text-xs text-surface-600">
                      Estimated freight uses ₹0.12 per quintal-km × distance (diesel index 1.0).
                      Verify a live transporter quote before ordering.
                    </p>
                    <p className="text-xs text-surface-600">
                            Nearest major hub: {details?.hub?.name || '—'} · estimated lag{' '}
                      {details?.lead_lag?.lag_days == null ? '—' : `${details.lead_lag.lag_days} days`}
                      {details?.lead_lag?.correlation == null ? '' : ` · correlation ${details.lead_lag.correlation}`}
                    </p>
                    <p className="rounded-lg bg-surface-50 p-3 text-xs text-surface-700">
                      {selectedDetails.signal_color === 'GREEN'
                        ? 'Buy-now view: this is among the lower landed prices in the selected area; confirm your demand before purchasing.'
                        : selectedDetails.signal_color === 'RED'
                          ? 'Wait view: the price is high or arrivals are low; avoid overbuying and compare again.'
                          : 'Watch view: prices are neutral or rising; compare again before a large purchase.'}
                    </p>
                    <p className="text-[10px] text-surface-400">
                      Analyst outputs are derived from demo seed prices; they are not a live market recommendation.
                    </p>
                  </div>
                </div>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
