import React from "react";
import {
  Sparkles,
  ShieldAlert,
  BookOpen,
  Layers,
  Terminal,
  RefreshCw,
  Paperclip,
  Globe,
  Send,
} from "lucide-react";
import MessageBubble from "./MessageBubble";

const STARTER_PROMPTS = [
  {
    title: "Summarize Documents",
    subtitle: "Extract core methodology, findings, and key takeaways.",
    prompt:
      "Summarize the main methodology, datasets, and conclusions from the indexed documents.",
    icon: BookOpen,
    iconClass: "text-cyan-400",
  },
  {
    title: "Comparative Analysis",
    subtitle: "Cross-reference insights and compare architectural tradeoffs.",
    prompt: "Compare the key differences and tradeoffs presented across the uploaded sources.",
    icon: Layers,
    iconClass: "text-indigo-400",
  },
  {
    title: "Codebase Extraction",
    subtitle: "Locate API routers, schemas, and implementation logic.",
    prompt: "Explain the system architecture and list all API endpoints in the repository.",
    icon: Terminal,
    iconClass: "text-purple-400",
  },
  {
    title: "Citation Discovery",
    subtitle: "Trace factual claims back to supporting citations.",
    prompt: "What are the most cited claims and evidence in these sources?",
    icon: ShieldAlert,
    iconClass: "text-emerald-400",
  },
];

const ChatPanel = ({
  activeWorkspace,
  documentsCount,
  messages,
  loadingHistory,
  historyError,
  isChatSending,
  chatInput,
  onChatInputChange,
  onSendMessage,
  onAttachPdfClick,
  onOpenImportModal,
  onCitationClick,
  onRetryHistory,
  messagesEndRef,
}) => {
  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!isChatSending && chatInput.trim()) {
        onSendMessage(chatInput);
      }
    }
  };

  return (
    <main className="workspace-main-pane">
      <div className="research-stream-container">
        <div className="research-stream-content">
          {loadingHistory && messages.length === 0 ? (
            <div className="editorial-empty-state" role="status">
              <RefreshCw className="animate-spin text-cyan-400" size={24} />
              <p style={{ marginTop: "12px", color: "var(--text-secondary)" }}>
                Loading conversation history...
              </p>
            </div>
          ) : historyError && messages.length === 0 ? (
            <div className="editorial-empty-state" role="alert">
              <p style={{ color: "#f87171", marginBottom: "12px" }}>{historyError}</p>
              {onRetryHistory && (
                <button type="button" className="btn btn-secondary" onClick={onRetryHistory}>
                  Retry
                </button>
              )}
            </div>
          ) : messages.length === 0 ? (
            <div className="editorial-empty-state">
              <div className="editorial-empty-icon">
                <Sparkles size={28} />
              </div>
              <h2
                style={{
                  fontSize: "2rem",
                  fontWeight: "800",
                  color: "#ffffff",
                  letterSpacing: "-0.03em",
                  marginBottom: "12px",
                }}
              >
                What are you researching today?
              </h2>
              <p
                style={{
                  fontSize: "1.05rem",
                  color: "var(--text-secondary)",
                  lineHeight: "1.6",
                }}
              >
                Ask natural language questions across all indexed documents, websites,
                repositories, and transcripts in <strong>{activeWorkspace?.name}</strong>.
              </p>

              {documentsCount === 0 && (
                <div
                  className="info-box-success flex items-center gap-3"
                  style={{ marginTop: "24px", textAlign: "left" }}
                >
                  <ShieldAlert size={20} className="text-cyan-400 shrink-0" />
                  <p style={{ margin: 0 }}>
                    <strong>Workspace Ready:</strong> Upload your first PDF or add website
                    links in the right panel to begin semantic vector search.
                  </p>
                </div>
              )}

              <div className="starter-suggestions-grid">
                {STARTER_PROMPTS.map((item) => {
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.title}
                      type="button"
                      className="starter-card"
                      disabled={isChatSending || !activeWorkspace}
                      onClick={() => onSendMessage(item.prompt)}
                    >
                      <div className="flex items-center gap-2">
                        <Icon size={14} className={item.iconClass} />
                        <span
                          style={{
                            fontSize: "0.88rem",
                            fontWeight: "600",
                            color: "#fff",
                          }}
                        >
                          {item.title}
                        </span>
                      </div>
                      <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                        {item.subtitle}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          ) : (
            messages.map((msg) => (
              <MessageBubble key={msg.id} message={msg} onCitationClick={onCitationClick} />
            ))
          )}

          {isChatSending && (
            <div
              className="assistant-response-paper"
              role="status"
              style={{ animation: "pulseGlow 2s infinite" }}
            >
              <div className="flex items-center gap-3">
                <RefreshCw className="animate-spin text-cyan-400 shrink-0" size={18} />
                <div>
                  <div style={{ fontSize: "0.92rem", fontWeight: "600", color: "#fff" }}>
                    Researching knowledge base...
                  </div>
                  <div
                    style={{
                      fontSize: "0.78rem",
                      color: "var(--text-muted)",
                      fontFamily: "var(--font-mono)",
                      marginTop: "2px",
                    }}
                  >
                    Embedding query → Retrieving Qdrant vector hits → Synthesizing cited answer
                  </div>
                </div>
              </div>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>
      </div>

      <div className="workspace-composer-wrapper">
        <div className="research-composer-box">
          <textarea
            aria-label="Ask a question about your research materials"
            className="composer-textarea"
            maxLength={4000}
            placeholder="Ask InfoSurf anything about your research materials..."
            value={chatInput}
            onChange={(e) => onChatInputChange(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={isChatSending}
          />

          <div className="composer-controls-row">
            <div className="flex items-center gap-2">
              <button
                type="button"
                className="btn btn-secondary flex items-center gap-2"
                style={{
                  padding: "6px 12px",
                  fontSize: "0.78rem",
                  borderRadius: "var(--radius-full)",
                }}
                onClick={onAttachPdfClick}
                disabled={!activeWorkspace}
                title="Attach local PDF"
              >
                <Paperclip size={13} /> Attach PDF
              </button>

              <button
                type="button"
                className="btn btn-secondary flex items-center gap-2"
                style={{
                  padding: "6px 12px",
                  fontSize: "0.78rem",
                  borderRadius: "var(--radius-full)",
                }}
                onClick={onOpenImportModal}
                disabled={!activeWorkspace}
                title="Add Web / YouTube / GitHub Link"
              >
                <Globe size={13} /> Add URL Link
              </button>
            </div>

            <div className="flex items-center gap-3">
              <span
                style={{
                  fontSize: "0.74rem",
                  fontFamily: "var(--font-mono)",
                  color: "var(--text-muted)",
                }}
              >
                ↵ Enter to send
              </span>

              <button
                type="button"
                className="btn btn-gradient flex items-center justify-center"
                style={{ width: 38, height: 38, borderRadius: "var(--radius-md)", padding: 0 }}
                onClick={() => onSendMessage(chatInput)}
                disabled={isChatSending || !chatInput.trim() || !activeWorkspace}
                title="Execute research query"
                aria-label="Send message"
              >
                {isChatSending ? (
                  <RefreshCw className="animate-spin" size={16} />
                ) : (
                  <Send size={16} />
                )}
              </button>
            </div>
          </div>
        </div>
      </div>
    </main>
  );
};

export default ChatPanel;
