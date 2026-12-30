import { useState } from 'react';
import { NavLink } from 'react-router-dom';
import GlobalSearch from './GlobalSearch';
import { useAuth } from '../context/AuthContext';
import { inviteStaff, logoutAccount } from '../data/api';

const navItems = [
  {
    to: '/',
    label: 'Home',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6" />
      </svg>
    ),
  },
  {
    to: '/alerts',
    label: 'Alerts',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
      </svg>
    ),
  },
  {
    to: '/inventory',
    label: 'Inventory',
    sub: 'Predictions',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10M4 7v10l8 4" />
      </svg>
    ),
  },
  {
    to: '/expiry',
    label: 'Expiry & Batches',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M8 3v3m8-3v3M4 9h16M5 5h14a1 1 0 011 1v13a1 1 0 01-1 1H5a1 1 0 01-1-1V6a1 1 0 011-1zm3 8h3m-3 4h3m3-4h3m-3 4h3" />
      </svg>
    ),
  },
  {
    to: '/mandi-map',
    label: 'Mandi Map',
    sub: 'Market prices',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M9 18l-6 3V6l6-3m0 15l6 3m-6-3V3m6 18l6-3V3l-6 3m0 15V6m0 0L9 3" />
      </svg>
    ),
  },
  {
    to: '/events',
    label: 'Events Ledger',
    sub: 'Imports & stock history',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01" />
      </svg>
    ),
  },
  {
    to: '/scan',
    label: 'QR Scan',
    sub: 'In & Out',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M12 4v1m6 11h2m-6 0h-2v4m0-11v3m0 0h.01M12 12h4.01M16 20h2M4 12h4m12 0h.01M5 8h2a1 1 0 001-1V5a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1zm12 0h2a1 1 0 001-1V5a1 1 0 00-1-1h-2a1 1 0 00-1 1v2a1 1 0 001 1zM5 20h2a1 1 0 001-1v-2a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1z" />
      </svg>
    ),
  },
  {
    to: '/analytics',
    label: 'Analytics',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
      </svg>
    ),
  },
  {
    to: '/live-feed',
    label: 'Live Feed',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M15 10l4.553-2.276A1 1 0 0121 8.618v6.764a1 1 0 01-1.447.894L15 14M5 18h8a2 2 0 002-2V8a2 2 0 00-2-2H5a2 2 0 00-2 2v8a2 2 0 002 2z" />
      </svg>
    ),
  },
  {
    to: '/ml-insights',
    label: 'ML Insights',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M9.75 3.104v5.714a2.25 2.25 0 01-.659 1.591L5 14.5M9.75 3.104c-.251.023-.501.05-.75.082m.75-.082a24.301 24.301 0 014.5 0m0 0v5.714c0 .597.237 1.17.659 1.591L19 14.5M14.25 3.104c.251.023.501.05.75.082M19 14.5l-1.455.654a3.375 3.375 0 01-3.09 0L13 14.5" />
      </svg>
    ),
  },
  {
    to: '/logistics',
    label: 'Logistics',
    sub: 'Fleet & Bill Out',
    icon: (
      <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8}
          d="M8 7h12m0 0l-4-4m4 4l-4 4m0 6H4m0 0l4 4m-4-4l4-4" />
      </svg>
    ),
  },
];

export default function Sidebar() {
  const { session, signOut } = useAuth();
  const [staffOpen, setStaffOpen] = useState(false);
  const [staffEmail, setStaffEmail] = useState('');
  const [staffError, setStaffError] = useState('');
  const [signOutError, setSignOutError] = useState('');
  const [staffResult, setStaffResult] = useState(null);
  const workerMode = session?.user?.role === 'WORKER';
  const visibleNavItems = workerMode
    ? navItems.filter((item) => ['/', '/scan', '/expiry', '/mandi-map'].includes(item.to))
    : navItems;

  const handleInvite = async (event) => {
    event.preventDefault();
    setStaffError('');
    setStaffResult(null);
    try {
      setStaffResult(await inviteStaff(staffEmail));
      setStaffEmail('');
    } catch (error) {
      setStaffError(error.message);
    }
  };

  const handleSignOut = async () => {
    setSignOutError('');
    try {
      await logoutAccount();
    } catch (error) {
      setSignOutError(error.message);
    } finally {
      signOut();
    }
  };

  return (
    <aside className="hidden md:flex w-64 min-h-screen bg-white border-r border-surface-200 flex-col flex-shrink-0">
      {/* Logo */}
      <div className="px-5 py-4 border-b border-surface-200">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 bg-brand-500 rounded-lg flex items-center justify-center">
            <svg className="w-4.5 h-4.5 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2}
                d="M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10M4 7v10l8 4" />
            </svg>
          </div>
          <div>
            <h1 className="text-sm font-bold text-surface-900 leading-tight">Sanchay</h1>
            <p className="text-[10px] text-surface-400 font-medium">Inventory Intelligence</p>
          </div>
        </div>
      </div>

      {/* Search */}
      {!workerMode && (
        <div className="px-4 py-3 border-b border-surface-100">
          <GlobalSearch />
        </div>
      )}

      {/* Navigation */}
      <nav className="flex-1 px-3 py-3 space-y-0.5 overflow-y-auto">
        {visibleNavItems.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.to === '/'}
            className={({ isActive }) =>
              `flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-all duration-150
              ${isActive
                ? 'bg-brand-50 text-brand-700 shadow-sm'
                : 'text-surface-600 hover:bg-surface-100 hover:text-surface-800'
              }`
            }
          >
            <span className="flex-shrink-0 opacity-80">{item.icon}</span>
            <div className="flex flex-col">
              <span>{item.label}</span>
              {item.sub && <span className="text-[10px] text-surface-400 -mt-0.5">{item.sub}</span>}
            </div>
          </NavLink>
        ))}
      </nav>

      {/* Footer */}
      <div className="px-4 py-3 border-t border-surface-200">
        <div className="flex items-center gap-2 text-[10px] text-surface-400">
          <div className="w-2 h-2 rounded-full bg-brand-400 animate-pulse" />
          {session?.user?.role || 'Account'}
        </div>
        {session?.user?.role === 'OWNER' && (
          <button
            type="button"
            className="mt-3 w-full rounded-lg px-2 py-2 text-left text-xs font-medium text-surface-600 hover:bg-surface-100"
            onClick={() => { setStaffOpen(true); setStaffError(''); setStaffResult(null); }}
          >
            + Invite staff
          </button>
        )}
        <button
          type="button"
          className="mt-1 w-full rounded-lg px-2 py-2 text-left text-xs font-medium text-surface-600 hover:bg-surface-100"
          onClick={handleSignOut}
        >
          Sign out
        </button>
        {signOutError && <p role="alert" className="mt-2 text-[10px] text-danger-600">{signOutError}</p>}
      </div>
      {staffOpen && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/40 p-4" role="presentation">
          <section role="dialog" aria-modal="true" aria-labelledby="invite-staff-title" className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl">
            <div className="flex items-center justify-between">
              <h2 id="invite-staff-title" className="text-lg font-bold text-surface-900">Invite a worker</h2>
              <button type="button" className="text-xl text-surface-500" aria-label="Close" onClick={() => setStaffOpen(false)}>×</button>
            </div>
            <form className="mt-4 space-y-3" onSubmit={handleInvite}>
              <label htmlFor="staff-email" className="block text-sm font-medium text-surface-700">Worker email address</label>
              <input
                id="staff-email"
                type="email"
                required
                value={staffEmail}
                onChange={(event) => setStaffEmail(event.target.value)}
                placeholder="worker@example.com"
                className="input-field w-full"
              />
              <button type="submit" className="btn-primary min-h-12 w-full">Create worker invite</button>
            </form>
            {staffResult && (
              <p role="status" className="mt-3 rounded-lg bg-green-50 p-3 text-sm text-green-800">
                {staffResult.message}
              </p>
            )}
            {staffError && <p role="alert" className="mt-3 rounded-lg bg-red-50 p-3 text-sm text-red-800">{staffError}</p>}
          </section>
        </div>
      )}
    </aside>
  );
}
