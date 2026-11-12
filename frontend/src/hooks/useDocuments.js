import { useState, useEffect, useCallback } from "react";
import {
  apiClient,
  getSafeErrorMessage,
  parseJsonResponse,
  validatePdfFile,
  validateSourceUrl,
} from "../services/api";
import { useToast } from "../context/ToastContext";

/**
 * Manage workspace documents: listing, async status polling, PDF upload,
 * URL import, retry on failure, and deletion.
 */
export function useDocuments(workspaceId, token) {
  const { showToast } = useToast();
  const [documents, setDocuments] = useState([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [docsError, setDocsError] = useState("");
  const [isUploading, setIsUploading] = useState(false);
  const [importLoading, setImportLoading] = useState(false);
  const [retryingDocId, setRetryingDocId] = useState(null);
  const [deletingDocId, setDeletingDocId] = useState(null);

  const fetchDocuments = useCallback(
    async ({ silent = false } = {}) => {
      if (!token || !workspaceId) {
        setDocuments([]);
        return;
      }
      if (!silent) {
        setLoadingDocs(true);
        setDocsError("");
      }
      try {
        const data = await parseJsonResponse(
          await apiClient.get(`/api/chat/${workspaceId}/documents`),
        );
        setDocuments(Array.isArray(data) ? data : []);
      } catch (err) {
        if (!silent) {
          const msg = getSafeErrorMessage(
            err?.status,
            err?.detail,
            "Could not load workspace sources.",
          );
          setDocsError(msg);
          showToast(msg, "error");
        }
      } finally {
        if (!silent) setLoadingDocs(false);
      }
    },
    [workspaceId, token, showToast],
  );

  useEffect(() => {
    fetchDocuments();
  }, [fetchDocuments]);

  // Poll every 2 seconds while any document is processing.
  useEffect(() => {
    if (!workspaceId || !token) return undefined;
    const hasProcessing = documents.some((doc) => doc.status === "processing");
    if (!hasProcessing) return undefined;

    const timer = setInterval(() => {
      fetchDocuments({ silent: true });
    }, 2000);
    return () => clearInterval(timer);
  }, [workspaceId, token, documents, fetchDocuments]);

  const uploadPdf = useCallback(
    async (file) => {
      if (!file || !workspaceId || isUploading) return null;

      const validationError = validatePdfFile(file);
      if (validationError) {
        showToast(validationError, "error");
        return null;
      }

      setIsUploading(true);
      const formData = new FormData();
      formData.append("file", file);

      try {
        const doc = await parseJsonResponse(
          await apiClient.postForm(`/api/chat/${workspaceId}/upload`, formData),
        );
        setDocuments((prev) => [...prev.filter((d) => d.id !== doc.id), doc]);
        showToast(`"${doc.name}" queued for indexing.`, "success");
        return doc;
      } catch (err) {
        const msg = getSafeErrorMessage(
          err?.status,
          err?.detail,
          "Failed to upload PDF document.",
        );
        showToast(msg, "error");
        return null;
      } finally {
        setIsUploading(false);
      }
    },
    [workspaceId, isUploading, showToast],
  );

  const importLink = useCallback(
    async (sourceType, rawUrl) => {
      if (!workspaceId || importLoading) return false;

      const validation = validateSourceUrl(sourceType, rawUrl);
      if (validation.error) {
        showToast(validation.error, "error");
        return false;
      }

      setImportLoading(true);
      try {
        const addedDocs = await parseJsonResponse(
          await apiClient.postJson(`/api/chat/${workspaceId}/add-link`, {
            source_type: sourceType,
            url: validation.normalized,
          }),
        );
        const docsList = Array.isArray(addedDocs) ? addedDocs : [];
        const addedIds = new Set(docsList.map((d) => d.id));
        setDocuments((prev) => [...prev.filter((d) => !addedIds.has(d.id)), ...docsList]);
        showToast("Source link queued for indexing.", "success");
        return true;
      } catch (err) {
        const msg = getSafeErrorMessage(err?.status, err?.detail, "Failed to import link.");
        showToast(msg, "error");
        return false;
      } finally {
        setImportLoading(false);
      }
    },
    [workspaceId, importLoading, showToast],
  );

  const retryDocument = useCallback(
    async (docId) => {
      if (!workspaceId || !docId || retryingDocId === docId) return null;
      setRetryingDocId(docId);
      try {
        const updated = await parseJsonResponse(
          await apiClient.postJson(`/api/chat/${workspaceId}/documents/${docId}/retry`, {}),
        );
        setDocuments((prev) => prev.map((d) => (d.id === updated.id ? updated : d)));
        showToast("Document re-queued for indexing.", "info");
        return updated;
      } catch (err) {
        const msg = getSafeErrorMessage(
          err?.status,
          err?.detail,
          "Could not retry ingestion for this document.",
        );
        showToast(msg, "error");
        return null;
      } finally {
        setRetryingDocId(null);
      }
    },
    [workspaceId, retryingDocId, showToast],
  );

  const deleteDocument = useCallback(
    async (docId) => {
      if (!workspaceId || !docId || deletingDocId === docId) return false;
      setDeletingDocId(docId);
      try {
        const res = await apiClient.delete(`/api/chat/${workspaceId}/documents/${docId}`);
        if (!res.ok) await parseJsonResponse(res);
        setDocuments((prev) => prev.filter((d) => d.id !== docId));
        showToast("Source removed.", "info");
        return true;
      } catch (err) {
        const msg = getSafeErrorMessage(err?.status, err?.detail, "Failed to remove source.");
        showToast(msg, "error");
        return false;
      } finally {
        setDeletingDocId(null);
      }
    },
    [workspaceId, deletingDocId, showToast],
  );

  return {
    documents,
    loadingDocs,
    docsError,
    isUploading,
    importLoading,
    retryingDocId,
    deletingDocId,
    refreshDocuments: fetchDocuments,
    uploadPdf,
    importLink,
    retryDocument,
    deleteDocument,
  };
}
