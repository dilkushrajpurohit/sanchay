import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { fetchExpiryAlerts } from '../data/api';

export default function ExpirySummary({ dark = false }) {
  const [lots, setLots] = useState([]);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    setError('');
    try {
      const result = await fetchExpiryAlerts(0, false, false);
      setLots(result.lots || []);
    } catch (requestError) {
      setError(requestError.message || 'Could not load expiry totals.');
    }
  }, []);

  useEffect(() => {
    refresh();
    window.addEventListener('sanchay:event-delta', refresh);
    return () => window.removeEventListener('sanchay:event-delta', refresh);
  }, [refresh]);

  const expiringToday = lots.filter((lot) => lot.days_to_expiry === 0);
  const productCount = new Set(expiringToday.map((lot) => lot.sku_id)).size;
  const unitCount = expiringToday.reduce(
    (sum, lot) => sum + Number(lot.qty_remaining || 0) + Number(lot.quarantined_qty || 0),
    0,
  );

  return (
    <section className={`flex flex-col gap-3 border-l-4 border-l-amber-400 sm:flex-row sm:items-center sm:justify-between ${
      dark ? 'rounded-2xl border border-[#34363F] bg-[#202329] p-4' : 'panel'
    }`}>
      <div>
        <p className={`text-[10px] font-semibold uppercase tracking-wide ${dark ? 'text-amber-300' : 'text-amber-700'}`}>Expiring today</p>
        {error ? (
          <p role="alert" className={`mt-1 text-xs ${dark ? 'text-red-300' : 'text-danger-700'}`}>{error}</p>
        ) : (
          <p className={`mt-0.5 text-lg font-bold ${dark ? 'text-zinc-100' : 'text-surface-900'}`}>
            {expiringToday.length} batch{expiringToday.length === 1 ? '' : 'es'}
            <span className={`ml-2 text-xs font-normal ${dark ? 'text-zinc-400' : 'text-surface-500'}`}>
              {unitCount.toLocaleString()} units
            </span>
          </p>
        )}
      </div>
      <Link
        to="/expiry"
        className="inline-flex min-h-9 items-center justify-center rounded-lg bg-amber-100 px-3 py-1.5 text-xs font-semibold text-amber-800 hover:bg-amber-200"
      >
        Batches →
      </Link>
    </section>
  );
}
