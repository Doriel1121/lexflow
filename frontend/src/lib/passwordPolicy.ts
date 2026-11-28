/**
 * Client-side mirror of the backend password policy. The server is the
 * source of truth (it also rejects very common passwords) — always show its
 * `detail` when it returns 400.
 */
export const MIN_PASSWORD_LENGTH = 10;
