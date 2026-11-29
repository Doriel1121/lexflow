import crypto from "node:crypto";

/**
 * TOTP codes (RFC 6238: HMAC-SHA1, 6 digits, 30-second steps) — the same scheme as the
 * backend's app/core/mfa.py, so the suite can act as the lawyer's authenticator app.
 */
const ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
const STEP_MS = 30_000;

function base32Decode(secret: string): Buffer {
  const clean = secret.replace(/[\s=-]/g, "").toUpperCase();
  let bits = "";
  for (const char of clean) {
    const value = ALPHABET.indexOf(char);
    if (value < 0) throw new Error(`not a base32 secret: ${char}`);
    bits += value.toString(2).padStart(5, "0");
  }
  const bytes: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}

export function totp(secret: string, at = Date.now()): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / STEP_MS)));
  const digest = crypto.createHmac("sha1", base32Decode(secret)).update(counter).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  return String((digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

/** A code with at least `minRemainingMs` left in its step, so it can't expire mid-test. */
export async function freshTotp(secret: string, minRemainingMs = 10_000): Promise<string> {
  const remaining = STEP_MS - (Date.now() % STEP_MS);
  if (remaining < minRemainingMs) await new Promise((resolve) => setTimeout(resolve, remaining + 250));
  return totp(secret);
}
