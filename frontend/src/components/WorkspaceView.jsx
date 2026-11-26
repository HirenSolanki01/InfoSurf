import React, { useState, useEffect, useRef } from "react";
import { ArrowLeft, Compass, Cpu, PanelRight, Settings, LogOut } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { getSavedSettings, isSafeExternalUrl } from "../services/api";
import { useWorkspaces } from "../hooks/useWorkspaces";
import { useDocuments } from "../hooks/useDocuments";
import { useChat } from "../hooks/useChat";
import AccessibleModal from "./AccessibleModal";
import SettingsModal from "./SettingsModal";
import Sidebar from "./workspace/Sidebar";
import ChatPanel from "./workspace/ChatPanel";
import SourcePanel, { ImportLinkModal } from "./workspace/SourcePanel";
import { DocumentInspectorModal } from "./workspace/DocumentList";

const CreateWorkspaceModal = ({ isOpen, onClose, onCreate, loading }) => {
  const [name, setName] = useState("");

  useEffect(() => {
    if (isOpen) setName("");
  }, [isOpen]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    const created = await onCreate(name.trim());
    if (created) onClose();
  };

  return (
    <AccessibleModal
      isOpen={isOpen}
      onClose={onClose}
      ariaLabelledBy="create-ws-title"
      overlayClassName="modal-overlay"
      contentClassName="modal-content"
      disableClose={loading}
    >
      <form onSubmit={handleSubmit}>
        <div className="modal-header">
          <h2
            id="create-ws-title"
            style={{ fontSize: "1.1rem", fontWeight: "700", color: "#fff" }}
          >
            Create Research Workspace
          </h2>
          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
            disabled={loading}
            aria-label="Close modal"
          >
            &times;
          </button>
        </div>
        <div className="modal-body">
          <div className="form-group">
            <label htmlFor="create-ws-input">Workspace Name</label>
            <input
              id="create-ws-input"
              type="text"
              required
              maxLength={100}
              disabled={loading}
              placeholder="e.g., Security Hardening Notes"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
        </div>
        <div className="modal-footer">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={onClose}
            disabled={loading}
          >
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={loading || !name.trim()}>
            {loading ? "Creating..." : "Create Workspace"}
          </button>
        </div>
      </form>
    </AccessibleModal>
  );
};

const ConfirmDeleteModal = ({ target, onClose, onConfirm, loading }) => (
  <AccessibleModal
    isOpen={Boolean(target)}
    onClose={onClose}
    ariaLabelledBy="confirm-delete-title"
    overlayClassName="modal-overlay"
    contentClassName="modal-content"
    disableClose={loading}
  >
    {target && (
      <div>
        <div className="modal-header">
          <h2
            id="confirm-delete-title"
            style={{ fontSize: "1.1rem", fontWeight: "700", color: "#fff" }}
          >
            {target.title}
          </h2>
          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
            disabled={loading}
            aria-label="Close confirmation dialog"
          >
            &times;
          </button>
        </div>
        <div className="modal-body">
          <p style={{ color: "var(--text-secondary)", fontSize: "0.92rem", lineHeight: 1.5 }}>
            {target.message}
          </p>
        </div>
        <div className="modal-footer">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={onClose}
            disabled={loading}
          >
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            style={{ background: "#dc2626", borderColor: "#ef4444" }}
            onClick={onConfirm}
            disabled={loading}
          >
            {loading ? "Deleting..." : "Delete"}
          </button>
        </div>
      </div>
    )}
  </AccessibleModal>
);

const WorkspaceView = ({ onBackToHome, initialPrompt = "" }) => {
  const { user, token, logout } = useAuth();

  const [newWorkspaceName, setNewWorkspaceName] = useState("");
  const [workspaceSearch, setWorkspaceSearch] = useState("");
  const [sourceFilter, setSourceFilter] = useState("all");
  const [chatInput, setChatInput] = useState(initialPrompt);

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [contextDrawerOpen, setContextDrawerOpen] = useState(true);

  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [isCreateWsOpen, setIsCreateWsOpen] = useState(false);
  const [isImportOpen, setIsImportOpen] = useState(false);
  const [importType, setImportType] = useState("website");
  const [importUrl, setImportUrl] = useState("");
  const [inspectingDoc, setInspectingDoc] = useState(null);
  const [confirmTarget, setConfirmTarget] = useState(null);
  const [confirmBusy, setConfirmBusy] = useState(false);

  const messagesEndRef = useRef(null);
  const fileInputRef = useRef(null);

  const {
    workspaces,
    activeWorkspace,
    setActiveWorkspace,
    loadingWorkspaces,
    creatingWorkspace,
    workspaceError,
    refreshWorkspaces,
    createWorkspace,
    deleteWorkspace,
  } = useWorkspaces(token);

  const {
    documents,
    loadingDocs,
    docsError,
    isUploading,
    importLoading,
    retryingDocId,
    deletingDocId,
    refreshDocuments,
    uploadPdf,
    importLink,
    retryDocument,
    deleteDocument,
  } = useDocuments(activeWorkspace?.id, token);

  const {
    messages,
    loadingHistory,
    historyError,
    isChatSending,
    refreshHistory,
    sendMessage,
  } = useChat(activeWorkspace?.id, token);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const handleQuickCreateWorkspace = async (e) => {
    e.preventDefault();
    const created = await createWorkspace(newWorkspaceName);
    if (created) setNewWorkspaceName("");
  };

  const handleImportSubmit = async (sourceType, normalizedUrl) => {
    const ok = await importLink(sourceType, normalizedUrl);
    if (ok) {
      setImportUrl("");
      setIsImportOpen(false);
    }
  };

  const handleSendMessage = async (queryText = chatInput) => {
    const trimmed = (queryText || "").trim();
    if (!trimmed || !activeWorkspace || isChatSending) return;
    if (queryText === chatInput) {
      setChatInput("");
    }
    await sendMessage(trimmed);
  };

  const handleCitationClick = (cite) => {
    if (cite?.doc_id) {
      const found = documents.find((d) => d.id === cite.doc_id);
      if (found) {
        setInspectingDoc(found);
        return;
      }
    }
    if (cite && isSafeExternalUrl(cite.source_url)) {
      window.open(cite.source_url, "_blank", "noopener,noreferrer");
    }
  };

  const handleConfirmDelete = async () => {
    if (!confirmTarget || confirmBusy) return;
    setConfirmBusy(true);
    try {
      if (confirmTarget.kind === "workspace") {
        await deleteWorkspace(confirmTarget.id);
      } else if (confirmTarget.kind === "document") {
        await deleteDocument(confirmTarget.id);
      }
      setConfirmTarget(null);
    } finally {
      setConfirmBusy(false);
    }
  };

  const [currentSettings, setCurrentSettings] = useState(getSavedSettings);
  const providerLabel =
    {
      local: "Offline Extractive Mode",
      ollama: `Ollama (${currentSettings.model})`,
      gemini: `Gemini (${currentSettings.model})`,
      openai: `OpenAI (${currentSettings.model})`,
      groq: `Groq (${currentSettings.model})`,
    }[currentSettings.provider] || "Offline Extractive Mode";

  const filteredDocs = documents.filter((doc) => {
    if (sourceFilter === "pdf") return doc.source_type === "pdf";
    if (sourceFilter === "web") {
      return doc.source_type === "website" || doc.source_type === "youtube";
    }
    if (sourceFilter === "github") return doc.source_type === "github";
    return true;
  });

  const visibleWorkspaces = workspaces.filter((ws) =>
    ws.name.toLowerCase().includes(workspaceSearch.toLowerCase()),
  );

  return (
    <div className="workspace-studio">
      <header className="workspace-topbar">
        <div className="workspace-topbar-left">
          <button
            type="button"
            className="btn btn-secondary flex items-center gap-2"
            style={{ padding: "6px 12px", fontSize: "0.82rem" }}
            onClick={onBackToHome}
          >
            <ArrowLeft size={14} /> Back to Website
          </button>

          <div
            className="flex items-center gap-2"
            style={{ borderLeft: "1px solid var(--border-subtle)", paddingLeft: "16px" }}
          >
            <div className="brand-icon-box" style={{ width: 28, height: 28 }}>
              <Compass size={16} />
            </div>
            <span style={{ fontWeight: "700", color: "#fff", fontSize: "1.05rem" }}>
              InfoSurf
            </span>
            <span
              style={{
                fontSize: "0.8rem",
                color: "var(--text-muted)",
                fontFamily: "var(--font-mono)",
              }}
            >
              Studio
            </span>
          </div>
        </div>

        <div className="workspace-topbar-center">
          {activeWorkspace && (
            <div
              className="flex items-center gap-2"
              style={{
                background: "rgba(255, 255, 255, 0.04)",
                border: "1px solid var(--border-subtle)",
                padding: "5px 14px",
                borderRadius: "var(--radius-full)",
              }}
            >
              <Compass size={14} className="text-cyan-400" />
              <span style={{ fontSize: "0.88rem", fontWeight: "600", color: "#fff" }}>
                {activeWorkspace.name}
              </span>
            </div>
          )}
        </div>

        <div className="workspace-topbar-right">
          <button
            type="button"
            className="pill-badge"
            style={{ cursor: "pointer" }}
            onClick={() => setIsSettingsOpen(true)}
            title="Configure AI model engine"
          >
            <Cpu size={12} />
            <span>{providerLabel}</span>
          </button>

          <button
            type="button"
            className={`btn btn-secondary ${contextDrawerOpen ? "active" : ""}`}
            style={{
              padding: "6px 12px",
              fontSize: "0.82rem",
              borderColor: contextDrawerOpen ? "var(--accent-cyan)" : "var(--border-subtle)",
            }}
            onClick={() => setContextDrawerOpen(!contextDrawerOpen)}
            title="Toggle Knowledge Sources Panel"
            aria-expanded={contextDrawerOpen}
          >
            <PanelRight size={14} className={contextDrawerOpen ? "text-cyan-400" : ""} />
            <span>Sources ({documents.length})</span>
          </button>

          <div
            className="flex items-center gap-2"
            style={{ borderLeft: "1px solid var(--border-subtle)", paddingLeft: "12px" }}
          >
            <div className="user-profile" title={user?.email} style={{ maxWidth: "120px" }}>
              <div
                className="message-avatar"
                style={{ width: 26, height: 26, fontSize: "0.75rem" }}
              >
                {user?.email?.charAt(0).toUpperCase() || "U"}
              </div>
              <span style={{ fontSize: "0.82rem" }}>{user?.email}</span>
            </div>

            <button
              type="button"
              className="icon-btn"
              title="Settings"
              aria-label="Open AI settings"
              onClick={() => setIsSettingsOpen(true)}
            >
              <Settings size={16} />
            </button>
            <button
              type="button"
              className="icon-btn"
              title="Sign Out"
              aria-label="Sign out"
              onClick={logout}
            >
              <LogOut size={16} />
            </button>
          </div>
        </div>
      </header>

      <div className="workspace-body">
        <Sidebar
          collapsed={sidebarCollapsed}
          onToggleCollapse={() => setSidebarCollapsed(!sidebarCollapsed)}
          workspaces={workspaces}
          visibleWorkspaces={visibleWorkspaces}
          activeWorkspace={activeWorkspace}
          loadingWorkspaces={loadingWorkspaces}
          workspaceError={workspaceError}
          workspaceSearch={workspaceSearch}
          onSearchChange={setWorkspaceSearch}
          newWorkspaceName={newWorkspaceName}
          onNewWorkspaceNameChange={setNewWorkspaceName}
          creatingWorkspace={creatingWorkspace}
          onSelectWorkspace={setActiveWorkspace}
          onOpenNewWorkspaceModal={() => setIsCreateWsOpen(true)}
          onQuickCreateWorkspace={handleQuickCreateWorkspace}
          onRequestDeleteWorkspace={(ws) =>
            setConfirmTarget({
              kind: "workspace",
              id: ws.id,
              title: "Delete Workspace",
              message: `Delete workspace "${ws.name}" and all indexed vectors? This cannot be undone.`,
            })
          }
          onRetryLoad={refreshWorkspaces}
        />

        <ChatPanel
          activeWorkspace={activeWorkspace}
          documentsCount={documents.length}
          messages={messages}
          loadingHistory={loadingHistory}
          historyError={historyError}
          isChatSending={isChatSending}
          chatInput={chatInput}
          onChatInputChange={setChatInput}
          onSendMessage={handleSendMessage}
          onAttachPdfClick={() => fileInputRef.current?.click()}
          onOpenImportModal={() => setIsImportOpen(true)}
          onCitationClick={handleCitationClick}
          onRetryHistory={refreshHistory}
          messagesEndRef={messagesEndRef}
        />

        <SourcePanel
          isOpen={contextDrawerOpen}
          onClose={() => setContextDrawerOpen(false)}
          documents={documents}
          filteredDocs={filteredDocs}
          sourceFilter={sourceFilter}
          onSourceFilterChange={setSourceFilter}
          loadingDocs={loadingDocs}
          docsError={docsError}
          isUploading={isUploading}
          retryingDocId={retryingDocId}
          deletingDocId={deletingDocId}
          fileInputRef={fileInputRef}
          onPdfFileSelected={uploadPdf}
          onOpenImportModal={() => setIsImportOpen(true)}
          onInspectDoc={setInspectingDoc}
          onRetryDoc={retryDocument}
          onRequestDeleteDoc={(doc) =>
            setConfirmTarget({
              kind: "document",
              id: doc.id,
              title: "Remove Knowledge Source",
              message: `Remove "${doc.name}" and delete its vector embeddings from Qdrant?`,
            })
          }
          onRefreshDocs={() => refreshDocuments()}
        />
      </div>

      <SettingsModal
        isOpen={isSettingsOpen}
        onClose={() => {
          setIsSettingsOpen(false);
          setCurrentSettings(getSavedSettings());
        }}
        onSave={(nextSettings) => setCurrentSettings(nextSettings)}
      />

      <CreateWorkspaceModal
        isOpen={isCreateWsOpen}
        onClose={() => setIsCreateWsOpen(false)}
        onCreate={createWorkspace}
        loading={creatingWorkspace}
      />

      <ImportLinkModal
        isOpen={isImportOpen}
        onClose={() => setIsImportOpen(false)}
        importType={importType}
        setImportType={setImportType}
        url={importUrl}
        setUrl={setImportUrl}
        onImport={handleImportSubmit}
        loading={importLoading}
      />

      <DocumentInspectorModal
        doc={inspectingDoc}
        workspaceId={activeWorkspace?.id}
        token={token}
        isOpen={Boolean(inspectingDoc)}
        onClose={() => setInspectingDoc(null)}
      />

      <ConfirmDeleteModal
        target={confirmTarget}
        onClose={() => setConfirmTarget(null)}
        onConfirm={handleConfirmDelete}
        loading={confirmBusy}
      />
    </div>
  );
};

export default WorkspaceView;
