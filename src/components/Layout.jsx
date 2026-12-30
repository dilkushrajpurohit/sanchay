import { useEffect, useState } from 'react';
import { NavLink, Outlet, useNavigate } from 'react-router-dom';
import ImportModal from './ImportModal';
import Sidebar from './Sidebar';
import VoiceAssistant from './VoiceAssistant';
import { useAuth } from '../context/AuthContext';
import { logoutAccount } from '../data/api';

const MOBILE_TABS = [
  {
    to: '/',
    label: 'Home',
    icon: (
      <svg className="h-7 w-7" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6" />
      </svg>
    ),
  },
  {
    to: '/scan',
    label: 'Bill',
    icon: (
      <svg className="h-7 w-7" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
      </svg>
    ),
  },
  {
    to: '/inventory',
    label: 'Stock',
    icon: (
      <svg className="h-7 w-7" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10M4 7v10l8 4" />
      </svg>
    ),
  },
  {
    to: '/mandi-map',
    label: 'Mandi',
    icon: (
      <svg className="h-7 w-7" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M9 18l-6 3V6l6-3m0 15l6 3m-6-3V3m6 18l6-3V3l-6 3m0 15V6m0 0L9 3" />
      </svg>
    ),
  },
];

const MORE_LINKS = [
  { to: '/logistics', label: 'Send / Trucks', icon: '🚚', roles: ['OWNER', 'ANALYST'] },
  { to: '/expiry', label: 'Expiry & 3D', icon: '📅', roles: ['OWNER', 'ANALYST', 'WORKER'] },
  { to: '/alerts', label: 'Alerts', icon: '🔔', roles: ['OWNER', 'ANALYST'] },
  { to: '/analytics', label: 'Hisaab / Reports', icon: '📊', roles: ['OWNER', 'ANALYST'] },
  { to: '/events', label: 'Events Ledger', icon: '📋', roles: ['OWNER', 'ANALYST'] },
  { to: '/ml-insights', label: 'Forecast', icon: '🔮', roles: ['OWNER', 'ANALYST'] },
  { to: '/live-feed', label: 'Live Camera', icon: '📷', roles: ['OWNER', 'ANALYST'] },
];

export default function Layout() {
  const navigate = useNavigate();
  const [importOpen, setImportOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const { session, signOut } = useAuth();
  const role = session?.user?.role || 'WORKER';
  const canImport = ['OWNER', 'ANALYST'].includes(role);
  const visibleMore = MORE_LINKS.filter((item) => item.roles.includes(role));

  useEffect(() => {
    const openImporter = () => setImportOpen(true);
    window.addEventListener('sanchay:open-import', openImporter);
    return () => window.removeEventListener('sanchay:open-import', openImporter);
  }, []);

  const handleSignOut = async () => {
    try { await logoutAccount(); } catch { /* noop */ }
    signOut();
  };

  return (
    <div className="flex min-h-screen w-full overflow-x-hidden bg-surface-100">
      <Sidebar />
      <main className="min-w-0 flex-1 overflow-y-auto pb-24 md:pb-8">
        <header className="sticky top-0 z-30 flex min-h-14 items-center justify-between border-b border-[#34363F] bg-[#202329]/95 px-4 backdrop-blur md:justify-end md:px-8">
          <div className="flex items-center gap-2 text-white md:hidden">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500 text-lg font-bold text-[#111318]">
              S
            </span>
            <span className="text-lg font-bold tracking-tight">Sanchay</span>
          </div>
          {canImport && (
            <button
              type="button"
              className="inline-flex min-h-[44px] items-center gap-2 rounded-xl bg-emerald-500 px-4 text-sm font-bold text-[#111318] transition hover:bg-emerald-400"
              onClick={() => setImportOpen(true)}
              aria-label="Import CSV or Tally data"
            >
              <span aria-hidden="true">⇧</span>
              <span className="hidden sm:inline">Import CSV / Tally</span>
              <span className="sm:hidden">Import</span>
            </button>
          )}
        </header>
        <div className="w-full max-w-[1600px] mx-auto">
          <Outlet />
        </div>
      </main>

      {/* Fixed Mobile Bottom Navigation Bar (5 large icon buttons) */}
      <nav
        aria-label="Mobile navigation"
        className="fixed bottom-0 inset-x-0 z-40 grid grid-cols-5 border-t border-surface-200 bg-white/95 backdrop-blur md:hidden"
      >
        {MOBILE_TABS.map((tab) => {
          const allowed = tab.to !== '/inventory' || role !== 'WORKER';
          return (
            <NavLink
              key={tab.to}
              to={allowed ? tab.to : '/expiry'}
              end={tab.to === '/'}
              className={({ isActive }) =>
                `flex min-h-[64px] flex-col items-center justify-center gap-0.5 text-[11px] font-bold transition-colors ${
                  isActive ? 'text-brand-600' : 'text-surface-500'
                }`
              }
            >
              {tab.icon}
              <span>{tab.label}</span>
            </NavLink>
          );
        })}
        <button
          type="button"
          onClick={() => setMoreOpen(true)}
          className={`flex min-h-[64px] flex-col items-center justify-center gap-0.5 text-[11px] font-bold ${
            moreOpen ? 'text-brand-600' : 'text-surface-500'
          }`}
        >
          <svg className="h-7 w-7" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
            <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
          </svg>
          <span>More</span>
        </button>
      </nav>

      {/* Mobile More Bottom Sheet */}
      {moreOpen && (
        <div
          className="fixed inset-0 z-50 flex items-end bg-black/45 md:hidden"
          onClick={() => setMoreOpen(false)}
        >
          <div
            className="w-full rounded-t-3xl bg-white p-5 pb-8 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-lg font-bold text-surface-900">More</h2>
              <button
                type="button"
                onClick={() => setMoreOpen(false)}
                className="flex h-11 w-11 items-center justify-center rounded-full bg-surface-100 text-2xl text-surface-600"
              >
                ×
              </button>
            </div>
            <div className="grid grid-cols-2 gap-3">
              {visibleMore.map((item) => (
                <button
                  key={item.to}
                  type="button"
                  onClick={() => { setMoreOpen(false); navigate(item.to); }}
                  className="flex min-h-[56px] items-center gap-3 rounded-2xl border border-surface-200 bg-surface-50 px-4 text-left text-base font-semibold text-surface-800 active:scale-95"
                >
                  <span className="text-2xl">{item.icon}</span>
                  <span className="truncate">{item.label}</span>
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={handleSignOut}
              className="mt-4 min-h-[50px] w-full rounded-2xl border border-danger-200 bg-danger-50 text-base font-bold text-danger-700"
            >
              Sign out
            </button>
          </div>
        </div>
      )}

      <VoiceAssistant />
      <ImportModal open={importOpen} onClose={() => setImportOpen(false)} />
    </div>
  );
}
