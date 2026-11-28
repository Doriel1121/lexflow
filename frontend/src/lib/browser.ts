/**
 * Which kind of browser this is — decides how Settings offers the Net HaMishpat Connector.
 * Chrome and Edge run the extension (as do Brave, Opera, Arc and Vivaldi, which install from
 * the Chrome Web Store); Firefox and Safari have no Connector yet; phones and tablets can't
 * run extensions at all.
 */
export type BrowserKind = "chrome" | "edge" | "firefox" | "safari" | "mobile" | "other";

export interface BrowserInfo {
  userAgent: string;
  /** navigator.userAgentData brands, where the browser exposes them (Chromium only). */
  brands?: string[];
  mobile?: boolean;
  maxTouchPoints?: number;
}

export function detectBrowser(info: BrowserInfo = currentBrowserInfo()): BrowserKind {
  const ua = info.userAgent;
  const brands = info.brands ?? [];
  // iPadOS reports itself as desktop Safari on a Mac; only the touch screen gives it away.
  const iPad = /Macintosh/.test(ua) && (info.maxTouchPoints ?? 0) > 1;
  if (info.mobile || iPad || /Android|iPhone|iPad|iPod|Mobile/i.test(ua)) return "mobile";
  if (brands.includes("Microsoft Edge") || /\bEdg\//.test(ua)) return "edge";
  if (/\bFirefox\//.test(ua)) return "firefox";
  if (brands.includes("Chromium") || /\b(Chrome|Chromium)\//.test(ua)) return "chrome";
  if (/\bSafari\//.test(ua)) return "safari";
  return "other";
}

function currentBrowserInfo(): BrowserInfo {
  if (typeof navigator === "undefined") return { userAgent: "" };
  const data = (navigator as Navigator & {
    userAgentData?: { brands?: { brand: string }[]; mobile?: boolean };
  }).userAgentData;
  return {
    userAgent: navigator.userAgent,
    brands: data?.brands?.map((b) => b.brand),
    mobile: data?.mobile,
    maxTouchPoints: navigator.maxTouchPoints,
  };
}
