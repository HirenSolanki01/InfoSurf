import React, { createContext, useState, useEffect, useContext, useCallback } from "react";

export const API_BASE = import.meta.env.VITE_API_URL || "http://localhost:8000";

const AuthContext = createContext(null);

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(null);
  const [token, setToken] = useState(localStorage.getItem("token") || null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const clearLocalSession = useCallback(() => {
    localStorage.removeItem("token");
    setToken(null);
    setUser(null);
    setError(null);
  }, []);

  const refreshAccessToken = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/api/auth/refresh`, {
        method: "POST",
        credentials: "include",
        headers: {
          "X-Requested-With": "XMLHttpRequest",
        },
      });
      if (!response.ok) {
        return null;
      }
      const data = await response.json();
      if (data.access_token) {
        localStorage.setItem("token", data.access_token);
        setToken(data.access_token);
        return data.access_token;
      }
      return null;
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    const fetchUser = async () => {
      let activeToken = token;
      if (!activeToken) {
        activeToken = await refreshAccessToken();
        if (!activeToken) {
          setLoading(false);
          return;
        }
      }

      try {
        let response = await fetch(`${API_BASE}/api/auth/me`, {
          headers: {
            Authorization: `Bearer ${activeToken}`,
          },
        });

        if (response.status === 401) {
          const refreshed = await refreshAccessToken();
          if (refreshed) {
            response = await fetch(`${API_BASE}/api/auth/me`, {
              headers: {
                Authorization: `Bearer ${refreshed}`,
              },
            });
          }
        }

        if (response.ok) {
          const userData = await response.json();
          setUser(userData);
        } else {
          clearLocalSession();
        }
      } catch (err) {
        console.error("Failed to load user:", err);
      } finally {
        setLoading(false);
      }
    };

    fetchUser();
  }, [token, refreshAccessToken, clearLocalSession]);

  const login = async (email, password) => {
    setError(null);
    try {
      const response = await fetch(`${API_BASE}/api/auth/login`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ email, password }),
      });

      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || "Login failed");
      }

      const data = await response.json();
      localStorage.setItem("token", data.access_token);
      setToken(data.access_token);
      return true;
    } catch (err) {
      setError(err.message);
      throw err;
    }
  };

  const signup = async (email, password) => {
    setError(null);
    try {
      const response = await fetch(`${API_BASE}/api/auth/signup`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ email, password }),
      });

      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        const detail = Array.isArray(data.detail)
          ? data.detail.map((d) => d.msg).join(" ")
          : data.detail;
        throw new Error(detail || "Signup failed");
      }

      await login(email, password);
      return true;
    } catch (err) {
      setError(err.message);
      throw err;
    }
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
      // Ignore network errors on logout and still clear local state
    } finally {
      clearLocalSession();
    }
  };

  return (
    <AuthContext.Provider
      value={{ user, token, loading, error, login, signup, logout, setError, refreshAccessToken }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => useContext(AuthContext);
