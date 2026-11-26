const SETTINGS_STORAGE_KEY = "infosurf_settings";
export const MAX_PDF_BYTES = 15 * 1024 * 1024;

export const API_BASE = (import.meta.env.VITE_API_URL || "").replace(/\/+$/, "");

let inMemoryAccessToken = null;
let inFlightRefresh = null;
let tokenChangeHandler = null;
let unauthorizedHandler = null;

export const getAccessToken = () => inMemoryAccessToken;

export const setAccessToken = (nextToken) => {
  inMemoryAccessToken = nextToken || null;
  if (tokenChangeHandler) {
    tokenChangeHandler(inMemoryAccessToken);
  }
};

export const setAuthHandlers = ({ onTokenChange, onUnauthorized }) => {
  tokenChangeHandler = onTokenChange || null;
  unauthorizedHandler = onUnauthorized || null;
};

export const resetApiClientState = () => {
  inMemoryAccessToken = null;
  inFlightRefresh = null;
  tokenChangeHandler = null;
  unauthorizedHandler = null;
};

export const refreshAccessToken = async () => {
  if (inFlightRefresh) {
    return inFlightRefresh;
  }

  inFlightRefresh = (async () => {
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
      const data = await response.json().catch(() => null);
      if (data?.access_token) {
        setAccessToken(data.access_token);
        return data.access_token;
      }
      return null;
    } catch {
      return null;
    } finally {
      inFlightRefresh = null;
    }
  })();

  return inFlightRefresh;
};

export const apiFetch = async (path, options = {}, { skipAuthRetry = false } = {}) => {
  const url = path.startsWith("http") ? path : `${API_BASE}${path}`;
  const buildInit = (tokenOverride = inMemoryAccessToken) => {
    const headers = new Headers(options.headers || {});
    if (tokenOverride && !headers.has("Authorization")) {
      headers.set("Authorization", `Bearer ${tokenOverride}`);
    }
    return {
      ...options,
      credentials: "include",
      headers,
    };
  };

  let response;
  try {
    response = await fetch(url, buildInit());
  } catch (err) {
    if (err instanceof TypeError && err.message.toLowerCase().includes("fetch")) {
      throw new Error(
        "Could not connect to the server (Failed to fetch). Please ensure the backend is running on http://localhost:8000.",
      );
    }
    throw err;
  }

  if (response.status === 401 && !skipAuthRetry) {
    const refreshedToken = await refreshAccessToken();
    if (refreshedToken) {
      try {
        response = await fetch(url, buildInit(refreshedToken));
      } catch (err) {
        if (err instanceof TypeError && err.message.toLowerCase().includes("fetch")) {
          throw new Error(
            "Could not connect to the server (Failed to fetch). Please ensure the backend is running on http://localhost:8000.",
          );
        }
        throw err;
      }
    }
    if (response.status === 401) {
      setAccessToken(null);
      if (unauthorizedHandler) {
        unauthorizedHandler();
      }
    }
  }

  return response;
};

export const parseJsonResponse = async (response) => {
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof payload?.detail === "string" ? payload.detail : "";
    const error = new Error(
      getSafeErrorMessage(response.status, detail, `Request failed (${response.status})`),
    );
    error.status = response.status;
    error.detail = detail;
    throw error;
  }
  return payload;
};

const _jsonFetch = (method, path, payload, options = {}) =>
  apiFetch(path, {
    ...options,
    method,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    body: JSON.stringify(payload),
  });

export const apiClient = {
  get: (path, options = {}) => apiFetch(path, { ...options, method: "GET" }),
  postJson: (path, payload, options = {}) => _jsonFetch("POST", path, payload, options),
  putJson: (path, payload, options = {}) => _jsonFetch("PUT", path, payload, options),
  postForm: (path, formData, options = {}) =>
    apiFetch(path, {
      ...options,
      method: "POST",
      body: formData,
    }),
  delete: (path, options = {}) => apiFetch(path, { ...options, method: "DELETE" }),
  stream: async (path, payload, options = {}) => {
    const response = await apiFetch(path, {
      ...options,
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        ...(options.headers || {}),
      },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      await parseJsonResponse(response);
    }
    return response;
  },
};

export const isSafeExternalUrl = (url) => {
  if (!url || typeof url !== "string") return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
};

export const validatePdfFile = (file) => {
  if (!file) return "Please choose a PDF file to upload.";
  const name = (file.name || "").toLowerCase();
  const isPdfType = !file.type || file.type === "application/pdf";
  if (!name.endsWith(".pdf") || !isPdfType) {
    return "Only PDF files (.pdf) are supported.";
  }
  if (file.size <= 0) {
    return "The selected PDF file is empty.";
  }
  if (file.size > MAX_PDF_BYTES) {
    return "PDF file exceeds the 15 MB upload limit.";
  }
  return null;
};

export const validateSourceUrl = (sourceType, rawUrl) => {
  const trimmed = (rawUrl || "").trim();
  if (!trimmed) {
    return { error: "Please enter a valid source URL.", normalized: null };
  }
  if (trimmed.length > 2048) {
    return { error: "URL is too long (maximum 2048 characters).", normalized: null };
  }

  const hasExplicitScheme = /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed);
  const candidate = hasExplicitScheme ? trimmed : `https://${trimmed}`;
  let parsed;
  try {
    parsed = new URL(candidate);
  } catch {
    return { error: "Please enter a valid http:// or https:// URL.", normalized: null };
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return { error: "Only http:// and https:// URLs are allowed.", normalized: null };
  }
  if (sourceType === "github" && parsed.hostname.toLowerCase() !== "github.com") {
    return {
      error: "GitHub imports require a github.com repository URL.",
      normalized: null,
    };
  }
  if (sourceType === "youtube") {
    const host = parsed.hostname.toLowerCase();
    const isYt =
      host === "youtu.be" || host === "youtube.com" || host.endsWith(".youtube.com");
    if (!isYt) {
      return {
        error: "YouTube imports require a youtube.com or youtu.be URL.",
        normalized: null,
      };
    }
  }
  return { error: null, normalized: parsed.toString() };
};

export const getSafeErrorMessage = (status, detail, fallback) => {
  if (Array.isArray(detail)) {
    const combined = detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
    if (combined.trim()) return combined.trim().slice(0, 220);
  }
  if (status >= 500) {
    return fallback || "A server error occurred. Please try again shortly.";
  }
  if (typeof detail === "string" && detail.trim()) {
    return detail.trim().slice(0, 220);
  }
  return fallback || "Request could not be completed.";
};

export const getSavedSettings = () => {
  const defaults = { provider: "local", model: "local" };
  try {
    const saved = localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (!saved) return defaults;
    const parsed = JSON.parse(saved);
    const provider = parsed?.provider || defaults.provider;
    const model = provider === "local" ? "local" : (parsed?.model || defaults.model);
    const sanitized = {
      provider,
      model,
    };
    if (parsed && ("apiKey" in parsed || "ollamaUrl" in parsed)) {
      localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(sanitized));
    }
    return sanitized;
  } catch {
    return defaults;
  }
};

export const saveSettings = (nextSettings) => {
  const provider = nextSettings?.provider || "local";
  const model = provider === "local" ? "local" : (nextSettings?.model || "local");
  const clean = {
    provider,
    model,
  };
  try {
    localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(clean));
  } catch {
    // Ignore storage quota errors cleanly
  }
  return clean;
};
