/**
 * Universal Hindi / Hinglish / English voice & text intent parser for Sanchay.
 * Maps natural commands into structured actions across the entire app.
 */

const COMMODITY_MAP = {
  pyaz: 'onion',
  pyaaz: 'onion',
  onion: 'onion',
  tamatar: 'tomato',
  tomato: 'tomato',
  gehu: 'wheat',
  gehun: 'wheat',
  atta: 'wheat',
  wheat: 'wheat',
  chawal: 'rice',
  rice: 'rice',
  sarso: 'mustard',
  sarson: 'mustard',
  mustard: 'mustard',
  daal: 'pulses',
  dal: 'pulses',
  pulse: 'pulses',
  pulses: 'pulses',
};

const UNIT_WORDS = /\b(bags?|boris?|bori|petis?|peti|boxes?|box|kilos?|kgs?|kg|grams?|gm|litres?|liters?|ltrs?|ltr|packets?|pkts?|pkt|packs?|pack|pieces?|pcs?|units?|quintals?|qtl)\b/i;
const FILLER_WORDS = /\b(ka|ki|ke|ko|se|mein|me|for|of|the|please|dikhao|dikhaye|show|open|kholo|batao|check|aaj|today|karo|kar|de|do|to|price|qty|quantity|rate|in|stock|inventory|batch)\b/gi;

function extractQtyAndItem(text) {
  const clean = text.trim();
  const numMatch = clean.match(/(\d+(?:\.\d+)?)/);
  const quantity = numMatch ? Number(numMatch[1]) : 1;
  const unitMatch = clean.match(UNIT_WORDS);
  const unit = unitMatch ? unitMatch[1].toLowerCase() : '';
  const itemRaw = clean
    .replace(/(\d+(?:\.\d+)?)/g, ' ')
    .replace(UNIT_WORDS, ' ')
    .replace(/\b(add|jodo|daalo|dalo|rakh|bhejo|send|dispatch|truck|delete|hatao|hatado|nikalo|remove|edit|badlo|change|update|bill|invoice|parchi|mandi|bhav|rate)\b/gi, ' ')
    .replace(FILLER_WORDS, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  return { quantity: quantity > 0 ? quantity : 1, unit, item: itemRaw };
}

export function parseVoiceCommand(rawText) {
  const text = String(rawText || '').trim();
  if (!text) return null;
  const lower = text.toLowerCase();

  // 1. Mandi rates
  if (/(mandi|bhav|market\s*rate|मंडी|भाव)/i.test(lower)) {
    let commodity = 'wheat';
    for (const [alias, canonical] of Object.entries(COMMODITY_MAP)) {
      if (lower.includes(alias)) {
        commodity = canonical;
        break;
      }
    }
    return {
      intent: 'MANDI',
      route: `/mandi-map?commodity=${encodeURIComponent(commodity)}`,
      commodity,
      needsConfirm: false,
      label: `Open Mandi Rates (${commodity})`,
    };
  }

  // 2. Low stock / Alerts
  if (/(low\s*stock|kam\s*stock|alert|expir|समाप्त|अलर्ट)/i.test(lower)) {
    return {
      intent: 'ALERTS',
      route: /(expir|समाप्त)/i.test(lower) ? '/expiry' : '/alerts',
      needsConfirm: false,
      label: /(expir|समाप्त)/i.test(lower) ? 'Open Expiry & Batches' : 'Open Alerts',
    };
  }

  // 3. Analytics / Hisaab / Profit / Kamai
  if (/(hisaab|hisab|kamai|profit|revenue|report|analytics|earnings|हिसाब|कमाई|मुनाफा)/i.test(lower)) {
    return {
      intent: 'ANALYTICS',
      route: '/analytics',
      needsConfirm: false,
      label: 'Open Hisaab / Reports',
    };
  }

  // 4. Bills / Invoice / Parchi lookup
  if (/(bill|invoice|parchi|बिल|पर्ची)/i.test(lower) && !/(new\s*bill|naya\s*bill|scan\s*bill)/i.test(lower)) {
    const query = extractQtyAndItem(text).item;
    return {
      intent: 'BILL_SEARCH',
      route: query ? `/events?q=${encodeURIComponent(query)}` : '/scan',
      query,
      needsConfirm: false,
      label: query ? `Show bills for "${query}"` : 'Open Bills',
    };
  }

  // 5. New Bill / Scan
  if (/(new\s*bill|naya\s*bill|scan\s*bill|qr\s*scan|नया\s*बिल)/i.test(lower)) {
    return {
      intent: 'NEW_BILL',
      route: '/scan',
      needsConfirm: false,
      label: 'Open New Bill / Scan',
    };
  }

  // 6. Send / Dispatch items
  if (/(bhejo|bhej|send|dispatch|truck|भेजो|डिस्पैच)/i.test(lower)) {
    const { quantity, unit, item } = extractQtyAndItem(text);
    const params = new URLSearchParams();
    if (item) params.set('item', item);
    if (quantity) params.set('qty', String(quantity));
    return {
      intent: 'DISPATCH',
      route: `/logistics?${params.toString()}`,
      item,
      quantity,
      unit,
      needsConfirm: false,
      label: `Dispatch ${quantity}${unit ? ` ${unit}` : ''} ${item || 'items'}`.trim(),
    };
  }

  // 7. Delete inventory (requires confirmation!)
  if (/(delete|hatao|hatado|remove|mitao|हटाओ|डिलीट)/i.test(lower)) {
    const { item } = extractQtyAndItem(text);
    return {
      intent: 'DELETE_STOCK',
      item: item || text,
      needsConfirm: true,
      label: `Delete "${item || text}" from stock`,
    };
  }

  // 8. Edit inventory qty/price (requires confirmation!)
  if (/(edit|badlo|change|update|बदलो)/i.test(lower)) {
    const { quantity, item } = extractQtyAndItem(text);
    const isPrice = /(price|rate|cost|dam|daam|कीमत|दाम)/i.test(lower);
    return {
      intent: 'EDIT_STOCK',
      item,
      value: quantity,
      field: isPrice ? 'price' : 'qty',
      needsConfirm: true,
      label: isPrice
        ? `Change "${item}" price to ₹${quantity}`
        : `Update "${item}" quantity to ${quantity}`,
    };
  }

  // 9. Add inventory (requires confirmation!)
  if (/(add|jodo|daalo|dalo|mila|aaya|जोड़ो|डालो|आया)/i.test(lower)) {
    const { quantity, unit, item } = extractQtyAndItem(text);
    return {
      intent: 'ADD_STOCK',
      item: item || 'ITEM',
      quantity,
      unit,
      needsConfirm: true,
      label: `Add ${quantity}${unit ? ` ${unit}` : ''} ${item || 'item'} to stock`,
    };
  }

  // 10. Stock / Inventory view
  if (/(stock|inventory|godown|maal|स्टॉक|गोदाम|माल)/i.test(lower)) {
    return {
      intent: 'STOCK',
      route: '/inventory',
      needsConfirm: false,
      label: 'Open Stock / Inventory',
    };
  }

  // 11. Home
  if (/(home|ghar|dashboard|होम)/i.test(lower)) {
    return {
      intent: 'HOME',
      route: '/',
      needsConfirm: false,
      label: 'Go to Home',
    };
  }

  // Fallback to backend worker command engine
  return {
    intent: 'BACKEND_COMMAND',
    text,
    needsConfirm: false,
    label: `Run "${text}"`,
  };
}
