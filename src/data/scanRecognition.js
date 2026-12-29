const CODE_PATTERN = /\b(?:SKU[-_ ]?[A-Z0-9][A-Z0-9._/-]*|PD\d{4,}|[A-Z]{2,}[-_]\d{2,})\b/i;
const QUANTITY_PATTERN = /\b(?:qty|quantity|count|units?|box(?:es)?|cases?|cartons?|pcs?|pieces?|bori|peti)[ \t]*[:=x-]?[ \t]*(\d+(?:\.\d+)?)/i;
const QUANTITY_SUFFIX_PATTERN = /\b(\d+(?:\.\d+)?)[ \t]*(box(?:es)?|cases?|cartons?|pcs?|pieces?|units?|bori|peti|kg)\b/i;
const UNIT_PATTERN = /\bunit(?:[ \t]*[:=]?[ \t]+)(box(?:es)?|cases?|cartons?|pcs?|pieces?|units?|bori|peti|kg)\b/i;
const BATCH_PATTERN = /\b(?:batch|lot)(?:[ \t]*(?:id|no|number))?[ \t]*[:#=-][ \t]*([A-Z0-9-]+)/i;
const FIELD_PATTERN = /\b(?:sku|item(?:[ \t]*(?:id|code))?|product(?:[ \t]*(?:id|code))?|code)[ \t]*[:#=-][ \t]*([A-Z0-9][A-Z0-9._/-]*)/i;
const EXPIRY_PATTERN = /(?:EXP(?:IRY)?|USE[ \t]*BY|BEST[ \t]*BEFORE|B\.?[ \t]*B\.?|BB|समाप्ति|उपयोग[ \t]*करें)[ \t]*[:#-]?[ \t]*(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}[./-]\d{4})/i;
const MANUFACTURE_PATTERN = /(?:MFG|MFD|MANUFACTURED)[ \t]*(?:DATE)?[ \t]*[:#-]?[ \t]*(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})/i;

function normalizeUnit(value) {
  const unit = String(value || '').toLowerCase();
  if (['pcs', 'pc', 'pieces'].includes(unit)) return 'piece';
  if (['boxes'].includes(unit)) return 'box';
  if (['cases'].includes(unit)) return 'case';
  if (['cartons'].includes(unit)) return 'carton';
  if (['units'].includes(unit)) return 'unit';
  return unit;
}

function gs1Date(raw, ai) {
  const match = String(raw || '').match(new RegExp(`\\(?${ai}\\)?(\\d{6})`));
  if (!match) return '';
  const [, value] = match;
  const year = Number(value.slice(0, 2)) + (Number(value.slice(0, 2)) < 70 ? 2000 : 1900);
  const month = Number(value.slice(2, 4));
  const day = Number(value.slice(4, 6)) || new Date(year, month, 0).getDate();
  if (month < 1 || month > 12 || day < 1 || day > 31) return '';
  return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

function normalizeLabelDate(value) {
  const parts = String(value || '').split(/[./-]/).map(Number);
  if (parts.length === 2) {
    const [month, yearValue] = parts;
    const year = yearValue < 100 ? 2000 + yearValue : yearValue;
    if (month < 1 || month > 12) return '';
    return `${year}-${String(month).padStart(2, '0')}-${String(new Date(year, month, 0).getDate()).padStart(2, '0')}`;
  }
  if (parts.length !== 3) return '';
  let [day, month, year] = parts;
  if (day > 31) [year, month, day] = parts;
  if (year < 100) year += year < 70 ? 2000 : 1900;
  const parsed = new Date(year, month - 1, day);
  if (parsed.getFullYear() !== year || parsed.getMonth() !== month - 1 || parsed.getDate() !== day) return '';
  return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

function expiryFields(text, barcode = '') {
  const raw = String(barcode || '');
  const expiryLabel = String(text || '').match(EXPIRY_PATTERN);
  const manufactureLabel = String(text || '').match(MANUFACTURE_PATTERN);
  return {
    expiry_date: gs1Date(raw, '17') || normalizeLabelDate(expiryLabel?.[1]),
    manufacture_date: gs1Date(raw, '11') || normalizeLabelDate(manufactureLabel?.[1]),
    batch_id: raw.match(/\(10\)([^()]*)/)?.[1]?.trim()
      || raw.match(/(?:^|\x1d)10([A-Z0-9-]+)(?=\x1d|$)/i)?.[1]?.trim()
      || '',
    expiry_source: gs1Date(raw, '17') ? 'GS1_AI_17' : expiryLabel ? 'LABEL_OCR' : '',
  };
}

export function parseExpiryLabel(text) {
  return expiryFields(text, text);
}

export async function recognizeImage(image, onProgress = () => {}) {
  const { createWorker } = await import('tesseract.js');
  const worker = await createWorker('eng', 1, {
    logger: (message) => onProgress({
      status: message.status,
      progress: Math.max(0, Math.min(1, Number(message.progress || 0))),
    }),
  });
  try {
    const result = await worker.recognize(image);
    return {
      text: result.data.text.trim(),
      confidence: Math.max(0, Math.min(1, Number(result.data.confidence || 0) / 100)),
    };
  } finally {
    await worker.terminate();
  }
}

export function parseProductLabel(text) {
  const expiry = expiryFields(text, text);
  const gtin = text.match(/\(?01\)?(\d{14})/)?.[1];
  const code = text.match(FIELD_PATTERN)?.[1] || gtin || text.match(CODE_PATTERN)?.[0] || '';
  const quantityMatch = text.match(QUANTITY_PATTERN);
  const suffixMatch = text.match(QUANTITY_SUFFIX_PATTERN);
  const quantity = Number(quantityMatch?.[1] || suffixMatch?.[1] || 1);
  const explicitUnit = text.match(UNIT_PATTERN)?.[1];
  const unit = normalizeUnit(explicitUnit || suffixMatch?.[2]);
  const batchId = text.match(BATCH_PATTERN)?.[1] || '';

  return {
    id: code.trim(),
    quantity: Number.isFinite(quantity) && quantity > 0 ? quantity : 1,
    unit,
    ...expiry,
    batch_id: expiry.batch_id || batchId,
  };
}

export function parseQrPayload(value) {
  const raw = String(value || '').trim();
  if (!raw) throw new Error('QR code is empty.');

  let fields;
  try {
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) fields = parsed;
  } catch {
    // QR labels are often plain text rather than JSON.
  }

  if (!fields && /^https?:\/\//i.test(raw)) {
    try {
      const url = new URL(raw);
      fields = Object.fromEntries(url.searchParams.entries());
    } catch {
      fields = undefined;
    }
  }

  if (fields) {
    const label = parseProductLabel(JSON.stringify(fields));
    const expiry = expiryFields(raw, raw);
    const id = fields.sku_code
      || fields.skuCode
      || fields.sku
      || fields.product_id
      || fields.productCode
      || fields.item_code
      || fields.itemCode
      || fields.code
      || label.id;
    const quantity = Number(
      fields.quantity || fields.qty || fields.count || fields.box_count || label.quantity,
    );
    if (!id) throw new Error('This QR code does not contain a product code.');
    if (!Number.isFinite(quantity) || quantity <= 0) throw new Error('QR quantity must be greater than zero.');
    return {
      id: String(id).trim(),
      quantity,
      unit: normalizeUnit(fields.unit || (fields.box_count ? 'box' : label.unit)),
      batch_id: String(fields.batch_id || fields.batchId || fields.batch || label.batch_id || ''),
      zone_id: String(fields.zone_id || fields.zoneId || ''),
      expiry_date: String(fields.expiry_date || fields.expiryDate || expiry.expiry_date || ''),
      manufacture_date: String(fields.manufacture_date || fields.manufactureDate || expiry.manufacture_date || ''),
      expiry_source: String(fields.expiry_source || expiry.expiry_source || ''),
      storage_class: String(fields.storage_class || fields.storageClass || ''),
      rack_id: String(fields.rack_id || fields.rackId || ''),
      bin_code: String(fields.bin_code || fields.binCode || ''),
    };
  }

  const expiry = expiryFields(raw, raw);
  const label = parseProductLabel(raw);
  const id = label.id || raw.split(/[|;,]/, 1)[0].trim();
  if (!id) throw new Error('This QR code does not contain a product code.');
  return { ...label, ...expiry, batch_id: expiry.batch_id || label.batch_id, id };
}
