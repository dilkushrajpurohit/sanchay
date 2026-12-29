import ScanStation from '../components/ScanStation';
import ScanBillStation from '../components/ScanBillStation';
import WarehouseMap from '../components/WarehouseMap';
import { useState, useEffect, useCallback } from 'react';
import {
  scanInventoryItem,
  fetchExpiryAlerts,
  fetchWarehouseStats,
  undoEvent,
} from '../data/api';

export default function ScanPage() {
  const [inventory, setInventory] = useState([]);
  const [zoneStates, setZoneStates] = useState([]);
  const [expiryLots, setExpiryLots] = useState([]);
  const [undoReceipt, setUndoReceipt] = useState(null);
  const [undoSeconds, setUndoSeconds] = useState(0);
  const [pulsingZone, setPulsingZone] = useState(null);
  const [scanError, setScanError] = useState(null);

  const refreshWarehouse = useCallback(() => {
    fetchWarehouseStats().then((res) => {
      const items = [];
      const warehouses = res.warehouses || {};
      Object.entries(warehouses).forEach(([zone, products]) => {
        products.forEach((product) => {
          items.push({ ...product, zone });
        });
      });
      setInventory(items);
      setZoneStates(res.zone_states || []);
    }).catch((err) => console.error('Failed to load warehouse stats:', err));
    fetchExpiryAlerts().then((res) => {
      setExpiryLots(res.lots || []);
    }).catch((err) => console.error('Failed to load expiry alerts:', err));
  }, []);

  useEffect(() => {
    refreshWarehouse();
    const handleDelta = (event) => {
      refreshWarehouse();
      const frame = document.querySelector('iframe[title="3D Warehouse Map"]');
      const frameWindow = frame?.contentWindow;
      frameWindow?.handleZoneStates?.(event.detail?.affected_zones || []);
      (event.detail?.chosen_lots || []).forEach((lot) => {
        frameWindow?.handleExternalScan?.({
          id: lot.sku_id,
          name: lot.sku_id,
          assigned_location: lot.bin_code,
        }, 'remove');
      });
    };
    window.addEventListener('sanchay:event-delta', handleDelta);
    return () => window.removeEventListener('sanchay:event-delta', handleDelta);
  }, [refreshWarehouse]);

  useEffect(() => {
    const frame = document.querySelector('iframe[title="3D Warehouse Map"]');
    frame?.contentWindow?.handleZoneStates?.(zoneStates);
  }, [zoneStates]);

  useEffect(() => {
    const frame = document.querySelector('iframe[title="3D Warehouse Map"]');
    frame?.contentWindow?.handleExpiryLots?.(expiryLots);
  }, [expiryLots]);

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

  const handleUndo = async () => {
    if (!undoReceipt) return;
    try {
      await undoEvent(undoReceipt.eventId);
      setUndoReceipt(null);
      refreshWarehouse();
    } catch (error) {
      setScanError(error.message || 'Could not undo this scan.');
      setUndoReceipt(null);
    }
  };

  const handleScan = async (item, mode, quantity = 1, metadata = {}) => {
    setScanError(null);
    try {
      const result = await scanInventoryItem(item.id, mode, quantity, metadata);
      if (result.queued) return result;
      if (result.undo_available && result.undo_expires_at) {
        const expiresAt = new Date(result.undo_expires_at).getTime();
        if (result.event_id && Number.isFinite(expiresAt) && expiresAt > Date.now()) {
          setUndoReceipt({ eventId: result.event_id, expiresAt });
        }
      }
      
      // Map WH_X to "WH X" for the 2D map zone format
      const warehouseId = result.warehouse_id || 'WH_1';
      const zoneKey = warehouseId.replace(/_/g, ' ');

      // 2. Send scan data to 3D Iframe for animation
      const iframe = document.querySelector('iframe[title="3D Warehouse Map"]');
      if (iframe && iframe.contentWindow && iframe.contentWindow.handleExternalScan) {
          iframe.contentWindow.handleZoneStates?.(result.affected_zones || []);
          const locationStr = `${warehouseId}-A-1-1`;
          iframe.contentWindow.handleExternalScan({
              id: item.id,
              name: result.product_name || item.id,
              assigned_location: locationStr
          }, mode);
      }

      // 3. Update local UI state so WarehouseMap reflects the change immediately
      setInventory((prev) => {
        const found = prev.find((z) => (
          (z.id === item.id || z.name === item.id) && z.zone === zoneKey
        ));
        if (found) {
          const delta = mode === 'remove' ? -result.applied_quantity : result.applied_quantity;
          return prev.map((z) => (
            (z.id === item.id || z.name === item.id) && z.zone === zoneKey
            ? { ...z, stock: Math.max(0, z.stock + delta) }
            : z));
        } else if (mode === 'add' || mode === 'return') {
          return [...prev, {
            id: item.id,
            name: result.product_name || item.id,
            stock: result.applied_quantity,
            safetyStock: 5,
            zone: zoneKey,
          }];
        }
        return prev;
      });
      window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
        detail: { event_id: result.event_id, affected_zones: result.affected_zones || [] },
      }));
      setPulsingZone(zoneKey);
      setTimeout(() => setPulsingZone(null), 3000);
      return result;
    } catch (err) {
      console.error('Scan Update Failed:', err);
      setScanError(err.message || `Scan failed for "${item.id}".`);
      setTimeout(() => setScanError(null), 6000);
      throw err;
    }
  };

  return (
    <div className="p-6 space-y-5 animate-fade-in">
      <div>
        <h2 className="text-xl font-bold text-surface-900">QR Scan — In, Out & Returns</h2>
        <p className="text-sm text-surface-500 mt-0.5">Scan items in/out of inventory or process returns with real-time map updates</p>
      </div>

      {/* Non-blocking error toast */}
      {scanError && (
        <div className="animate-alert-slide bg-danger-50 border border-danger-200 rounded-xl px-4 py-3 flex items-start gap-3">
          <span className="text-danger-500 text-lg">⚠️</span>
          <div className="flex-1">
            <div className="text-sm font-medium text-danger-700">{scanError}</div>
          </div>
          <button onClick={() => setScanError(null)} className="text-danger-400 hover:text-danger-600 text-sm font-bold">✕</button>
        </div>
      )}
      {undoReceipt && (
        <button
          type="button"
          onClick={handleUndo}
          className="rounded-lg bg-surface-100 px-4 py-2 text-sm font-semibold text-surface-800"
        >
          Undo last scan · {undoSeconds}s
        </button>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="space-y-5">
          <ScanStation onScan={handleScan} />
          <ScanBillStation />
        </div>
        <WarehouseMap
          inventory={inventory}
          pulsingZone={pulsingZone}
          zoneStates={zoneStates}
          expiryLots={expiryLots}
        />
      </div>

      <div className="mt-8 panel overflow-hidden p-0 flex flex-col" style={{ height: '600px' }}>
        <div className="p-4 border-b border-surface-200 bg-white">
          <h3 className="font-semibold text-surface-800 flex items-center gap-2">
            <span className="text-brand-500">🏭</span> 3D Warehouse Digital Twin
          </h3>
          <p className="text-xs text-surface-500">Interactive live view with bays added as warehouse capacity grows</p>
        </div>
        <iframe 
          src="/3d/index.html" 
          className="w-full flex-1 border-0" 
          title="3D Warehouse Map" 
          onLoad={(event) => {
            event.currentTarget.contentWindow?.handleZoneStates?.(zoneStates);
            event.currentTarget.contentWindow?.handleExpiryLots?.(expiryLots);
          }}
        />
      </div>
    </div>
  );
}
