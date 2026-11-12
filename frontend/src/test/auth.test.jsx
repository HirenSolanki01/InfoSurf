import React from "react";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider, useAuth } from "../context/AuthContext";
import { ToastProvider } from "../context/ToastContext";
import AuthModal from "../components/AuthModal";
import SettingsModal from "../components/SettingsModal";
import { apiClient, getAccessToken, setAccessToken } from "../services/api";

const TestAuthHarness = () => {
  const { user, token, loading, login, logout } = useAuth();
  return (
    <div>
      <span data-testid="loading">{loading ? "loading" : "ready"}</span>
      <span data-testid="user-email">{user?.email || "none"}</span>
      <span data-testid="has-token">{token ? "yes" : "no"}</span>
      <button type="button" onClick={() => login("alice@example.com", "StrongPass123!")}>
        Trigger Login
      </button>
      <button type="button" onClick={() => logout()}>
        Trigger Logout
      </button>
    </div>
  );
};

describe("Phase 6 Authentication & Settings Security", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("clears legacy localStorage token on mount and stores new tokens strictly in memory", async () => {
    localStorage.setItem("token", "legacy-leaked-jwt");

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      if (String(url).endsWith("/api/auth/refresh")) {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: "No cookie" }), { status: 401 }),
        );
      }
      if (String(url).endsWith("/api/auth/login")) {
        return Promise.resolve(
          new Response(JSON.stringify({ access_token: "fresh-memory-token" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (String(url).endsWith("/api/auth/me")) {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 1, email: "alice@example.com" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(
      <ToastProvider>
        <AuthProvider>
          <TestAuthHarness />
        </AuthProvider>
      </ToastProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("loading")).toHaveTextContent("ready");
    });

    expect(localStorage.getItem("token")).toBeNull();
    expect(screen.getByTestId("has-token")).toHaveTextContent("no");

    fireEvent.click(screen.getByText("Trigger Login"));

    await waitFor(() => {
      expect(screen.getByTestId("user-email")).toHaveTextContent("alice@example.com");
      expect(screen.getByTestId("has-token")).toHaveTextContent("yes");
    });

    expect(localStorage.getItem("token")).toBeNull();
    expect(getAccessToken()).toBe("fresh-memory-token");

    const refreshCall = fetchMock.mock.calls.find(([u]) =>
      String(u).endsWith("/api/auth/refresh"),
    );
    expect(refreshCall[1].credentials).toBe("include");
    expect(refreshCall[1].headers["X-Requested-With"]).toBe("XMLHttpRequest");
  });

  it("refreshes access token once on 401 and logs out when refresh fails", async () => {
    setAccessToken("expired-token");
    let callCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      if (String(url).endsWith("/api/workspaces")) {
        callCount += 1;
        if (callCount === 1) {
          return Promise.resolve(new Response("{}", { status: 401 }));
        }
        return Promise.resolve(
          new Response(JSON.stringify([{ id: 7, name: "Recovered" }]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (String(url).endsWith("/api/auth/refresh")) {
        return Promise.resolve(
          new Response(JSON.stringify({ access_token: "rotated-token" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    const okRes = await apiClient.get("/api/workspaces");
    expect(okRes.status).toBe(200);
    expect(getAccessToken()).toBe("rotated-token");

    vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      if (String(url).endsWith("/api/auth/refresh")) {
        return Promise.resolve(new Response("{}", { status: 401 }));
      }
      return Promise.resolve(new Response("{}", { status: 401 }));
    });

    const failRes = await apiClient.get("/api/workspaces");
    expect(failRes.status).toBe(401);
    expect(getAccessToken()).toBeNull();
  });

  it("strips legacy apiKey/ollamaUrl from settings, uses server catalog, and supports Escape close", async () => {
    localStorage.setItem(
      "infosurf_settings",
      JSON.stringify({
        provider: "openai",
        model: "gpt-4o-mini",
        apiKey: "sk-leaked",
        ollamaUrl: "http://127.0.0.1:11434",
      }),
    );

    vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      if (String(url).endsWith("/api/auth/refresh")) {
        return Promise.resolve(
          new Response(JSON.stringify({ access_token: "tok-1" }), { status: 200 }),
        );
      }
      if (String(url).endsWith("/api/auth/me")) {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 1, email: "alice@example.com" }), {
            status: 200,
          }),
        );
      }
      if (String(url).endsWith("/api/settings/providers")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              providers: {
                local: ["local"],
                openai: ["gpt-4o-mini"],
              },
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    const onClose = vi.fn();
    render(
      <ToastProvider>
        <AuthProvider>
          <SettingsModal isOpen onClose={onClose} />
        </AuthProvider>
      </ToastProvider>,
    );

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(screen.queryByLabelText(/api key/i)).not.toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/sk-/i)).not.toBeInTheDocument();

    const stored = JSON.parse(localStorage.getItem("infosurf_settings"));
    expect(stored).toEqual({ provider: "openai", model: "gpt-4o-mini" });
    expect("apiKey" in stored).toBe(false);
    expect("ollamaUrl" in stored).toBe(false);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("renders AuthModal with ARIA dialog semantics and closes on Escape", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("{}", { status: 401 }));
    const onClose = vi.fn();

    render(
      <ToastProvider>
        <AuthProvider>
          <AuthModal isOpen onClose={onClose} />
        </AuthProvider>
      </ToastProvider>,
    );

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveAttribute("aria-label", "Sign in to InfoSurf");

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
