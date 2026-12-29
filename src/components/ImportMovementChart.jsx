import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { fetchImportMovements } from '../data/api';

export default function ImportMovementChart({ dark = false }) {
  const [data, setData] = useState([]);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    setError('');
    try {
      setData(await fetchImportMovements());
    } catch (requestError) {
      setError(requestError.message || 'Could not load imported movement history.');
    }
  }, []);

  useEffect(() => {
    refresh();
    window.addEventListener('sanchay:event-delta', refresh);
    return () => window.removeEventListener('sanchay:event-delta', refresh);
  }, [refresh]);

  const totals = useMemo(() => data.reduce((result, day) => ({
    inbound: result.inbound + Number(day.inbound || 0),
    outbound: result.outbound + Number(day.outbound || 0),
  }), { inbound: 0, outbound: 0 }), [data]);

  return (
    <section className="mx-auto w-full max-w-6xl pb-2" aria-label="Imported stock movement">
      <div className={dark ? 'rounded-2xl border border-[#34363F] bg-[#202329] p-4 sm:p-5' : 'panel'}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className={`text-sm font-bold ${dark ? 'text-zinc-100' : 'text-surface-900'}`}>Daily Stock Movement</h2>
          </div>
          <div className="flex gap-4 text-xs">
            <span className={dark ? 'text-emerald-300' : 'text-emerald-700'}>IN {totals.inbound.toLocaleString('en-IN')}</span>
            <span className={dark ? 'text-amber-300' : 'text-amber-700'}>OUT {totals.outbound.toLocaleString('en-IN')}</span>
          </div>
        </div>
        {error ? (
          <p role="alert" className={`mt-4 text-sm ${dark ? 'text-red-300' : 'text-red-700'}`}>{error}</p>
        ) : data.length ? (
          <div className="mt-4 h-56 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.slice(-30)} margin={{ top: 8, right: 12, bottom: 4, left: -12 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={dark ? '#34363F' : '#e5e7eb'} />
                <XAxis dataKey="date" tick={{ fontSize: 10, fill: dark ? '#A1A1AA' : '#6b7280' }} minTickGap={24} />
                <YAxis tick={{ fontSize: 10, fill: dark ? '#A1A1AA' : '#6b7280' }} />
                <Tooltip contentStyle={dark ? { background: '#17191E', border: '1px solid #34363F', color: '#F4F4F5' } : undefined} />
                <Legend wrapperStyle={{ fontSize: '11px', color: dark ? '#D4D4D8' : undefined }} />
                <Bar dataKey="inbound" name="Supplier IN" fill="#10b981" radius={[4, 4, 0, 0]} />
                <Bar dataKey="outbound" name="Retailer OUT" fill="#f59e0b" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <p className={`mt-4 rounded-lg p-3 text-sm ${dark ? 'bg-[#17191E] text-zinc-400' : 'bg-surface-50 text-surface-500'}`}>
            Import a CSV or Tally file to see its historical daily movement here.
          </p>
        )}
      </div>
    </section>
  );
}

