import React from "react";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { ToastProvider } from "../context/ToastContext";
import WorkspaceView from "../components/WorkspaceView";

function buildSseStream(chunks) {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

describe("Phase 6 Chat Rendering, SSE Streaming & XSS Protection", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("streams SSE answer, strips unsafe HTML/javascript links, and secures external citations", async () => {
    const sseBody = buildSseStream([
      'event: meta\ndata: {"provider_used":"local","is_offline_mode":true}\n\n',
      'event: token\ndata: {"token":"Verified insight [1]. "}\n\n',
      `event: done\ndata: ${JSON.stringify({
        answer:
          'Verified insight [1]. <script>window.__xss=true</script><img src="x" onerror="alert(1)"> [Bad Link](javascript:alert(1)) [Safe Docs](https://docs.example.com)',
        provider_used: "local",
        is_offline_mode: true,
        citations: [
          {
            index: 1,
            doc_id: 99,
            name: "Security Guide",
            source_type: "website",
            source_url: "https://security.example.com/guide",
            page: 2,
            snippet: "Always sanitize untrusted markdown outputs.",
          },
          {
            index: 2,
            doc_id: 100,
            name: "Untrusted Link Source",
            source_type: "website",
            source_url: "javascript:alert(99)",
            snippet: "Unsafe URI scheme.",
          },
        ],
      })}\n\n`,
    ]);

    vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      const target = String(url);
      if (target.endsWith("/api/auth/refresh")) {
        return Promise.resolve(
          new Response(JSON.stringify({ access_token: "test-jwt" }), { status: 200 }),
        );
      }
      if (target.endsWith("/api/auth/me")) {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 1, email: "alice@example.com" }), {
            status: 200,
          }),
        );
      }
      if (target.endsWith("/api/workspaces")) {
        return Promise.resolve(
          new Response(JSON.stringify([{ id: 5, name: "XSS Audit" }]), { status: 200 }),
        );
      }
      if (target.endsWith("/api/chat/5/documents") || target.endsWith("/api/chat/5/history")) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
      }
      if (target.endsWith("/api/chat/5/query/stream")) {
        return Promise.resolve(
          new Response(sseBody, {
            status: 200,
            headers: { "Content-Type": "text/event-stream" },
          }),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    const { container } = render(
      <ToastProvider>
        <AuthProvider>
          <WorkspaceView onBackToHome={vi.fn()} />
        </AuthProvider>
      </ToastProvider>,
    );

    await waitFor(() => {
      expect(screen.getAllByText("XSS Audit").length).toBeGreaterThanOrEqual(1);
    });

    const composer = screen.getByLabelText("Ask a question about your research materials");
    fireEvent.change(composer, { target: { value: "How is markdown sanitized?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => {
      expect(screen.getByText(/Verified insight/i)).toBeInTheDocument();
    });

    // No script injection or inline event handlers
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img[onerror]")).toBeNull();
    expect(window.__xss).toBeUndefined();

    // Offline extractive mode badge shown in response header
    expect(screen.getAllByText("Offline Extractive Mode").length).toBeGreaterThanOrEqual(1);

    // Unsafe javascript: markdown link is neutralized (not rendered as <a>)
    expect(screen.queryByRole("link", { name: "Bad Link" })).toBeNull();

    // Safe https: markdown link has target="_blank" and rel="noopener noreferrer"
    const safeDocLink = screen.getByRole("link", { name: "Safe Docs" });
    expect(safeDocLink).toHaveAttribute("href", "https://docs.example.com");
    expect(safeDocLink).toHaveAttribute("target", "_blank");
    expect(safeDocLink).toHaveAttribute("rel", "noopener noreferrer");

    // Citation card validates scheme cleanly
    const safeCiteLink = screen.getByRole("link", {
      name: /Open external link for Security Guide/i,
    });
    expect(safeCiteLink).toHaveAttribute("href", "https://security.example.com/guide");
    expect(safeCiteLink).toHaveAttribute("rel", "noopener noreferrer");

    expect(
      screen.queryByRole("link", { name: /Open external link for Untrusted Link Source/i }),
    ).toBeNull();
  });
});
