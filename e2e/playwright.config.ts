import { defineConfig, devices } from "@playwright/test";

/**
 * Headed by default: the browser window stays visible while the suite runs. CI (or
 * E2E_HEADLESS=1) runs it headless and without slow motion. Slow motion applies only to
 * UI actions, not to the API volume seed.
 */
export default defineConfig({
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0,
  timeout: 180_000,
  expect: { timeout: 20_000 },
  reporter: [
    ["list"],
    ["html", { open: "never", outputFolder: "playwright-report" }],
  ],
  use: {
    baseURL: process.env.E2E_BASE_URL || "http://localhost:5173",
    headless: !!process.env.CI || process.env.E2E_HEADLESS === "1",
    viewport: { width: 1440, height: 900 },
    locale: "en-US",
    actionTimeout: 20_000,
    navigationTimeout: 30_000,
    launchOptions: { slowMo: process.env.CI || process.env.E2E_HEADLESS === "1" ? 0 : 90 },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "off",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
