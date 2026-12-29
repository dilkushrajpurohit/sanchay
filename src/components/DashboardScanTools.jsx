import { useState } from 'react';
import ScanBillStation from './ScanBillStation';
import ScanStation from './ScanStation';
import { scanInventoryItem } from '../data/api';
import { useAuth } from '../context/AuthContext';
import { Link } from 'react-router-dom';

export default function DashboardScanTools({ dark = false }) {
  const [activeTool, setActiveTool] = useState(null);
  const { session } = useAuth();
  const canImport = ['OWNER', 'ANALYST'].includes(session?.user?.role);
  const actionClass = dark
    ? 'flex min-h-20 items-center gap-4 rounded-2xl border border-[#34363F] bg-[#202329] p-4 text-left text-zinc-100 transition hover:border-emerald-500/60 hover:bg-[#262930]'
    : 'panel flex min-h-20 items-center gap-4 text-left transition hover:border-brand-300 hover:shadow-card-hover';
  const descriptionClass = dark ? 'text-zinc-400' : 'text-surface-500';

  const handleScan = async (item, mode, quantity, metadata) => {
    const receipt = await scanInventoryItem(item.id, mode, quantity, metadata);
    if (receipt.event_id) {
      window.dispatchEvent(new CustomEvent('sanchay:event-delta', {
        detail: { event_id: receipt.event_id, affected_skus: receipt.affected_skus || [] },
      }));
    }
    return receipt;
  };
  const openImporter = () => window.dispatchEvent(new Event('sanchay:open-import'));

  return (
    <section className="mx-auto w-full max-w-6xl" aria-label="Scan and import actions">
      <div className={`grid gap-3 sm:grid-cols-2 ${canImport ? 'lg:grid-cols-4' : 'lg:grid-cols-3'}`}>
        <button
          type="button"
          aria-expanded={activeTool === 'product'}
          aria-controls={activeTool === 'product' ? 'dashboard-product-scan' : undefined}
          onClick={() => setActiveTool(activeTool === 'product' ? null : 'product')}
          className={actionClass}
        >
          <span aria-hidden="true" className="text-2xl">📦</span>
          <span className="font-semibold text-sm">Scan Product</span>
        </button>
        <button
          type="button"
          aria-expanded={activeTool === 'bill'}
          aria-controls={activeTool === 'bill' ? 'dashboard-bill-scan' : undefined}
          onClick={() => setActiveTool(activeTool === 'bill' ? null : 'bill')}
          className={actionClass}
        >
          <span aria-hidden="true" className="text-2xl">🧾</span>
          <span className="font-semibold text-sm">Scan Bill / Challan</span>
        </button>
        <Link to="/scan" className={actionClass}>
          <span aria-hidden="true" className="text-2xl">▦</span>
          <span className="font-semibold text-sm">QR &amp; 3D Map</span>
        </Link>
        {canImport && <button
          type="button"
          onClick={openImporter}
          className={actionClass}
        >
          <span aria-hidden="true" className="text-2xl text-emerald-400">⇧</span>
          <span className="font-semibold text-sm">Import CSV / Tally</span>
        </button>}
      </div>

      {activeTool && (
        <div className="mt-4" id={`dashboard-${activeTool}-scan`}>
          <div className="mb-2 flex justify-end">
            <button
              type="button"
              onClick={() => setActiveTool(null)}
              className="text-sm font-medium text-surface-500 hover:text-surface-800"
            >
              Close scanner
            </button>
          </div>
          {activeTool === 'product'
            ? <ScanStation onScan={handleScan} />
            : <ScanBillStation />}
        </div>
      )}
    </section>
  );
}
