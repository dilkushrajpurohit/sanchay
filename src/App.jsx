import { BrowserRouter, Navigate, Routes, Route } from 'react-router-dom';
import Layout from './components/Layout';
import { AuthProvider, useAuth } from './context/AuthContext';
import HomePage from './pages/HomePage';
import AlertsPage from './pages/AlertsPage';
import InventoryPage from './pages/InventoryPage';
import ScanPage from './pages/ScanPage';
import AnalyticsPage from './pages/AnalyticsPage';
import VisionPage from './pages/VisionPage';
import MLInsightsPage from './pages/MLInsightsPage';
import LogisticsPage from './pages/LogisticsPage';
import OnboardingPage from './pages/OnboardingPage';
import SignInPage from './pages/SignInPage';
import EventStreamNotifications from './components/EventStreamNotifications';
import ExpiryPage from './pages/ExpiryPage';
import MandiMapPage from './pages/MandiMapPage';
import EventLedgerPage from './pages/EventLedgerPage';

export default function App() {
  return (
    <AuthProvider>
      <AppSession />
    </AuthProvider>
  );
}

function AppSession() {
  const { session, loading, startSession, loadAccount } = useAuth();

  if (loading) {
    return <main className="flex min-h-screen items-center justify-center text-surface-600">Loading Sanchay…</main>;
  }
  if (!session) return <SignInPage onAuthenticated={startSession} />;
  if (session.user.role === 'OWNER' && !session.onboarding_complete) {
    return <OnboardingPage onComplete={loadAccount} />;
  }

  return (
    <BrowserRouter>
      <EventStreamNotifications />
      <Routes>
        <Route element={<Layout />}>
          <Route path="/" element={<HomePage />} />
          <Route path="/alerts" element={<RolePage roles={['OWNER', 'ANALYST']}><AlertsPage /></RolePage>} />
          <Route path="/inventory" element={<RolePage roles={['OWNER', 'ANALYST']}><InventoryPage /></RolePage>} />
          <Route path="/scan" element={<ScanPage />} />
          <Route path="/expiry" element={<ExpiryPage />} />
          <Route path="/mandi-map" element={<MandiMapPage />} />
          <Route path="/events" element={<RolePage roles={['OWNER', 'ANALYST']}><EventLedgerPage /></RolePage>} />
          <Route path="/analytics" element={<RolePage roles={['OWNER', 'ANALYST']}><AnalyticsPage /></RolePage>} />
          <Route path="/live-feed" element={<RolePage roles={['OWNER', 'ANALYST']}><VisionPage /></RolePage>} />
          <Route path="/ml-insights" element={<RolePage roles={['OWNER', 'ANALYST']}><MLInsightsPage /></RolePage>} />
          <Route path="/logistics" element={<RolePage roles={['OWNER', 'ANALYST']}><LogisticsPage /></RolePage>} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

function RolePage({ roles, children }) {
  const { session } = useAuth();
  return roles.includes(session?.user?.role) ? children : <Navigate to="/" replace />;
}
