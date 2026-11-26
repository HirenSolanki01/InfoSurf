import { useState, useEffect, useCallback } from "react";
import {
  apiClient,
  getSafeErrorMessage,
  getSavedSettings,
  parseJsonResponse,
} from "../services/api";
import { useToast } from "../context/ToastContext";

function parseCitations(rawCitations) {
  if (!rawCitations) return [];
  if (Array.isArray(rawCitations)) return rawCitations;
  try {
    const parsed = JSON.parse(rawCitations);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

/**
 * Manage workspace chat history and SSE/JSON research query streaming.
 */
export function useChat(workspaceId, token) {
  const { showToast } = useToast();
  const [messages, setMessages] = useState([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [isChatSending, setIsChatSending] = useState(false);

  const fetchHistory = useCallback(async () => {
    if (!token || !workspaceId) {
      setMessages([]);
      return;
    }

    setLoadingHistory(true);
    setHistoryError("");
    try {
      const historyData = await parseJsonResponse(
        await apiClient.get(`/api/chat/${workspaceId}/history`),
      );
      const formatted = Array.isArray(historyData)
        ? historyData.map((msg) => ({
            ...msg,
            citations: parseCitations(msg.citations),
          }))
        : [];
      setMessages(formatted);
    } catch (err) {
      const msg = getSafeErrorMessage(
        err?.status,
        err?.detail,
        "Could not load chat history.",
      );
      setHistoryError(msg);
      showToast(msg, "error");
    } finally {
      setLoadingHistory(false);
    }
  }, [workspaceId, token, showToast]);

  useEffect(() => {
    fetchHistory();
  }, [fetchHistory]);

  const sendMessage = useCallback(
    async (queryText) => {
      const trimmed = (queryText || "").trim();
      if (!trimmed || !workspaceId || isChatSending) return false;

      if (trimmed.length > 4000) {
        showToast("Question exceeds the 4,000 character limit.", "error");
        return false;
      }

      setIsChatSending(true);
      const activeSettings = getSavedSettings();
      const userMsgId = Date.now();
      const assistantMsgId = userMsgId + 1;

      const tempUserMsg = {
        id: userMsgId,
        role: "user",
        content: trimmed,
        created_at: new Date().toISOString(),
      };
      const streamingAssistantMsg = {
        id: assistantMsgId,
        role: "assistant",
        content: "",
        citations: [],
        provider_used: activeSettings.provider,
        is_offline_mode: activeSettings.provider === "local",
        streaming: true,
        created_at: new Date().toISOString(),
      };

      setMessages((prev) => [...prev, tempUserMsg, streamingAssistantMsg]);

      const removePlaceholder = () => {
        setMessages((prev) => prev.filter((m) => m.id !== assistantMsgId));
      };

      try {
        const res = await apiClient.stream(`/api/chat/${workspaceId}/query/stream`, {
          message: trimmed,
          provider: activeSettings.provider,
          model: activeSettings.model,
        });

        const contentType = res.headers.get("content-type") || "";
        if (!contentType.includes("text/event-stream") || !res.body) {
          const responseData = await res.json().catch(() => ({}));
          if (!res.ok) {
            removePlaceholder();
            const msg = getSafeErrorMessage(
              res.status,
              responseData?.detail,
              "Error communicating with knowledge engine.",
            );
            showToast(msg, "error");
            return false;
          }
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantMsgId
                ? {
                    ...m,
                    content: responseData.answer || "",
                    citations: responseData.citations || [],
                    provider_used: responseData.provider_used || m.provider_used,
                    is_offline_mode: Boolean(responseData.is_offline_mode),
                    streaming: false,
                  }
                : m,
            ),
          );
          return true;
        }

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let streamError = null;

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });

          const frames = buffer.split("\n\n");
          buffer = frames.pop() || "";

          for (const frame of frames) {
            if (!frame.trim()) continue;
            let eventName = "message";
            const dataLines = [];
            for (const line of frame.split("\n")) {
              if (line.startsWith("event:")) {
                eventName = line.slice(6).trim();
              } else if (line.startsWith("data:")) {
                dataLines.push(line.slice(5).trim());
              }
            }
            if (!dataLines.length) continue;

            let payload;
            try {
              payload = JSON.parse(dataLines.join("\n"));
            } catch {
              continue;
            }

            if (eventName === "meta") {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId
                    ? {
                        ...m,
                        provider_used: payload.provider_used ?? m.provider_used,
                        is_offline_mode: Boolean(payload.is_offline_mode),
                      }
                    : m,
                ),
              );
            } else if (eventName === "token" && payload.token) {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId ? { ...m, content: m.content + payload.token } : m,
                ),
              );
            } else if (eventName === "done") {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId
                    ? {
                        ...m,
                        content: payload.answer ?? m.content,
                        citations: Array.isArray(payload.citations) ? payload.citations : [],
                        provider_used: payload.provider_used ?? m.provider_used,
                        is_offline_mode: Boolean(payload.is_offline_mode),
                        streaming: false,
                      }
                    : m,
                ),
              );
            } else if (eventName === "error") {
              streamError =
                payload.detail || "The selected AI provider is currently unavailable.";
            }
          }
        }

        if (streamError) {
          removePlaceholder();
          showToast(streamError, "error");
          return false;
        }

        setMessages((prev) =>
          prev.map((m) => (m.id === assistantMsgId ? { ...m, streaming: false } : m)),
        );
        return true;
      } catch (err) {
        removePlaceholder();
        const msg = getSafeErrorMessage(
          err?.status,
          err?.detail,
          "Error communicating with knowledge engine.",
        );
        showToast(msg, "error");
        return false;
      } finally {
        setIsChatSending(false);
      }
    },
    [workspaceId, isChatSending, showToast],
  );

  return {
    messages,
    loadingHistory,
    historyError,
    isChatSending,
    refreshHistory: fetchHistory,
    sendMessage,
  };
}
