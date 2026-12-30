import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { fetchGrowthForecast } from '../data/api';

const colorMap = {
  GREEN: { light: 'border-emerald-200 bg-emerald-50/70', dark: 'border-emerald-500/35 bg-emerald-500/10' },
  YELLOW: { light: 'border-amber-200 bg-amber-50/70', dark: 'border-amber-400/35 bg-amber-400/10' },
  RED: { light: 'border-red-200 bg-red-50/70', dark: 'border-red-400/35 bg-red-500/10' },
};

export default function GrowthForecastCard({ dark = false, language = 'en' }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');

  const refresh = useCallback(() => {
    setError('');
    fetchGrowthForecast(language, 30)
      .then(setData)
      .catch((err) => setError(err.message || 'Could not load forecast.'));
  }, [language]);

  useEffect(() => {
    refresh();
    window.addEventListener('sanchay:event-delta', refresh);
    return () => window.removeEventListener('sanchay:event-delta', refresh);
  }, [refresh]);

  const speakText = (text) => {
    if (!('speechSynthesis' in window) || !text) return;
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = language === 'en' ? 'en-IN' : 'hi-IN';
    window.speechSynthesis.speak(u);
  };

  const cardBg = dark
    ? 'border-[#34363F] bg-[#202329] text-zinc-100'
    : 'border-surface-200 bg-white text-surface-900';
  const muted = dark ? 'text-zinc-400' : 'text-surface-500';
  const chip = dark ? 'bg-[#17191E] text-zinc-300 border-[#34363F]' : 'bg-surface-50 text-surface-700 border-surface-200';

  return (
    <section
      className={`rounded-2xl border p-4 sm:p-5 space-y-3 ${cardBg}`}
      aria-label="Seasonal growth forecast"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-xl" aria-hidden="true">📈</span>
          <div>
            <h2 className="text-base font-bold leading-tight">Growth Forecast</h2>
            {data?.seasonal_event && (
              <p className={`text-xs ${muted}`}>{data.seasonal_event}</p>
            )}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {data?.top_summary && (
            <button
              type="button"
              onClick={() => speakText(data.top_summary)}
              className={`min-h-[42px] rounded-xl border px-3.5 text-sm font-bold transition ${
                dark ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25' : 'border-brand-200 bg-brand-50 text-brand-700 hover:bg-brand-100'
              }`}
              aria-label="Speak growth forecast"
            >
              🔊 Speak
            </button>
          )}
          <Link to="/ml-insights" className={`text-xs font-semibold ${dark ? 'text-emerald-300' : 'text-brand-700'}`}>
            All →
          </Link>
        </div>
      </div>

      {error && <p role="alert" className="rounded-lg bg-red-500/10 p-2.5 text-xs text-red-400">{error}</p>}

      {!error && data && data.items?.length === 0 && (
        <p className={`text-sm ${muted}`}>Add inventory items to see seasonal growth predictions.</p>
      )}

      {data?.items?.length > 0 && (
        <div className="grid gap-3 md:grid-cols-2">
          {data.items.slice(0, 4).map((item) => {
            const tone = colorMap[item.status_color] || colorMap.YELLOW;
            return (
              <article
                key={item.sku_id}
                className={`rounded-2xl border p-3.5 ${dark ? tone.dark : tone.light}`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <h3 className="truncate text-base font-bold">{item.sku_id}</h3>
                      <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${chip}`}>
                        {item.abc_xyz}
                      </span>
                    </div>
                    <p className={`mt-0.5 text-xs ${muted}`}>{item.sentence}</p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <span className={`rounded-full px-2.5 py-1 text-xs font-bold ${
                      dark ? 'bg-emerald-500/20 text-emerald-300' : 'bg-emerald-100 text-emerald-800'
                    }`}>
                      +{item.growth_chance_pct.toFixed(0)}%
                    </span>
                    <button
                      type="button"
                      onClick={() => speakText(item.tts)}
                      className={`flex h-9 w-9 items-center justify-center rounded-full text-sm ${
                        dark ? 'bg-[#17191E] text-emerald-300' : 'bg-white text-brand-700'
                      }`}
                      aria-label={`Speak forecast for ${item.sku_id}`}
                    >
                      🔊
                    </button>
                  </div>
                </div>
                <div className="mt-2.5 grid grid-cols-3 gap-2 text-center text-xs">
                  <div className={`rounded-lg border px-2 py-1.5 ${chip}`}>
                    <div className="font-bold">{Math.round(item.forecast_monthly_units)}</div>
                    <div className={`text-[10px] ${muted}`}>30d est.</div>
                  </div>
                  <div className={`rounded-lg border px-2 py-1.5 ${chip}`}>
                    <div className="font-bold">{Math.round(item.reorder_point)}</div>
                    <div className={`text-[10px] ${muted}`}>ROP</div>
                  </div>
                  <div className={`rounded-lg border px-2 py-1.5 ${chip}`}>
                    <div className="font-bold">₹{Math.round(item.score).toLocaleString('en-IN')}</div>
                    <div className={`text-[10px] ${muted}`}>Profit−Risk</div>
                  </div>
                </div>
                <div className={`mt-2 flex flex-wrap justify-between text-[10px] ${muted}`}>
                  <span>{item.algorithm}</span>
                  <span>{item.current_stock} in stock · {item.days_of_cover}d cover</span>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
