import { describe, it, expect } from "vitest";
import {
  initialLoginState,
  isMfaChallengeExpired,
  isMfaCodeComplete,
  loginReducer,
  mfaChallengeState,
  MFA_TOKEN_TTL_MS,
  normalizeMfaCode,
  type LoginAction,
  type LoginState,
} from "../../lib/mfaLogin";
import { captureSsoMfaChallenge, clearSsoMfaChallenge, getSsoMfaChallenge } from "../../lib/ssoCallback";

const NOW = 1_700_000_000_000;

function run(actions: LoginAction[], start: LoginState = initialLoginState): LoginState {
  return actions.reduce(loginReducer, start);
}

const challenge: LoginAction = {
  type: "MFA_REQUIRED",
  mfaToken: "mfa-tok",
  methods: ["totp", "recovery_code"],
  now: NOW,
};

describe("loginReducer — credentials step", () => {
  it("submits and finishes with a normal session", () => {
    const submitting = run([{ type: "SUBMIT" }]);
    expect(submitting).toMatchObject({ step: "credentials", submitting: true, error: null });
    expect(run([{ type: "SUBMIT" }, { type: "SESSION" }]).step).toBe("done");
  });

  it("moves to the MFA step with the token, methods and a 5-minute expiry", () => {
    const s = run([{ type: "SUBMIT" }, challenge]);
    expect(s).toMatchObject({
      step: "mfa",
      submitting: false,
      mfaToken: "mfa-tok",
      methods: ["totp", "recovery_code"],
      method: "totp",
      expiresAt: NOW + MFA_TOKEN_TTL_MS,
      error: null,
    });
  });

  it("maps credential failures", () => {
    expect(run([{ type: "SUBMIT" }, { type: "FAILED", status: 401, detail: "Bad" }]).error).toEqual({
      kind: "invalid_credentials",
      detail: "Bad",
    });
    expect(run([{ type: "SUBMIT" }, { type: "FAILED", status: 429, retryAfter: 30 }]).error).toEqual({
      kind: "rate_limited",
      retryAfter: 30,
    });
    expect(run([{ type: "SUBMIT" }, { type: "FAILED" }]).error).toEqual({ kind: "network" });
    expect(run([{ type: "SUBMIT" }, { type: "FAILED", status: 500 }]).error?.kind).toBe("unknown");
  });

  it("ignores method switching outside the MFA step", () => {
    expect(run([{ type: "SWITCH_METHOD" }])).toEqual(initialLoginState);
  });
});

describe("loginReducer — MFA step", () => {
  const atMfa = run([challenge]);

  it("verifies a code into a session", () => {
    expect(run([{ type: "SUBMIT" }, { type: "SESSION" }], atMfa).step).toBe("done");
  });

  it("stays on the MFA step with an error for a wrong code", () => {
    const s = run([{ type: "SUBMIT" }, { type: "FAILED", status: 401 }], atMfa);
    expect(s).toMatchObject({ step: "mfa", submitting: false, mfaToken: "mfa-tok", error: { kind: "invalid_code" } });
  });

  it("stays on the MFA step when rate limited", () => {
    const s = run([{ type: "SUBMIT" }, { type: "FAILED", status: 429, retryAfter: 12 }], atMfa);
    expect(s).toMatchObject({ step: "mfa", error: { kind: "rate_limited", retryAfter: 12 } });
  });

  it("restarts sign-in when the mfa_token is rejected (400)", () => {
    const s = run([{ type: "SUBMIT" }, { type: "FAILED", status: 400 }], atMfa);
    expect(s).toEqual({ ...initialLoginState, error: { kind: "mfa_expired" } });
  });

  it("restarts sign-in on client-side expiry", () => {
    expect(isMfaChallengeExpired(atMfa, NOW + MFA_TOKEN_TTL_MS - 1)).toBe(false);
    expect(isMfaChallengeExpired(atMfa, NOW + MFA_TOKEN_TTL_MS)).toBe(true);
    expect(run([{ type: "EXPIRED" }], atMfa)).toEqual({ ...initialLoginState, error: { kind: "mfa_expired" } });
  });

  it("switches between authenticator and recovery code, clearing the error", () => {
    const withError = run([{ type: "SUBMIT" }, { type: "FAILED", status: 401 }], atMfa);
    const recovery = run([{ type: "SWITCH_METHOD" }], withError);
    expect(recovery).toMatchObject({ method: "recovery_code", error: null });
    expect(run([{ type: "SWITCH_METHOD" }], recovery).method).toBe("totp");
  });

  it("only offers methods the server listed", () => {
    const totpOnly = run([{ ...challenge, methods: ["totp"] } as LoginAction]);
    expect(run([{ type: "SWITCH_METHOD" }], totpOnly).method).toBe("totp");
    const recoveryOnly = run([{ ...challenge, methods: ["recovery_code", "sms"] } as LoginAction]);
    expect(recoveryOnly).toMatchObject({ methods: ["recovery_code"], method: "recovery_code" });
    // Missing/unknown list → both known methods.
    expect(run([{ ...challenge, methods: null } as LoginAction]).methods).toEqual(["totp", "recovery_code"]);
  });

  it("can go back to the password form", () => {
    expect(run([{ type: "RESTART" }], atMfa)).toEqual(initialLoginState);
  });

  it("mfaChallengeState starts directly at the MFA step (SSO callback)", () => {
    expect(mfaChallengeState("sso-tok", undefined, NOW)).toMatchObject({
      step: "mfa",
      mfaToken: "sso-tok",
      method: "totp",
      expiresAt: NOW + MFA_TOKEN_TTL_MS,
    });
  });
});

describe("MFA code normalization", () => {
  it("keeps only six digits for TOTP", () => {
    expect(normalizeMfaCode(" 123 456 ", "totp")).toBe("123456");
    expect(normalizeMfaCode("12-34-5678", "totp")).toBe("123456");
    expect(isMfaCodeComplete("123 456", "totp")).toBe(true);
    expect(isMfaCodeComplete("12345", "totp")).toBe(false);
  });

  it("normalizes recovery codes to lowercase xxxx-xxxx", () => {
    expect(normalizeMfaCode("ABCD-1234", "recovery_code")).toBe("abcd-1234");
    expect(normalizeMfaCode("abcd1234", "recovery_code")).toBe("abcd-1234");
    expect(normalizeMfaCode(" ab cd 12 34 ", "recovery_code")).toBe("abcd-1234");
    expect(isMfaCodeComplete("abcd1234", "recovery_code")).toBe(true);
    expect(isMfaCodeComplete("abc-123", "recovery_code")).toBe(false);
  });
});

describe("SSO callback mfa_token capture", () => {
  it("moves the one-time token into memory and strips it from the URL", () => {
    clearSsoMfaChallenge();
    window.history.pushState({}, "", "/auth/callback?mfa_token=secret-tok&methods=totp,recovery_code&x=1");
    captureSsoMfaChallenge();
    expect(getSsoMfaChallenge()).toEqual({ mfaToken: "secret-tok", methods: ["totp", "recovery_code"] });
    expect(window.location.pathname + window.location.search).toBe("/auth/callback?x=1");
    // Idempotent (StrictMode / re-render): the captured value survives.
    captureSsoMfaChallenge();
    expect(getSsoMfaChallenge()?.mfaToken).toBe("secret-tok");
    clearSsoMfaChallenge();
    expect(getSsoMfaChallenge()).toBeNull();
  });

  it("ignores other paths", () => {
    clearSsoMfaChallenge();
    window.history.pushState({}, "", "/login?mfa_token=nope");
    captureSsoMfaChallenge();
    expect(getSsoMfaChallenge()).toBeNull();
    expect(window.location.search).toBe("?mfa_token=nope");
    window.history.pushState({}, "", "/");
  });
});
