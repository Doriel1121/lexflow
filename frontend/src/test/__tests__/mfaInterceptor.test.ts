import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { AxiosError, type AxiosAdapter, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
import api, { __resetApiStateForTests } from "../../services/api";
import { registerNavigator, type AppNavigator } from "../../lib/navigation";
import { buildMfaSetupRedirect, isMfaSetupRequiredError, MFA_SETUP_PATH } from "../../lib/mfa";
import { __resetAccessTokenStoreForTests } from "../../lib/authToken";

function respondWith(status: number, data: unknown): AxiosAdapter {
  return async (config: InternalAxiosRequestConfig) => {
    const response = { status, statusText: "", headers: {}, config, data } as AxiosResponse;
    if (status >= 200 && status < 300) return response;
    throw new AxiosError(`HTTP ${status}`, "ERR_BAD_REQUEST", config, null, response);
  };
}

const originalAdapter = api.defaults.adapter;
let navigate: ReturnType<typeof vi.fn<AppNavigator>>;

beforeEach(() => {
  __resetApiStateForTests();
  __resetAccessTokenStoreForTests();
  navigate = vi.fn<AppNavigator>();
  registerNavigator(navigate);
  window.history.pushState({}, "", "/cases/5?tab=docs");
});

afterEach(() => {
  api.defaults.adapter = originalAdapter;
  registerNavigator(null);
  window.history.pushState({}, "", "/");
});

describe("403 MFA_SETUP_REQUIRED interceptor", () => {
  it("routes to the MFA setup page with a next back-link and still rejects the call", async () => {
    api.defaults.adapter = respondWith(403, { detail: "MFA_SETUP_REQUIRED" });

    const error = await api.get("/v1/cases/5").catch((e: unknown) => e);

    expect(isMfaSetupRequiredError(error)).toBe(true);
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(navigate).toHaveBeenCalledWith(`${MFA_SETUP_PATH}?next=%2Fcases%2F5%3Ftab%3Ddocs`, { replace: true });
  });

  it("navigates only once for a burst of 403s", async () => {
    api.defaults.adapter = respondWith(403, { detail: "MFA_SETUP_REQUIRED" });
    await Promise.allSettled([api.get("/v1/a"), api.get("/v1/b"), api.get("/v1/c")]);
    expect(navigate).toHaveBeenCalledTimes(1);
  });

  it("does not redirect when already on the setup page", async () => {
    window.history.pushState({}, "", `${MFA_SETUP_PATH}?next=%2Fcases`);
    api.defaults.adapter = respondWith(403, { detail: "MFA_SETUP_REQUIRED" });
    await api.get("/v1/notifications").catch(() => undefined);
    expect(navigate).not.toHaveBeenCalled();
  });

  it("does not redirect from public pages (e.g. /login)", async () => {
    window.history.pushState({}, "", "/login");
    api.defaults.adapter = respondWith(403, { detail: "MFA_SETUP_REQUIRED" });
    await api.get("/v1/users/me").catch(() => undefined);
    expect(navigate).not.toHaveBeenCalled();
  });

  it("ignores other 403s", async () => {
    api.defaults.adapter = respondWith(403, { detail: "Not enough permissions" });
    const error = await api.get("/v1/admin").catch((e: unknown) => e);
    expect(isMfaSetupRequiredError(error)).toBe(false);
    expect(navigate).not.toHaveBeenCalled();
  });

  it("before the router is mounted it leaves the redirect to AuthGate (no full reload)", async () => {
    registerNavigator(null);
    const assign = vi.fn();
    const originalLocation = window.location;
    // A hard navigation here would restart the auth bootstrap.
    Object.defineProperty(window, "location", { configurable: true, value: { ...originalLocation, assign, replace: assign } });
    try {
      api.defaults.adapter = respondWith(403, { detail: "MFA_SETUP_REQUIRED" });
      await api.get("/v1/users/me").catch(() => undefined);
      expect(assign).not.toHaveBeenCalled();
    } finally {
      Object.defineProperty(window, "location", { configurable: true, value: originalLocation });
    }
  });
});

describe("buildMfaSetupRedirect", () => {
  it("keeps a safe next path and drops unsafe / root ones", () => {
    expect(buildMfaSetupRedirect("/documents/3")).toBe(`${MFA_SETUP_PATH}?next=%2Fdocuments%2F3`);
    expect(buildMfaSetupRedirect("/")).toBe(MFA_SETUP_PATH);
    expect(buildMfaSetupRedirect("//evil.example")).toBe(MFA_SETUP_PATH);
    expect(buildMfaSetupRedirect(`${MFA_SETUP_PATH}?next=/x`)).toBeNull();
  });
});
