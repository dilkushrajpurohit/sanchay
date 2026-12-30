import { useEffect, useState } from 'react';
import { useAuth } from '../context/AuthContext';
import {
  classifyDocumentText,
  ingestBusinessEvent,
  planDispatchPick,
  undoEvent,
} from '../data/api';
import { parseExpiryLabel, recognizeImage } from '../data/scanRecognition';

const emptyItem = () => ({ sku_code: '', name: '', quantity: '1', unit: '', unit_cost: '' });
const speechLanguage = { en: 'en-IN', hi: 'hi-IN', hinglish: 'hi-IN' };

function speak(text, language) {
  if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) return;
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = speechLanguage[language] || speechLanguage.en;
  window.speechSynthesis.speak(utterance);
}

export default function ScanBillStation() {
  const { session } = useAuth();
  const [document, setDocument] = useState(null);
  const [preview, setPreview] = useState('');
  const [progress, setProgress] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [receiptMessage, setReceiptMessage] = useState('');
  const [pickPlan, setPickPlan] = useState(null);
  const [undoReceipt, setUndoReceipt] = useState(null);
  const [undoSeconds, setUndoSeconds] = useState(0);
  const canRecordSupplierBill = ['OWNER', 'ANALYST'].includes(session?.user?.role);
  const isOwner = session?.user?.role === 'OWNER';
  const [managerOverride, setManagerOverride] = useState(false);
  const [routeName, setRouteName] = useState('');
  const [buyerDailyTake, setBuyerDailyTake] = useState('');
  const [strictContract, setStrictContract] = useState(false);
  const [referenceDate, setReferenceDate] = useState('');
  const language = session?.user?.preferred_language || 'en';

  useEffect(() => () => {
    if (preview) URL.revokeObjectURL(preview);
  }, [preview]);

  useEffect(() => {
    if (!undoReceipt) return undefined;
    const updateRemaining = () => {
      const secondsLeft = Math.max(0, Math.ceil((undoReceipt.expiresAt - Date.now()) / 1000));
      setUndoSeconds(secondsLeft);
      if (secondsLeft === 0) setUndoReceipt(null);
    };
    updateRemaining();
    const timer = window.setInterval(updateRemaining, 200);
    return () => window.clearInterval(timer);
  }, [undoReceipt]);

  const recordDocument = async (documentData) => {
    if (!documentData || busy) return;
    setBusy(true);
    setError('');
    setReceiptMessage('');
    setPickPlan(null);
    setManagerOverride(false);
    try {
      const direction = documentData.direction === 'AMBIGUOUS'
        ? documentData.suggested_direction
        : documentData.direction;
      const items = documentData.items
        .filter((item) => item.sku_code.trim() || item.name.trim())
        .map((item) => {
          const quantity = Number(item.quantity);
          if (!Number.isFinite(quantity) || quantity <= 0) {
            throw new Error(`Enter a valid quantity for ${item.sku_code || item.name}.`);
          }
          const unitCost = item.unit_cost.trim() ? Number(item.unit_cost) : undefined;
          if (unitCost !== undefined && (!Number.isFinite(unitCost) || unitCost < 0)) {
            throw new Error(`Enter a valid unit cost for ${item.sku_code || item.name}.`);
          }
          return {
            ...(item.sku_code.trim() ? { sku_code: item.sku_code.trim() } : {}),
            name: item.name.trim() || item.sku_code.trim(),
            quantity,
            unit: item.unit.trim() || undefined,
            batch_id: item.batch_id?.trim() || undefined,
            expiry_date: item.expiry_date || undefined,
            manufacture_date: item.manufacture_date || undefined,
            expiry_source: item.expiry_source || undefined,
            storage_class: item.storage_class || undefined,
            rack_id: item.rack_id || undefined,
            bin_code: item.bin_code || undefined,
            zone_id: documentData.zone_id,
            ...(unitCost === undefined ? {} : { unit_cost: unitCost }),
          };
        });
      if (!items.length) throw new Error('Add at least one product name or code and quantity.');

      const isInbound = direction === 'IN';
      if (isInbound && !canRecordSupplierBill) {
        throw new Error('Supplier bill intake requires the owner account.');
      }
      if (isInbound && !documentData.supplier_name.trim()) {
        throw new Error('Enter the supplier name before recording a supplier bill.');
      }
      const totalAmount = Number(documentData.total_amount || 0);
      if (isInbound && (!Number.isFinite(totalAmount) || totalAmount < 0)) {
        throw new Error('Bill total must be a non-negative number.');
      }
      if (!isInbound && !documentData.customer_name.trim()) {
        throw new Error('Enter the customer or delivery destination.');
      }
      const receipt = isInbound
        ? await ingestBusinessEvent({
          event_type: 'BILL_CAPTURED',
          source: 'BILL_OCR',
          confidence_score: Math.min(documentData.confidence_score, documentData.ocr_confidence),
          payload: {
            ocr_text: documentData.ocr_text,
            parsed_supplier: { name: documentData.supplier_name.trim() },
            parsed_items: items,
            total_amount: totalAmount,
          },
        })
        : await planDispatchPick({
          destination: documentData.customer_name.trim(),
          route_name: routeName.trim() || undefined,
          buyer_avg_daily_take_units: buyerDailyTake.trim() ? Number(buyerDailyTake) : undefined,
          strict_buyer_contract: strictContract,
          reference_date: referenceDate || undefined,
          items: items.map((item) => ({
            sku_code: item.sku_code,
            name: item.name,
            quantity: item.quantity,
            unit_cost_inr: item.unit_cost ? Number(item.unit_cost) : undefined,
          })),
          manager_override: isOwner && managerOverride,
          idempotency_key: documentData.idempotency_key,
        });
      if (!isInbound) setPickPlan(receipt);
      if (receipt.status === 'NEEDS_REVIEW') {
        setError(
          receipt.warnings?.join(' ')
          || 'No eligible non-expired batches available for dispatch.',
        );
        return;
      }
      const action = items.map((item) => `${item.quantity} ${item.unit || 'units'} ${item.name}`).join(', ');
      const party = isInbound ? documentData.supplier_name : documentData.customer_name;
      const voiceLine = isInbound
        ? `${party}: ${action} added to stock.`
        : `${party}: ${receipt.tts_message || `${action} dispatched using expiry-safe lots.`}`;
      if (receipt.queued) {
        setReceiptMessage('Saved on this device. It will sync when connection returns.');
      } else if (receipt.confirmation_required) {
        setReceiptMessage('Recorded. Owner confirmation is needed for this supplier or quantity.');
      } else if (receipt.warnings?.length) {
        setReceiptMessage(receipt.warnings.join(' '));
      } else {
        setReceiptMessage(isInbound
          ? 'Supplier bill recorded and inventory updated.'
          : 'Customer dispatch recorded and inventory deducted.');
      }
      speak(
        receipt.queued
          ? 'Saved on this device. It will sync when connection returns.'
          : voiceLine,
        language,
      );
      if (receipt.event_id) {
        window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
          detail: {
            event_id: receipt.event_id,
            affected_skus: receipt.affected_skus || [],
            affected_zones: receipt.affected_zones || [],
            chosen_lots: receipt.chosen_lots || [],
          },
        }));
      }
      if (receipt.undo_available && receipt.undo_expires_at) {
        const expiresAt = new Date(receipt.undo_expires_at).getTime();
        if (Number.isFinite(expiresAt) && expiresAt > Date.now()) {
          setUndoReceipt({ eventId: receipt.event_id, expiresAt });
        }
      }
      setDocument(null);
      setPreview('');
    } catch (submitError) {
      setError(submitError.message || 'Could not record this document.');
    } finally {
      setBusy(false);
    }
  };

  const handleUndo = async () => {
    if (!undoReceipt) return;
    try {
      await undoEvent(undoReceipt.eventId);
      setUndoReceipt(null);
      setPickPlan(null);
      setReceiptMessage('Document entry undone; stock was restored.');
      window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
        detail: { event_id: undoReceipt.eventId },
      }));
      speak('Document entry undone. Stock restored.', language);
    } catch (undoError) {
      setError(undoError.message || 'Could not undo this document.');
      setUndoReceipt(null);
    }
  };

  const scanDocument = async (event) => {
    const image = event.target.files?.[0];
    if (!image) return;
    setBusy(true);
    setError('');
    setReceiptMessage('');
    setPickPlan(null);
    setManagerOverride(false);
    const imagePreview = URL.createObjectURL(image);
    setPreview((previous) => {
      if (previous) URL.revokeObjectURL(previous);
      return imagePreview;
    });
    setProgress({ status: 'Preparing OCR', progress: 0 });
    try {
      const recognition = await recognizeImage(image, setProgress);
      if (recognition.text.length < 10) {
        throw new Error('Could not read enough text. Try a clearer, well-lit photo.');
      }
      const result = await classifyDocumentText(recognition.text);
      const parsedItems = (result.items || []).filter((item) => item && (item.name || item.sku_code));
      const expiry = parsedItems.length === 1
        ? parseExpiryLabel(recognition.text)
        : {};
      const documentData = {
        ...result,
        zone_id: 'WH_1',
        supplier_name: result.supplier_name || '',
        customer_name: result.customer_name || '',
        truck_plate: '',
        autofilled_count: parsedItems.length,
        items: parsedItems.length ? parsedItems.map((item) => ({
          sku_code: item.sku_code || '',
          name: item.name || item.sku_code || '',
          quantity: item.quantity != null && Number(item.quantity) > 0 ? String(item.quantity) : '1',
          unit: item.unit || '',
          batch_id: item.batch_id || '',
          expiry_date: item.expiry_date || expiry.expiry_date || '',
          manufacture_date: item.manufacture_date || expiry.manufacture_date || '',
          expiry_source: item.expiry_source || expiry.expiry_source || '',
          storage_class: item.storage_class || '',
          unit_cost: item.unit_cost == null ? '' : String(item.unit_cost),
        })) : [emptyItem()],
        total_amount: result.total_amount == null ? '' : String(result.total_amount),
        ocr_confidence: recognition.confidence,
      };
      setDocument(documentData);
      if (parsedItems.length) {
        setReceiptMessage(`Autofilled ${parsedItems.length} item${parsedItems.length === 1 ? '' : 's'} (name & qty) from bill. Review and confirm.`);
      }
      const direction = documentData.direction === 'AMBIGUOUS'
        ? documentData.suggested_direction
        : documentData.direction;
      const hasRequiredParty = direction === 'IN'
        ? Boolean(documentData.supplier_name.trim())
        : Boolean(documentData.customer_name.trim());
      const confidence = Math.min(documentData.confidence_score, documentData.ocr_confidence);
      if (
        documentData.direction !== 'AMBIGUOUS'
        && confidence >= 0.8
        && hasRequiredParty
        && documentData.items.some((item) => item.sku_code.trim() || item.name.trim())
        && (direction !== 'IN' || canRecordSupplierBill)
      ) {
        await recordDocument(documentData);
      }
    } catch (scanError) {
      setError(scanError.message || 'Could not scan this document.');
    } finally {
      setBusy(false);
      setProgress(null);
      event.target.value = '';
    }
  };

  const updateDocument = (key, value) => {
    setDocument((current) => ({ ...current, [key]: value }));
  };

  const updateItem = (index, key, value) => {
    setDocument((current) => ({
      ...current,
      items: current.items.map((item, itemIndex) => (
        itemIndex === index ? { ...item, [key]: value } : item
      )),
    }));
  };

  const submitDocument = async (event) => {
    event.preventDefault();
    await recordDocument(document);
  };

  return (
    <section className="panel flex flex-col gap-3">
      <div className="panel-header">🧾 Scan Bill / Challan</div>
      <p className="text-sm text-surface-600">
        Take one photo. Clear bills are identified and recorded automatically; unclear scans need a quick review.
      </p>
      <label className="btn-secondary flex min-h-12 cursor-pointer items-center justify-center">
        {busy && progress !== null ? `${progress.status}… ${Math.round(progress.progress * 100)}%` : '📷 Take bill / challan photo'}
        <input
          type="file"
          accept="image/*"
          capture="environment"
          className="sr-only"
          onChange={scanDocument}
          disabled={busy}
        />
      </label>
      {progress !== null && <progress className="h-2 w-full" value={progress.progress} max="1" aria-label="OCR progress" />}
      {preview && <img src={preview} alt="Scanned bill or challan" className="max-h-48 self-center rounded-lg object-contain" />}
      {error && <p role="alert" className="rounded-lg bg-danger-50 p-3 text-sm text-danger-700">{error}</p>}
      {receiptMessage && <p role="status" className="rounded-lg bg-brand-50 p-3 text-sm text-brand-700">{receiptMessage}</p>}
      {pickPlan && (
        <div className="space-y-2 rounded-lg border border-surface-200 bg-surface-50 p-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 font-semibold text-surface-900">
            <span>
              Dispatch · {pickPlan.status} · {pickPlan.risk_badge}
              {pickPlan.route ? ` · ${pickPlan.route}` : ''}
            </span>
            <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
              pickPlan.FEFO_compliant ? 'bg-green-100 text-green-800' : 'bg-amber-100 text-amber-800'
            }`}>
              FEFO: {pickPlan.FEFO_compliant ? 'YES' : 'NO'}
            </span>
          </div>
          {(pickPlan.explanation?.line || pickPlan.tts_message) && (
            <p className="text-surface-700">{pickPlan.explanation?.line || pickPlan.tts_message}</p>
          )}
          {pickPlan.shortfall_qty > 0 && (
            <p className="rounded bg-danger-50 px-2 py-1 font-semibold text-danger-700">
              Shortfall: {pickPlan.shortfall_qty} units could not be allocated.
            </p>
          )}
          {(pickPlan.allocated_batches || pickPlan.chosen_lots || []).length > 0 && (
            <div className="space-y-1">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-surface-500">Allocated Batches</div>
              {(pickPlan.allocated_batches || pickPlan.chosen_lots || []).map((lot) => (
                <div key={`${lot.lot_id}-${lot.batch_no || lot.batch_code}`} className="rounded border border-surface-200 bg-white px-2.5 py-1.5">
                  <div className="flex flex-wrap justify-between gap-1 font-semibold text-surface-800">
                    <span>{lot.qty_allocated ?? lot.quantity} × {lot.batch_no || lot.batch_code}</span>
                    <span>
                      {lot.days_left ?? lot.days_to_expiry}d left
                      {lot.score != null ? ` · Score ${lot.score}` : ''}
                      {lot.value_at_risk_inr > 0 ? ` · ₹${Number(lot.value_at_risk_inr).toLocaleString('en-IN')} risk` : ''}
                    </span>
                  </div>
                  {lot.reason && <div className="mt-0.5 text-[10px] text-surface-500">{lot.reason}</div>}
                </div>
              ))}
            </div>
          )}
          {(pickPlan.needs_review || []).length > 0 && (
            <div className="space-y-1">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-amber-700">Needs Review (Missing / Invalid Expiry)</div>
              {pickPlan.needs_review.map((row) => (
                <div key={row.lot_id || row.batch_no} className="rounded bg-amber-50 px-2 py-1 text-[11px] text-amber-900">
                  {row.batch_no}: {row.qty_on_hand} units — {row.detail || row.reason}
                </div>
              ))}
            </div>
          )}
          {(pickPlan.rejected_batches || []).length > 0 && (
            <div className="space-y-1">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-danger-700">Rejected / Skipped Batches</div>
              {pickPlan.rejected_batches.map((row) => (
                <div key={`${row.lot_id || row.batch_no}-${row.reason}`} className="rounded bg-danger-50 px-2 py-1 text-[11px] text-danger-800">
                  {row.batch_no}: {row.reason}{row.days_left != null ? ` (${row.days_left}d)` : ''}
                </div>
              ))}
            </div>
          )}
          {(pickPlan.warnings || []).length > 0 && (
            <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-amber-800">
              {pickPlan.warnings.map((w, idx) => <li key={idx}>{w}</li>)}
            </ul>
          )}
        </div>
      )}
      {undoReceipt && (
        <button
          type="button"
          onClick={handleUndo}
          className="min-h-11 rounded-lg bg-surface-100 px-4 text-sm font-semibold text-surface-800"
        >
          Undo bill / dispatch · {undoSeconds}s
        </button>
      )}

      {document && (
        <form className="space-y-3 border-t border-surface-200 pt-3" onSubmit={submitDocument}>
          {(() => {
            const direction = document.direction === 'AMBIGUOUS'
              ? document.suggested_direction
              : document.direction;
            return (
              <>
                <div className={`rounded-lg border p-3 text-sm font-semibold ${
                  direction === 'IN'
                    ? 'border-brand-200 bg-brand-50 text-brand-700'
                    : 'border-amber-200 bg-amber-50 text-amber-800'
                }`}>
                  {document.direction === 'AMBIGUOUS' ? 'Direction unclear. ' : ''}
                  Detected as {direction === 'IN' ? 'Supplier Bill · Maal Aaya' : 'Retailer Challan · Maal Gaya'}
                  {' '}({Math.round(Math.min(document.confidence_score, document.ocr_confidence) * 100)}% confidence).
                  {document.direction === 'AMBIGUOUS' && ' Confirm the suggested direction below or retake a clearer photo.'}
                </div>
                <input type="hidden" name="direction" value={direction} />
                {direction !== 'IN' && isOwner && (
                  <label className="flex items-start gap-2 rounded-lg bg-amber-50 p-3 text-xs text-amber-900">
                    <input
                      type="checkbox"
                      checked={managerOverride}
                      onChange={(event) => setManagerOverride(event.target.checked)}
                    />
                    Owner override: allow lots with a transit or shelf-life warning.
                  </label>
                )}
              </>
            );
          })()}
          {!canRecordSupplierBill && (
            <p className="text-xs text-amber-700">Supplier bill intake requires the owner account; staff can record customer dispatches.</p>
          )}
          <label className="block text-sm font-medium">
            Warehouse / zone
            <select
              className="input-field mt-1 w-full"
              value={document.zone_id}
              onChange={(event) => updateDocument('zone_id', event.target.value)}
            >
              {Array.from({ length: 5 }, (_, index) => `WH_${index + 1}`).map((zone) => (
                <option key={zone} value={zone}>{zone.replace('_', ' ')}</option>
              ))}
            </select>
          </label>
          {(document.direction === 'IN' || document.suggested_direction === 'IN') ? (
            <label className="block text-sm font-medium">
              Supplier
              <input
                className="input-field mt-1 w-full"
                value={document.supplier_name}
                onChange={(event) => updateDocument('supplier_name', event.target.value)}
                required
              />
            </label>
          ) : (
            <>
              <label className="block text-sm font-medium">
                Customer / destination
                <input
                  className="input-field mt-1 w-full"
                  value={document.customer_name}
                  onChange={(event) => updateDocument('customer_name', event.target.value)}
                  required
                />
              </label>
              <label className="block text-sm font-medium">
                Truck plate (optional)
                <input
                  className="input-field mt-1 w-full"
                  value={document.truck_plate}
                  onChange={(event) => updateDocument('truck_plate', event.target.value)}
                />
              </label>
              <details className="rounded-lg border border-surface-200 bg-surface-50 p-2.5 text-xs">
                <summary className="cursor-pointer font-medium text-surface-700">Dispatch options (route / velocity / strict contract)</summary>
                <div className="mt-2 grid grid-cols-2 gap-2">
                  <input
                    className="input-field text-xs"
                    placeholder="Route name (e.g. Route A)"
                    value={routeName}
                    onChange={(e) => setRouteName(e.target.value)}
                  />
                  <input
                    className="input-field text-xs"
                    type="number"
                    min="0"
                    step="any"
                    placeholder="Buyer daily take (units/day)"
                    value={buyerDailyTake}
                    onChange={(e) => setBuyerDailyTake(e.target.value)}
                  />
                  <input
                    className="input-field text-xs"
                    type="date"
                    aria-label="Reference date"
                    value={referenceDate}
                    onChange={(e) => setReferenceDate(e.target.value)}
                  />
                  <label className="flex items-center gap-1.5 text-[11px] text-surface-700">
                    <input
                      type="checkbox"
                      checked={strictContract}
                      onChange={(e) => setStrictContract(e.target.checked)}
                    />
                    Strict buyer contract
                  </label>
                </div>
              </details>
            </>
          )}
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="text-sm font-semibold">Detected items</div>
              {document.autofilled_count > 0 && (
                <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-[11px] font-semibold text-brand-700">
                  {document.autofilled_count} autofilled
                </span>
              )}
            </div>
            {document.items.map((item, index) => (
              <div key={index} className="grid grid-cols-2 gap-2 rounded-lg bg-surface-50 p-2 sm:grid-cols-5">
                <input
                  className="input-field"
                  aria-label={`Product code ${index + 1}`}
                  placeholder="SKU (optional)"
                  value={item.sku_code}
                  onChange={(event) => updateItem(index, 'sku_code', event.target.value)}
                />
                <input
                  className="input-field"
                  aria-label={`Product name ${index + 1}`}
                  placeholder="Product name"
                  value={item.name}
                  onChange={(event) => updateItem(index, 'name', event.target.value)}
                />
                <input
                  className="input-field"
                  aria-label={`Quantity ${index + 1}`}
                  type="number"
                  min="0.01"
                  step="any"
                  value={item.quantity}
                  onChange={(event) => updateItem(index, 'quantity', event.target.value)}
                />
                <input
                  className="input-field"
                  aria-label={`Unit ${index + 1}`}
                  placeholder="Unit"
                  value={item.unit}
                  onChange={(event) => updateItem(index, 'unit', event.target.value)}
                />
                <input
                  className="input-field"
                  aria-label={`Batch ${index + 1}`}
                  placeholder="Batch / lot"
                  value={item.batch_id || ''}
                  onChange={(event) => updateItem(index, 'batch_id', event.target.value)}
                />
                {(document.direction === 'IN' || document.suggested_direction === 'IN') && (
                  <input
                    className="input-field"
                    aria-label={`Unit cost ${index + 1}`}
                    type="number"
                    min="0"
                    step="any"
                    placeholder="Unit cost"
                    value={item.unit_cost}
                    onChange={(event) => updateItem(index, 'unit_cost', event.target.value)}
                  />
                )}
              </div>
            ))}
            <button type="button" className="btn-secondary min-h-10" onClick={() => updateDocument('items', [...document.items, emptyItem()])}>
              + Add item
            </button>
          </div>
          {(document.direction === 'IN' || document.suggested_direction === 'IN') && (
            <label className="block text-sm font-medium">
              Bill total
              <input
                className="input-field mt-1 w-full"
                type="number"
                min="0"
                step="any"
                value={document.total_amount}
                onChange={(event) => updateDocument('total_amount', event.target.value)}
              />
            </label>
          )}
          <details>
            <summary className="cursor-pointer text-sm text-surface-600">Review OCR text</summary>
            <textarea className="input-field mt-2 min-h-28 w-full" value={document.ocr_text} readOnly />
          </details>
          <button type="submit" className="btn-primary min-h-12 w-full" disabled={busy || ((document.direction === 'IN' || document.suggested_direction === 'IN') && !canRecordSupplierBill)}>
            {busy
              ? 'Saving…'
              : (document.direction === 'IN' || document.suggested_direction === 'IN')
                ? 'Confirm detected supplier bill · stock in'
                : 'Confirm detected retailer challan · stock out'}
          </button>
        </form>
      )}
    </section>
  );
}
