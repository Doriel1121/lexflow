import fs from "node:fs";
import path from "node:path";
import { expect, request as playwrightRequest, test, type APIRequestContext, type BrowserContext, type Page } from "@playwright/test";
import {
  API_ORIGIN,
  PASSWORD,
  VOLUME,
  bearer,
  login,
  seedVolume,
  statusOf,
  type Session,
} from "../helpers/api";
import { metrics, timed, writeMetrics } from "../helpers/metrics";

/**
 * One visible browser session walks the product, then a second window accepts
 * an invite. High-volume clients, cases, notes, deadlines, documents, and
 * users are created through the API and then checked in the UI.
 *
 * Catalog
 *  1. Public pages: login, register, forgot password, terms, privacy, accessibility, 404
 *  2. Unknown credentials are rejected
 *  3. Registration blocks a mismatched password
 *  4. A new firm registers and lands in the workspace
 *  5. Every tenant screen opens
 *  6. An org admin cannot open the system-admin console
 *  7. English / Hebrew direction toggle
 *  8. Create a client in the UI
 *  9. Create a case, a note, and a deadline in the UI
 * 10. Upload documents from the documents screen
 * 11. Invite a viewer, accept in a second window, and prove they cannot create a case
 * 12. Seed a high-volume workspace (users, clients, cases, notes, deadlines, files)
 * 13. Lists and search stay usable under that volume
 * 14. Many signed-in users read cases, search, and stats together
 * 15. Sign out and sign back in
 */

const UI = process.env.E2E_BASE_URL || "http://localhost:5173";

/** YYYY-MM-DD, n days from today — keeps dates in the future whenever the suite runs. */
function daysFromNow(days: number): string {
  return new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);
}

const state: {
  stamp: string;
  email: string;
  org: string;
  token: string;
  clientName: string;
  caseTitle: string;
  viewerEmail: string;
  viewerToken: string;
  needleClient: string;
  needleCase: string;
  documentName: string;
  users: Session[];
} = {
  stamp: "",
  email: "",
  org: "",
  token: "",
  clientName: "",
  caseTitle: "",
  viewerEmail: "",
  viewerToken: "",
  needleClient: "",
  needleCase: "",
  documentName: "",
  users: [],
};

let context: BrowserContext;
let page: Page;
let api: APIRequestContext;

async function banner(label: string): Promise<void> {
  await page.evaluate((message) => {
    let el = document.getElementById("e2e-banner");
    if (!el) {
      el = document.createElement("div");
      el.id = "e2e-banner";
      el.setAttribute(
        "style",
        "position:fixed;top:12px;inset-inline-start:50%;transform:translateX(-50%);z-index:99999;background:#111827;color:#fff;padding:10px 18px;border-radius:999px;font:600 14px/1.3 Segoe UI,sans-serif;box-shadow:0 10px 30px rgba(0,0,0,.28);pointer-events:none;max-width:70vw;text-align:center",
      );
      document.body.appendChild(el);
    }
    el.textContent = message;
  }, label);
}

async function openScreen(urlPath: string, label: string): Promise<number> {
  const started = Date.now();
  await page.goto(urlPath, { waitUntil: "domcontentloaded" });
  await expect(page.locator("h1").first()).toBeVisible();
  await banner(label);
  return Date.now() - started;
}

test.describe("LexFlow end-to-end", () => {
  test.describe.configure({ mode: "serial" });

  test.beforeAll(async ({ browser }) => {
    api = await playwrightRequest.newContext();
    state.stamp = String(Date.now());
    metrics.stamp = state.stamp;
    state.email = `e2e.${state.stamp}.admin@example.com`;
    state.org = `E2E Firm ${state.stamp}`;
    state.clientName = `E2E Holdings ${state.stamp}`;
    state.caseTitle = `E2E Matter UI ${state.stamp}`;
    state.viewerEmail = `e2e.${state.stamp}.viewer.ui@example.com`;

    // The watch video is for headed runs (or E2E_VIDEO=1); headless runs skip it and need no ffmpeg.
    const headless = !!process.env.CI || process.env.E2E_HEADLESS === "1";
    const video = process.env.E2E_VIDEO === "1" || !headless;
    context = await browser.newContext({
      baseURL: UI,
      locale: "en-US",
      viewport: { width: 1440, height: 900 },
      ...(video ? { recordVideo: { dir: path.join("test-results", "watch"), size: { width: 1440, height: 900 } } } : {}),
    });
    await context.addInitScript(() => {
      localStorage.setItem("lexflow_lang", "en");
    });
    page = await context.newPage();
  });

  test.afterAll(async () => {
    writeMetrics();
    await api?.dispose();
    await context?.close();
  });

  test("public pages render", async () => {
    const pages: Array<[string, string]> = [
      ["/login", "Login"],
      ["/register", "Register"],
      ["/forgot-password", "Forgot password"],
      ["/terms", "Terms"],
      ["/privacy", "Privacy"],
      ["/accessibility", "Accessibility"],
    ];
    for (const [urlPath, label] of pages) {
      metrics.timingsMs[`public${label.replace(/\s/g, "")}`] = await openScreen(urlPath, label);
    }

    await page.goto("/forgot-password");
    await page.locator("#forgot-email").fill(`nobody.${state.stamp}@example.com`);
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole("status").filter({ hasText: /account exists/i })).toBeVisible();
    metrics.checks.forgotPasswordHidesAccountExistence = true;

    await page.goto("/no-such-lexflow-route");
    await expect(page.getByText("404", { exact: true })).toBeVisible();
    await banner("Unknown route");
    metrics.checks.notFoundPage = true;
  });

  test("login rejects unknown credentials", async () => {
    await page.goto("/login");
    await banner("Rejected sign-in");
    await page.locator("#login-email").fill(`missing.${state.stamp}@example.com`);
    await page.locator("#login-password").fill(PASSWORD);
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole("alert").filter({ hasText: /incorrect email or password/i })).toBeVisible();
    await expect(page).toHaveURL(/\/login/);
    metrics.checks.badLoginRejected = true;
  });

  test("register blocks mismatched passwords", async () => {
    await page.goto("/register");
    await banner("Password check");
    await page.locator("#reg-org").fill(state.org);
    await page.locator("#reg-name").fill("E2E Admin");
    await page.locator("#reg-email").fill(state.email);
    await page.locator("#reg-password").fill(PASSWORD);
    await page.locator("#reg-confirm").fill(`${PASSWORD}x`);
    await page.locator("#reg-accept-terms").check();
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole("alert").filter({ hasText: /do not match|match/i })).toBeVisible();
    await expect(page).toHaveURL(/\/register/);
    metrics.checks.passwordMismatchBlocked = true;
  });

  test("a new firm can register and reach the dashboard", async () => {
    await page.goto("/register");
    await banner("Creating a firm");
    await page.locator("#reg-org").fill(state.org);
    await page.locator("#reg-name").fill("E2E Admin");
    await page.locator("#reg-email").fill(state.email);
    await page.locator("#reg-password").fill(PASSWORD);
    await page.locator("#reg-confirm").fill(PASSWORD);
    await page.locator("#reg-accept-terms").check();
    const registered = page.waitForResponse(
      (res) => res.url().includes("/v1/auth/register") && res.request().method() === "POST",
    );
    const started = Date.now();
    await page.locator('form button[type="submit"]').click();
    const response = await registered;
    metrics.timingsMs.register = Date.now() - started;
    const raw = await response.text();
    expect(response.ok(), raw).toBeTruthy();
    const body = JSON.parse(raw) as { access_token?: string };
    expect(body.access_token).toBeTruthy();
    state.token = body.access_token || "";
    await expect(page.locator('a[href="/cases"]')).toBeVisible();
    await banner(`Signed in as ${state.org}`);
    metrics.checks.registered = true;
  });

  test("every tenant screen opens", async () => {
    const screens: Array<[string, string]> = [
      ["/", "Dashboard"],
      ["/cases", "Cases"],
      ["/clients", "Clients"],
      ["/documents", "Documents"],
      ["/email", "Intake"],
      ["/search", "Search"],
      ["/collections", "Collections"],
      ["/team", "Team"],
      ["/settings/ai-usage", "AI usage"],
      ["/settings/audit-logs", "Audit logs"],
      ["/settings", "Settings"],
    ];
    for (const [urlPath, label] of screens) {
      metrics.timingsMs[`nav${label.replace(/\s/g, "")}`] = await openScreen(urlPath, label);
    }
    metrics.checks.tenantScreens = screens.length;
  });

  test("org admin is kept out of the system admin console", async () => {
    await page.goto("/admin/users");
    await expect(page).not.toHaveURL(/\/admin/, { timeout: 20_000 });
    await expect(page.locator('a[href="/cases"]')).toBeVisible();
    await banner("Admin console blocked for this firm");
    metrics.checks.orgAdminBlockedFromSystemAdmin = true;
  });

  test("language toggle switches direction", async () => {
    await page.goto("/");
    await page.getByRole("button", { name: "Toggle language" }).click();
    await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
    await banner("Hebrew layout");
    await expect(page.locator("h1").first()).toBeVisible();
    await page.getByRole("button", { name: "החלף שפה" }).click();
    await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
    metrics.checks.languageToggle = true;
  });

  test("create a client from the UI", async () => {
    await page.goto("/clients/new");
    await banner("Onboarding a client");
    await page.locator('input[name="name"]').fill(state.clientName);
    await page.locator('input[name="contact_person"]').fill("Noa Levi");
    await page.locator('input[name="contact_email"]').fill(`noa.${state.stamp}@example.com`);
    await page.locator('input[name="phone_number"]').fill("0501234567");
    await page.locator('input[name="address"]').fill("1 Herzl St, Tel Aviv");
    const started = Date.now();
    await page.getByRole("button", { name: "Save client" }).click();
    await expect(page).toHaveURL(/\/clients\/?$/);
    await expect(page.getByText(state.clientName)).toBeVisible();
    metrics.timingsMs.uiCreateClient = Date.now() - started;
    await banner("Client saved");
    metrics.checks.uiClientCreated = true;
  });

  test("create a case, note, and deadline from the UI", async () => {
    await page.goto("/cases");
    await banner("Opening a matter");
    await page.locator("#main-content").getByRole("button", { name: "New Case" }).click();
    await page.locator("#create-case-title").fill(state.caseTitle);
    await page.locator("#create-case-description").fill("Opened from the visible end-to-end run.");
    const created = page.waitForResponse(
      (res) => res.url().includes("/v1/cases/") && res.request().method() === "POST" && res.ok(),
    );
    const started = Date.now();
    await page.getByRole("button", { name: "Create Case" }).click();
    await created;
    metrics.timingsMs.uiCreateCase = Date.now() - started;
    await expect(page.getByText(state.caseTitle).first()).toBeVisible();
    await page.getByText(state.caseTitle).first().click();
    await expect(page).toHaveURL(/\/cases\/\d+/);

    await page.locator("section:has(#case-notes-title)").getByRole("button").click();
    const note = `Hearing prep note ${state.stamp}`;
    await page.locator("#note-content").fill(note);
    await page.getByRole("button", { name: "Add Note" }).click();
    await expect(page.getByText(note)).toBeVisible();

    await page.getByRole("button", { name: "Add New Deadline" }).click();
    await page.locator("#deadline-title").fill(`Response due ${state.stamp}`);
    await page.locator("#deadline-date").fill(daysFromNow(14));
    await page.locator("#deadline-time").fill("10:30");
    await page.locator("form").filter({ has: page.locator("#deadline-title") }).locator('button[type="submit"]').click();
    await expect(page.getByText(`Response due ${state.stamp}`)).toBeVisible();
    await banner("Case, note, and deadline saved");
    metrics.checks.uiCaseNoteDeadline = true;
  });

  test("upload documents from the documents screen", async () => {
    const dir = path.join(process.cwd(), "fixtures", "generated");
    fs.mkdirSync(dir, { recursive: true });
    const files = [0, 1, 2].map((i) => {
      const filePath = path.join(dir, `e2e-visible-${state.stamp}-${i}.txt`);
      fs.writeFileSync(
        filePath,
        `Visible upload ${i} for ${state.stamp}. Agreement excerpt and Hebrew sample: נספח א.\n`,
        "utf8",
      );
      return filePath;
    });

    await page.goto("/documents");
    await banner("Uploading documents");
    const uploaded = page.waitForResponse(
      (res) => res.url().includes("/v1/documents/") && res.request().method() === "POST",
    );
    const started = Date.now();
    await page.locator("#document-upload-input").setInputFiles(files);
    const first = await uploaded;
    metrics.timingsMs.uiUploadFirstDocument = Date.now() - started;
    expect(first.ok(), await first.text().catch(() => "upload failed")).toBeTruthy();
    const filename = path.basename(files[0]);
    await expect(page.getByText(filename).first()).toBeVisible({ timeout: 30_000 });
    metrics.checks.uiDocumentsUploaded = files.length;
    metrics.counts.visibleUploads = files.length;
  });

  test("a viewer can join and cannot create a case", async () => {
    await page.goto("/team");
    await banner("Inviting a read-only viewer");
    await page.locator("#invite-email").fill(state.viewerEmail);
    await page.locator("#invite-role").selectOption("viewer");
    const invited = page.waitForResponse(
      (res) => /\/v1\/invitations\/?$/.test(new URL(res.url()).pathname) && res.request().method() === "POST",
    );
    await page.locator('form button[type="submit"]').click();
    const inviteResponse = await invited;
    const inviteRaw = await inviteResponse.text();
    expect(inviteResponse.ok(), inviteRaw).toBeTruthy();
    const inviteBody = JSON.parse(inviteRaw) as { invite_link?: string };
    const token = new URL(String(inviteBody.invite_link)).searchParams.get("token");
    expect(token).toBeTruthy();

    const viewerContext = await page.context().browser()!.newContext({
      baseURL: UI,
      locale: "en-US",
      viewport: { width: 1280, height: 860 },
    });
    await viewerContext.addInitScript(() => {
      localStorage.setItem("lexflow_lang", "en");
    });
    const viewerPage = await viewerContext.newPage();
    await viewerPage.goto(`/auth/accept-invite?token=${encodeURIComponent(token || "")}`);
    await viewerPage.locator("#invite-name").fill("E2E Viewer");
    await viewerPage.locator("#invite-password").fill(PASSWORD);
    await viewerPage.locator("#invite-confirm").fill(PASSWORD);
    await viewerPage.locator("#invite-accept-terms").check();
    await viewerPage.locator('form button[type="submit"]').click();
    await expect(viewerPage).toHaveURL(/\/login/);
    await expect(viewerPage.getByRole("status").filter({ hasText: /account was created/i })).toBeVisible();

    await viewerPage.locator("#login-email").fill(state.viewerEmail);
    await viewerPage.locator("#login-password").fill(PASSWORD);
    await viewerPage.locator('form button[type="submit"]').click();
    await expect(viewerPage.locator('a[href="/cases"]')).toBeVisible();
    await viewerPage.goto("/cases");
    await expect(viewerPage.getByRole("heading", { name: "Cases" })).toBeVisible();
    // A viewer sees no create actions, and the clients screen (which the API refuses them) is out of reach.
    await expect(viewerPage.getByRole("button", { name: "New Case" })).toHaveCount(0);
    metrics.checks.viewerSeesNewCaseButton = false;
    await expect(viewerPage.locator('a[href="/clients"]')).toHaveCount(0);
    await viewerPage.goto("/cases?newCase=true");
    await expect(viewerPage.locator("#create-case-title")).toHaveCount(0);
    await viewerPage.goto("/clients");
    await expect(viewerPage).not.toHaveURL(/\/clients/);
    await viewerContext.close();

    state.viewerToken = await login(api, state.viewerEmail);
    const denied = await statusOf(api, state.viewerToken, "POST", "/v1/cases/", {
      title: "Viewer API create",
      description: "must fail",
      status: "OPEN",
    });
    expect(denied).toBe(403);
    const clientsDenied = await statusOf(api, state.viewerToken, "GET", "/v1/clients/?limit=5");
    metrics.checks.viewerClientsApiStatus = clientsDenied;
    expect(clientsDenied).toBe(403);
    metrics.checks.viewerCannotCreateCase = true;
  });

  test("high-volume data and users stay searchable", async () => {
    test.setTimeout(420_000);
    await page.goto("/");
    await banner(
      `Seeding ${VOLUME.clients} clients, ${VOLUME.cases} cases, ${VOLUME.apiUsers} users…`,
    );

    const seeded = await timed("seedVolume", () => seedVolume(api, state.token, state.stamp));
    state.needleClient = seeded.needleClient;
    state.needleCase = seeded.needleCase;
    state.documentName = seeded.documentName;
    state.users = seeded.users;
    metrics.counts = {
      ...metrics.counts,
      ...seeded.created,
      orgMembersIncludingAdminAndViewer: seeded.created.users + 2,
    };

    const assistant = seeded.users.find((user) => user.role === "assistant");
    const lawyer = seeded.users.find((user) => user.role === "lawyer");
    expect(assistant && lawyer).toBeTruthy();
    expect(
      await statusOf(api, assistant!.token, "POST", "/v1/cases/", {
        title: `Assistant matter ${state.stamp}`,
        description: "Write role check",
        status: "OPEN",
      }),
    ).toBe(201);
    expect(await statusOf(api, lawyer!.token, "GET", "/v1/cases/?limit=5")).toBe(200);
    // Assistants handle intake, so they work with clients too (viewers do not).
    expect(await statusOf(api, assistant!.token, "GET", "/v1/clients/?limit=5")).toBe(200);
    metrics.checks.assistantCanListClients = true;
    metrics.checks.assistantCanCreateCase = true;
    metrics.checks.lawyerCanListCases = true;

    const listStarted = Date.now();
    const listRes = await api.get(
      `${API_ORIGIN}/v1/cases/?limit=50&search=${encodeURIComponent(state.needleCase)}`,
      { headers: bearer(state.token) },
    );
    metrics.timingsMs.apiCaseSearch = Date.now() - listStarted;
    expect(listRes.ok()).toBeTruthy();
    const listBody = (await listRes.json()) as Array<{ title: string }>;
    expect(listBody.some((row) => row.title === state.needleCase)).toBeTruthy();

    const statsStarted = Date.now();
    const statsRes = await api.get(`${API_ORIGIN}/v1/cases/stats`, { headers: bearer(state.token) });
    metrics.timingsMs.apiCaseStats = Date.now() - statsStarted;
    expect(statsRes.ok()).toBeTruthy();
    const stats = (await statsRes.json()) as { active_cases?: number; total_documents?: number };
    metrics.counts.activeCasesReported = Number(stats.active_cases || 0);
    metrics.counts.documentsReported = Number(stats.total_documents || 0);
    expect(metrics.counts.activeCasesReported).toBeGreaterThan(50);

    await page.goto("/cases");
    const uiListStarted = Date.now();
    await expect(page.getByRole("heading", { name: "Cases" })).toBeVisible();
    await page.getByPlaceholder("Search cases...").fill(state.needleCase);
    await expect(page.getByText(state.needleCase).first()).toBeVisible();
    metrics.timingsMs.uiCaseSearch = Date.now() - uiListStarted;
    await banner("Case search under load");

    await page.goto("/clients");
    const uiClientsStarted = Date.now();
    await expect(page.getByText(state.needleClient).first()).toBeVisible();
    const firstPageCount = await page.locator("table tbody tr").count();
    await page.locator("#main-content").evaluate((el) => {
      el.scrollTop = el.scrollHeight;
    });
    await expect
      .poll(async () => page.locator("table tbody tr").count(), { timeout: 20_000 })
      .toBeGreaterThan(firstPageCount);
    metrics.timingsMs.uiClientsFirstPageAndScroll = Date.now() - uiClientsStarted;
    metrics.counts.clientsRenderedAfterScroll = await page.locator("table tbody tr").count();
    await banner(`${metrics.counts.clientsRenderedAfterScroll} clients on screen`);

    await page.goto("/search");
    await page.locator("form input").fill(state.needleClient);
    const searchStarted = Date.now();
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByText(state.needleClient).first()).toBeVisible();
    metrics.timingsMs.uiGlobalSearch = Date.now() - searchStarted;

    await page.goto("/documents");
    const uploadedName = state.documentName.replace(/\.txt$/, "");
    const uploadedLink = page.getByRole("link", { name: uploadedName, exact: true }).first();
    await uploadedLink.scrollIntoViewIfNeeded();
    await expect(uploadedLink).toBeVisible();
    await banner("Volume is on screen");
    metrics.checks.volumeVisibleInUi = true;
  });

  test("many signed-in users can read at once", async () => {
    const tokens = [state.token, state.viewerToken, ...state.users.map((user) => user.token)].filter(Boolean);
    const clientQuery = encodeURIComponent(state.needleClient);
    const started = Date.now();
    const results = await Promise.all(
      tokens.map(async (token) => {
        const [cases, search, stats] = await Promise.all([
          statusOf(api, token, "GET", "/v1/cases/?limit=50"),
          statusOf(api, token, "GET", `/v1/search?query=${clientQuery}`),
          statusOf(api, token, "GET", "/v1/cases/stats"),
        ]);
        return { cases, search, stats };
      }),
    );
    metrics.timingsMs.concurrentReadWall = Date.now() - started;
    metrics.counts.concurrentUsers = tokens.length;
    metrics.counts.concurrentRequests = tokens.length * 3;
    const failed = results.filter((row) => row.cases !== 200 || row.search !== 200 || row.stats !== 200);
    metrics.checks.concurrentReadFailures = failed.length;
    expect(failed).toEqual([]);

    const caseSearch = await api.get(
      `${API_ORIGIN}/v1/search?query=${encodeURIComponent(state.needleCase)}`,
      { headers: bearer(state.token) },
    );
    metrics.checks.globalSearchByCaseTitleStatus = caseSearch.status();
    expect(caseSearch.status(), await caseSearch.text()).toBe(200);
    const found = (await caseSearch.json()) as { cases: Array<{ title: string }> };
    expect(found.cases.some((row) => row.title === state.needleCase)).toBeTruthy();
    await page.goto("/");
    await banner(`${tokens.length} users read the workspace at once`);
  });

  test("sign out and sign back in", async () => {
    await page.getByRole("button", { name: /sign out/i }).first().click();
    await expect(page).toHaveURL(/\/login/);
    await banner("Signed out");
    await page.locator("#login-email").fill(state.email);
    await page.locator("#login-password").fill(PASSWORD);
    const started = Date.now();
    await page.locator('form button[type="submit"]').click();
    await expect(page.locator('a[href="/cases"]')).toBeVisible();
    metrics.timingsMs.relogin = Date.now() - started;
    await page.goto("/cases");
    await page.getByPlaceholder("Search cases...").fill(state.caseTitle);
    await expect(page.getByText(state.caseTitle).first()).toBeVisible();
    await banner("Session restored");
    metrics.checks.sessionRestored = true;
  });
});
