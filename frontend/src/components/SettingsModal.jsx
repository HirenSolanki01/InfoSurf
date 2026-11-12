import React, { useState, useEffect } from "react";
import { X, ShieldAlert, Cpu } from "lucide-react";
import { API_BASE, useAuth } from "../context/AuthContext";

const FALLBACK_PROVIDERS = {
  local: ["local"],
  ollama: ["llama3.1", "llama3.2", "mistral", "qwen2.5"],
  gemini: ["gemini-1.5-flash", "gemini-2.0-flash", "gemini-2.5-flash"],
  openai: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
};

export const getSavedSettings = () => {
  const defaults = {
    provider: "local",
    model: "local",
  };
  try {
    const saved = localStorage.getItem("infosurf_settings");
    if (!saved) return defaults;
    const parsed = JSON.parse(saved);
    // Strip legacy client-stored secrets/URLs if present from earlier versions.
    const sanitized = {
      provider: parsed.provider || defaults.provider,
      model: parsed.model || defaults.model,
    };
    if ("apiKey" in parsed || "ollamaUrl" in parsed) {
      localStorage.setItem("infosurf_settings", JSON.stringify(sanitized));
    }
    return sanitized;
  } catch {
    return defaults;
  }
};

const SettingsModal = ({ isOpen, onClose }) => {
  const { token } = useAuth();
  const [settings, setSettings] = useState(getSavedSettings);
  const [providerCatalog, setProviderCatalog] = useState(FALLBACK_PROVIDERS);
  const [saveStatus, setSaveStatus] = useState("");

  useEffect(() => {
    if (!isOpen || !token) return;
    let cancelled = false;
    fetch(`${API_BASE}/api/settings/providers`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled && data?.providers) {
          setProviderCatalog(data.providers);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [isOpen, token]);

  if (!isOpen) return null;

  const availableModels = providerCatalog[settings.provider] || ["local"];

  const handleSave = () => {
    const cleanSettings = {
      provider: settings.provider,
      model: availableModels.includes(settings.model) ? settings.model : availableModels[0],
    };
    localStorage.setItem("infosurf_settings", JSON.stringify(cleanSettings));
    setSettings(cleanSettings);
    setSaveStatus("Settings saved successfully!");
    setTimeout(() => {
      setSaveStatus("");
      onClose();
    }, 1200);
  };

  return (
    <div className="modal-overlay">
      <div className="modal-content glassmorphism settings-modal">
        <div className="modal-header">
          <div className="flex items-center gap-2">
            <Cpu className="text-cyan-400" size={20} />
            <h2>AI Model &amp; Settings</h2>
          </div>
          <button className="close-btn" onClick={onClose} aria-label="Close settings">
            <X size={18} />
          </button>
        </div>

        <div className="modal-body">
          <div className="form-group">
            <label htmlFor="provider">LLM Provider</label>
            <select
              id="provider"
              value={settings.provider}
              onChange={(e) => {
                const prov = e.target.value;
                const models = providerCatalog[prov] || ["local"];
                setSettings({ provider: prov, model: models[0] });
              }}
            >
              <option value="local">Local Smart Matcher (Offline Mode)</option>
              <option value="ollama">Ollama (Server Configured)</option>
              <option value="gemini">Google Gemini (Server Configured)</option>
              <option value="openai">OpenAI (Server Configured)</option>
            </select>
          </div>

          {settings.provider === "local" ? (
            <div className="info-box-success flex gap-2">
              <ShieldAlert size={18} className="text-cyan-400 shrink-0" />
              <p>
                <strong>Offline local mode active.</strong> No internet connection or external
                servers are required. Synthesizes answers using keyword-relevance matching over
                indexed files.
              </p>
            </div>
          ) : (
            <div className="form-group">
              <label htmlFor="modelSelect">Allowed Model</label>
              <select
                id="modelSelect"
                value={availableModels.includes(settings.model) ? settings.model : availableModels[0]}
                onChange={(e) => setSettings({ ...settings, model: e.target.value })}
              >
                {availableModels.map((modelName) => (
                  <option key={modelName} value={modelName}>
                    {modelName}
                  </option>
                ))}
              </select>
              <p style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "6px" }}>
                Provider credentials and endpoints are managed securely on the server.
              </p>
            </div>
          )}
        </div>

        <div className="modal-footer flex items-center justify-between">
          <span className="save-status text-cyan-400">{saveStatus}</span>
          <div className="flex gap-2">
            <button className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button className="btn btn-primary" onClick={handleSave}>
              Save Changes
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export default SettingsModal;
