import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { fetchBusinessEvents } from '../data/api';

const SOURCES = [
  { value: '', label: 'All sources' },
  { value: 'API', label: 'Manual / App' },
  { value: 'CAMERA_SCAN', label: 'Camera scan' },
  { value: 'GATE_QR', label: 'QR / Gate scan' },
  { value: 'BILL_OCR', label: 'Bill scan' },
  { value: 'VOICE_STT', label: 'Voice' },
  { value: 'CSV_IMPORT', label: 'CSV import' },
  { value: 'TALLY_XML', label: 'Tally XML' },
];

function eventSummary(event) {
  const summary = event.payload_summary || {};
  if (summary.item_count) {
    const products = summary.items
      .map((item) => `${item.sku_id || 'Item'} ${item.direction || ''} ${item.quantity ?? ''}`)
      .join(' · ');
    return `${summary.item_count} item rows${products ? ` — ${products}` : ''}`;
  }
  return event.event_type.replaceAll('_', ' ').toLocaleLowerCase();
}

export default function EventLedgerPage() {
  const [searchParams] = useSearchParams();
  const [source, setSource] = useState(searchParams.get('source') || '');
  const [query, setQuery] = useState(searchParams.get('q') || '');
  const [events, setEvents] = useState([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const q = searchParams.get('q');
    if (q !== null) setQuery(q);
    const s = searchParams.get('source');
    if (s !== null) setSource(s);
  }, [searchParams]);

  const refresh = useCallback(async () => {
    setError('');
    try {
      setEvents(await fetchBusinessEvents(200, source));
    } catch (requestError) {
      setError(requestError.message || 'Could not load the event ledger.');
    } finally {
      setLoading(false);
    }
  }, [source]);

  useEffect(() => {
    refresh();
    window.addEventListener('sanchay:event-delta', refresh);
    return () => window.removeEventListener('sanchay:event-delta', refresh);
  }, [refresh]);

  return (
    <div className="space-y-5 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-surface-900">Immutable Events Ledger</h1>
          <p className="mt-1 text-sm text-surface-500">Stock changes and imported history, scoped to this business.</p>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search party / item…"
            aria-label="Search events"
            className="input-field min-w-[180px]"
          />
          <label className="block">
            <span className="mb-1 block text-xs font-medium text-surface-600">Source</span>
            <select
              value={source}
              onChange={(event) => setSource(event.target.value)}
              className="input-field min-w-44"
            >
              {SOURCES.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </label>
        </div>
      </header>

      {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      <section className="panel overflow-hidden p-0">
        {loading ? (
          <p className="p-5 text-sm text-surface-500">Loading ledger…</p>
        ) : events.length ? (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[700px] text-left text-sm">
              <thead className="bg-surface-50 text-xs uppercase tracking-wide text-surface-500">
                <tr>
                  <th className="px-4 py-3">Time</th>
                  <th className="px-4 py-3">Event</th>
                  <th className="px-4 py-3">Source</th>
                  <th className="px-4 py-3">Details</th>
                  <th className="px-4 py-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-surface-100">
                {events
                  .filter((event) => {
                    const q = query.trim().toLowerCase();
                    if (!q) return true;
                    return JSON.stringify(event).toLowerCase().includes(q);
                  })
                  .map((event) => (
                  <tr key={event.event_id} className="align-top">
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-surface-500">
                      {new Date(event.created_at || event.timestamp).toLocaleString()}
                    </td>
                    <td className="px-4 py-3 font-medium text-surface-800">
                      {event.event_type.replaceAll('_', ' ')}
                    </td>
                    <td className="px-4 py-3 text-xs text-surface-600">
                      {SOURCES.find((entry) => entry.value === event.source)?.label || event.source}
                    </td>
                    <td className="max-w-[34rem] px-4 py-3 text-xs text-surface-600">
                      {eventSummary(event)}
                    </td>
                    <td className="px-4 py-3 text-xs font-semibold text-surface-700">{event.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="p-5 text-sm text-surface-500">No events match this source filter.</p>
        )}
      </section>
    </div>
  );
}

