import React, { useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  Cpu,
  Eye,
  EyeOff,
  Key,
  ShieldAlert,
  Trash2,
  X,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { apiClient, getSavedSettings, parseJsonResponse, saveSettings } from "../services/api";
import AccessibleModal from "./AccessibleModal";

const FALLBACK_PROVIDERS = {
  local: ["local"],
  ollama: ["llama3.1", "llama3.2", "mistral", "qwen2.5"],
  gemini: ["gemini-1.5-flash", "gemini-2.0-flash", "gemini-2.5-flash"],
  openai: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
  groq: [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "mixtral-8x7b-32768",
    "gemma2-9b-it",
  ],
};

const PROVIDER_META = {
  local: {
    label: "Local Smart Matcher (Offline Mode)",
    requiresKey: false,
  },
  ollama: {
    label: "Ollama (Server Configured)",
    requiresKey: false,
  },
  gemini: {
    label: "Google Gemini",
    requiresKey: true,
    placeholder: "AIza...",
  },
  openai: {
    label: "OpenAI",
    requiresKey: true,
    placeholder: "sk-...",
  },
  groq: {
    label: "Groq (High-Speed LPU)",
    requiresKey: true,
    placeholder: "gsk_...",
  },
};

const DarkSelect = ({ id, labelId, options, value, onChange, disabled = false }) => {
  const [isOpen, setIsOpen] = useState(false);
  const selectedIndex = Math.max(
    0,
    options.findIndex((opt) => opt.value === value),
  );
  const [activeIndex, setActiveIndex] = useState(selectedIndex);
  const wrapperRef = useRef(null);

  useEffect(() => {
    setActiveIndex(selectedIndex);
  }, [selectedIndex, isOpen]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const handleOutside = (event) => {
      if (wrapperRef.current && !wrapperRef.current.contains(event.target)) {
        setIsOpen(false);
      }
    };
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("focusin", handleOutside);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("focusin", handleOutside);
    };
  }, [isOpen]);

  const currentOption = options[selectedIndex] || options[0];

  const handleSelect = (nextValue) => {
    onChange(nextValue);
    setIsOpen(false);
  };

  const handleKeyDown = (event) => {
    if (disabled || options.length === 0) return;

    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (!isOpen) {
        setIsOpen(true);
      } else {
        setActiveIndex((prev) => (prev + 1) % options.length);
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (!isOpen) {
        setIsOpen(true);
      } else {
        setActiveIndex((prev) => (prev - 1 + options.length) % options.length);
      }
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (!isOpen) {
        setIsOpen(true);
      } else {
        const chosen = options[activeIndex];
        if (chosen) handleSelect(chosen.value);
      }
    } else if (event.key === "Escape" && isOpen) {
      event.preventDefault();
      event.stopPropagation();
      setIsOpen(false);
    } else if (event.key === "Tab" && isOpen) {
      setIsOpen(false);
    }
  };

  return (
    <div className="custom-select-wrapper" ref={wrapperRef}>
      <button
        id={id}
        type="button"
        disabled={disabled}
        className={`custom-select-trigger ${isOpen ? "open" : ""}`}
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        aria-labelledby={labelId}
        onClick={() => !disabled && setIsOpen((prev) => !prev)}
        onKeyDown={handleKeyDown}
      >
        <span className="custom-select-value">
          <span>{currentOption?.label ?? ""}</span>
          {currentOption?.badge && (
            <span className={`custom-select-badge ${currentOption.badgeReady ? "ready" : ""}`}>
              {currentOption.badge}
            </span>
          )}
        </span>
        <ChevronDown size={16} className="custom-select-chevron" />
      </button>

      {isOpen && (
        <ul
          className="custom-select-menu"
          role="listbox"
          aria-labelledby={labelId}
          tabIndex={-1}
          onKeyDown={handleKeyDown}
        >
          {options.map((option, idx) => {
            const isSelected = option.value === value;
            const isActive = idx === activeIndex;
            return (
              <li
                key={option.value}
                role="option"
                aria-selected={isSelected}
                className={`custom-select-option ${isSelected ? "selected" : ""} ${
                  isActive ? "active" : ""
                }`}
                onMouseEnter={() => setActiveIndex(idx)}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => handleSelect(option.value)}
              >
                <span>{option.label}</span>
                <span className="custom-select-option-meta">
                  {option.badge && (
                    <span
                      className={`custom-select-badge ${option.badgeReady ? "ready" : ""}`}
                    >
                      {option.badge}
                    </span>
                  )}
                  {isSelected && <Check size={15} className="custom-select-check" />}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
};

const SettingsModal = ({ isOpen, onClose, onSave }) => {
  const { token } = useAuth();
  const { showToast } = useToast();
  const [settings, setSettings] = useState(getSavedSettings);
  const [providerCatalog, setProviderCatalog] = useState(FALLBACK_PROVIDERS);
  const [serverConfigured, setServerConfigured] = useState({});
  const [userKeys, setUserKeys] = useState({});
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [showApiKey, setShowApiKey] = useState(false);
  const [savingKey, setSavingKey] = useState(false);
  const [keyError, setKeyError] = useState("");
  const [isCustomModel, setIsCustomModel] = useState(false);
  const [loadingCatalog, setLoadingCatalog] = useState(false);
  const [catalogError, setCatalogError] = useState("");
  const [saveStatus, setSaveStatus] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    const initial = getSavedSettings();
    setSettings(initial);
    const initialModels = providerCatalog[initial.provider] || ["local"];
    setIsCustomModel(initial.provider !== "local" && !initialModels.includes(initial.model));
    setApiKeyInput("");
    setShowApiKey(false);
    setKeyError("");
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
          setServerConfigured(data.server_configured || {});
          setUserKeys(data.user_keys || {});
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

  const providerMeta = PROVIDER_META[settings.provider] || { label: settings.provider };
  const supportsApiKey = Boolean(providerMeta.requiresKey);
  const savedKeyHint = userKeys[settings.provider] || "";
  const hasServerDefault = Boolean(serverConfigured[settings.provider]);

  const providerOptions = Object.keys(providerCatalog).map((prov) => {
    const meta = PROVIDER_META[prov] || { label: prov, requiresKey: false };
    let badge = "";
    let badgeReady = false;
    if (meta.requiresKey) {
      if (userKeys[prov]) {
        badge = `Key ${userKeys[prov]}`;
        badgeReady = true;
      } else if (serverConfigured[prov]) {
        badge = "Server Key";
        badgeReady = true;
      } else {
        badge = "Add Key";
      }
    }
    return {
      value: prov,
      label: meta.label,
      badge,
      badgeReady,
    };
  });

  const modelOptions = availableModels.map((modelName) => ({
    value: modelName,
    label: modelName,
  }));

  const submitUserApiKey = async (rawKey) => {
    const trimmed = rawKey.trim();
    if (!trimmed) return true;
    if (trimmed.length < 10 || /\s/.test(trimmed)) {
      setKeyError("Enter a valid API key (at least 10 characters, no spaces).");
      return false;
    }

    setSavingKey(true);
    setKeyError("");
    try {
      const res = await apiClient.putJson("/api/settings/api-keys", {
        provider: settings.provider,
        api_key: trimmed,
      });
      const data = await parseJsonResponse(res);
      setUserKeys((prev) => ({
        ...prev,
        [settings.provider]: data?.key_hint || "••••",
      }));
      setApiKeyInput("");
      setShowApiKey(false);
      showToast(`${providerMeta.label} API key saved securely.`, "success");
      return true;
    } catch (err) {
      setKeyError(err?.message || "Could not save API key.");
      return false;
    } finally {
      setSavingKey(false);
    }
  };

  const handleSaveKeyClick = async () => {
    const ok = await submitUserApiKey(apiKeyInput);
    if (ok) {
      const chosenModel = isCustomModel
        ? (settings.model || "").trim() || availableModels[0]
        : selectedModel;
      const cleanSettings = saveSettings({
        provider: settings.provider,
        model: chosenModel,
      });
      setSettings(cleanSettings);
      if (onSave) onSave(cleanSettings);
      setSaveStatus(`${providerMeta.label} active & key saved securely.`);
    }
  };

  const handleRemoveKey = async () => {
    setSavingKey(true);
    setKeyError("");
    try {
      await parseJsonResponse(
        await apiClient.delete(`/api/settings/api-keys/${settings.provider}`),
      );
      setUserKeys((prev) => {
        const next = { ...prev };
        delete next[settings.provider];
        return next;
      });
      setSaveStatus("Saved API key removed.");
      showToast(`${providerMeta.label} API key removed.`, "info");
    } catch (err) {
      setKeyError(err?.message || "Could not remove API key.");
    } finally {
      setSavingKey(false);
    }
  };

  const handleSave = async () => {
    if (supportsApiKey && apiKeyInput.trim()) {
      const keySaved = await submitUserApiKey(apiKeyInput);
      if (!keySaved) return;
    }

    const chosenModel = isCustomModel
      ? (settings.model || "").trim() || availableModels[0]
      : selectedModel;

    const cleanSettings = saveSettings({
      provider: settings.provider,
      model: chosenModel,
    });
    setSettings(cleanSettings);
    if (onSave) onSave(cleanSettings);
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
          <div className="error-alert" role="status" style={{ marginBottom: "4px" }}>
            {catalogError}
          </div>
        )}

        <div className="form-group">
          <label id="provider-label" htmlFor="provider">
            LLM Provider
          </label>
          <DarkSelect
            id="provider"
            labelId="provider-label"
            disabled={loadingCatalog}
            options={providerOptions}
            value={settings.provider}
            onChange={(prov) => {
              const models = providerCatalog[prov] || ["local"];
              setSettings({ provider: prov, model: models[0] });
              setIsCustomModel(false);
              setApiKeyInput("");
              setKeyError("");
              setSaveStatus("");
            }}
          />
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
          <>
            <div className="form-group">
              <div className="flex items-center justify-between">
                <label
                  id="model-select-label"
                  htmlFor={isCustomModel ? "customModelInput" : "modelSelect"}
                >
                  Model Name
                </label>
                <button
                  type="button"
                  className="model-toggle-mode-btn"
                  onClick={() => {
                    if (!isCustomModel) {
                      setIsCustomModel(true);
                    } else {
                      setIsCustomModel(false);
                      setSettings((prev) => ({
                        ...prev,
                        model: availableModels[0],
                      }));
                    }
                  }}
                >
                  {isCustomModel ? "Pick from suggested models" : "+ Enter custom model"}
                </button>
              </div>

              {isCustomModel ? (
                <input
                  id="customModelInput"
                  type="text"
                  autoComplete="off"
                  spellCheck={false}
                  value={settings.model || ""}
                  placeholder="e.g. llama-3.3-70b-versatile, gpt-4o, deepseek-r1..."
                  onChange={(e) => setSettings({ ...settings, model: e.target.value.trim() })}
                />
              ) : (
                <DarkSelect
                  id="modelSelect"
                  labelId="model-select-label"
                  disabled={loadingCatalog}
                  options={modelOptions}
                  value={selectedModel}
                  onChange={(modelName) => setSettings({ ...settings, model: modelName })}
                />
              )}
              <p className="api-key-helper" style={{ marginTop: "2px" }}>
                {isCustomModel
                  ? "Type any valid model ID supported by your provider or API key."
                  : "Select a suggested model or switch to enter a custom model name."}
              </p>
            </div>

            {supportsApiKey ? (
              <div className="api-key-panel">
                <div className="api-key-header">
                  <span className="api-key-title">
                    <Key size={14} className="text-cyan-400" />
                    <label htmlFor="providerApiKey">{providerMeta.label} API Key</label>
                  </span>
                  {savedKeyHint ? (
                    <span className="api-key-status-pill saved">Saved ({savedKeyHint})</span>
                  ) : hasServerDefault ? (
                    <span className="api-key-status-pill server">Server key configured</span>
                  ) : (
                    <span className="api-key-status-pill">No key configured</span>
                  )}
                </div>

                {keyError && (
                  <div className="error-alert" role="alert">
                    {keyError}
                  </div>
                )}

                <div className="api-key-input-row">
                  <div className="api-key-input-wrap form-group" style={{ margin: 0 }}>
                    <input
                      id="providerApiKey"
                      type={showApiKey ? "text" : "password"}
                      autoComplete="off"
                      spellCheck={false}
                      disabled={savingKey}
                      value={apiKeyInput}
                      onChange={(e) => {
                        setApiKeyInput(e.target.value);
                        if (keyError) setKeyError("");
                      }}
                      placeholder={
                        savedKeyHint
                          ? `Replace saved key (${savedKeyHint})...`
                          : providerMeta.placeholder || "Paste your API key..."
                      }
                    />
                    <button
                      type="button"
                      className="api-key-toggle-btn"
                      onClick={() => setShowApiKey((prev) => !prev)}
                      aria-label={showApiKey ? "Hide API key" : "Show API key"}
                    >
                      {showApiKey ? <EyeOff size={15} /> : <Eye size={15} />}
                    </button>
                  </div>

                  <button
                    type="button"
                    className="btn btn-secondary api-key-btn-sm"
                    disabled={savingKey || !apiKeyInput.trim()}
                    onClick={handleSaveKeyClick}
                  >
                    {savingKey ? "Saving..." : savedKeyHint ? "Update Key" : "Save Key"}
                  </button>
                </div>

                <div className="api-key-actions justify-between">
                  <p className="api-key-helper">
                    Keys are encrypted at rest on the server and never saved in browser
                    storage.
                  </p>
                  {savedKeyHint && (
                    <button
                      type="button"
                      className="api-key-remove-btn"
                      disabled={savingKey}
                      onClick={handleRemoveKey}
                    >
                      <Trash2 size={13} />
                      Remove Key
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <p className="api-key-helper">
                Ollama endpoint and credentials are managed securely on the server.
              </p>
            )}
          </>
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
          <button
            type="button"
            className="btn btn-primary"
            disabled={savingKey}
            onClick={handleSave}
          >
            Save Changes
          </button>
        </div>
      </div>
    </AccessibleModal>
  );
};

export default SettingsModal;
