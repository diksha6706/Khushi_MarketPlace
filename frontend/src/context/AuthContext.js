"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  apiRequest,
  loginAccount,
  logoutAccount,
  refreshSession,
} from "@/lib/apiClient";

const AuthContext = createContext(null);

// Performance hint only (strictly "1" or absent; never stores tokens, IDs, emails, or PII).
const SESSION_HINT_KEY = "khushi_has_session";
const PROTECTED_PATH_PREFIXES = [
  "/account",
  "/checkout",
  "/orders",
  "/supplier",
  "/admin",
];

function readSessionHint() {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(SESSION_HINT_KEY) === "1";
  } catch {
    return false;
  }
}

function writeSessionHint(active) {
  if (typeof window === "undefined") return;
  try {
    if (active) {
      window.localStorage.setItem(SESSION_HINT_KEY, "1");
    } else {
      window.localStorage.removeItem(SESSION_HINT_KEY);
    }
  } catch {
    // Ignore storage quota/privacy mode errors; backend cookies remain authoritative.
  }
}

export function AuthProvider({ children }) {
  // Keep short-lived JWT access token strictly in memory (never localStorage).
  const [accessToken, setAccessToken] = useState(null);
  const [user, setUser] = useState(null);
  const [initializing, setInitializing] = useState(true);

  const accessTokenRef = useRef(null);
  const refreshInFlightRef = useRef(null);

  const applySession = useCallback((sessionData) => {
    accessTokenRef.current = sessionData.access_token;
    setAccessToken(sessionData.access_token);
    setUser(sessionData.user);
    writeSessionHint(true);
  }, []);

  const clearSession = useCallback(() => {
    accessTokenRef.current = null;
    setAccessToken(null);
    setUser(null);
    writeSessionHint(false);
  }, []);

  const refreshAuth = useCallback(
    async (failedAccessToken = null) => {
      // If another caller already rotated to a newer access token while we waited, reuse it.
      if (
        failedAccessToken &&
        accessTokenRef.current &&
        accessTokenRef.current !== failedAccessToken
      ) {
        return accessTokenRef.current;
      }

      if (refreshInFlightRef.current) {
        return refreshInFlightRef.current;
      }

      const promise = (async () => {
        try {
          const data = await refreshSession();
          applySession(data);
          return data.access_token;
        } catch {
          clearSession();
          return null;
        } finally {
          refreshInFlightRef.current = null;
        }
      })();

      refreshInFlightRef.current = promise;
      return promise;
    },
    [applySession, clearSession]
  );

  useEffect(() => {
    let active = true;
    const currentPath =
      typeof window !== "undefined" ? window.location.pathname : "";
    const isProtectedRoute = PROTECTED_PATH_PREFIXES.some((prefix) =>
      currentPath.startsWith(prefix)
    );

    if (!readSessionHint() && !isProtectedRoute) {
      setInitializing(false);
      return () => {
        active = false;
      };
    }

    refreshAuth().finally(() => {
      if (active) {
        setInitializing(false);
      }
    });

    return () => {
      active = false;
    };
  }, [refreshAuth]);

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
      let token = accessTokenRef.current;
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
          const nextToken = await refreshAuth(token);
          if (nextToken) {
            return await apiRequest(path, { ...options, accessToken: nextToken });
          }
        }
        throw err;
      }
    },
    [refreshAuth]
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
