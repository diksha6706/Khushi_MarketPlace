"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  apiRequest,
  loginAccount,
  logoutAccount,
  refreshSession,
} from "@/lib/apiClient";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  // Keep short-lived JWT access token strictly in memory (never localStorage).
  const [accessToken, setAccessToken] = useState(null);
  const [user, setUser] = useState(null);
  const [initializing, setInitializing] = useState(true);

  const applySession = useCallback((sessionData) => {
    setAccessToken(sessionData.access_token);
    setUser(sessionData.user);
  }, []);

  const clearSession = useCallback(() => {
    setAccessToken(null);
    setUser(null);
  }, []);

  const refreshAuth = useCallback(async () => {
    try {
      const data = await refreshSession();
      applySession(data);
      return data.access_token;
    } catch {
      clearSession();
      return null;
    }
  }, [applySession, clearSession]);

  useEffect(() => {
    let active = true;
    refreshSession()
      .then((data) => {
        if (active && data) {
          applySession(data);
        }
      })
      .catch(() => {
        if (active) {
          clearSession();
        }
      })
      .finally(() => {
        if (active) {
          setInitializing(false);
        }
      });

    return () => {
      active = false;
    };
  }, [applySession, clearSession]);

  const signIn = useCallback(
    async ({ email, password }) => {
      const data = await loginAccount({ email, password });
      applySession(data);
      return data.user;
    },
    [applySession]
  );

  const signOut = useCallback(async () => {
    try {
      await logoutAccount();
    } finally {
      clearSession();
    }
  }, [clearSession]);

  const authFetch = useCallback(
    async (path, options = {}) => {
      let token = accessToken;
      if (!token) {
        token = await refreshAuth();
      }
      if (!token) {
        const err = new Error("Your session has expired. Please sign in again.");
        err.status = 401;
        throw err;
      }

      try {
        return await apiRequest(path, { ...options, accessToken: token });
      } catch (err) {
        if (err.status === 401) {
          const nextToken = await refreshAuth();
          if (nextToken) {
            return await apiRequest(path, { ...options, accessToken: nextToken });
          }
        }
        throw err;
      }
    },
    [accessToken, refreshAuth]
  );

  const value = useMemo(
    () => ({
      user,
      accessToken,
      initializing,
      isAuthenticated: Boolean(user && accessToken),
      signIn,
      signOut,
      refreshAuth,
      authFetch,
    }),
    [user, accessToken, initializing, signIn, signOut, refreshAuth, authFetch]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider.");
  }
  return context;
}
