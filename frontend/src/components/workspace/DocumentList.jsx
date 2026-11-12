import React, { useState, useEffect } from "react";
import {
  FileText,
  Globe,
  RefreshCw,
  Search,
  Trash2,
  Copy,
  Check,
  ExternalLink,
} from "lucide-react";
import AccessibleModal from "../AccessibleModal";
import { apiClient, isSafeExternalUrl, parseJsonResponse } from "../../services/api";
import { GithubIcon, YoutubeIcon } from "./Icons";

export const DocumentInspectorModal = ({ doc, workspaceId, token, isOpen, onClose }) => {
  const [copied, setCopied] = useState(false);
  const [text, setText] = useState("");
  const [totalChars, setTotalChars] = useState(0);
  const [truncated, setTruncated] = useState(false);
  const [loadingContent, setLoadingContent] = useState(false);
  const [contentError, setContentError] = useState("");

  useEffect(() => {
    if (!isOpen || !doc || !workspaceId || !token) return undefined;
    let cancelled = false;
    setLoadingContent(true);
    setContentError("");
    setText("");

    apiClient
      .get(`/api/chat/${workspaceId}/documents/${doc.id}/content?offset=0&limit=5000`)
      .then((res) => parseJsonResponse(res))
      .then((data) => {
        if (!cancelled && data) {
          setText(data.content || "");
          setTotalChars(data.total_chars || 0);
          setTruncated(Boolean(data.truncated));
        }
      })
      .catch(() => {
        if (!cancelled) setContentError("Unable to load document text preview.");
      })
      .finally(() => {
        if (!cancelled) setLoadingContent(false);
      });

    return () => {
      cancelled = true;
    };
  }, [isOpen, doc, workspaceId, token]);

  const charCount = totalChars || text.length;
  const wordCount = text.trim() ? text.trim().split(/\s+/).length : 0;

  const handleCopy = () => {
    if (!text) return;
    navigator.clipboard?.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <AccessibleModal
      isOpen={Boolean(isOpen && doc)}
      onClose={onClose}
      ariaLabelledBy="doc-inspector-title"
      overlayClassName="modal-overlay"
      contentClassName="modal-content doc-inspector-card"
    >
      {doc && (
        <>
          <div className="modal-header">
            <div className="flex items-center gap-2" style={{ minWidth: 0, flex: 1 }}>
              <FileText size={18} className="text-cyan-400 shrink-0" />
              <span
                id="doc-inspector-title"
                style={{
                  fontSize: "1rem",
                  fontWeight: "700",
                  color: "#fff",
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                {doc.name}
              </span>
            </div>
            <button
              type="button"
              className="icon-btn"
              onClick={onClose}
              aria-label="Close document inspector"
            >
              &times;
            </button>
          </div>
          <div className="modal-body" style={{ overflowY: "auto", maxHeight: "65vh" }}>
            <div
              className="flex items-center justify-between"
              style={{
                background: "rgba(255, 255, 255, 0.03)",
                padding: "8px 12px",
                borderRadius: "var(--radius-sm)",
                border: "1px solid var(--border-subtle)",
              }}
            >
              <div
                className="flex items-center gap-3 text-xs"
                style={{ fontFamily: "var(--font-mono)", color: "var(--text-muted)" }}
              >
                <span
                  style={{
                    color: "var(--accent-cyan)",
                    textTransform: "uppercase",
                    fontWeight: "600",
                  }}
                >
                  {doc.source_type}
                </span>
                <span>·</span>
                <span>
                  Status:{" "}
                  <strong
                    style={{
                      color:
                        doc.status === "ready" || doc.status === "active"
                          ? "var(--accent-emerald)"
                          : doc.status === "failed"
                            ? "#f87171"
                            : "var(--accent-amber)",
                    }}
                  >
                    {doc.status}
                  </strong>
                </span>
                <span>·</span>
                <span>
                  {charCount.toLocaleString()} chars ({wordCount.toLocaleString()} words)
                </span>
              </div>

              {text && (
                <button
                  type="button"
                  className="icon-btn flex items-center gap-1 text-xs"
                  onClick={handleCopy}
                  title="Copy full text"
                >
                  {copied ? (
                    <Check size={12} className="text-emerald-400" />
                  ) : (
                    <Copy size={12} />
                  )}
                  <span>{copied ? "Copied" : "Copy"}</span>
                </button>
              )}
            </div>

            {doc.source_url && isSafeExternalUrl(doc.source_url) && (
              <div style={{ fontSize: "0.82rem", wordBreak: "break-all" }}>
                <a
                  href={doc.source_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex items-center gap-1 text-cyan-400"
                >
                  <ExternalLink size={12} /> {doc.source_url}
                </a>
              </div>
            )}

            <div>
              <div
                className="flex items-center justify-between"
                style={{ marginBottom: "6px" }}
              >
                <span
                  style={{
                    fontSize: "0.75rem",
                    fontFamily: "var(--font-mono)",
                    color: "var(--text-muted)",
                    textTransform: "uppercase",
                  }}
                >
                  Extracted Text Preview
                </span>
                <span
                  style={{
                    fontSize: "0.72rem",
                    color: "var(--text-muted)",
                    fontFamily: "var(--font-mono)",
                  }}
                >
                  {truncated ? "Showing first 5,000 characters" : "Full document text"}
                </span>
              </div>

              <div
                style={{
                  background: "#07080B",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "var(--radius-sm)",
                  padding: "14px",
                  fontSize: "0.85rem",
                  lineHeight: "1.6",
                  color: "var(--text-secondary)",
                  whiteSpace: "pre-wrap",
                  maxHeight: "400px",
                  overflowY: "auto",
                  fontFamily:
                    doc.source_type === "github" ? "var(--font-mono)" : "var(--font-sans)",
                }}
              >
                {loadingContent
                  ? "Loading document text..."
                  : contentError
                    ? contentError
                    : text
                      ? truncated
                        ? `${text}\n\n[... truncated preview for display ...]`
                        : text
                      : "No text content was parsed from this source."}
              </div>
            </div>
          </div>
          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Close Inspector
            </button>
          </div>
        </>
      )}
    </AccessibleModal>
  );
};

const DocumentList = ({
  documents,
  totalDocumentsCount,
  loadingDocs,
  docsError,
  retryingDocId,
  deletingDocId,
  onInspectDoc,
  onRetryDoc,
  onRequestDeleteDoc,
  onRefreshDocs,
}) => {
  if (loadingDocs && totalDocumentsCount === 0) {
    return (
      <div
        role="status"
        style={{
          padding: "20px 12px",
          textAlign: "center",
          color: "var(--text-muted)",
          fontSize: "0.82rem",
        }}
      >
        Loading workspace sources...
      </div>
    );
  }

  if (docsError && totalDocumentsCount === 0) {
    return (
      <div style={{ padding: "16px 12px", textAlign: "center" }}>
        <p style={{ color: "#f87171", fontSize: "0.82rem", marginBottom: "8px" }}>
          {docsError}
        </p>
        {onRefreshDocs && (
          <button type="button" className="btn btn-secondary" onClick={onRefreshDocs}>
            Retry Loading
          </button>
        )}
      </div>
    );
  }

  if (totalDocumentsCount === 0) {
    return (
      <div
        style={{
          padding: "24px 12px",
          textAlign: "center",
          color: "var(--text-muted)",
          fontSize: "0.82rem",
        }}
      >
        No sources indexed yet. Add a PDF or link above.
      </div>
    );
  }

  if (documents.length === 0) {
    return (
      <div
        style={{
          padding: "20px 12px",
          textAlign: "center",
          color: "var(--text-muted)",
          fontSize: "0.82rem",
        }}
      >
        No sources match this filter.
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "8px" }} role="list">
      {documents.map((doc) => {
        const IconComponent =
          {
            pdf: FileText,
            website: Globe,
            github: GithubIcon,
            youtube: YoutubeIcon,
          }[doc.source_type] || FileText;

        const isRetrying = retryingDocId === doc.id;
        const isDeleting = deletingDocId === doc.id;

        return (
          <div key={doc.id} role="listitem" className="source-item-card">
            <button
              type="button"
              onClick={() => onInspectDoc(doc)}
              style={{
                minWidth: 0,
                flex: 1,
                cursor: "pointer",
                background: "transparent",
                border: "none",
                textAlign: "left",
                padding: 0,
              }}
            >
              <div className="flex items-center gap-2" style={{ marginBottom: "4px" }}>
                <IconComponent size={14} className="text-cyan-400 shrink-0" />
                <span
                  style={{
                    fontSize: "0.85rem",
                    fontWeight: "600",
                    color: "#fff",
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    display: "block",
                  }}
                  title={doc.name}
                >
                  {doc.name}
                </span>
              </div>
              <div className="flex items-center gap-2" style={{ flexWrap: "wrap" }}>
                <span className={`doc-status-badge doc-status-${doc.status}`}>
                  {doc.status === "processing" ? (
                    <RefreshCw size={10} className="animate-spin" />
                  ) : (
                    <span className="status-dot-pulse" style={{ width: 5, height: 5 }} />
                  )}
                  {doc.status}
                </span>
                <span style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                  {doc.source_type}
                </span>
                {doc.status === "failed" && doc.error_code && (
                  <span
                    style={{
                      fontSize: "0.7rem",
                      color: "#f87171",
                      fontFamily: "var(--font-mono)",
                    }}
                  >
                    ({doc.error_code})
                  </span>
                )}
              </div>
            </button>

            <div className="flex items-center gap-1">
              {doc.status === "failed" && (
                <button
                  type="button"
                  className="doc-retry-btn"
                  onClick={() => onRetryDoc(doc.id)}
                  disabled={isRetrying || isDeleting}
                  title="Retry ingestion"
                  aria-label={`Retry ingestion for ${doc.name}`}
                >
                  <RefreshCw size={11} className={isRetrying ? "animate-spin" : ""} />
                  <span>Retry</span>
                </button>
              )}
              <button
                type="button"
                className="icon-btn"
                style={{ padding: "4px" }}
                onClick={() => onInspectDoc(doc)}
                title="Inspect parsed text"
                aria-label={`Inspect ${doc.name}`}
              >
                <Search size={13} />
              </button>
              <button
                type="button"
                className="icon-btn"
                style={{ padding: "4px" }}
                onClick={() => onRequestDeleteDoc(doc)}
                disabled={isDeleting}
                title="Delete source"
                aria-label={`Delete ${doc.name}`}
              >
                <Trash2 size={13} />
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
};

export default DocumentList;
