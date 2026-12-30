import { useCallback, useEffect, useRef, useState } from 'react';
import {
  executeWorkerCommand,
  closeBusinessDay,
  fetchLiveAlerts,
  fetchWorkerForecast,
  fetchWorkerSummary,
  fetchWorkerVoiceReport,
  undoEvent,
  updatePreferredLanguage,
} from '../data/api';
import { useAuth } from '../context/AuthContext';
import MandiFeed from './MandiFeed';
import ExpirySummary from './ExpirySummary';
import DashboardScanTools from './DashboardScanTools';
import ImportMovementChart from './ImportMovementChart';
import ShopsCard from './ShopsCard';
import GrowthForecastCard from './GrowthForecastCard';
import LateTrucksModal from './LateTrucksModal';
import { Link } from 'react-router-dom';

const copy = {
  en: {
    stock: "Today's Stock",
    low: 'Low Items',
    trucks: 'Late Trucks',
    ask: 'Ask or tell Sanchay what changed',
    placeholder: 'For example: 2 SKU_5 sold',
    send: 'Send',
    listening: 'Listening… tap to stop',
    speak: 'Tap to speak',
    undo: 'Undo',
    seconds: 's',
    allSafe: 'Stock looks good.',
    lowNotice: 'Some items need restocking.',
    lateNotice: 'Check delayed deliveries.',
    noLate: 'No delayed trucks.',
    voiceUnsupported: 'Voice input is not supported in this browser.',
    error: 'Could not complete that. Please try again.',
    language: 'Language',
    loading: 'Loading stock…',
    items: 'items',
    readReport: 'Speak today’s business report',
    reportLoading: 'Preparing report…',
    reportError: 'Could not speak the report. Please try again.',
    speechUnavailable: 'Speech playback is not supported in this browser.',
    closeDay: 'Speak summary & lock today',
    closeDayLoading: 'Closing today’s ledger…',
    closedToday: 'Today’s ledger is locked.',
  },
  hi: {
    stock: 'Aaj ka stock',
    low: 'Kam stock',
    trucks: 'Late trucks',
    ask: 'Sanchay ko boliye ya likhiye',
    placeholder: 'Jaise: 2 SKU_5 bik gaya',
    send: 'Bhejein',
    listening: 'Sun raha hai… rokne ke liye tap karein',
    speak: 'Bolne ke liye tap karein',
    undo: 'Wapas karein',
    seconds: 'sec',
    allSafe: 'Stock theek hai.',
    lowNotice: 'Kuch samaan mangwana hai.',
    lateNotice: 'Late delivery check karein.',
    noLate: 'Koi late truck nahi.',
    voiceUnsupported: 'Is browser mein voice input nahi chalta.',
    error: 'Yeh kaam nahi hua. Dobara koshish karein.',
    language: 'Bhasha',
    loading: 'Stock load ho raha hai…',
    items: 'items',
    readReport: 'Aaj ki business report sunayein',
    reportLoading: 'Report taiyar ho rahi hai…',
    reportError: 'Report nahi bol paaye. Dobara koshish karein.',
    speechUnavailable: 'Is browser mein speech playback available nahi hai.',
    closeDay: 'Aaj ka summary bolkar ledger lock karein',
    closeDayLoading: 'Aaj ka ledger band ho raha hai…',
    closedToday: 'Aaj ka ledger lock ho gaya hai.',
  },
  hinglish: {
    stock: "Aaj ka stock",
    low: 'Low items',
    trucks: 'Late trucks',
    ask: 'Sanchay ko bolo ya type karo',
    placeholder: 'Example: 2 SKU_5 bik gaya',
    send: 'Send',
    listening: 'Sun raha hai… rokne ke liye tap karo',
    speak: 'Bolne ke liye tap karo',
    undo: 'Undo',
    seconds: 'sec',
    allSafe: 'Stock theek hai.',
    lowNotice: 'Kuch items restock karne hain.',
    lateNotice: 'Late delivery check karo.',
    noLate: 'Koi late truck nahi.',
    voiceUnsupported: 'Is browser mein voice input support nahi hai.',
    error: 'Command nahi chala. Dobara try karo.',
    language: 'Language',
    loading: 'Stock load ho raha hai…',
    items: 'items',
    readReport: 'Aaj ki business report sunao',
    reportLoading: 'Report ready ho rahi hai…',
    reportError: 'Report nahi bol paaye. Dobara try karo.',
    speechUnavailable: 'Is browser mein speech playback available nahi hai.',
    closeDay: 'Aaj ka summary bolo aur ledger lock karo',
    closeDayLoading: 'Aaj ka ledger close ho raha hai…',
    closedToday: 'Aaj ka ledger lock ho gaya hai.',
  },
};

const speechLanguages = { en: 'en-IN', hi: 'hi-IN', hinglish: 'hi-IN' };

function formatCurrency(value) {
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: 0,
  }).format(value);
}

function buildSpokenReport(report, trucks, language, isWorker) {
  const isEnglish = language === 'en';
  const isHindi = language === 'hi';
  const number = (value) => Number(value || 0).toLocaleString('en-IN');
  const { inventory, sales, damage, truck_dispatches: dispatches } = report;
  const lowProducts = report.forecasts.map((item) => {
    const stock = `${item.sku_id || item.product_id}: ${number(item.current_stock)} ${
      isEnglish ? 'left' : 'bache'
    }, ${number(item.predicted_daily_demand)} ${
      isEnglish ? 'forecast units per day' : 'units roz ki forecast'
    }, ${isEnglish ? 'risk' : 'risk'} ${item.risk_level}.`;
    return stock;
  });
  const truckStatuses = [
    ['in-transit', isEnglish ? 'in transit' : 'raaste mein'],
    ['delayed', isEnglish ? 'delayed' : 'late'],
    ['at-dock', isEnglish ? 'at the dock' : 'dock par'],
  ].map(([status, label]) => {
    const count = trucks.filter((truck) => truck.status === status).length;
    return `${number(count)} ${label}`;
  });
  const cargo = trucks.map(
    (truck) => `${truck.id}: ${truck.cargoDetails || truck.cargo} (${truck.status})`,
  );
  const dispatchedCargo = dispatches.manifests.map((manifest) => (
    `${manifest.truck}: ${manifest.items.map(
      (item) => `${number(item.quantity)} ${item.sku_id}`,
    ).join(', ')}`
  ));
  const parts = [];

  if (isEnglish) {
    parts.push(`Sanchay business report for ${report.date}.`);
    parts.push(
      `Inventory records show ${number(inventory.total_units)} units across ${
        number(inventory.product_location_count)
      } product and warehouse entries. The latest inventory snapshot is dated ${
        inventory.snapshot_date || 'unknown'
      }. ${number(inventory.low_stock_count)} entries are below reorder level and ${
        number(inventory.out_of_stock_count)
      } are out of stock.`,
    );
    if (isWorker) {
      parts.push('Financial totals are available to owners and analysts only.');
    } else if (sales.recorded_events === 0) {
      parts.push('No sales have been recorded in Sanchay today, so profit cannot be calculated.');
    } else if (sales.financials_available) {
      parts.push(
        `Recorded sales today: ${number(sales.recorded_units)} units, ${
          formatCurrency(sales.revenue)
        } revenue, and estimated gross profit of ${
          formatCurrency(sales.gross_profit)
        } before other expenses. Net profit is not available.`,
      );
    } else {
      parts.push('Today’s sales and gross profit totals are unavailable from recorded data.');
    }
    parts.push(
      `${number(damage.recorded_units)} damaged units were recorded today.${
        !isWorker && damage.loss_available
          ? ` Estimated inventory cost loss: ${formatCurrency(damage.estimated_cost_loss)}.`
          : ''
      }`,
    );
    parts.push(
      dispatches.tracking_available
        ? `${number(dispatches.recorded_today)} truck dispatches are recorded today.${
          dispatchedCargo.length ? ` Dispatched cargo: ${dispatchedCargo.join('; ')}.` : ''
        }`
        : 'A daily truck dispatch log is not connected, so trucks dispatched today cannot be confirmed.',
    );
    parts.push(
      `Current demo fleet: ${number(trucks.length)} trucks; ${truckStatuses.join(', ')}.`,
    );
    if (cargo.length) parts.push(`Demo cargo manifests: ${cargo.join('; ')}.`);
    parts.push(
      lowProducts.length
        ? `Existing model forecast for low-stock products: ${lowProducts.join(' ')}`
        : 'No low-stock product forecast is available.',
    );
  } else {
    const opening = isHindi ? 'Sanchay ki aaj ki business report.' : 'Sanchay ka aaj ka business update.';
    parts.push(opening);
    parts.push(
      `Inventory records mein ${number(inventory.total_units)} units, ${
        number(inventory.product_location_count)
      } product aur warehouse entries mein hain. Latest inventory snapshot ${
        inventory.snapshot_date || 'unknown'
      } ka hai. ${number(inventory.low_stock_count)} entries reorder level se kam aur ${
        number(inventory.out_of_stock_count)
      } stock mein khatam hain.`,
    );
    if (isWorker) {
      parts.push('Profit aur paise ki jaankari sirf owner aur analyst ke liye hai.');
    } else if (sales.recorded_events === 0) {
      parts.push('Aaj Sanchay mein koi sales record nahi hui, isliye profit calculate nahi ho sakta.');
    } else if (sales.financials_available) {
      parts.push(
        `Aaj recorded sales ${number(sales.recorded_units)} units hain. Revenue ${
          formatCurrency(sales.revenue)
        } aur doosre kharche se pehle estimated gross profit ${
          formatCurrency(sales.gross_profit)
        } hai. Net profit available nahi hai.`,
      );
    } else {
      parts.push('Aaj ki sales aur gross profit ka data available nahi hai.');
    }
    parts.push(
      `Aaj ${number(damage.recorded_units)} damaged units record hue.${
        !isWorker && damage.loss_available
          ? ` Inventory cost ka estimated loss ${formatCurrency(damage.estimated_cost_loss)} hai.`
          : ''
      }`,
    );
    parts.push(
      dispatches.tracking_available
        ? `Aaj ${number(dispatches.recorded_today)} truck dispatch record hue.${
          dispatchedCargo.length ? ` Bheja gaya cargo: ${dispatchedCargo.join('; ')}.` : ''
        }`
        : 'Aaj ke truck dispatch ka record connected nahi hai, isliye aaj kitne truck bheje confirm nahi ho sakta.',
    );
    parts.push(
      `Current demo fleet mein ${number(trucks.length)} trucks hain: ${truckStatuses.join(', ')}.`,
    );
    if (cargo.length) parts.push(`Demo cargo: ${cargo.join('; ')}.`);
    parts.push(
      lowProducts.length
        ? `Low-stock products ki existing model forecast: ${lowProducts.join(' ')}`
        : 'Low-stock products ki forecast available nahi hai.',
    );
  }
  return parts.join(' ');
}

export default function WorkerHome() {
  const { session } = useAuth();
  const [language, setLanguage] = useState(session?.user?.preferred_language || 'en');
  const [summary, setSummary] = useState(null);
  const [forecastCards, setForecastCards] = useState([]);
  const [forecastInfo, setForecastInfo] = useState(null);
  const [forecastError, setForecastError] = useState('');
  const [error, setError] = useState('');
  const [input, setInput] = useState('');
  const [listening, setListening] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reportText, setReportText] = useState('');
  const [undo, setUndo] = useState(null);
  const [undoSeconds, setUndoSeconds] = useState(0);
  const [lateTrucks, setLateTrucks] = useState([]);
  const [lateTruckCount, setLateTruckCount] = useState(0);
  const [truckModalOpen, setTruckModalOpen] = useState(false);
  const recognitionRef = useRef(null);
  const t = copy[language];

  const refreshLateTrucks = useCallback(() => {
    fetchLiveAlerts()
      .then((res) => {
        setLateTrucks(res.late_trucks || []);
        setLateTruckCount(Number(res.late_count || 0));
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    refreshLateTrucks();
    window.addEventListener('sanchay:event-delta', refreshLateTrucks);
    return () => window.removeEventListener('sanchay:event-delta', refreshLateTrucks);
  }, [refreshLateTrucks]);
  const modelLabels = {
    seasonal_naive: 'Seasonal baseline',
    holt_trend: 'Holt trend',
    gradient_boosted_quantiles: 'Gradient-boosted quantiles',
    ensemble: 'Ensemble',
  };

  const handleLanguageChange = (nextLanguage) => {
    setLanguage(nextLanguage);
    updatePreferredLanguage(nextLanguage).catch((err) => setError(err.message));
  };

  const refreshSummary = useCallback(async () => {
    const data = await fetchWorkerSummary();
    setSummary(data);
  }, []);

  useEffect(() => {
    refreshSummary().catch((err) => setError(err.message));
  }, [refreshSummary]);

  useEffect(() => {
    const refreshForecast = (event) => {
      const refreshError = event?.detail?.forecast_refresh_error || '';
      fetchWorkerForecast(language)
        .then((result) => {
          setForecastCards(result.cards || []);
          setForecastInfo(result);
          setForecastError(refreshError);
        })
        .catch((err) => setForecastError(err.message));
    };
    refreshForecast();
    window.addEventListener('sanchay:event-delta', refreshForecast);
    return () => window.removeEventListener('sanchay:event-delta', refreshForecast);
  }, [language]);

  useEffect(() => {
    if (!undo) return undefined;
    const updateRemaining = () => {
      const secondsLeft = Math.max(
        0,
        Math.ceil((undo.expiresAt - Date.now()) / 1000),
      );
      setUndoSeconds(secondsLeft);
      if (secondsLeft === 0) setUndo(null);
    };
    updateRemaining();
    const timer = window.setInterval(updateRemaining, 200);
    return () => window.clearInterval(timer);
  }, [undo]);

  useEffect(() => () => {
    if (recognitionRef.current) recognitionRef.current.abort();
  }, []);

  const say = (text) => {
    if (!('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = speechLanguages[language];
    window.speechSynthesis.speak(utterance);
  };

  useEffect(() => {
    const handleDelta = () => refreshSummary().catch((err) => setError(err.message));
    window.addEventListener('sanchay:event-delta', handleDelta);
    return () => window.removeEventListener('sanchay:event-delta', handleDelta);
  }, [refreshSummary]);

  const handleSpeakReport = async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const report = await fetchWorkerVoiceReport();
      const text = buildSpokenReport(
        report,
        lateTrucks,
        language,
        session?.user?.role === 'WORKER',
      );
      setReportText(text);
      if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) {
        setError(t.speechUnavailable);
        return;
      }
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = speechLanguages[language];
      utterance.onerror = () => setError(t.reportError);
      window.speechSynthesis.speak(utterance);
    } catch (err) {
      setError(err.message || t.reportError);
    } finally {
      setBusy(false);
    }
  };

  const handleCloseDay = async () => {
    if (busy || summary?.ledger_closed) return;
    if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) {
      setError(t.speechUnavailable);
      return;
    }
    setBusy(true);
    setError('');
    try {
      const report = await fetchWorkerVoiceReport();
      const result = await closeBusinessDay();
      const spokenReport = buildSpokenReport(report, lateTrucks, language, false);
      const closeMessage = language === 'en'
        ? `The ledger for ${result.operation_date} is now locked.`
        : `${result.operation_date} ka ledger ab lock ho gaya hai.`;
      const text = `${spokenReport} ${closeMessage}`;
      setSummary((current) => ({ ...current, ledger_closed: true }));
      setReportText(text);
      say(text);
    } catch (err) {
      setError(err.message || t.reportError);
    } finally {
      setBusy(false);
    }
  };

  const handleCommand = async (commandText) => {
    if (!commandText.trim() || busy) return;
    setBusy(true);
    setError('');
    setInput('');
    try {
      const result = await executeWorkerCommand(commandText, language);
      if (result.queued) {
        setError('');
        say(result.message);
        return;
      }
      if (result.kind === 'action' && result.event_id) {
        setUndo({
          eventId: result.event_id,
          expiresAt: result.undo_expires_at
            ? new Date(result.undo_expires_at).getTime()
            : Date.now() + 5000,
          message: !result.projection_applied
            ? language === 'en'
              ? 'No stock changed; owner confirmation is pending.'
              : 'Stock mein koi badlav nahi hua; owner confirmation baki hai.'
            : language === 'en'
            ? result.message
            : `${result.quantity} ${result.sku_id || result.product_id} ${
              result.mode === 'remove'
                ? 'stock se hata diya.'
                : result.mode === 'damage'
                  ? 'damaged mark kiya.'
                  : 'stock mein jod diya.'
            }`,
        });
        await refreshSummary();
        const product = result.sku_id || result.product_id;
        const text = !result.projection_applied
          ? language === 'en'
            ? result.message
            : 'Stock mein koi badlav nahi hua; owner confirmation ka intezar hai.'
          : language === 'hi'
          ? `${product} ka naya stock ${result.new_level} hai.`
          : language === 'hinglish'
            ? `${product} ka new stock ${result.new_level} hai.`
            : result.message;
        say(text);
      } else {
        const text = language === 'en'
          ? result.message
          : `${result.summary.low_item_count} items ka stock kam hai. ${result.summary.out_of_stock_count} items khatam hain.`;
        say(text);
      }
    } catch (err) {
      setError(err.message || t.error);
      say(language === 'hi' ? t.error : err.message || t.error);
    } finally {
      setBusy(false);
    }
  };

  const toggleListening = () => {
    if (listening) {
      recognitionRef.current?.stop();
      return;
    }
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      setError(t.voiceUnsupported);
      return;
    }
    const recognition = new Recognition();
    recognition.lang = speechLanguages[language];
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      const transcript = event.results[0][0].transcript;
      setInput(transcript);
      handleCommand(transcript);
    };
    recognition.onerror = (event) => {
      setError(event.error === 'not-allowed' ? 'Allow microphone access to use voice.' : t.error);
      setListening(false);
    };
    recognition.onend = () => setListening(false);
    recognitionRef.current = recognition;
    setListening(true);
    try {
      recognition.start();
    } catch (err) {
      setListening(false);
      setError(err.message || t.error);
    }
  };

  const handleUndo = async () => {
    if (!undo) return;
    setError('');
    try {
      await undoEvent(undo.eventId);
      setUndo(null);
      await refreshSummary();
      say(language === 'hi' ? 'Stock wapas kar diya.' : 'The stock change was undone.');
    } catch (err) {
      setError(err.message);
      setUndo(null);
    }
  };

  const lowCount = summary?.low_item_count || 0;
  const tiles = [
    {
      label: t.stock,
      value: summary ? summary.total_stock.toLocaleString() : '—',
      detail: summary ? `${summary.item_count.toLocaleString()} ${t.items}` : t.loading,
      color: '#16A34A',
      icon: '📦',
    },
    {
      label: t.low,
      value: summary ? lowCount.toLocaleString() : '—',
      detail: lowCount ? t.lowNotice : t.allSafe,
      color: lowCount ? '#EAB308' : '#16A34A',
      icon: lowCount ? '⚠️' : '✅',
    },
    {
      label: t.trucks,
      value: lateTruckCount,
      detail: lateTruckCount ? t.lateNotice : t.noLate,
      color: lateTruckCount ? '#DC2626' : '#16A34A',
      icon: lateTruckCount ? '🚚' : '✅',
    },
  ];

  const actionTiles = [
    { label: '+ Bill', to: '/scan', bg: 'bg-emerald-600 hover:bg-emerald-500 text-white', icon: (
      <svg className="h-11 w-11" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M9 12h6m-3-3v6m-5 6h10a2 2 0 002-2V5a2 2 0 00-2-2H7a2 2 0 00-2 2v14a2 2 0 002 2z" />
      </svg>
    ) },
    { label: 'Stock', to: '/inventory', bg: 'bg-blue-600 hover:bg-blue-500 text-white', icon: (
      <svg className="h-11 w-11" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10M4 7v10l8 4" />
      </svg>
    ) },
    { label: 'Send', to: '/logistics', bg: 'bg-orange-500 hover:bg-orange-400 text-white', icon: (
      <svg className="h-11 w-11" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M13 16V6a1 1 0 00-1-1H4a1 1 0 00-1 1v10a1 1 0 001 1h1m8-1a1 1 0 01-1 1H9m4-1V8a1 1 0 011-1h2.586a1 1 0 01.707.293l3.414 3.414a1 1 0 01.293.707V16a1 1 0 01-1 1h-1m-6-1a1 1 0 001 1h1M5 17a2 2 0 104 0m-4 0a2 2 0 114 0m6 0a2 2 0 104 0m-4 0a2 2 0 114 0" />
      </svg>
    ) },
    { label: 'Mandi', to: '/mandi-map', bg: 'bg-purple-600 hover:bg-purple-500 text-white', icon: (
      <svg className="h-11 w-11" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M9 18l-6 3V6l6-3m0 15l6 3m-6-3V3m6 18l6-3V3l-6 3m0 15V6m0 0L9 3" />
      </svg>
    ) },
    { label: 'Hisaab', to: '/analytics', bg: 'bg-teal-600 hover:bg-teal-500 text-white', icon: (
      <svg className="h-11 w-11" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
      </svg>
    ) },
    { label: 'Alerts', to: '/alerts', bg: 'bg-red-600 hover:bg-red-500 text-white', icon: (
      <svg className="h-11 w-11" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
      </svg>
    ) },
  ].filter((t) => session?.user?.role !== 'WORKER' || ['+ Bill', 'Mandi'].includes(t.label));

  return (
    <div className="min-h-[calc(100vh-3.5rem)] w-full bg-[#17191E] px-4 py-5 text-zinc-100 md:px-8">
      <div className="w-full space-y-5 pb-8">
        <header className="flex items-center justify-between gap-3">
          <h1 className="text-2xl font-bold text-zinc-50 md:text-3xl">Sanchay</h1>
          <select
            aria-label={t.language}
            className="min-h-[48px] rounded-xl border border-[#41444E] bg-[#202329] px-4 text-base text-zinc-100 focus:border-emerald-500 focus:outline-none"
            value={language}
            onChange={(event) => handleLanguageChange(event.target.value)}
          >
            <option value="en">English</option>
            <option value="hi">हिन्दी</option>
            <option value="hinglish">Hinglish</option>
          </select>
        </header>

        {/* Big Color-Coded Visual Action Tiles */}
        <section aria-label="Quick actions" className="grid grid-cols-2 gap-3.5 md:grid-cols-3 md:gap-5 xl:grid-cols-6">
          {actionTiles.map((tile) => (
            <Link
              key={tile.label}
              to={tile.to}
              className={`flex min-h-[120px] flex-col items-center justify-center gap-2 rounded-2xl p-4 shadow-lg transition active:scale-95 md:min-h-[140px] ${tile.bg}`}
            >
              {tile.icon}
              <span className="text-lg font-bold tracking-tight md:text-xl">{tile.label}</span>
            </Link>
          ))}
        </section>

        <section aria-label="Daily status" className="grid gap-3.5 sm:grid-cols-3 md:gap-5">
          {tiles.map((tile) => {
            const isTruckTile = tile.label === t.trucks;
            return (
              <article
                key={tile.label}
                onClick={isTruckTile ? () => setTruckModalOpen(true) : undefined}
                role={isTruckTile ? 'button' : undefined}
                tabIndex={isTruckTile ? 0 : undefined}
                onKeyDown={isTruckTile ? (e) => { if (e.key === 'Enter' || e.key === ' ') setTruckModalOpen(true); } : undefined}
                className={`flex items-center justify-between rounded-2xl border bg-[#202329] p-5 ${
                  isTruckTile ? 'cursor-pointer transition hover:border-emerald-400 active:scale-[0.99]' : ''
                }`}
                style={{ borderColor: `${tile.color}55` }}
              >
                <div>
                  <h2 className="text-sm font-medium text-zinc-400 md:text-base">{tile.label}</h2>
                  <div className="mt-1 text-3xl font-bold text-zinc-50 md:text-4xl">{tile.value}</div>
                  {isTruckTile && (
                    <span className="mt-0.5 inline-block text-[11px] font-semibold text-emerald-300">
                      Tap for items &amp; route →
                    </span>
                  )}
                </div>
                <span
                  aria-hidden="true"
                  className="flex h-12 w-12 items-center justify-center rounded-xl text-2xl"
                  style={{ backgroundColor: `${tile.color}20` }}
                >
                  {tile.icon}
                </span>
              </article>
            );
          })}
        </section>

        <GrowthForecastCard dark language={language} />

        {truckModalOpen && (
          <LateTrucksModal
            trucks={lateTrucks}
            onClose={() => setTruckModalOpen(false)}
            onUpdated={refreshLateTrucks}
          />
        )}

        <DashboardScanTools dark />

        <MandiFeed dark />

        <ShopsCard dark />

        <div className="grid gap-3 md:grid-cols-2">
          <ExpirySummary dark />
          <div className={`flex items-center justify-between rounded-2xl border p-4 ${
            lateTruckCount ? 'border-red-400/30 bg-red-500/10' : 'border-[#34363F] bg-[#202329]'
          }`}>
            <div>
              <p className={`text-[10px] font-semibold uppercase tracking-wide ${lateTruckCount ? 'text-red-300' : 'text-zinc-400'}`}>{t.trucks}</p>
              <p className="mt-0.5 text-lg font-bold text-zinc-100">{lateTruckCount}</p>
            </div>
            <Link to="/alerts" className="rounded-lg bg-[#17191E] px-3 py-1.5 text-xs font-semibold text-zinc-200 hover:text-white">
              Alerts →
            </Link>
          </div>
        </div>

        <section className="rounded-2xl border border-[#34363F] bg-[#202329] p-4">
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              handleCommand(input);
            }}
          >
            <input
              aria-label={t.ask}
              className="min-h-11 min-w-[180px] flex-1 rounded-xl border border-[#41444E] bg-[#17191E] px-3.5 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-emerald-500 focus:outline-none"
              value={input}
              onChange={(event) => setInput(event.target.value)}
              placeholder={t.placeholder}
              disabled={busy}
            />
            <button
              type="button"
              onClick={toggleListening}
              disabled={busy}
              aria-label={listening ? t.listening : t.speak}
              aria-pressed={listening}
              className={`min-h-11 rounded-xl border px-3.5 text-sm font-semibold ${
                listening
                  ? 'border-red-400/50 bg-red-500/15 text-red-200'
                  : 'border-[#41444E] bg-[#292C33] text-zinc-100 hover:border-emerald-500/60'
              }`}
            >
              {listening ? '■' : '🎙️'}
            </button>
            <button
              type="submit"
              disabled={busy || !input.trim()}
              className="min-h-11 rounded-xl bg-emerald-500 px-4 text-sm font-semibold text-[#111318] hover:bg-emerald-400 disabled:opacity-50"
            >
              {busy ? '…' : t.send}
            </button>
            <button
              type="button"
              onClick={handleSpeakReport}
              disabled={busy}
              title={t.readReport}
              className="min-h-11 rounded-xl border border-[#41444E] bg-[#292C33] px-3.5 text-sm font-semibold text-emerald-300 hover:border-emerald-500/60 disabled:opacity-60"
            >
              🔊 Report
            </button>
            {session?.user?.role === 'OWNER' && (
              <button
                type="button"
                onClick={handleCloseDay}
                disabled={busy || summary?.ledger_closed}
                className="min-h-11 rounded-xl border border-[#41444E] px-3.5 text-xs font-semibold text-zinc-200 hover:bg-[#292C33] disabled:opacity-50"
              >
                {summary?.ledger_closed ? 'Locked' : 'Close Day'}
              </button>
            )}
          </form>
          {error && (
            <div role="alert" className="mt-2 rounded-lg bg-red-500/10 p-2.5 text-xs text-red-200">{error}</div>
          )}
          {reportText && (
            <p role="status" className="mt-2 rounded-lg bg-[#17191E] p-3 text-xs leading-5 text-zinc-300">{reportText}</p>
          )}
          {undo && undoSeconds > 0 && (
            <div role="status" className="mt-2 flex items-center justify-between gap-2 rounded-lg bg-[#17191E] p-2.5">
              <span className="text-xs text-zinc-300">{undo.message}</span>
              <button type="button" className="rounded-lg border border-[#41444E] px-2.5 py-1 text-xs font-semibold" onClick={handleUndo}>
                {t.undo} {undoSeconds}{t.seconds}
              </button>
            </div>
          )}
        </section>

        {forecastCards.length > 0 && (
          <section aria-label="Forecast" className="space-y-2">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-zinc-100">Forecast</h2>
              <Link to="/ml-insights" className="text-xs font-semibold text-emerald-300 hover:text-emerald-200">Details →</Link>
            </div>
            <div className="grid gap-2.5 md:grid-cols-2">
              {forecastCards.slice(0, 4).map((card) => {
                const colorStyles = {
                  GREEN: 'border-emerald-500/30 bg-emerald-500/10',
                  YELLOW: 'border-amber-400/30 bg-amber-400/10',
                  RED: 'border-red-400/30 bg-red-500/10',
                };
                return (
                  <article
                    key={card.sku_id}
                    className={`flex items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 ${
                      colorStyles[card.color] || 'border-[#34363F] bg-[#202329]'
                    }`}
                  >
                    <div className="min-w-0">
                      <h3 className="truncate text-sm font-semibold text-zinc-50">{card.sku_id}</h3>
                      <p className="truncate text-xs text-zinc-300">{card.sentence}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => say(card.tts)}
                      className="shrink-0 rounded-lg bg-[#17191E] px-2.5 py-1.5 text-xs"
                      aria-label={`Speak forecast for ${card.sku_id}`}
                    >
                      🔊
                    </button>
                  </article>
                );
              })}
            </div>
          </section>
        )}

        <ImportMovementChart dark />
      </div>
    </div>
  );
}
