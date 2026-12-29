import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  buildCanonicalImportRows,
  IMPORT_FIELDS,
  parseUniversalText,
  suggestColumnMapping,
} from '../utils/universalImporter';
import {
  fetchImportHistory,
  submitImportBatch,
  undoImportBatch,
} from '../data/api';

const SAMPLE_CSV = `SKU,Quantity,Type,Rate,Date,Expiry,Supplier,Godown,Batch
Atta,24,Purchase,31.5,2026-12-19,2027-01-03,Ramesh Traders,Zone A,ATTA-2412
Atta,3,Sale,42,2026-12-20,,Local Retailer,Zone A,ATTA-2412
Rice,18,Inward,58,2026-12-21,2027-06-01,Shree Foods,Zone B,RICE-881
Rice,2,Outward,72,2026-12-22,,City Store,Zone B,RICE-881`;

const SAMPLE_TALLY_XML = `<?xml version="1.0" encoding="UTF-8"?>
<ENVELOPE><BODY><DATA><TALLYMESSAGE>
  <VOUCHER VCHTYPE="Purchase">
    <DATE>20261220</DATE><VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME>
    <PARTYLEDGERNAME>Ramesh Traders</PARTYLEDGERNAME>
    <ALLINVENTORYENTRIES.LIST>
      <STOCKITEMNAME>Atta</STOCKITEMNAME><ACTUALQTY>12 Nos</ACTUALQTY>
      <BILLEDQTY>12 Nos</BILLEDQTY><RATE>31.5/Nos</RATE><AMOUNT>378</AMOUNT>
      <BATCHALLOCATIONS.LIST><GODOWNNAME>Zone A</GODOWNNAME>
        <BATCHNAME>ATTA-XML-1</BATCHNAME><ACTUALQTY>12 Nos</ACTUALQTY>
        <EXPIRYDATE>20270110</EXPIRYDATE></BATCHALLOCATIONS.LIST>
    </ALLINVENTORYENTRIES.LIST>
  </VOUCHER>
  <LEDGER NAME="Ramesh Traders"><NAME>Ramesh Traders</NAME></LEDGER>
</TALLYMESSAGE></DATA></BODY></ENVELOPE>`;

function formatTime(value) {
  if (!value) return 'Just now';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

function createBatchId() {
  return globalThis.crypto?.randomUUID?.()
    || `import-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export default function ImportModal({ open, onClose }) {
  const [fileName, setFileName] = useState('');
  const [parsed, setParsed] = useState(null);
  const [mapping, setMapping] = useState({});
  const [defaultDirection, setDefaultDirection] = useState('');
  const [error, setError] = useState('');
  const [historyError, setHistoryError] = useState('');
  const [busy, setBusy] = useState(false);
  const [rollingBack, setRollingBack] = useState('');
  const [result, setResult] = useState(null);
  const [history, setHistory] = useState([]);
  const [remainingSeconds, setRemainingSeconds] = useState(0);
  const [dragging, setDragging] = useState(false);

  const reloadHistory = useCallback(async () => {
    setHistoryError('');
    try {
      setHistory(await fetchImportHistory());
    } catch (requestError) {
      setHistoryError(requestError.message || 'Could not load import history.');
    }
  }, []);

  useEffect(() => {
    if (open) reloadHistory();
  }, [open, reloadHistory]);

  useEffect(() => {
    if (!result?.undo_expires_at) {
      setRemainingSeconds(0);
      return undefined;
    }
    const updateRemaining = () => {
      setRemainingSeconds(Math.max(
        0,
        Math.ceil((new Date(result.undo_expires_at).getTime() - Date.now()) / 1000),
      ));
    };
    updateRemaining();
    const timer = window.setInterval(updateRemaining, 200);
    return () => window.clearInterval(timer);
  }, [result]);

  const importPreview = useMemo(() => (
    parsed
      ? buildCanonicalImportRows(parsed.rows, mapping, defaultDirection)
      : { items: [], invalidRows: [] }
  ), [defaultDirection, mapping, parsed]);

  const loadFile = async (file) => {
    setError('');
    setResult(null);
    if (!file) return;
    const allowed = /\.(csv|tsv|txt|xml)$/i.test(file.name);
    if (!allowed) {
      setError('Choose a CSV, TSV, TXT, or Tally XML file.');
      return;
    }
    if (file.size > 20 * 1024 * 1024) {
      setError('Files must be 20 MB or smaller.');
      return;
    }
    try {
      const contents = await file.text();
      const nextParsed = parseUniversalText(file.name, contents);
      setParsed(nextParsed);
      setMapping(suggestColumnMapping(nextParsed.headers));
      setDefaultDirection('');
      setFileName(file.name);
    } catch (parseError) {
      setParsed(null);
      setFileName('');
      setError(parseError.message || 'Could not read this file.');
    }
  };

  const loadSample = (kind) => {
    const xml = kind === 'xml';
    const name = xml ? 'sample-tally.xml' : 'sample-inventory.csv';
    const content = xml ? SAMPLE_TALLY_XML : SAMPLE_CSV;
    try {
      const nextParsed = parseUniversalText(name, content);
      setParsed(nextParsed);
      setMapping(suggestColumnMapping(nextParsed.headers));
      setDefaultDirection('');
      setFileName(name);
      setError('');
      setResult(null);
    } catch (parseError) {
      setError(parseError.message || 'Could not load the sample.');
    }
  };

  const setFieldMapping = (field, header) => {
    setMapping((previous) => ({
      ...previous,
      [field]: { header, confidence: header ? 1 : 0 },
    }));
    setResult(null);
  };

  const handleImport = async () => {
    if (busy || !importPreview.items.length) return;
    setBusy(true);
    setError('');
    try {
      const receipt = await submitImportBatch({
        importBatchId: createBatchId(),
        source: parsed.delimiter === 'xml' ? 'TALLY_XML' : 'CSV_IMPORT',
        items: importPreview.items,
      });
      setResult(receipt);
      await reloadHistory();
      const message = `Imported ${receipt.rows_total} rows from ${
        receipt.source === 'TALLY_XML' ? 'Tally XML' : 'CSV'
      } — ${receipt.rows_in} IN, ${receipt.rows_out} OUT. ${
        receipt.expiring_soon
      } batches expiring soon.`;
      if ('speechSynthesis' in window && 'SpeechSynthesisUtterance' in window) {
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(new SpeechSynthesisUtterance(message));
      }
    } catch (requestError) {
      setError(requestError.message || 'The import could not be saved.');
    } finally {
      setBusy(false);
    }
  };

  const rollback = async (batchId) => {
    if (rollingBack) return;
    setRollingBack(batchId);
    setError('');
    try {
      const receipt = await undoImportBatch(batchId);
      if (result?.import_batch_id === batchId) setResult(null);
      await reloadHistory();
      setError('');
      if ('speechSynthesis' in window && 'SpeechSynthesisUtterance' in window) {
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(new SpeechSynthesisUtterance(
          receipt.tts_message || 'Imported batch rolled back.',
        ));
      }
    } catch (requestError) {
      setError(requestError.message || 'Could not roll back this import batch.');
      await reloadHistory();
    } finally {
      setRollingBack('');
    }
  };

  if (!open) return null;

  const previewHeaders = ['sku', 'qty', 'eventType', 'date', 'expiry'];
  return (
    <div
      className="fixed inset-0 z-[120] flex items-end justify-center bg-black/60 p-0 md:items-center md:p-6"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="universal-import-title"
        className="flex h-[100dvh] w-full max-w-4xl flex-col overflow-hidden rounded-t-3xl border border-[#34363F] bg-[#17191E] text-white shadow-2xl md:h-auto md:max-h-[92vh] md:rounded-2xl"
      >
        <header className="flex shrink-0 items-center justify-between border-b border-[#34363F] px-4 py-4 sm:px-6">
          <div>
            <h2 id="universal-import-title" className="text-lg font-bold">Import CSV / Tally</h2>
            <p className="mt-1 text-xs text-zinc-400">Bring your existing stock history into Sanchay.</p>
          </div>
          <button
            type="button"
            className="flex h-11 w-11 items-center justify-center rounded-full border border-[#34363F] text-2xl text-zinc-300 hover:bg-[#262930]"
            aria-label="Close importer"
            onClick={onClose}
          >
            ×
          </button>
        </header>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-4 sm:p-6">
          <div className="grid gap-3 sm:grid-cols-2">
            <button type="button" className="min-h-12 rounded-xl border border-[#34363F] bg-[#202329] px-4 text-left text-sm font-semibold hover:border-emerald-500/60" onClick={() => loadSample('csv')}>
              <span className="text-emerald-400">Try Sample CSV</span>
              <span className="mt-1 block text-xs font-normal text-zinc-400">See column matching and stock direction.</span>
            </button>
            <button type="button" className="min-h-12 rounded-xl border border-[#34363F] bg-[#202329] px-4 text-left text-sm font-semibold hover:border-emerald-500/60" onClick={() => loadSample('xml')}>
              <span className="text-emerald-400">Try Sample Tally XML</span>
              <span className="mt-1 block text-xs font-normal text-zinc-400">Preview voucher, lot, and expiry extraction.</span>
            </button>
          </div>

          <label
            className={`flex min-h-32 cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed px-4 py-5 text-center transition ${
              dragging ? 'border-emerald-400 bg-emerald-400/10' : 'border-[#41444E] bg-[#202329] hover:border-zinc-500'
            }`}
            onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={(event) => {
              event.preventDefault();
              setDragging(false);
              loadFile(event.dataTransfer.files?.[0]);
            }}
          >
            <input
              type="file"
              accept=".csv,.tsv,.txt,.xml,text/csv,text/plain,application/xml,text/xml"
              className="sr-only"
              onChange={(event) => loadFile(event.target.files?.[0])}
            />
            <span className="text-sm font-semibold text-zinc-100">
              {fileName || 'Drop a file here or choose a file'}
            </span>
            <span className="mt-1 text-xs text-zinc-400">CSV · TSV · TXT · Tally XML · up to 20 MB</span>
          </label>

          {parsed && (
            <section className="space-y-4 rounded-2xl border border-[#34363F] bg-[#202329] p-4 sm:p-5" aria-label="Column mapping preview">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="font-semibold">Column mapping</h3>
                  <p className="mt-1 text-xs text-zinc-400">{parsed.rows.length} rows detected · first five shown below</p>
                  {parsed.ledgerNames?.length > 0 && (
                    <p className="mt-1 text-xs text-zinc-400">
                      Tally ledgers: {parsed.ledgerNames.slice(0, 3).join(', ')}
                      {parsed.ledgerNames.length > 3 ? ` +${parsed.ledgerNames.length - 3} more` : ''}
                    </p>
                  )}
                </div>
                <span className="rounded-full bg-emerald-400/10 px-2.5 py-1 text-xs font-medium text-emerald-300">
                  {parsed.delimiter === 'xml' ? 'Tally XML' : `Delimiter: ${parsed.delimiter === '\t' ? 'tab' : parsed.delimiter}`}
                </span>
              </div>

              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {IMPORT_FIELDS.map((field) => {
                  const selected = mapping[field.key]?.header || '';
                  const confidence = mapping[field.key]?.confidence || 0;
                  return (
                    <label key={field.key} className="block min-w-0">
                      <span className="flex items-center justify-between gap-2 text-xs font-medium text-zinc-300">
                        <span>{field.label}{field.required ? ' *' : ''}</span>
                        <span className={confidence >= 0.88 ? 'text-emerald-400' : selected ? 'text-amber-300' : 'text-red-300'}>
                          {confidence >= 0.88 ? 'Matched' : selected ? 'Review' : 'Unmapped'}
                        </span>
                      </span>
                      <select
                        value={selected}
                        onChange={(event) => setFieldMapping(field.key, event.target.value)}
                        className="mt-1.5 min-h-11 w-full rounded-lg border border-[#41444E] bg-[#17191E] px-3 text-sm text-white focus:border-emerald-500 focus:outline-none"
                      >
                        <option value="">Not mapped</option>
                        {parsed.headers.map((header) => <option key={header} value={header}>{header}</option>)}
                      </select>
                    </label>
                  );
                })}
              </div>

              <label className="block">
                <span className="text-xs font-medium text-amber-200">Direction fallback for unknown or unmapped rows</span>
                <select
                  value={defaultDirection}
                  onChange={(event) => setDefaultDirection(event.target.value)}
                  className="mt-1.5 min-h-11 w-full rounded-lg border border-amber-500/40 bg-[#17191E] px-3 text-sm text-white focus:border-amber-400 focus:outline-none"
                >
                  <option value="">Keep unknown rows out of the import</option>
                  <option value="SUPPLIER_IN">Supplier IN · stock received</option>
                  <option value="RETAILER_OUT">Retailer OUT · stock dispatched</option>
                </select>
              </label>

              <div className="overflow-x-auto rounded-xl border border-[#34363F]">
                <table className="w-full min-w-[560px] text-left text-xs">
                  <thead className="bg-[#292C33] text-zinc-400">
                    <tr>
                      {previewHeaders.map((fieldKey) => (
                        <th key={fieldKey} className="px-3 py-2 font-medium">
                          {IMPORT_FIELDS.find((field) => field.key === fieldKey)?.label}
                        </th>
                      ))}
                      <th className="px-3 py-2 font-medium">Preview status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {parsed.rows.slice(0, 5).map((row, index) => {
                      const preview = importPreview.items.find((item) => item.source_row_number === index + 2);
                      const invalid = importPreview.invalidRows.some((entry) => entry.rowNumber === index + 2);
                      return (
                        <tr key={index} className="border-t border-[#34363F]">
                          {previewHeaders.map((fieldKey) => (
                            <td key={fieldKey} className="max-w-40 truncate px-3 py-2 text-zinc-200">
                              {row[mapping[fieldKey]?.header] || '—'}
                            </td>
                          ))}
                          <td className={`px-3 py-2 font-medium ${invalid ? 'text-red-300' : 'text-emerald-300'}`}>
                            {invalid ? 'Needs mapping' : preview?.direction === 'in' ? 'Supplier IN' : 'Retailer OUT'}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <div className="flex flex-col gap-3 border-t border-[#34363F] pt-4 sm:flex-row sm:items-center sm:justify-between">
                <p className="text-xs text-zinc-400">
                  <span className="text-emerald-300">{importPreview.items.length} ready</span>
                  {' · '}
                  <span className={importPreview.invalidRows.length ? 'text-amber-300' : 'text-zinc-500'}>
                    {importPreview.invalidRows.length} skipped until corrected
                  </span>
                </p>
                <button
                  type="button"
                  disabled={busy || importPreview.items.length === 0}
                  onClick={handleImport}
                  className="min-h-12 rounded-xl bg-emerald-500 px-5 text-sm font-bold text-black transition hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {busy ? 'Importing into ledger…' : `Import ${importPreview.items.length} valid rows`}
                </button>
              </div>
            </section>
          )}

          {result && (
            <section role="status" className="rounded-2xl border border-emerald-500/40 bg-emerald-500/10 p-4">
              <p className="text-sm font-semibold text-emerald-200">
                Imported {result.rows_total} rows — {result.rows_in} IN, {result.rows_out} OUT.
                {' '}{result.expiring_soon} batches expiring soon.
              </p>
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                <p className="text-xs text-zinc-300">
                  {remainingSeconds > 0
                    ? `Undo available for ${remainingSeconds} seconds.`
                    : 'Undo window expired; the ledger entry remains recorded.'}
                </p>
                <button
                  type="button"
                  disabled={remainingSeconds === 0 || rollingBack === result.import_batch_id}
                  onClick={() => rollback(result.import_batch_id)}
                  className="min-h-11 rounded-lg border border-amber-400/50 px-4 text-sm font-semibold text-amber-200 hover:bg-amber-400/10 disabled:opacity-40"
                >
                  {rollingBack === result.import_batch_id ? 'Rolling back…' : 'Undo this batch'}
                </button>
              </div>
              {result.warnings?.length > 0 && (
                <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-amber-200">
                  {result.warnings.map((warning, index) => <li key={index}>{warning}</li>)}
                </ul>
              )}
            </section>
          )}

          <section className="rounded-2xl border border-[#34363F] bg-[#202329] p-4 sm:p-5">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="font-semibold">Recent import batches</h3>
                <p className="mt-1 text-xs text-zinc-400">Batch rollback is available for five seconds after import.</p>
              </div>
              <button type="button" onClick={reloadHistory} className="min-h-10 rounded-lg border border-[#41444E] px-3 text-xs font-medium text-zinc-200 hover:bg-[#292C33]">
                Refresh
              </button>
            </div>
            {historyError && <p role="alert" className="mt-3 text-sm text-red-300">{historyError}</p>}
            {!historyError && history.length === 0 && (
              <p className="mt-3 text-sm text-zinc-500">No files imported yet.</p>
            )}
            <ul className="mt-3 divide-y divide-[#34363F]">
              {history.map((batch) => {
                const undoIsAvailable = batch.undo_available
                  && new Date(batch.undo_expires_at).getTime() >= Date.now();
                return (
                  <li key={batch.import_batch_id} className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-zinc-100">
                        {batch.source === 'TALLY_XML' ? 'Tally XML' : 'CSV'} · {batch.rows_total} rows
                      </p>
                      <p className="mt-1 text-xs text-zinc-400">
                        {batch.rows_in} IN · {batch.rows_out} OUT · {formatTime(batch.created_at)}
                      </p>
                      <p className={`mt-1 text-[10px] font-semibold ${batch.status === 'UNDONE' ? 'text-amber-300' : 'text-emerald-300'}`}>
                        {batch.status}
                      </p>
                    </div>
                    {undoIsAvailable && (
                      <button
                        type="button"
                        disabled={rollingBack === batch.import_batch_id}
                        onClick={() => rollback(batch.import_batch_id)}
                        className="min-h-10 rounded-lg border border-amber-400/50 px-3 text-xs font-semibold text-amber-200 hover:bg-amber-400/10 disabled:opacity-40"
                      >
                        {rollingBack === batch.import_batch_id ? 'Undoing…' : 'Undo batch'}
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          </section>

          {error && <p role="alert" className="rounded-xl border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-200">{error}</p>}
        </div>
      </section>
    </div>
  );
}

