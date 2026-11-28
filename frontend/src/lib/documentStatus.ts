import type { TFunction } from "i18next";

/** `failure_reason` prefix set when the firm's AI data policy skipped AI processing. */
export const AI_DISABLED_BY_POLICY = "ai_disabled_by_policy";

export function isAiDisabledByPolicy(reason: string | null | undefined): boolean {
  return typeof reason === "string" && reason.trim().toLowerCase().startsWith(AI_DISABLED_BY_POLICY);
}

/**
 * Human-readable failure reason. Known machine codes are localized; anything
 * else (free-text from the pipeline) is returned unchanged.
 */
export function describeFailureReason(reason: string | null | undefined, t: TFunction): string | null {
  if (!reason) return null;
  if (isAiDisabledByPolicy(reason)) {
    // e.g. "ai_disabled_by_policy" or "ai_disabled_by_policy:self_hosted_only"
    const suffix = reason.trim().slice(AI_DISABLED_BY_POLICY.length).replace(/^[\s:._-]+/, "").toLowerCase();
    if (suffix.startsWith("self_hosted_only")) return t("documentStatus.aiDisabledSelfHosted");
    return t("documentStatus.aiDisabledByPolicy");
  }
  return reason;
}
