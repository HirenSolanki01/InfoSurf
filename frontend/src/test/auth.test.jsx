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

  it("strips legacy localStorage secrets, renders dark custom dropdown, manages encrypted user keys, and closes on Escape", async () => {
    localStorage.setItem(
      "infosurf_settings",
      JSON.stringify({
        provider: "openai",
        model: "gpt-4o-mini",
        apiKey: "sk-leaked",
        ollamaUrl: "http://127.0.0.1:11434",
      }),
    );

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((url, options = {}) => {
      const target = String(url);
      if (target.endsWith("/api/auth/refresh")) {
        return Promise.resolve(
          new Response(JSON.stringify({ access_token: "tok-1" }), { status: 200 }),
        );
      }
      if (target.endsWith("/api/auth/me")) {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 1, email: "alice@example.com" }), {
            status: 200,
          }),
        );
      }
      if (target.endsWith("/api/settings/providers")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              default_provider: "local",
              providers: {
                local: ["local"],
                gemini: ["gemini-2.5-flash"],
                openai: ["gpt-4o-mini"],
                groq: ["llama-3.3-70b-versatile"],
              },
              server_configured: { local: true, gemini: false, openai: false, groq: false },
              user_keys: {},
            }),
            { status: 200 },
          ),
        );
      }
      if (target.endsWith("/api/settings/api-keys") && options.method === "PUT") {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              provider: "openai",
              configured: true,
              key_hint: "••••9999",
            }),
            { status: 200 },
          ),
        );
      }
      if (target.endsWith("/api/settings/api-keys/openai") && options.method === "DELETE") {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              provider: "openai",
              configured: false,
              key_hint: null,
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

    const stored = JSON.parse(localStorage.getItem("infosurf_settings"));
    expect(stored).toEqual({ provider: "openai", model: "gpt-4o-mini" });
    expect("apiKey" in stored).toBe(false);
    expect("ollamaUrl" in stored).toBe(false);

    // Custom accessible dark listbox replaces OS-native <select>
    const providerTrigger = await screen.findByRole("button", { name: /llm provider/i });
    await waitFor(() => expect(providerTrigger).not.toBeDisabled());
    fireEvent.click(providerTrigger);
    expect(screen.getByRole("listbox", { name: /llm provider/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("option", { name: /google gemini/i }));
    expect(screen.getByLabelText(/google gemini api key/i)).toBeInTheDocument();

    fireEvent.click(providerTrigger);
    fireEvent.click(screen.getByRole("option", { name: /^openai/i }));

    // Saving encrypted key sends PUT /api/settings/api-keys and never touches localStorage
    const keyInput = screen.getByLabelText(/openai api key/i);
    fireEvent.change(keyInput, { target: { value: "sk-user-secret-9999" } });
    fireEvent.click(screen.getByRole("button", { name: /save key/i }));

    await waitFor(() => {
      expect(screen.getByText(/saved \(••••9999\)/i)).toBeInTheDocument();
    });
    expect(localStorage.getItem("infosurf_settings")).not.toContain("sk-user-secret-9999");

    const putCall = fetchMock.mock.calls.find(
      ([u, opts]) => String(u).endsWith("/api/settings/api-keys") && opts?.method === "PUT",
    );
    expect(putCall).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /remove key/i }));
    await waitFor(() => {
      expect(screen.getByText(/no key configured/i)).toBeInTheDocument();
    });

    // Custom model input test
    fireEvent.click(screen.getByRole("button", { name: /\+ enter custom model/i }));
    const customInput = screen.getByPlaceholderText(/e\.g\. llama-3\.3-70b-versatile/i);
    fireEvent.change(customInput, { target: { value: "custom-special-model-v2" } });
    expect(customInput.value).toBe("custom-special-model-v2");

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
