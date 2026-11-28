import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { useAuth } from "../context/AuthContext";
import {
  initialLoginState,
  isMfaChallengeExpired,
  loginReducer,
  normalizeMfaCode,
  type LoginAction,
  type LoginState,
} from "../lib/mfaLogin";
import { isMfaChallenge, isSessionPayload, passwordLogin, verifyMfa, type SessionPayload } from "../services/auth";
import { getApiErrorDetail, getHttpStatus, getRetryAfterSeconds } from "../lib/apiError";

function failedAction(err: unknown): LoginAction {
  return {
    type: "FAILED",
    status: getHttpStatus(err),
    detail: getApiErrorDetail(err),
    retryAfter: getRetryAfterSeconds(err),
  };
}

/**
 * Drives the password sign-in and the MFA code step (see lib/mfaLogin.ts).
 * `onSuccess` runs after the session is stored and the user is loaded.
 */
export function useLoginFlow(onSuccess: () => void, initial: LoginState = initialLoginState) {
  const { completeLogin } = useAuth();
  const [state, dispatch] = useReducer(loginReducer, initial);
  const [retryLeft, setRetryLeft] = useState<number | null>(null);
  const onSuccessRef = useRef(onSuccess);
  onSuccessRef.current = onSuccess;

  const finishSession = useCallback(
    async (data: SessionPayload) => {
      await completeLogin(data.access_token);
      dispatch({ type: "SESSION" });
      onSuccessRef.current();
    },
    [completeLogin],
  );

  const submitCredentials = useCallback(
    async (email: string, password: string) => {
      dispatch({ type: "SUBMIT" });
      try {
        const data = await passwordLogin(email, password);
        if (isMfaChallenge(data)) {
          dispatch({ type: "MFA_REQUIRED", mfaToken: data.mfa_token, methods: data.methods, now: Date.now() });
        } else if (isSessionPayload(data)) {
          await finishSession(data);
        } else {
          dispatch({ type: "FAILED", status: 500 });
        }
      } catch (err) {
        dispatch(failedAction(err));
      }
    },
    [finishSession],
  );

  const submitCode = useCallback(
    async (rawCode: string) => {
      if (state.step !== "mfa" || !state.mfaToken) return;
      if (isMfaChallengeExpired(state, Date.now())) {
        dispatch({ type: "EXPIRED" });
        return;
      }
      dispatch({ type: "SUBMIT" });
      try {
        const data = await verifyMfa(state.mfaToken, normalizeMfaCode(rawCode, state.method));
        if (isSessionPayload(data)) await finishSession(data);
        else dispatch({ type: "FAILED", status: 500 });
      } catch (err) {
        dispatch(failedAction(err));
      }
    },
    [state, finishSession],
  );

  // The mfa_token is only valid for 5 minutes.
  useEffect(() => {
    if (state.step !== "mfa" || state.expiresAt === null) return;
    const ms = Math.max(0, state.expiresAt - Date.now());
    const timer = window.setTimeout(() => dispatch({ type: "EXPIRED" }), ms);
    return () => window.clearTimeout(timer);
  }, [state.step, state.expiresAt]);

  // Rate-limit countdown (Retry-After).
  useEffect(() => {
    setRetryLeft(state.error?.kind === "rate_limited" ? state.error.retryAfter : null);
  }, [state.error]);

  useEffect(() => {
    if (retryLeft === null || retryLeft <= 0) return;
    const timer = window.setTimeout(() => setRetryLeft((s) => (s === null ? null : s - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [retryLeft]);

  const rateLimited = retryLeft !== null && retryLeft > 0;

  return {
    state,
    dispatch,
    submitCredentials,
    submitCode,
    restart: useCallback(() => dispatch({ type: "RESTART" }), []),
    switchMethod: useCallback(() => dispatch({ type: "SWITCH_METHOD" }), []),
    retryLeft,
    rateLimited,
  };
}
