import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import axios, { AxiosError, type AxiosAdapter, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
import api, { __resetApiStateForTests } from "../../services/api";
import { __resetAccessTokenStoreForTests, clearAccessToken, getAccessToken, setAccessToken } from "../../lib/authToken";

const originalAdapter = api.defaults.adapter;

function response(config: InternalAxiosRequestConfig, status: number, data: unknown = {}): AxiosResponse {
  return { status, statusText: "", headers: {}, config, data } as AxiosResponse;
}

/** Adapter that records the Authorization header of every call. */
function recordingAdapter(handler: (auth: string | undefined, call: number) => number): { adapter: AxiosAdapter; seen: Array<string | undefined> } {
  const seen: Array<string | undefined> = [];
  const adapter: AxiosAdapter = async (config) => {
    const auth = config.headers?.Authorization as string | undefined;
    seen.push(auth);
    const status = handler(auth, seen.length);
    if (status >= 400) throw new AxiosError(`HTTP ${status}`, "ERR_BAD_REQUEST", config, null, response(config, status));
    return response(config, status, { ok: true });
  };
  return { adapter, seen };
}

beforeEach(() => {
  __resetApiStateForTests();
  __resetAccessTokenStoreForTests();
  localStorage.clear();
  window.history.pushState({}, "", "/login"); // public page: no session-expired redirect
});

afterEach(() => {
  api.defaults.adapter = originalAdapter;
  vi.restoreAllMocks();
});

describe("API client — Authorization header from the in-memory store", () => {
  it("sends the current access token", async () => {
    const { adapter, seen } = recordingAdapter(() => 200);
    api.defaults.adapter = adapter;
    setAccessToken("mem-token");
    await api.get("/v1/users/me");
    expect(seen).toEqual(["Bearer mem-token"]);
    expect(localStorage.getItem("access_token")).toBeNull();
  });

  it("sends no Authorization header without a token", async () => {
    const { adapter, seen } = recordingAdapter(() => 200);
    api.defaults.adapter = adapter;
    clearAccessToken();
    await api.get("/v1/auth/providers");
    expect(seen).toEqual([undefined]);
  });
});

describe("API client — 401 handling", () => {
  it("refreshes once and retries the request with the new token", async () => {
    setAccessToken("expired");
    const { adapter, seen } = recordingAdapter((auth) => (auth === "Bearer expired" ? 401 : 200));
    api.defaults.adapter = adapter;
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: { access_token: "renewed" } } as AxiosResponse);

    const res = await api.get("/v1/cases");

    expect(res.data).toEqual({ ok: true });
    expect(post).toHaveBeenCalledTimes(1);
    expect(seen).toEqual(["Bearer expired", "Bearer renewed"]);
    expect(getAccessToken()).toBe("renewed");
  });

  it("concurrent 401s trigger a single refresh", async () => {
    setAccessToken("expired");
    const { adapter } = recordingAdapter((auth) => (auth === "Bearer expired" ? 401 : 200));
    api.defaults.adapter = adapter;
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: { access_token: "renewed" } } as AxiosResponse);

    await Promise.all([api.get("/v1/a"), api.get("/v1/b"), api.get("/v1/c")]);

    expect(post).toHaveBeenCalledTimes(1);
  });

  it("clears the session when the refresh cookie is rejected", async () => {
    setAccessToken("expired");
    api.defaults.adapter = recordingAdapter(() => 401).adapter;
    const cfg = { headers: {} } as InternalAxiosRequestConfig;
    vi.spyOn(axios, "post").mockRejectedValue(new AxiosError("HTTP 401", "ERR_BAD_REQUEST", cfg, null, response(cfg, 401)));

    await expect(api.get("/v1/cases")).rejects.toBeInstanceOf(AxiosError);
    expect(getAccessToken()).toBeNull();
  });

  it("never refreshes for the MFA verify call (a wrong code must surface as-is)", async () => {
    api.defaults.adapter = recordingAdapter(() => 401).adapter;
    const post = vi.spyOn(axios, "post");
    const err = await api.post("/v1/auth/mfa/verify", { mfa_token: "t", code: "000000" }).catch((e: AxiosError) => e);
    expect((err as AxiosError).response?.status).toBe(401);
    expect(post).not.toHaveBeenCalled();
  });
});
