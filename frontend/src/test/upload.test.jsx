import React from "react";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { ToastProvider } from "../context/ToastContext";
import WorkspaceView from "../components/WorkspaceView";

describe("Phase 6 Source Upload, Validation & Ingestion Retry", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("validates PDFs client-side, uploads valid PDFs, polls processing status, and retries failed docs", async () => {
    let docsState = [
      {
        id: 2,
        name: "Broken.pdf",
        source_type: "pdf",
        status: "failed",
        error_code: "parse_error",
      },
    ];
    let docPolls = 0;

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => {
      const target = String(url);
      if (target.endsWith("/api/auth/refresh")) {
        return Promise.resolve(
          new Response(JSON.stringify({ access_token: "test-jwt" }), { status: 200 }),
        );
      }
      if (target.endsWith("/api/auth/me")) {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 1, email: "researcher@example.com" }), {
            status: 200,
          }),
        );
      }
      if (target.endsWith("/api/workspaces")) {
        return Promise.resolve(
          new Response(JSON.stringify([{ id: 10, name: "Security Lab" }]), {
            status: 200,
          }),
        );
      }
      if (target.endsWith("/api/chat/10/history")) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
      }
      if (target.endsWith("/api/chat/10/documents")) {
        docPolls += 1;
        if (docPolls >= 2) {
          docsState = docsState.map((d) => (d.id === 3 ? { ...d, status: "ready" } : d));
        }
        return Promise.resolve(new Response(JSON.stringify(docsState), { status: 200 }));
      }
      if (target.endsWith("/api/chat/10/upload") && init?.method === "POST") {
        const queuedDoc = {
          id: 3,
          name: "paper.pdf",
          source_type: "pdf",
          status: "processing",
        };
        docsState = [...docsState, queuedDoc];
        return Promise.resolve(new Response(JSON.stringify(queuedDoc), { status: 202 }));
      }
      if (target.endsWith("/api/chat/10/documents/2/retry")) {
        const retried = { ...docsState[0], status: "processing", error_code: null };
        docsState = docsState.map((d) => (d.id === 2 ? retried : d));
        return Promise.resolve(new Response(JSON.stringify(retried), { status: 202 }));
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(
      <ToastProvider>
        <AuthProvider>
          <WorkspaceView onBackToHome={vi.fn()} />
        </AuthProvider>
      </ToastProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Broken.pdf")).toBeInTheDocument();
    });
    expect(screen.getByText("failed")).toBeInTheDocument();

    // Retry failed document
    fireEvent.click(screen.getByRole("button", { name: /Retry ingestion for Broken\.pdf/i }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/chat/10/documents/2/retry"),
        expect.objectContaining({ method: "POST" }),
      );
    });

    // Reject non-PDF file client-side without calling /upload
    const input = screen.getByTestId("pdf-upload-input");
    const badFile = new File(["plain"], "notes.txt", { type: "text/plain" });
    fireEvent.change(input, { target: { files: [badFile] } });

    await waitFor(() => {
      expect(screen.getByText("Only PDF files (.pdf) are supported.")).toBeInTheDocument();
    });
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/api/chat/10/upload"))).toBe(
      false,
    );

    // Reject oversized (>15MB) PDF file client-side
    const largePdf = new File(["%PDF"], "huge.pdf", { type: "application/pdf" });
    Object.defineProperty(largePdf, "size", { value: 16 * 1024 * 1024 });
    fireEvent.change(input, { target: { files: [largePdf] } });
    await waitFor(() => {
      expect(screen.getByText("PDF file exceeds the 15 MB upload limit.")).toBeInTheDocument();
    });

    // Valid PDF upload triggers POST /upload, shows processing, then polls -> ready
    const validPdf = new File(["%PDF-1.4 content"], "paper.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(input, { target: { files: [validPdf] } });

    await waitFor(() => {
      expect(screen.getByText("paper.pdf")).toBeInTheDocument();
    });
    expect(screen.getAllByText("processing").length).toBeGreaterThanOrEqual(1);

    await waitFor(
      () => {
        expect(screen.getByText("ready")).toBeInTheDocument();
      },
      { timeout: 3500 },
    );
  });

  it("blocks invalid URLs and non-github links in ImportLinkModal", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      const target = String(url);
      if (target.endsWith("/api/auth/refresh")) {
        return Promise.resolve(
          new Response(JSON.stringify({ access_token: "test-jwt" }), { status: 200 }),
        );
      }
      if (target.endsWith("/api/auth/me")) {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 1, email: "researcher@example.com" }), {
            status: 200,
          }),
        );
      }
      if (target.endsWith("/api/workspaces")) {
        return Promise.resolve(
          new Response(JSON.stringify([{ id: 10, name: "Security Lab" }]), {
            status: 200,
          }),
        );
      }
      if (
        target.endsWith("/api/chat/10/documents") ||
        target.endsWith("/api/chat/10/history")
      ) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(
      <ToastProvider>
        <AuthProvider>
          <WorkspaceView onBackToHome={vi.fn()} />
        </AuthProvider>
      </ToastProvider>,
    );

    await waitFor(() => {
      expect(screen.getAllByText("Security Lab").length).toBeGreaterThanOrEqual(1);
    });

    fireEvent.click(screen.getByRole("button", { name: /Add Web \/ YouTube \/ GitHub/i }));
    const urlInput = await screen.findByLabelText(/Website Article \/ Documentation URL/i);

    fireEvent.change(urlInput, { target: { value: "javascript:alert(1)" } });
    fireEvent.click(screen.getByRole("button", { name: "Index Source" }));

    expect(
      await screen.findByText("Only http:// and https:// URLs are allowed."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /GitHub Repo/i }));
    fireEvent.change(screen.getByLabelText(/Public GitHub Repository URL/i), {
      target: { value: "https://gitlab.com/org/repo" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Index Source" }));

    expect(
      await screen.findByText("GitHub imports require a github.com repository URL."),
    ).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/add-link"))).toBe(false);
  });
});
