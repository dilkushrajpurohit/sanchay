import { useEffect, useState } from 'react';
import { Outlet } from 'react-router-dom';
import ImportModal from './ImportModal';
import Sidebar from './Sidebar';
import { useAuth } from '../context/AuthContext';

export default function Layout() {
  const [importOpen, setImportOpen] = useState(false);
  const { session } = useAuth();
  const canImport = ['OWNER', 'ANALYST'].includes(session?.user?.role);

  useEffect(() => {
    const openImporter = () => setImportOpen(true);
    window.addEventListener('sanchay:open-import', openImporter);
    return () => window.removeEventListener('sanchay:open-import', openImporter);
  }, []);

  return (
    <div className="flex min-h-screen bg-surface-100">
      <Sidebar />
      <main className="flex-1 overflow-y-auto">
        <header className="sticky top-0 z-30 flex min-h-14 items-center justify-end border-b border-[#34363F] bg-[#202329]/95 px-4 backdrop-blur sm:px-8">
          {canImport && <button
            type="button"
            className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-emerald-500 px-4 text-sm font-semibold text-[#111318] transition hover:bg-emerald-400 focus:outline-none focus:ring-2 focus:ring-emerald-500"
            onClick={() => setImportOpen(true)}
            aria-label="Import CSV or Tally data"
          >
            <span aria-hidden="true">⇧</span>
            <span className="hidden sm:inline">Import CSV / Tally</span>
            <span className="sm:hidden">Import</span>
          </button>}
        </header>
        <Outlet />
      </main>
      <ImportModal open={importOpen} onClose={() => setImportOpen(false)} />
    </div>
  );
}
