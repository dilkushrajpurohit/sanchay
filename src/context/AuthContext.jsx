import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import {
  clearAuthTokens,
  refreshCurrentAccount,
  saveAuthTokens,
} from '../data/api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(true);

  const loadAccount = useCallback(async () => {
    const account = await refreshCurrentAccount();
    setSession(account);
    return account;
  }, []);

  useEffect(() => {
    let active = true;
    refreshCurrentAccount()
      .then((account) => {
        if (active) setSession(account);
      })
      .catch(() => {
        clearAuthTokens();
        if (active) setSession(null);
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    const handleUnauthorized = () => {
      clearAuthTokens();
      setSession(null);
    };
    window.addEventListener('sanchay:unauthorized', handleUnauthorized);
    return () => {
      active = false;
      window.removeEventListener('sanchay:unauthorized', handleUnauthorized);
    };
  }, []);

  const startSession = useCallback(async (result) => {
    saveAuthTokens({
      access_token: result.access_token,
      refresh_token: result.refresh_token,
      token_type: result.token_type,
      expires_in: result.expires_in,
    });
    const account = result.user
      ? {
          user: result.user,
          profile: result.profile,
          adaptive_config: result.adaptive_config,
          onboarding_complete: Boolean(result.profile),
        }
      : await refreshCurrentAccount();
    setSession(account);
    return account;
  }, []);

  const signOut = useCallback(() => {
    clearAuthTokens();
    setSession(null);
  }, []);

  const value = useMemo(() => ({
    session,
    loading,
    startSession,
    loadAccount,
    signOut,
  }), [session, loading, startSession, loadAccount, signOut]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used inside AuthProvider.');
  return context;
}
