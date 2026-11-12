import React, { useState, useEffect } from "react";
import { Paperclip, UploadCloud, Plus, Globe, RefreshCw } from "lucide-react";
import AccessibleModal from "../AccessibleModal";
import { validateSourceUrl } from "../../services/api";
import { GithubIcon, YoutubeIcon } from "./Icons";
import DocumentList from "./DocumentList";

export const ImportLinkModal = ({
  isOpen,
  onClose,
  onImport,
  importType,
  setImportType,
  url,
  setUrl,
  loading,
}) => {
  const [validationError, setValidationError] = useState("");

  useEffect(() => {
    setValidationError("");
  }, [isOpen, importType]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    const result = validateSourceUrl(importType, url);
    if (result.error) {
      setValidationError(result.error);
      return;
    }
    setValidationError("");
    await onImport(importType, result.normalized);
  };

  const getLoadingText = () => {
    if (importType === "website") return "Extracting Web Content...";
    if (importType === "youtube") return "Retrieving Transcript & Metadata...";
    if (importType === "github") return "Indexing Repository Files...";
    return "Indexing Source...";
  };

  return (
    <AccessibleModal
      isOpen={isOpen}
      onClose={onClose}
      ariaLabelledBy="import-link-modal-title"
      overlayClassName="modal-overlay"
      contentClassName="modal-content"
      disableClose={loading}
    >
      <form onSubmit={handleSubmit}>
        <div className="modal-header">
          <h2
            id="import-link-modal-title"
            style={{ fontSize: "1.15rem", fontWeight: "700", color: "#fff" }}
          >
            Add Knowledge Source Link
          </h2>
          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
            disabled={loading}
            aria-label="Close import modal"
          >
            &times;
          </button>
        </div>
        <div className="modal-body">
          <div className="form-group">
            <label>Source Type</label>
            <div className="import-tabs" role="tablist" aria-label="Source type">
              <button
                type="button"
                role="tab"
                aria-selected={importType === "website"}
                className={`import-tab ${importType === "website" ? "active" : ""}`}
                onClick={() => setImportType("website")}
                disabled={loading}
              >
                <Globe size={14} className="mt-1" /> Web URL
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={importType === "youtube"}
                className={`import-tab ${importType === "youtube" ? "active" : ""}`}
                onClick={() => setImportType("youtube")}
                disabled={loading}
              >
                <YoutubeIcon size={14} className="mt-1" /> YouTube Video
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={importType === "github"}
                className={`import-tab ${importType === "github" ? "active" : ""}`}
                onClick={() => setImportType("github")}
                disabled={loading}
              >
                <GithubIcon size={14} className="mt-1" /> GitHub Repo
              </button>
            </div>
          </div>

          <div className="form-group">
            <label htmlFor="modal-url-input">
              {importType === "website"
                ? "Website Article / Documentation URL"
                : importType === "youtube"
                  ? "YouTube Video / Shorts URL"
                  : "Public GitHub Repository URL"}
            </label>
            <input
              id="modal-url-input"
              type="text"
              required
              maxLength={2048}
              disabled={loading}
              placeholder={
                importType === "website"
                  ? "https://example.com/docs"
                  : importType === "youtube"
                    ? "https://www.youtube.com/watch?v=video_id"
                    : "https://github.com/owner/repository"
              }
              value={url}
              onChange={(e) => {
                setUrl(e.target.value);
                if (validationError) setValidationError("");
              }}
            />
          </div>

          {validationError && (
            <div className="error-alert" role="alert">
              {validationError}
            </div>
          )}

          {importType === "website" && (
            <p className="text-xs text-secondary">
              InfoSurf will extract readable content and page titles from standard web pages or
              documentation sites.
            </p>
          )}
          {importType === "youtube" && (
            <p className="text-xs text-secondary">
              Supports all YouTube video, shorts, and live URLs. Captions and metadata will be
              parsed automatically.
            </p>
          )}
          {importType === "github" && (
            <p className="text-xs text-secondary">
              Public repositories: InfoSurf will automatically extract and index code files
              (.py, .js, .ts, .md, etc.).
            </p>
          )}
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
            type="submit"
            className="btn btn-primary flex items-center gap-2"
            disabled={loading || !url.trim()}
          >
            {loading ? (
              <>
                <RefreshCw className="animate-spin" size={16} />
                <span>{getLoadingText()}</span>
              </>
            ) : (
              "Index Source"
            )}
          </button>
        </div>
      </form>
    </AccessibleModal>
  );
};

const SourcePanel = ({
  isOpen,
  onClose,
  documents,
  filteredDocs,
  sourceFilter,
  onSourceFilterChange,
  loadingDocs,
  docsError,
  isUploading,
  retryingDocId,
  deletingDocId,
  fileInputRef,
  onPdfFileSelected,
  onOpenImportModal,
  onInspectDoc,
  onRetryDoc,
  onRequestDeleteDoc,
  onRefreshDocs,
}) => {
  const [isDragging, setIsDragging] = useState(false);

  const handleFileChange = async (e) => {
    const file = e.target.files?.[0];
    if (file) {
      await onPdfFileSelected(file);
    }
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const handleDrop = async (e) => {
    e.preventDefault();
    setIsDragging(false);
    if (isUploading) return;
    const file = e.dataTransfer?.files?.[0];
    if (file) {
      await onPdfFileSelected(file);
    }
  };

  return (
    <aside
      className={`workspace-context-drawer ${isOpen ? "" : "closed"}`}
      aria-label="Knowledge sources panel"
    >
      <div className="context-drawer-header">
        <div className="flex items-center gap-2">
          <Paperclip size={16} className="text-cyan-400" />
          <span style={{ fontSize: "0.95rem", fontWeight: "700", color: "#fff" }}>
            Knowledge Sources
          </span>
          <span className="citation-index" style={{ fontSize: "0.7rem" }}>
            {documents.length}
          </span>
        </div>
        <button
          type="button"
          className="icon-btn"
          onClick={onClose}
          title="Close drawer"
          aria-label="Close knowledge sources drawer"
        >
          &times;
        </button>
      </div>

      <div className="context-drawer-body">
        <div
          role="button"
          tabIndex={isUploading ? -1 : 0}
          aria-disabled={isUploading}
          aria-label="Upload PDF document"
          className={`upload-drag ${isDragging ? "active" : ""}`}
          onClick={() => !isUploading && fileInputRef.current?.click()}
          onKeyDown={(e) => {
            if (!isUploading && (e.key === "Enter" || e.key === " ")) {
              e.preventDefault();
              fileInputRef.current?.click();
            }
          }}
          onDragOver={(e) => {
            e.preventDefault();
            setIsDragging(true);
          }}
          onDragLeave={() => setIsDragging(false)}
          onDrop={handleDrop}
        >
          <UploadCloud size={24} className="text-cyan-400" />
          <p>
            <strong>Upload PDF Document</strong>
          </p>
          <p>Click or drop PDF (max 15 MB)</p>
          {isUploading && (
            <p className="text-cyan-400" role="status">
              Uploading PDF to Qdrant...
            </p>
          )}
          <input
            type="file"
            ref={fileInputRef}
            style={{ display: "none" }}
            accept=".pdf,application/pdf"
            disabled={isUploading}
            onChange={handleFileChange}
            data-testid="pdf-upload-input"
          />
        </div>

        <button
          type="button"
          className="btn btn-secondary flex items-center justify-center gap-2"
          style={{ width: "100%", padding: "10px", fontSize: "0.85rem" }}
          onClick={onOpenImportModal}
        >
          <Plus size={14} /> Add Web / YouTube / GitHub
        </button>

        <div className="source-filters-row" role="tablist" aria-label="Filter sources">
          <button
            type="button"
            role="tab"
            aria-selected={sourceFilter === "all"}
            className={`source-filter-btn ${sourceFilter === "all" ? "active" : ""}`}
            onClick={() => onSourceFilterChange("all")}
          >
            All ({documents.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={sourceFilter === "pdf"}
            className={`source-filter-btn ${sourceFilter === "pdf" ? "active" : ""}`}
            onClick={() => onSourceFilterChange("pdf")}
          >
            PDFs
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={sourceFilter === "web"}
            className={`source-filter-btn ${sourceFilter === "web" ? "active" : ""}`}
            onClick={() => onSourceFilterChange("web")}
          >
            Web/Video
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={sourceFilter === "github"}
            className={`source-filter-btn ${sourceFilter === "github" ? "active" : ""}`}
            onClick={() => onSourceFilterChange("github")}
          >
            Code
          </button>
        </div>

        <DocumentList
          documents={filteredDocs}
          totalDocumentsCount={documents.length}
          loadingDocs={loadingDocs}
          docsError={docsError}
          retryingDocId={retryingDocId}
          deletingDocId={deletingDocId}
          onInspectDoc={onInspectDoc}
          onRetryDoc={onRetryDoc}
          onRequestDeleteDoc={onRequestDeleteDoc}
          onRefreshDocs={onRefreshDocs}
        />
      </div>
    </aside>
  );
};

export default SourcePanel;
