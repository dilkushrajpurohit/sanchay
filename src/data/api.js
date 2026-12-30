import {
  enqueueOfflineEvent,
  listOfflineEvents,
  removeOfflineEvent,
} from './eventOutbox';

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000';
const AUTH_STORAGE_KEY = 'sanchay.auth';
let refreshInProgress = null;

function readAuthTokens() {
  try {
    return JSON.parse(localStorage.getItem(AUTH_STORAGE_KEY) || 'null');
  } catch {
    return null;
  }
}

export function saveAuthTokens(tokens) {
  localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(tokens));
}

export function clearAuthTokens() {
  localStorage.removeItem(AUTH_STORAGE_KEY);
}

async function apiFetch(url, options = {}) {
  const { auth = true, ...fetchOptions } = options;
  const headers = new Headers(fetchOptions.headers || {});
  let tokens = readAuthTokens();
  if (auth && tokens?.access_token) {
    headers.set('Authorization', `Bearer ${tokens.access_token}`);
  }
  let response = await fetch(url, { ...fetchOptions, headers });
  if (response.status !== 401 || !auth || !tokens?.refresh_token) return response;

  const latestTokens = readAuthTokens();
  if (latestTokens?.refresh_token !== tokens.refresh_token && latestTokens?.access_token) {
    tokens = latestTokens;
  } else {
    if (!refreshInProgress) {
      refreshInProgress = fetch(`${API_BASE}/api/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: tokens.refresh_token }),
      }).then(async (refreshed) => {
        if (!refreshed.ok) return null;
        const nextTokens = await refreshed.json();
        saveAuthTokens(nextTokens);
        return nextTokens;
      }).finally(() => {
        refreshInProgress = null;
      });
    }
    tokens = await refreshInProgress;
    if (!tokens) {
      clearAuthTokens();
      window.dispatchEvent(new Event('sanchay:unauthorized'));
      return response;
    }
  }
  headers.set('Authorization', `Bearer ${tokens.access_token}`);
  response = await fetch(url, { ...fetchOptions, headers });
  if (response.status === 401) {
    clearAuthTokens();
    window.dispatchEvent(new Event('sanchay:unauthorized'));
  }
  return response;
}

function createIdempotencyKey() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `evt-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function publishConfirmation(receipt) {
  if (
    receipt?.confirmation_required
    && receipt.event_id
    && typeof window !== 'undefined'
  ) {
    window.dispatchEvent(new CustomEvent('sanchay:event-confirmation', {
      detail: receipt,
    }));
  }
}

export async function flushPendingEventOutbox() {
  const pending = await listOfflineEvents();
  const receipts = [];
  for (const queued of pending) {
    let response;
    try {
      response = await apiFetch(`${API_BASE}${queued.path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(queued.body),
      });
    } catch {
      return receipts;
    }
    if (response.status === 401 || response.status === 403 || response.status >= 500) {
      return receipts;
    }
    const result = await response.json();
    if (!response.ok) {
      await removeOfflineEvent(queued.idempotency_key);
      throw new Error(result.detail || `Queued event failed: ${response.status}`);
    }
    await removeOfflineEvent(queued.idempotency_key);
    receipts.push(result);
  }
  return receipts;
}

export async function ingestBusinessEvent(event) {
  const idempotency_key = event.idempotency_key || createIdempotencyKey();
  const body = {
    event_type: event.event_type,
    source: event.source || 'API',
    idempotency_key,
    payload: event.payload,
    confidence_score: event.confidence_score ?? 1,
  };
  await enqueueOfflineEvent({
    idempotency_key,
    path: '/api/events/ingest',
    body,
  });
  const receipts = await flushPendingEventOutbox();
  const receipt = receipts.find((item) => item.idempotency_key === idempotency_key) || {
    queued: true,
    idempotency_key,
    event_type: event.event_type,
  };
  publishConfirmation(receipt);
  return receipt;
}

if (typeof window !== 'undefined') {
  window.addEventListener('online', () => {
    flushPendingEventOutbox().catch((error) => console.error('Offline event replay failed:', error));
  });
}

async function authRequest(path, body, method = 'POST') {
  const response = await apiFetch(`${API_BASE}${path}`, {
    method,
    auth: false,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || `Authentication failed: ${response.status}`);
  return result;
}

export function signupAccount(full_name, email, password, preferred_language) {
  return authRequest('/api/auth/signup', { full_name, email, password, preferred_language });
}

export function loginAccount(email, password) {
  return authRequest('/api/auth/login', { email, password });
}

export function refreshCurrentAccount() {
  return apiFetch(`${API_BASE}/api/auth/me`).then(async (response) => {
    if (!response.ok) throw new Error(`Account lookup failed: ${response.status}`);
    return response.json();
  });
}

export function logoutAccount() {
  const tokens = readAuthTokens();
  return authRequest('/api/auth/logout', { refresh_token: tokens?.refresh_token || '' });
}

export function saveOnboardingProfile(profile) {
  return apiFetch(`${API_BASE}/api/onboarding/profile`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(profile),
  }).then(async (response) => {
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || `Setup failed: ${response.status}`);
    return result;
  });
}

export function inviteStaff(email) {
  return apiFetch(`${API_BASE}/api/staff/invite`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email }),
  }).then(async (response) => {
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || `Invite failed: ${response.status}`);
    return result;
  });
}

export function updatePreferredLanguage(preferred_language) {
  return apiFetch(`${API_BASE}/api/auth/language`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ preferred_language }),
  }).then(async (response) => {
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || `Language update failed: ${response.status}`);
    return result;
  });
}

export async function fetchKPIs() {
  const res = await apiFetch(`${API_BASE}/api/kpis`);
  if (!res.ok) throw new Error(`KPI fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchReturns() {
  const res = await apiFetch(`${API_BASE}/api/returns`);
  if (!res.ok) throw new Error(`Returns fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchInventory(limit = 50) {
  const res = await apiFetch(`${API_BASE}/api/inventory?limit=${limit}`);
  if (!res.ok) throw new Error(`Inventory fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchWarehouseStats() {
  const res = await apiFetch(`${API_BASE}/api/inventory/warehouse-stats`);
  if (!res.ok) throw new Error(`Warehouse stats fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchExpiryAlerts(horizonDays = 3650, includeUnknown = true, includeAll = true) {
  const res = await apiFetch(
    `${API_BASE}/api/expiry/alerts?horizon_days=${horizonDays}&include_unknown=${includeUnknown}&include_all=${includeAll}`,
  );
  if (!res.ok) throw new Error(`Expiry alerts fetch failed: ${res.status}`);
  return res.json();
}

export async function submitImportBatch({ importBatchId, source, items }) {
  const res = await apiFetch(`${API_BASE}/api/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      import_batch_id: importBatchId,
      source,
      items,
    }),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Import failed: ${res.status}`);
  window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
    detail: {
      event_id: result.event_id,
      import_batch_id: result.import_batch_id,
      affected_skus: items.map((item) => item.sku_code),
    },
  }));
  return result;
}

export async function fetchImportHistory() {
  const res = await apiFetch(`${API_BASE}/api/import/history`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Import history fetch failed: ${res.status}`);
  return result.data || [];
}

export async function fetchImportMovements() {
  const res = await apiFetch(`${API_BASE}/api/import/movements`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Import movements fetch failed: ${res.status}`);
  return result.data || [];
}

export async function fetchBusinessEvents(limit = 100, source = '', includePayload = false) {
  const params = new URLSearchParams({
    limit: String(limit),
    include_payload: String(includePayload),
  });
  if (source) params.set('source', source);
  const res = await apiFetch(`${API_BASE}/api/events?${params}`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Event history fetch failed: ${res.status}`);
  return result.data || [];
}

export async function undoImportBatch(importBatchId) {
  const res = await apiFetch(
    `${API_BASE}/api/import/${encodeURIComponent(importBatchId)}/undo`,
    { method: 'POST' },
  );
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Batch rollback failed: ${res.status}`);
  window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
    detail: { event_id: result.event_id, import_batch_id: importBatchId, status: 'undone' },
  }));
  return result;
}

export async function fetchMandiDashboardFeed(limit = 5) {
  const res = await apiFetch(`${API_BASE}/api/market/dashboard-feed?limit=${limit}`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Mandi feed fetch failed: ${res.status}`);
  return result;
}

export async function fetchMandiMap({
  commodity = 'wheat',
  latitude,
  longitude,
  radiusKm,
  state,
} = {}) {
  const params = new URLSearchParams({ commodity });
  if (latitude != null && longitude != null) {
    params.set('lat', String(latitude));
    params.set('lon', String(longitude));
  }
  if (radiusKm != null) params.set('radius_km', String(radiusKm));
  if (state) params.set('state', state);
  const res = await apiFetch(`${API_BASE}/api/market/map?${params}`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Mandi map fetch failed: ${res.status}`);
  return result;
}

export async function fetchMandiDetails(mandiId, commodity) {
  const res = await apiFetch(
    `${API_BASE}/api/market/mandi/${encodeURIComponent(mandiId)}/details?commodity=${encodeURIComponent(commodity)}`,
  );
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Mandi details fetch failed: ${res.status}`);
  return result;
}

export async function saveBusinessLocation(latitude, longitude, locationLabel = '') {
  const res = await apiFetch(`${API_BASE}/api/business/location`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      latitude,
      longitude,
      location_label: locationLabel,
    }),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Business location save failed: ${res.status}`);
  return result;
}

export async function predictStockout(features) {
  const res = await apiFetch(`${API_BASE}/api/predict-stockout`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(features),
  });
  if (!res.ok) throw new Error(`Prediction failed: ${res.status}`);
  return res.json();
}

export async function fetchScanLog() {
  const res = await apiFetch(`${API_BASE}/api/scan-log`);
  if (!res.ok) throw new Error(`Scan log fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchEngineStatus() {
  const res = await apiFetch(`${API_BASE}/api/engine-status`);
  if (!res.ok) throw new Error(`Engine status fetch failed: ${res.status}`);
  return res.json();
}
export async function scanInventoryItem(product_id, mode, quantity = 1, metadata = {}) {
  const event_type = mode === 'remove' ? 'SCAN_OUT' : 'SCAN_IN';
  const receipt = await ingestBusinessEvent({
    event_type,
    source: 'CAMERA_SCAN',
    payload: {
      sku_code: product_id,
      direction: event_type === 'SCAN_OUT' ? 'out' : 'in',
      quantity,
      unit: metadata.unit || null,
      lot_id: metadata.lot_id || null,
      batch_id: metadata.batch_id || null,
      expiry_date: metadata.expiry_date || null,
      manufacture_date: metadata.manufacture_date || null,
      expiry_source: metadata.expiry_source || null,
      storage_class: metadata.storage_class || null,
      rack_id: metadata.rack_id || null,
      bin_code: metadata.bin_code || null,
      barcode: metadata.barcode || null,
      zone_id: metadata.zone_id || null,
      device_id: metadata.device_id || null,
      captured_at: new Date().toISOString(),
    },
  });
  const normalizedItem = receipt.payload?.normalized_items?.[0];
  return {
    ...receipt,
    warehouse_id: receipt.affected_zones?.[0]?.zone_id || 'WH_1',
    product_name: product_id,
    sku_id: product_id,
    product_id,
    mode,
    quantity,
    applied_quantity: normalizedItem?.applied_quantity ?? quantity,
    warnings: receipt.warnings || [],
  };
}

export async function classifyDocumentText(ocr_text) {
  const res = await apiFetch(`${API_BASE}/api/documents/classify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ocr_text }),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Document classification failed: ${res.status}`);
  return result;
}

// ==========================================
// ML MODEL API HELPERS
// ==========================================
export async function fetchMLSummary() {
  const res = await apiFetch(`${API_BASE}/api/ml/summary`);
  if (!res.ok) throw new Error(`ML summary fetch failed: ${res.status}`);
  return res.json();
}

export async function predictDemand(data) {
  const res = await apiFetch(`${API_BASE}/api/ml/predict-demand`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
  if (!res.ok) throw new Error(`Demand prediction failed: ${res.status}`);
  return res.json();
}

export async function fetchTopRisk(limit = 10) {
  const res = await apiFetch(`${API_BASE}/api/ml/top-risk?limit=${limit}`);
  if (!res.ok) throw new Error(`Top risk fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchAvailableInputs() {
  const res = await apiFetch(`${API_BASE}/api/ml/available-inputs`);
  if (!res.ok) throw new Error(`Available inputs fetch failed: ${res.status}`);
  return res.json();
}

export async function searchInventory(query) {
  const res = await apiFetch(`${API_BASE}/api/inventory/search?q=${encodeURIComponent(query)}`);
  if (!res.ok) throw new Error(`Search failed: ${res.status}`);
  return res.json();
}

export async function fetchAlerts() {
  const res = await apiFetch(`${API_BASE}/api/alerts`);
  if (!res.ok) throw new Error(`Alerts fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchSellingInsights() {
  const res = await apiFetch(`${API_BASE}/api/ml/selling-insights`);
  if (!res.ok) throw new Error(`Selling insights fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchChartData() {
  const res = await apiFetch(`${API_BASE}/api/inventory/chart-data`);
  if (!res.ok) throw new Error(`Chart data fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchWorkerSummary() {
  const res = await apiFetch(`${API_BASE}/api/worker/summary`);
  if (!res.ok) throw new Error(`Worker summary fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchWorkerForecast(language = 'en') {
  const res = await apiFetch(
    `${API_BASE}/api/worker/forecast?language=${encodeURIComponent(language)}`,
  );
  if (!res.ok) throw new Error(`Worker forecast fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchWorkerVoiceReport() {
  const res = await apiFetch(`${API_BASE}/api/worker/voice-report`);
  if (!res.ok) throw new Error(`Business report fetch failed: ${res.status}`);
  return res.json();
}

export async function executeWorkerCommand(text, language) {
  const idempotency_key = createIdempotencyKey();
  let res;
  try {
    res = await apiFetch(`${API_BASE}/api/worker/command`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, language, idempotency_key }),
    });
  } catch {
    return queueVoiceCommand(text, language, idempotency_key);
  }
  const result = await res.json();
  if (!res.ok) {
    if (res.status >= 500) return queueVoiceCommand(text, language, idempotency_key);
    throw new Error(result.detail || `Command failed: ${res.status}`);
  }
  publishConfirmation(result);
  return result;
}

function queueVoiceCommand(text, language, idempotency_key) {
  const expressions = [
    {
      event_type: 'VOICE_SALE',
      pattern: /^(\d+(?:\.\d+)?)\s+(.+?)\s+(?:bik\s+gaya|bik\s+gaye|bik\s+gayi|sold|sale\s+ho\s+gaya)\.?$/i,
      direction: 'out',
    },
    {
      event_type: 'INVENTORY_DAMAGED',
      pattern: /^(\d+(?:\.\d+)?)\s+(.+?)\s+(?:damaged|broken|expired|kharab|kharaab|toot\s+gaya)\.?$/i,
      direction: 'out',
    },
    {
      event_type: 'VOICE_ADJUSTMENT',
      pattern: /^(\d+(?:\.\d+)?)\s+(.+?)\s+(?:aaya|aaye|aayi|mila|mili|received|arrived)\.?$/i,
      direction: 'in',
    },
  ];
  const parsed = expressions
    .map((expression) => ({ ...expression, match: text.trim().match(expression.pattern) }))
    .find((expression) => expression.match);
  if (!parsed) throw new Error('This voice command cannot be queued offline.');

  const unitPattern = /\b(bori|boris|bag|bags|peti|box|boxes|pack|packs|kg|kilogram|strip|strips|piece|pieces|unit|units)\b/i;
  const unitMatch = parsed.match[2].match(unitPattern);
  const item = parsed.match[2].replace(unitPattern, ' ').replace(/\s+/g, ' ').trim();
  if (!item) throw new Error('Include the product or SKU in the voice command.');
  return ingestBusinessEvent({
    event_type: parsed.event_type,
    source: 'VOICE_STT',
    idempotency_key,
    payload: {
      transcript: text,
      language,
      intent: parsed.event_type,
      entities: {
        item,
        qty: Number(parsed.match[1]),
        unit: unitMatch?.[1]?.toLowerCase() || '',
        direction: parsed.direction,
      },
    },
  }).then((receipt) => ({
    kind: 'queued',
    queued: true,
    idempotency_key,
    message: 'Saved on this device. It will sync when the connection is restored.',
    ...receipt,
  }));
}

export async function confirmBusinessEvent(eventId, confirmed) {
  const res = await apiFetch(`${API_BASE}/api/events/${encodeURIComponent(eventId)}/confirm`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ confirmed }),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Confirmation failed: ${res.status}`);
  window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
    detail: { event_id: eventId, status: confirmed ? 'confirmed' : 'rejected' },
  }));
  return result;
}

export async function closeBusinessDay() {
  const res = await apiFetch(`${API_BASE}/api/events/close-day`, { method: 'POST' });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not close today's ledger: ${res.status}`);
  window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
    detail: { event_id: result.snapshot?.latest_event_id, ledger_closed: true },
  }));
  return result;
}

export async function listenForEventDeltas(onDelta, signal) {
  const response = await apiFetch(`${API_BASE}/api/events/stream`, {
    headers: { Accept: 'text/event-stream' },
    signal,
  });
  if (!response.ok || !response.body) {
    throw new Error(`Event stream failed: ${response.status}`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  while (true) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const messages = buffer.split('\n\n');
    buffer = messages.pop() || '';
    messages.forEach((message) => {
      const data = message.split('\n')
        .filter((line) => line.startsWith('data:'))
        .map((line) => line.slice(5).trim())
        .join('\n');
      if (data) onDelta(JSON.parse(data));
    });
  }
}

export async function planDispatchPick(request) {
  const response = await apiFetch(`${API_BASE}/api/dispatch/plan-pick`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || `Dispatch pick planning failed: ${response.status}`);
  return result;
}

export async function undoEvent(eventId) {
  const res = await apiFetch(`${API_BASE}/api/events/${encodeURIComponent(eventId)}/undo`, {
    method: 'POST',
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Undo failed: ${res.status}`);
  return result;
}

export async function updateInventoryLot(lotId, payload) {
  const res = await apiFetch(`${API_BASE}/api/inventory/lots/${encodeURIComponent(lotId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not update batch: ${res.status}`);
  window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
    detail: { lot_id: lotId, status: 'updated' },
  }));
  return result;
}

export async function deleteInventoryLot(lotId) {
  const res = await apiFetch(`${API_BASE}/api/inventory/lots/${encodeURIComponent(lotId)}`, {
    method: 'DELETE',
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not delete batch: ${res.status}`);
  window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
    detail: { lot_id: lotId, status: 'deleted' },
  }));
  return result;
}

export async function fetchShops() {
  const res = await apiFetch(`${API_BASE}/api/shops`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not load shops: ${res.status}`);
  return result.shops || [];
}

export async function createShop(payload) {
  const res = await apiFetch(`${API_BASE}/api/shops`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not add shop: ${res.status}`);
  return result.shop;
}

export async function updateShop(shopId, payload) {
  const res = await apiFetch(`${API_BASE}/api/shops/${encodeURIComponent(shopId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not update shop: ${res.status}`);
  return result.shop;
}

export async function deleteShop(shopId) {
  const res = await apiFetch(`${API_BASE}/api/shops/${encodeURIComponent(shopId)}`, {
    method: 'DELETE',
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not delete shop: ${res.status}`);
  return result;
}

export async function fetchWmsGodowns() {
  const res = await apiFetch(`${API_BASE}/api/wms/godowns`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not load godowns: ${res.status}`);
  return result.godowns || [];
}

export async function fetchWmsTrucks() {
  const res = await apiFetch(`${API_BASE}/api/wms/trucks`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not load trucks: ${res.status}`);
  return result.trucks || [];
}

export async function addWmsTruck(payload) {
  const res = await apiFetch(`${API_BASE}/api/wms/trucks`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not add truck: ${res.status}`);
  return result.truck;
}

export async function updateWmsTruckStatus(truckId, status) {
  const res = await apiFetch(`${API_BASE}/api/wms/trucks/${encodeURIComponent(truckId)}/status`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status }),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not update truck status: ${res.status}`);
  return result.truck;
}

export async function fetchWmsOrders(limit = 20) {
  const res = await apiFetch(`${API_BASE}/api/wms/orders?limit=${limit}`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not load dispatch orders: ${res.status}`);
  return result.orders || [];
}

export async function runWmsBillOut(payload) {
  const res = await apiFetch(`${API_BASE}/api/wms/bill-out`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Bill out failed: ${res.status}`);
  if (payload.commit && result.event_id) {
    window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
      detail: { event_id: result.event_id, order_id: result.order_id },
    }));
  }
  return result;
}

export async function fetchLiveAlerts() {
  const res = await apiFetch(`${API_BASE}/api/alerts/live`);
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not load alerts: ${res.status}`);
  return result;
}

export async function createCustomAlert(payload) {
  const res = await apiFetch(`${API_BASE}/api/alerts/custom`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not create alert: ${res.status}`);
  return result.alert;
}

export async function deleteCustomAlert(alertId) {
  const res = await apiFetch(`${API_BASE}/api/alerts/custom/${encodeURIComponent(alertId)}`, {
    method: 'DELETE',
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not delete alert: ${res.status}`);
  return result;
}

export async function updateWmsOrderStatus(orderId, status) {
  const res = await apiFetch(`${API_BASE}/api/wms/orders/${encodeURIComponent(orderId)}/status`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status }),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not update order status: ${res.status}`);
  window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
    detail: { order_id: orderId, status },
  }));
  return result;
}

export async function pitchWarehouseLocation(coords = {}) {
  const res = await apiFetch(`${API_BASE}/api/wms/pitch-warehouse`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(coords),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not compute warehouse pitch: ${res.status}`);
  return result;
}

export async function fetchGrowthForecast(language = 'en', horizonDays = 30) {
  const res = await apiFetch(
    `${API_BASE}/api/forecast/growth?language=${encodeURIComponent(language)}&horizon_days=${horizonDays}`,
  );
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Could not load growth forecast: ${res.status}`);
  return result;
}

export async function askAssistant(question, language = 'auto', history = []) {
  const res = await apiFetch(`${API_BASE}/api/assistant/ask`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, language, history }),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || `Assistant failed: ${res.status}`);
  return result;
}
