import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import axios, { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
import {
  __resetAccessTokenStoreForTests,
  clearAccessToken,
  getAccessToken,
  LEGACY_TOKEN_KEYS,
  purgeLegacyTokens,
  setAccessToken,
  subscribeAccessToken,
} from "../../lib/authToken";
import { __resetBootstrapForTests, bootstrapAuth, bootstrapAuthOnce } from "../../lib/authBootstrap";
import { __resetApiStateForTests, refreshAccessToken } from "../../services/api";

function httpError(status: number): AxiosError {
  const config = { headers: {} } as InternalAxiosRequestConfig;
  const response = { status, statusText: "", headers: {}, config, data: { detail: "nope" } } as AxiosResponse;
  return new AxiosError(`HTTP ${status}`, "ERR_BAD_REQUEST", config, null, response);
}

function okResponse<T>(data: T): AxiosResponse<T> {
  return { status: 200, statusText: "OK", headers: {}, config: { headers: {} } as InternalAxiosRequestConfig, data };
}

beforeEach(() => {
  __resetAccessTokenStoreForTests();
  __resetBootstrapForTests();
  __resetApiStateForTests();
  localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("in-memory access token store", () => {
  it("keeps the token in memory only (never in localStorage/sessionStorage)", () => {
    setAccessToken("abc");
    expect(getAccessToken()).toBe("abc");
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    clearAccessToken();
    expect(getAccessToken()).toBeNull();
  });

  it("notifies subscribers on change and stops after unsubscribe", () => {
    const seen: Array<string | null> = [];
    const unsubscribe = subscribeAccessToken((t) => seen.push(t));
    setAccessToken("one");
    setAccessToken("one"); // unchanged → no event
    setAccessToken("two");
    clearAccessToken();
    clearAccessToken(); // already cleared → no event
    unsubscribe();
    setAccessToken("three");
    expect(seen).toEqual(["one", "two", null]);
  });

  it("treats an empty token as a logout", () => {
    setAccessToken("x");
    setAccessToken("");
    expect(getAccessToken()).toBeNull();
  });

  it("purges tokens persisted by older builds", () => {
    localStorage.setItem("access_token", "legacy");
    localStorage.setItem("token", "legacy2");
    localStorage.setItem("i18nextLng", "he");
    purgeLegacyTokens();
    for (const key of LEGACY_TOKEN_KEYS) expect(localStorage.getItem(key)).toBeNull();
    expect(localStorage.getItem("i18nextLng")).toBe("he");
  });
});

describe("session bootstrap (POST /v1/auth/refresh)", () => {
  it("refresh success → authenticated, token stored in memory, legacy keys removed", async () => {
    localStorage.setItem("access_token", "stale");
    const post = vi.spyOn(axios, "post").mockResolvedValue(okResponse({ access_token: "fresh", token_type: "bearer" }));

    const result = await bootstrapAuth();

    expect(result).toEqual({ status: "authenticated", token: "fresh" });
    expect(getAccessToken()).toBe("fresh");
    expect(localStorage.getItem("access_token")).toBeNull();
    expect(post).toHaveBeenCalledTimes(1);
    const [url, , config] = post.mock.calls[0];
    expect(String(url)).toMatch(/\/v1\/auth\/refresh$/);
    expect(config).toMatchObject({ withCredentials: true });
  });

  it("refresh 401 → anonymous (logged out), no token", async () => {
    setAccessToken("leftover");
    vi.spyOn(axios, "post").mockRejectedValue(httpError(401));

    const result = await bootstrapAuth();

    expect(result).toEqual({ status: "anonymous", reason: "no_session" });
    expect(getAccessToken()).toBeNull();
  });

  it("network failure → anonymous with reason 'network'", async () => {
    vi.spyOn(axios, "post").mockRejectedValue(new AxiosError("Network Error", "ERR_NETWORK"));
    expect(await bootstrapAuth()).toEqual({ status: "anonymous", reason: "network" });
  });

  it("runs the refresh only once per page load (StrictMode double effects)", async () => {
    const post = vi.spyOn(axios, "post").mockResolvedValue(okResponse({ access_token: "t1" }));
    const [a, b] = await Promise.all([bootstrapAuthOnce(), bootstrapAuthOnce()]);
    expect(a).toBe(b);
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("concurrent refresh callers share one request (single flight)", async () => {
    let resolve!: (v: AxiosResponse) => void;
    const post = vi.spyOn(axios, "post").mockReturnValue(new Promise((r) => (resolve = r)));
    const p1 = refreshAccessToken();
    const p2 = refreshAccessToken();
    resolve(okResponse({ access_token: "shared" }));
    expect(await p1).toBe("shared");
    expect(await p2).toBe("shared");
    expect(post).toHaveBeenCalledTimes(1);
  });
});
