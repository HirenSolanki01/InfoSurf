import { useState, useEffect, useCallback } from "react";
import { apiClient, getSafeErrorMessage, parseJsonResponse } from "../services/api";
import { useToast } from "../context/ToastContext";

/**
 * Manage workspace listing, auto-initialization, creation, and deletion.
 */
export function useWorkspaces(token) {
  const { showToast } = useToast();
  const [workspaces, setWorkspaces] = useState([]);
  const [activeWorkspace, setActiveWorkspace] = useState(null);
  const [loadingWorkspaces, setLoadingWorkspaces] = useState(false);
  const [creatingWorkspace, setCreatingWorkspace] = useState(false);
  const [workspaceError, setWorkspaceError] = useState("");

  const fetchWorkspaces = useCallback(async () => {
    if (!token) {
      setWorkspaces([]);
      setActiveWorkspace(null);
      return;
    }

    setLoadingWorkspaces(true);
    setWorkspaceError("");
    try {
      let data = await parseJsonResponse(await apiClient.get("/api/workspaces"));
      if (Array.isArray(data) && data.length === 0) {
        const defaultWs = await parseJsonResponse(
          await apiClient.postJson("/api/workspaces", {
            name: "General Research",
          }),
        );
        data = [defaultWs];
      }
      const list = Array.isArray(data) ? data : [];
      setWorkspaces(list);
      if (list.length > 0) {
        setActiveWorkspace((prev) =>
          prev ? list.find((w) => w.id === prev.id) || list[0] : list[0],
        );
      } else {
        setActiveWorkspace(null);
      }
    } catch (err) {
      const msg = getSafeErrorMessage(err?.status, err?.detail, "Could not load workspaces.");
      setWorkspaceError(msg);
      showToast(msg, "error");
    } finally {
      setLoadingWorkspaces(false);
    }
  }, [token, showToast]);

  useEffect(() => {
    fetchWorkspaces();
  }, [fetchWorkspaces]);

  const createWorkspace = useCallback(
    async (name) => {
      const trimmed = (name || "").trim();
      if (!trimmed || creatingWorkspace) return null;

      setCreatingWorkspace(true);
      try {
        const newWs = await parseJsonResponse(
          await apiClient.postJson("/api/workspaces", { name: trimmed }),
        );
        setWorkspaces((prev) => [...prev, newWs]);
        setActiveWorkspace(newWs);
        showToast(`Workspace "${newWs.name}" created.`, "success");
        return newWs;
      } catch (err) {
        const msg = getSafeErrorMessage(
          err?.status,
          err?.detail,
          "Failed to create workspace.",
        );
        showToast(msg, "error");
        return null;
      } finally {
        setCreatingWorkspace(false);
      }
    },
    [creatingWorkspace, showToast],
  );

  const deleteWorkspace = useCallback(
    async (workspaceId) => {
      if (!workspaceId) return false;
      try {
        const res = await apiClient.delete(`/api/workspaces/${workspaceId}`);
        if (!res.ok) await parseJsonResponse(res);
        setWorkspaces((prev) => {
          const filtered = prev.filter((w) => w.id !== workspaceId);
          setActiveWorkspace((curr) =>
            curr?.id === workspaceId ? filtered[0] || null : curr,
          );
          return filtered;
        });
        showToast("Workspace deleted.", "info");
        return true;
      } catch (err) {
        const msg = getSafeErrorMessage(
          err?.status,
          err?.detail,
          "Failed to delete workspace.",
        );
        showToast(msg, "error");
        return false;
      }
    },
    [showToast],
  );

  return {
    workspaces,
    activeWorkspace,
    setActiveWorkspace,
    loadingWorkspaces,
    creatingWorkspace,
    workspaceError,
    refreshWorkspaces: fetchWorkspaces,
    createWorkspace,
    deleteWorkspace,
  };
}
