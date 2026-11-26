import React, { createContext, useState, useEffect, useContext, useCallback } from "react";
import {
  API_BASE,
  apiClient,
  refreshAccessToken,
  setAccessToken,
  setAuthHandlers,
} from "../services/api";

const AuthContext = createContext(null);

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(null);
  const [token, setToken] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const clearLocalSession = useCallback(() => {
    try {
      localStorage.removeItem("token");
    } catch {
      // Ignore storage access errors
    }
    setAccessToken(null);
    setToken(null);
    setUser(null);
    setError(null);
  }, []);

  useEffect(() => {
    setAuthHandlers({
      onTokenChange: (nextToken) => setToken(nextToken),
      onUnauthorized: clearLocalSession,
    });
    return () => {
      setAuthHandlers({});
    };
  }, [clearLocalSession]);

  const loadCurrentUser = useCallback(async () => {
    try {
      const response = await apiClient.get("/api/auth/me");
      if (response.ok) {
        const userData = await response.json();
        setUser(userData);
        return true;
      }
      clearLocalSession();
      return false;
    } catch {
      return false;
    }
  }, [clearLocalSession]);

  useEffect(() => {
    let active = true;
    const bootstrapSession = async () => {
      // Clear any legacy token left in localStorage from older releases
      try {
        localStorage.removeItem("token");
      } catch {
        // Ignore
      }

      const restoredToken = await refreshAccessToken();
      if (!active) return;

      if (!restoredToken) {
        setLoading(false);
        return;
      }

      await loadCurrentUser();
      if (active) {
        setLoading(false);
      }
    };

    bootstrapSession();
    return () => {
      active = false;
    };
  }, [loadCurrentUser]);

  const login = async (email, password) => {
    setError(null);
    let response;
    try {
      response = await fetch(`${API_BASE}/api/auth/login`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ email, password }),
      });
    } catch {
      const netMsg =
        "Could not reach authentication server. Please ensure the backend is running at http://localhost:8000.";
      setError(netMsg);
      throw new Error(netMsg);
    }

    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const msg = data.detail || "Login failed";
      setError(msg);
      throw new Error(msg);
    }

    const data = await response.json();
    setAccessToken(data.access_token);
    await loadCurrentUser();
    return true;
  };

  const signup = async (email, password) => {
    setError(null);
    let response;
    try {
      response = await fetch(`${API_BASE}/api/auth/signup`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ email, password }),
      });
    } catch {
      const netMsg =
        "Could not reach authentication server. Please ensure the backend is running at http://localhost:8000.";
      setError(netMsg);
      throw new Error(netMsg);
    }

    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const detail = Array.isArray(data.detail)
        ? data.detail.map((d) => d.msg).join(" ")
        : data.detail;
      const msg = detail || "Signup failed";
      setError(msg);
      throw new Error(msg);
    }

    await login(email, password);
    return true;
  };

  const logout = async () => {
    try {
      await fetch(`${API_BASE}/api/auth/logout`, {
        method: "POST",
        credentials: "include",
        headers: {
          "X-Requested-With": "XMLHttpRequest",
        },
      });
    } catch {
      // Ignore network errors on logout and still clear memory state
    } finally {
      clearLocalSession();
    }
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        loading,
        error,
        login,
        signup,
        logout,
        setError,
        refreshAccessToken,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => useContext(AuthContext);
