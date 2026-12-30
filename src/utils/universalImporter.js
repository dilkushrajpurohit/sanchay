const FIELD_SYNONYMS = {
  sku: [
    'sku', 'sku id', 'sku code', 'item', 'item name', 'product', 'product name',
    'stock item', 'goods', 'particulars', 'description', 'maal', 'samaan',
    'vastu', 'product naam', 'item naam', 'उत्पाद', 'सामान', 'माल', 'वस्तु',
  ],
  qty: [
    'qty', 'quantity', 'units', 'stock', 'balance', 'count', 'billed qty',
    'actual qty', 'billedqty', 'actualqty', 'weight', 'nos', 'pcs', 'quantity sold',
    'units sold', 'matra', 'sankhya', 'qty in', 'qty out', 'मात्रा', 'संख्या', 'वजन',
  ],
  eventType: [
    'event type', 'type', 'voucher type', 'direction', 'in out', 'flow', 'status',
    'dr cr', 'transaction type', 'movement', 'प्रकार', 'लेनदेन प्रकार', 'दिशा',
  ],
  price: [
    'price', 'rate', 'unit price', 'unit cost', 'purchase rate', 'cost', 'mrp',
    'amount', 'total', 'value', 'rs', 'रकम', 'मूल्य', 'दर', 'कीमत',
  ],
  date: [
    'date', 'bill date', 'voucher date', 'dt', 'timestamp', 'time',
    'transaction date', 'दिनांक', 'तारीख',
  ],
  expiry: [
    'expiry', 'expiry date', 'exp', 'best before', 'shelf life', 'exp date',
    'use by', 'bb date', 'समाप्ति', 'समाप्ति तिथि',
  ],
  party: [
    'party', 'supplier', 'vendor', 'customer', 'buyer', 'ledger', 'retailer',
    'naam', 'party name', 'supplier name', 'customer name', 'पार्टी', 'आपूर्तिकर्ता',
    'ग्राहक', 'विक्रेता',
  ],
  location: [
    'godown', 'warehouse', 'rack', 'bin', 'zone', 'location', 'shelf', 'store',
    'गोदाम', 'स्थान', 'रैक',
  ],
  batch: [
    'batch', 'batch no', 'batch number', 'lot', 'lot no', 'serial',
    'batch code', 'lot number', 'बैच', 'लॉट',
  ],
};

export const IMPORT_FIELDS = [
  { key: 'sku', label: 'Product / SKU', required: true },
  { key: 'qty', label: 'Quantity', required: true },
  { key: 'eventType', label: 'IN / OUT type', required: true },
  { key: 'price', label: 'Rate / Amount', required: false },
  { key: 'date', label: 'Date', required: false },
  { key: 'expiry', label: 'Expiry date', required: false },
  { key: 'party', label: 'Supplier / Customer', required: false },
  { key: 'location', label: 'Warehouse / Location', required: false },
  { key: 'batch', label: 'Batch / Lot', required: false },
];

function normalizeHeader(value) {
  return String(value || '').normalize('NFKC').toLocaleLowerCase().replace(/[\s_\-./\\()[\]{}:]+/g, '');
}

function delimiterCounts(line) {
  const counts = { ',': 0, ';': 0, '\t': 0, '|': 0 };
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const character = line[index];
    if (character === '"') {
      if (quoted && line[index + 1] === '"') index += 1;
      else quoted = !quoted;
    } else if (!quoted && Object.hasOwn(counts, character)) {
      counts[character] += 1;
    }
  }
  return counts;
}

export function detectDelimiter(text) {
  const lines = String(text || '').replace(/^\uFEFF/, '').split(/\r\n|\n|\r/).filter((line) => line.trim()).slice(0, 12);
  if (!lines.length) return ',';
  const candidates = [',', ';', '\t', '|'];
  return candidates
    .map((delimiter) => {
      const counts = lines.map((line) => delimiterCounts(line)[delimiter]);
      const positive = counts.filter((count) => count > 0);
      const consistency = positive.length ? positive.length / counts.length : 0;
      const average = positive.length
        ? positive.reduce((sum, count) => sum + count, 0) / positive.length
        : 0;
      return { delimiter, score: consistency * average };
    })
    .sort((left, right) => right.score - left.score)[0].delimiter;
}

export function parseDelimited(text, delimiter = detectDelimiter(text)) {
  const input = String(text || '').replace(/^\uFEFF/, '');
  const records = [];
  let row = [];
  let cell = '';
  let quoted = false;

  for (let index = 0; index < input.length; index += 1) {
    const character = input[index];
    if (character === '"') {
      if (quoted && input[index + 1] === '"') {
        cell += '"';
        index += 1;
      } else {
        quoted = !quoted;
      }
    } else if (!quoted && character === delimiter) {
      row.push(cell);
      cell = '';
    } else if (!quoted && (character === '\n' || character === '\r')) {
      if (character === '\r' && input[index + 1] === '\n') index += 1;
      row.push(cell);
      if (row.some((value) => value.trim())) records.push(row);
      row = [];
      cell = '';
    } else {
      cell += character;
    }
  }
  row.push(cell);
  if (row.some((value) => value.trim())) records.push(row);
  if (quoted) throw new Error('The file has an unclosed quoted field.');
  if (!records.length) throw new Error('The file does not contain any rows.');

  const seenHeaders = new Map();
  const headers = records[0].map((header, index) => {
    const base = String(header || '').trim() || `Column ${index + 1}`;
    const seen = seenHeaders.get(base) || 0;
    seenHeaders.set(base, seen + 1);
    return seen ? `${base} (${seen + 1})` : base;
  });
  const rows = records.slice(1).map((cells) => Object.fromEntries(
    headers.map((header, index) => [header, String(cells[index] || '').trim()]),
  ));
  return { headers, rows, delimiter };
}

function xmlText(node, names) {
  for (const name of names) {
    const found = Array.from(node.getElementsByTagName('*'))
      .find((element) => element.localName?.toUpperCase() === name.toUpperCase());
    if (found?.textContent?.trim()) return found.textContent.trim();
  }
  return '';
}

function descendants(node, name) {
  return Array.from(node.getElementsByTagName('*'))
    .filter((element) => element.localName?.toUpperCase() === name.toUpperCase());
}

function parseNumeric(value) {
  const normalized = String(value || '').trim().replace(/,/g, '').replace(/[₹$£€]/g, '');
  const match = normalized.match(/[-+]?\d+(?:\.\d+)?/);
  return match ? Number(match[0]) : null;
}

function classifyDirection(value) {
  const text = String(value || '').normalize('NFKC').toLocaleLowerCase().trim();
  if (/^(in|inward|supplier_in|purchase|receipt|grn|buy|cr)$/.test(text)
    || /(purchase|inward|receipt|grn|supplier|maal aaya|kharid|आवक|खरीद|आया|जमा)/i.test(text)) {
    return 'SUPPLIER_IN';
  }
  if (/^(out|outward|retailer_out|sale|sales|dispatch|sell|dr)$/.test(text)
    || /(sale|sales|outward|dispatch|delivery|retailer|customer|invoice|maal gaya|bikri|बिक्री|निकासी|भेजा)/i.test(text)) {
    return 'RETAILER_OUT';
  }
  return '';
}

function addRelativePeriod(baseIso, periodText) {
  if (!baseIso || !periodText) return '';
  const match = String(periodText).trim().match(
    /^(\d+(?:\.\d+)?)\s*(day|days|d|week|weeks|wk|wks|month|months|mon|mo|year|years|yr|yrs)$/i,
  );
  if (!match) return '';
  const base = new Date(`${baseIso}T00:00:00Z`);
  if (Number.isNaN(base.getTime())) return '';
  const amount = Math.round(Number(match[1]));
  const unit = match[2].toLowerCase();
  if (unit.startsWith('d')) base.setUTCDate(base.getUTCDate() + amount);
  else if (unit.startsWith('w')) base.setUTCDate(base.getUTCDate() + amount * 7);
  else if (unit.startsWith('m')) base.setUTCMonth(base.getUTCMonth() + amount);
  else if (unit.startsWith('y')) base.setUTCFullYear(base.getUTCFullYear() + amount);
  return base.toISOString().slice(0, 10);
}

function parseDate(value, mfdDate = '', expiryPeriod = '') {
  const text = String(value || '').trim();
  if (text) {
    let year;
    let month;
    let day;
    let match = text.match(/^(\d{4})(\d{2})(\d{2})$/);
    if (match) [, year, month, day] = match;
    if (!match) {
      match = text.match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/);
      if (match) [, year, month, day] = match;
    }
    if (!match) {
      match = text.match(/^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$/);
      if (match) {
        day = match[1];
        month = match[2];
        year = match[3].length === 2 ? `20${match[3]}` : match[3];
      }
    }
    if (match) {
      const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day)));
      if (date.getUTCFullYear() === Number(year)
        && date.getUTCMonth() === Number(month) - 1
        && date.getUTCDate() === Number(day)) {
        return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
      }
    }
    const relFromValue = addRelativePeriod(mfdDate, text);
    if (relFromValue) return relFromValue;
  }
  return addRelativePeriod(mfdDate, expiryPeriod);
}

export function parseTallyXml(text) {
  if (typeof DOMParser === 'undefined') {
    throw new Error('Tally XML parsing needs a browser with XML support.');
  }
  const document = new DOMParser().parseFromString(String(text || ''), 'application/xml');
  if (document.getElementsByTagName('parsererror').length) {
    throw new Error('The Tally XML file is not well-formed.');
  }
  const headers = ['Item', 'Quantity', 'Voucher Type', 'Rate', 'Date', 'Expiry', 'Party', 'Godown', 'Batch'];
  const rows = [];
  const ledgers = descendants(document, 'LEDGER').map((ledger) => (
    ledger.getAttribute('NAME') || xmlText(ledger, ['NAME'])
  )).filter(Boolean);

  for (const voucher of descendants(document, 'VOUCHER')) {
    const voucherType = voucher.getAttribute('VCHTYPE')
      || xmlText(voucher, ['VOUCHERTYPENAME', 'VOUCHERTYPE']);
    const voucherDate = parseDate(xmlText(voucher, ['DATE']));
    const party = xmlText(voucher, ['PARTYLEDGERNAME', 'PARTYNAME', 'LEDGERNAME']);
    const voucherDirection = classifyDirection(voucherType);
    for (const entry of descendants(voucher, 'ALLINVENTORYENTRIES.LIST')) {
      const itemName = xmlText(entry, ['STOCKITEMNAME', 'STOCKITEM']);
      if (!itemName) continue;
      const parentQuantity = parseNumeric(
        xmlText(entry, ['ACTUALQTY', 'BILLEDQTY', 'QTY']),
      );
      if (parentQuantity == null || parentQuantity === 0) continue;
      const entryDirection = classifyDirection(voucherType)
        || (parentQuantity < 0 ? 'RETAILER_OUT' : '');
      const rateText = xmlText(entry, ['RATE']);
      const amount = parseNumeric(xmlText(entry, ['AMOUNT']));
      const rate = parseNumeric(rateText) ?? (
        amount == null ? '' : Math.abs(amount / parentQuantity)
      );
      const batchEntries = descendants(entry, 'BATCHALLOCATIONS.LIST');
      const explicitBatchRows = batchEntries.map((batchEntry) => {
        const batchQuantity = parseNumeric(xmlText(batchEntry, ['ACTUALQTY', 'BILLEDQTY', 'QTY']));
        if (batchQuantity == null || batchQuantity === 0) return null;
        const mfd = parseDate(xmlText(batchEntry, ['MFDON', 'MANUFACTUREDATE', 'MFGDATE']))
          || parseDate(xmlText(entry, ['MFDON', 'MANUFACTUREDATE', 'MFGDATE']))
          || voucherDate;
        const expiryPeriod = xmlText(batchEntry, ['EXPIRYPERIOD', 'SHELFLIFE'])
          || xmlText(entry, ['EXPIRYPERIOD', 'SHELFLIFE']);
        return {
          Item: itemName,
          Quantity: Math.abs(batchQuantity),
          'Voucher Type': entryDirection,
          Rate: rate,
          Date: voucherDate,
          Expiry: parseDate(xmlText(batchEntry, ['EXPIRYDATE', 'EXPIRY', 'USEBY']), mfd, expiryPeriod),
          Party: party,
          Godown: xmlText(batchEntry, ['GODOWNNAME', 'GODOWN']),
          Batch: xmlText(batchEntry, ['BATCHNAME', 'BATCH', 'BATCHNO']),
        };
      }).filter(Boolean);
      if (explicitBatchRows.length) rows.push(...explicitBatchRows);
      else {
        const mfd = parseDate(xmlText(entry, ['MFDON', 'MANUFACTUREDATE', 'MFGDATE'])) || voucherDate;
        const expiryPeriod = xmlText(entry, ['EXPIRYPERIOD', 'SHELFLIFE']);
        rows.push({
          Item: itemName,
          Quantity: Math.abs(parentQuantity),
          'Voucher Type': entryDirection,
          Rate: rate,
          Date: voucherDate,
          Expiry: parseDate(xmlText(entry, ['EXPIRYDATE', 'EXPIRY', 'USEBY']), mfd, expiryPeriod),
          Party: party,
          Godown: xmlText(entry, ['GODOWNNAME', 'GODOWN']),
          Batch: xmlText(entry, ['BATCHNAME', 'BATCH', 'BATCHNO']),
        });
      }
    }
  }

  if (!rows.length) throw new Error('No stock voucher rows were found in this Tally XML.');
  return { headers, rows, delimiter: 'xml', ledgerNames: ledgers };
}

export function parseUniversalText(filename, text) {
  const contents = String(text || '').replace(/^\uFEFF/, '');
  if (/\.xml$/i.test(filename) || /^\s*</.test(contents)) {
    return parseTallyXml(contents);
  }
  return parseDelimited(contents);
}

function editDistance(left, right) {
  const previous = Array.from({ length: right.length + 1 }, (_, index) => index);
  for (let row = 1; row <= left.length; row += 1) {
    let diagonal = previous[0];
    previous[0] = row;
    for (let column = 1; column <= right.length; column += 1) {
      const above = previous[column];
      previous[column] = Math.min(
        previous[column] + 1,
        previous[column - 1] + 1,
        diagonal + (left[row - 1] === right[column - 1] ? 0 : 1),
      );
      diagonal = above;
    }
  }
  return previous[right.length];
}

function matchScore(header, synonym) {
  const normalizedHeader = normalizeHeader(header);
  const normalizedSynonym = normalizeHeader(synonym);
  if (!normalizedHeader || !normalizedSynonym) return 0;
  if (normalizedHeader === normalizedSynonym) return 1;
  if (normalizedHeader.includes(normalizedSynonym) || normalizedSynonym.includes(normalizedHeader)) return 0.88;
  const distance = editDistance(normalizedHeader, normalizedSynonym);
  return 1 - distance / Math.max(normalizedHeader.length, normalizedSynonym.length);
}

export function suggestColumnMapping(headers) {
  const usedHeaders = new Set();
  const mapping = {};
  for (const field of IMPORT_FIELDS) {
    let best = { header: '', confidence: 0 };
    for (const header of headers) {
      if (usedHeaders.has(header)) continue;
      const confidence = Math.max(...FIELD_SYNONYMS[field.key].map((synonym) => matchScore(header, synonym)));
      if (confidence > best.confidence) best = { header, confidence };
    }
    if (best.confidence >= 0.68) {
      mapping[field.key] = best;
      usedHeaders.add(best.header);
    } else {
      mapping[field.key] = { header: '', confidence: 0 };
    }
  }
  return mapping;
}

function readCell(row, mapping, field) {
  const header = mapping[field]?.header;
  return header ? String(row[header] ?? '').trim() : '';
}

function normalizedLocation(value) {
  const text = String(value || '').trim();
  if (!text) return {};
  if (/^rack[\s_-]/i.test(text)) return { zone_id: 'MAIN', rack_id: text };
  if (/^bin[\s_-]/i.test(text)) return { zone_id: 'MAIN', bin_code: text };
  return { zone_id: text };
}

export function buildCanonicalImportRows(rows, mapping, defaultDirection = '') {
  const items = [];
  const invalidRows = [];
  rows.forEach((row, index) => {
    const sku = readCell(row, mapping, 'sku');
    const rawQuantity = parseNumeric(readCell(row, mapping, 'qty'));
    const rawType = readCell(row, mapping, 'eventType');
    const direction = classifyDirection(rawType)
      || (rawQuantity != null && rawQuantity < 0 ? 'RETAILER_OUT' : '')
      || defaultDirection;
    const quantity = rawQuantity == null ? null : Math.abs(rawQuantity);
    if (!sku || !quantity || !Number.isFinite(quantity) || !direction) {
      invalidRows.push({
        rowNumber: index + 2,
        reason: !sku ? 'Product is missing' : !quantity ? 'Quantity must be a non-zero number' : 'Choose or map an IN / OUT direction',
      });
      return;
    }
    const priceValue = parseNumeric(readCell(row, mapping, 'price'));
    const priceHeader = mapping.price?.header || '';
    const amountIsTotal = /amount|total|value|रकम/i.test(priceHeader);
    const unitCost = direction === 'SUPPLIER_IN' && priceValue != null
      ? (amountIsTotal ? Math.abs(priceValue / quantity) : Math.abs(priceValue))
      : undefined;
    const batch = readCell(row, mapping, 'batch');
    const expiry = parseDate(readCell(row, mapping, 'expiry'));
    const location = normalizedLocation(readCell(row, mapping, 'location'));
    items.push({
      source_row_number: index + 2,
      sku_code: sku,
      item: sku,
      name: sku,
      quantity,
      direction: direction === 'SUPPLIER_IN' ? 'in' : 'out',
      ...(unitCost === undefined ? {} : { unit_cost: unitCost }),
      business_date: parseDate(readCell(row, mapping, 'date')),
      expiry_date: expiry || undefined,
      expiry_source: expiry ? 'EXPLICIT' : 'UNKNOWN',
      party_name: readCell(row, mapping, 'party') || undefined,
      batch_code: batch || undefined,
      ...(batch ? { batch_id: batch, lot_code: batch } : {}),
      ...location,
    });
  });
  return { items, invalidRows };
}

