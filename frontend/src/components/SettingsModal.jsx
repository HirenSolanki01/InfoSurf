import React, { useState, useEffect } from "react";
import { X, ShieldAlert, Cpu } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { apiClient, getSavedSettings, parseJsonResponse, saveSettings } from "../services/api";
import AccessibleModal from "./AccessibleModal";

const FALLBACK_PROVIDERS = {
  local: ["local"],
  ollama: ["llama3.1", "llama3.2", "mistral", "qwen2.5"],
  gemini: ["gemini-1.5-flash", "gemini-2.0-flash", "gemini-2.5-flash"],
  openai: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
};

const SettingsModal = ({ isOpen, onClose }) => {
  const { token } = useAuth();
  const { showToast } = useToast();
  const [settings, setSettings] = useState(getSavedSettings);
  const [providerCatalog, setProviderCatalog] = useState(FALLBACK_PROVIDERS);
  const [loadingCatalog, setLoadingCatalog] = useState(false);
  const [catalogError, setCatalogError] = useState("");
  const [saveStatus, setSaveStatus] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    setSettings(getSavedSettings());
    setSaveStatus("");
    setCatalogError("");
    if (!token) return;

    let cancelled = false;
    setLoadingCatalog(true);
    apiClient
      .get("/api/settings/providers")
      .then((res) => parseJsonResponse(res))
      .then((data) => {
        if (!cancelled && data?.providers) {
          setProviderCatalog(data.providers);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setCatalogError("Using default model list (could not reach server catalog).");
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingCatalog(false);
      });

    return () => {
      cancelled = true;
    };
  }, [isOpen, token]);

  const availableModels = providerCatalog[settings.provider] || ["local"];
  const selectedModel = availableModels.includes(settings.model)
    ? settings.model
    : availableModels[0];

  const handleSave = () => {
    const cleanSettings = saveSettings({
      provider: settings.provider,
      model: selectedModel,
    });
    setSettings(cleanSettings);
    setSaveStatus("Settings saved successfully!");
    showToast("AI model preference updated.", "success");
    setTimeout(() => {
      setSaveStatus("");
      onClose();
    }, 600);
  };

  return (
    <AccessibleModal
      isOpen={isOpen}
      onClose={onClose}
      ariaLabelledBy="settings-modal-title"
      overlayClassName="modal-overlay"
      contentClassName="modal-content glassmorphism settings-modal"
    >
      <div className="modal-header">
        <div className="flex items-center gap-2">
          <Cpu className="text-cyan-400" size={20} />
          <h2 id="settings-modal-title">AI Model &amp; Settings</h2>
        </div>
        <button
          type="button"
          className="close-btn"
          onClick={onClose}
          aria-label="Close settings"
        >
          <X size={18} />
        </button>
      </div>

      <div className="modal-body">
        {catalogError && (
          <div className="error-alert" role="status" style={{ marginBottom: "12px" }}>
            {catalogError}
          </div>
        )}

        <div className="form-group">
          <label htmlFor="provider">LLM Provider</label>
          <select
            id="provider"
            disabled={loadingCatalog}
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
              disabled={loadingCatalog}
              value={selectedModel}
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
        <span className="save-status text-cyan-400" role="status">
          {saveStatus}
        </span>
        <div className="flex gap-2">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="btn btn-primary" onClick={handleSave}>
            Save Changes
          </button>
        </div>
      </div>
    </AccessibleModal>
  );
};

export default SettingsModal;
