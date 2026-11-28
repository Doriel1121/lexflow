import { describe, expect, it } from "vitest";
import { detectBrowser } from "../../lib/browser";

const UA = {
  chromeWindows:
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
  edgeWindows:
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
  operaWindows:
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 OPR/116.0.0.0",
  firefoxWindows: "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
  safariMac:
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
  chromeMac:
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
  iPhone:
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
  chromeAndroid:
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
};

describe("detectBrowser", () => {
  it("tells the browsers that run the Connector apart from those that don't", () => {
    expect(detectBrowser({ userAgent: UA.chromeWindows })).toBe("chrome");
    expect(detectBrowser({ userAgent: UA.chromeMac })).toBe("chrome");
    expect(detectBrowser({ userAgent: UA.edgeWindows })).toBe("edge");
    expect(detectBrowser({ userAgent: UA.firefoxWindows })).toBe("firefox");
    expect(detectBrowser({ userAgent: UA.safariMac })).toBe("safari");
  });

  it("treats Brave and Opera as Chrome — they install from the Chrome Web Store", () => {
    expect(detectBrowser({ userAgent: UA.operaWindows })).toBe("chrome");
    expect(detectBrowser({ userAgent: UA.chromeWindows, brands: ["Not?A_Brand", "Brave", "Chromium"] })).toBe("chrome");
  });

  it("trusts Edge's brand even when the user agent string is reduced", () => {
    expect(detectBrowser({ userAgent: UA.chromeWindows, brands: ["Chromium", "Not_A Brand", "Microsoft Edge"] })).toBe("edge");
  });

  it("recognises phones and tablets, including an iPad posing as a Mac", () => {
    expect(detectBrowser({ userAgent: UA.iPhone })).toBe("mobile");
    expect(detectBrowser({ userAgent: UA.chromeAndroid })).toBe("mobile");
    expect(detectBrowser({ userAgent: UA.safariMac, maxTouchPoints: 5 })).toBe("mobile");
    expect(detectBrowser({ userAgent: UA.chromeWindows, mobile: true })).toBe("mobile");
  });

  it("falls back to other for anything it doesn't know", () => {
    expect(detectBrowser({ userAgent: "" })).toBe("other");
  });
});
