import os from "node:os";
import path from "node:path";
import fs from "node:fs";
import { expect, request as playwrightRequest, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";
import { API_ORIGIN, PASSWORD, addMember, bearer, expectOk, login, registerFirm, type Session } from "../helpers/api";
import { newRunMetrics, writeResults } from "../helpers/metrics";
import { freshTotp } from "../helpers/totp";

/**
 * The paths the first suite left out. One firm of its own (one registration, two invite
 * acceptances), so it can run next to lexflow.e2e.spec.ts within the hourly limits.
 *
 * Catalog
 *  1. Several writers create cases, notes, deadlines, clients and assignments at the same time
 *  2. Edit, assign and delete in the UI: lawyer, client, deadline (edit / complete / delete), document
 *  3. Edit and delete through the API: case title and status, client details, case removal
 *  4. Two-factor authentication: set up in Settings, sign in with a code, a wrong code,
 *     a replayed code, a recovery code, and a recovery code used twice
 *  5. SSO: buttons only for configured providers, unconfigured and unknown providers refused,
 *     a forged callback rejected with a readable message
 *  6. Platform admin console (runs when E2E_PLATFORM_ADMIN_EMAIL / _PASSWORD are set)
 *  7. The session survives a full browser restart; signing out ends it for good
 */

const UI = process.env.E2E_BASE_URL || "http://localhost:5173";
const run = newRunMetrics();

const state = {
  stamp: "",
  adminEmail: "",
  adminToken: "",
  lawyerA: null as Session | null,
  lawyerB: null as Session | null,
};

let api: APIRequestContext;
let page: Page;

function daysFromNow(days: number, hour = 9): string {
  const date = new Date(Date.now() + days * 86_400_000);
  date.setUTCHours(hour, 0, 0, 0);
  return date.toISOString();
}

async function post(token: string, url: string, data: Record<string, unknown>) {
  return api.post(`${API_ORIGIN}${url}`, { headers: bearer(token), data });
}

async function getJson<T>(token: string, url: string): Promise<T> {
  return (await expectOk(await api.get(`${API_ORIGIN}${url}`, { headers: bearer(token) }), `GET ${url}`)) as T;
}

async function newPage(browser: Browser): Promise<Page> {
  const context = await browser.newContext({ baseURL: UI, locale: "en-US", viewport: { width: 1440, height: 900 } });
  await context.addInitScript(() => localStorage.setItem("lexflow_lang", "en"));
  return context.newPage();
}

async function uiLogin(target: Page, email: string): Promise<void> {
  // Signing out already lands on /login (sometimes with a second redirect); don't race it.
  if (!new URL(target.url(), UI).pathname.startsWith("/login")) await target.goto("/login");
  await target.locator("#login-email").fill(email);
  await target.locator("#login-password").fill(PASSWORD);
  await target.locator('form button[type="submit"]').click();
}

async function signOut(target: Page): Promise<void> {
  await target.getByRole("button", { name: /sign out/i }).first().click();
  await expect(target).toHaveURL(/\/login/);
  await expect(target.locator("#login-email")).toBeVisible();
  await target.waitForLoadState("load");
}

test.describe("LexFlow depth", () => {
  test.describe.configure({ mode: "serial" });

  test.beforeAll(async ({ browser }) => {
    api = await playwrightRequest.newContext();
    state.stamp = String(Date.now());
    run.stamp = state.stamp;
    state.adminEmail = `e2e.${state.stamp}.depth.admin@example.com`;
    state.adminToken = await registerFirm(api, state.adminEmail, `E2E Depth Firm ${state.stamp}`);
    state.lawyerA = await addMember(api, state.adminToken, `e2e.${state.stamp}.depth.lawyer.a@example.com`, "lawyer", "Dana Lawyer");
    state.lawyerB = await addMember(api, state.adminToken, `e2e.${state.stamp}.depth.lawyer.b@example.com`, "lawyer", "Yoav Lawyer");
    page = await newPage(browser);
  });

  test.afterAll(async () => {
    writeResults("metrics-depth.json", run);
    await api?.dispose();
    await page?.context().close();
  });

  test("several writers create and assign at the same time", async () => {
    const writers = [state.adminToken, state.lawyerA!.token, state.lawyerB!.token];
    const tag = `PAR-${state.stamp}`;

    // 30 cases at once, 10 from each writer.
    let started = Date.now();
    const created = await Promise.all(
      Array.from({ length: 30 }, (_, i) =>
        post(writers[i % writers.length], "/v1/cases/", { title: `${tag} matter ${i}`, description: "parallel write", status: "OPEN" }),
      ),
    );
    run.timingsMs.parallelCreate30Cases = Date.now() - started;
    expect(created.map((r) => r.status())).toEqual(Array(30).fill(201));
    const caseIds = await Promise.all(created.map(async (r) => Number((await r.json()).id)));
    expect(new Set(caseIds).size).toBe(30);
    const listed = await getJson<Array<{ id: number }>>(state.adminToken, `/v1/cases/?limit=100&search=${tag}`);
    expect(listed.map((c) => c.id).sort()).toEqual([...caseIds].sort());

    // 15 notes on one case at once, from all three writers.
    started = Date.now();
    const notes = await Promise.all(
      Array.from({ length: 15 }, (_, i) =>
        post(writers[i % writers.length], `/v1/cases/${caseIds[0]}/notes`, { content: `parallel note ${i}` }),
      ),
    );
    run.timingsMs.parallelCreate15Notes = Date.now() - started;
    expect(notes.map((r) => r.status())).toEqual(Array(15).fill(201));
    const [row] = await getJson<Array<{ notes_count: number }>>(state.adminToken, `/v1/cases/?search=${encodeURIComponent(`${tag} matter 0`)}&limit=1`);
    expect(row.notes_count).toBe(15);

    // Deadlines, clients and lawyer assignments in parallel.
    started = Date.now();
    const lawyerAId = (await getJson<{ id: number }>(state.lawyerA!.token, "/v1/users/me")).id;
    const [deadlines, clients, assigned] = await Promise.all([
      Promise.all(caseIds.slice(0, 12).map((caseId, i) =>
        post(writers[i % writers.length], "/v1/deadlines/", {
          title: `${tag} deadline ${i}`, deadline_type: "filing", case_id: caseId, deadline_date: daysFromNow(10 + i),
        }))),
      Promise.all(Array.from({ length: 12 }, (_, i) =>
        post(writers[i % writers.length], "/v1/clients/", { name: `${tag} client ${i}` }))),
      Promise.all(caseIds.slice(12, 22).map((caseId) =>
        api.patch(`${API_ORIGIN}/v1/cases/${caseId}/assign-lawyer`, { headers: bearer(state.adminToken), data: { lawyer_id: lawyerAId } }))),
    ]);
    run.timingsMs.parallelMixedWrites = Date.now() - started;
    expect(deadlines.map((r) => r.status()).every((s) => s === 200 || s === 201)).toBeTruthy();
    expect(clients.map((r) => r.status())).toEqual(Array(12).fill(201));
    expect(assigned.map((r) => r.status())).toEqual(Array(10).fill(200));
    const afterAssign = await getJson<Array<{ id: number; assigned_lawyer_id: number | null }>>(state.adminToken, `/v1/cases/?limit=100&search=${tag}`);
    const assignedIds = new Set(caseIds.slice(12, 22));
    expect(afterAssign.filter((c) => assignedIds.has(c.id)).every((c) => c.assigned_lawyer_id === lawyerAId)).toBeTruthy();

    run.counts.parallelWriters = writers.length;
    run.counts.parallelWrites = 30 + 15 + 12 + 12 + 10;
  });

  test("edit, assign and delete from the UI", async () => {
    const tag = `EDIT-${state.stamp}`;
    const caseRes = await post(state.adminToken, "/v1/cases/", { title: `${tag} matter`, description: "edit flows", status: "OPEN" });
    const caseId = Number((await expectOk(caseRes, "create case")).id);
    const client = await expectOk(await post(state.adminToken, "/v1/clients/", { name: `${tag} Holdings` }), "create client");
    const keep = await expectOk(await post(state.adminToken, "/v1/deadlines/", {
      title: `${tag} reply`, deadline_type: "filing", case_id: caseId, deadline_date: daysFromNow(7),
    }), "deadline 1");
    await expectOk(await post(state.adminToken, "/v1/deadlines/", {
      title: `${tag} hearing`, deadline_type: "hearing", case_id: caseId, deadline_date: daysFromNow(20),
    }), "deadline 2");
    const lawyerAId = (await getJson<{ id: number }>(state.lawyerA!.token, "/v1/users/me")).id;

    await uiLogin(page, state.adminEmail);
    await expect(page.locator('a[href="/cases"]')).toBeVisible();

    // Assign a lawyer from the case header.
    await page.goto(`/cases/${caseId}`);
    await page.getByRole("button", { name: "Unassigned" }).click();
    await page.locator("#assign-lawyer-select").selectOption(String(lawyerAId));
    await page.getByRole("dialog").getByRole("button", { name: "Assign", exact: true }).click();
    await expect(page.getByRole("button", { name: "Dana Lawyer" })).toBeVisible();

    // Edit a deadline's title.
    await page.locator("li", { hasText: `${tag} reply` }).getByRole("button", { name: "Edit Deadline" }).click();
    await page.locator("#deadline-title").fill(`${tag} reply (amended)`);
    await page.getByRole("button", { name: "Update Deadline" }).click();
    await expect(page.getByText(`${tag} reply (amended)`)).toBeVisible();

    // Delete the other deadline.
    await page.locator("li", { hasText: `${tag} hearing` }).getByRole("button", { name: "Delete deadline" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
    await expect(page.locator("li", { hasText: `${tag} hearing` })).toHaveCount(0);

    // Mark the amended one done.
    await page.locator("li", { hasText: `${tag} reply (amended)` }).getByRole("button", { name: "Mark as completed" }).click();
    await expect
      .poll(async () => {
        const detail = await getJson<{ deadlines: Array<{ id: number; title: string; is_completed: boolean }>; assigned_lawyer_id: number }>(
          state.adminToken, `/v1/cases/${caseId}`);
        const kept = detail.deadlines.find((d) => d.id === Number(keep.id));
        return [detail.assigned_lawyer_id, kept?.title, kept?.is_completed, detail.deadlines.length].join("|");
      })
      .toBe([lawyerAId, `${tag} reply (amended)`, true, 1].join("|"));

    // Assign the client from the cases list.
    await page.goto("/cases");
    await page.getByPlaceholder("Search cases...").fill(`${tag} matter`);
    await page.getByRole("button", { name: `Actions for ${tag} matter` }).click();
    await page.getByRole("button", { name: "Assign Client" }).click();
    const dialog = page.getByRole("dialog", { name: "Assign Client to Case" });
    await dialog.locator("#assign-client-select").selectOption(String(client.id));
    await dialog.getByRole("button", { name: "Assign Client" }).click();
    await expect(page.getByRole("row", { name: new RegExp(`${tag} matter`) }).getByText(`${tag} Holdings`)).toBeVisible();

    // Delete a document from the documents list.
    const filename = `e2e-delete-${state.stamp}.txt`;
    const uploaded = await expectOk(await api.post(`${API_ORIGIN}/v1/documents/`, {
      headers: bearer(state.adminToken),
      multipart: { file: { name: filename, mimeType: "text/plain", buffer: Buffer.from("to be deleted\n", "utf8") } },
    }), "upload");
    await page.goto("/documents");
    await page.getByRole("button", { name: `Actions for ${filename}` }).click();
    await page.getByRole("button", { name: "Delete", exact: true }).click();
    // The row leaves the list at once (optimistic); the server's answer comes after.
    const deleted = page.waitForResponse(
      (res) => res.url().includes(`/v1/documents/${uploaded.id}`) && res.request().method() === "DELETE",
    );
    await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
    await expect(page.getByRole("button", { name: `Actions for ${filename}` })).toHaveCount(0);
    expect((await deleted).status()).toBe(204);
    expect((await api.get(`${API_ORIGIN}/v1/documents/${uploaded.id}`, { headers: bearer(state.adminToken) })).status()).toBe(404);
    run.checks.uiEditAssignDelete = true;
  });

  test("edit and delete through the API show up in the UI", async () => {
    const tag = `API-${state.stamp}`;
    const caseId = Number((await expectOk(await post(state.adminToken, "/v1/cases/", { title: `${tag} draft`, status: "OPEN" }), "case")).id);
    const client = await expectOk(await post(state.adminToken, "/v1/clients/", { name: `${tag} Client` }), "client");

    const edited = await api.put(`${API_ORIGIN}/v1/cases/${caseId}`, {
      headers: bearer(state.lawyerA!.token), data: { title: `${tag} final`, status: "PENDING" },
    });
    expect(edited.status(), await edited.text()).toBe(200);
    await page.goto(`/cases/${caseId}`);
    await expect(page.getByRole("heading", { name: `${tag} final` })).toBeVisible();

    const clientEdit = await api.put(`${API_ORIGIN}/v1/clients/${client.id}`, {
      headers: bearer(state.adminToken), data: { phone_number: "050-7654321" },
    });
    expect(clientEdit.status(), await clientEdit.text()).toBe(200);
    await page.goto("/clients");
    await expect(page.getByRole("row", { name: new RegExp(`${tag} Client`) }).getByText("050-7654321")).toBeVisible();

    expect((await api.delete(`${API_ORIGIN}/v1/cases/${caseId}`, { headers: bearer(state.adminToken) })).status()).toBe(204);
    expect((await api.get(`${API_ORIGIN}/v1/cases/${caseId}`, { headers: bearer(state.adminToken) })).status()).toBe(404);
    run.checks.apiEditDelete = true;
  });

  test("two-factor authentication: set up, codes, replay and recovery", async ({ browser }) => {
    test.setTimeout(240_000);
    const lawyer = state.lawyerB!;
    const mfaPage = await newPage(browser);

    // Set up in Settings, as the lawyer would with an authenticator app.
    await uiLogin(mfaPage, lawyer.email);
    await expect(mfaPage.locator('a[href="/cases"]')).toBeVisible();
    await mfaPage.goto("/settings");
    await mfaPage.getByRole("button", { name: "Set up", exact: true }).click();
    const wizard = mfaPage.getByRole("dialog");
    const secret = (await wizard.locator("code").first().innerText()).replace(/\s/g, "");
    expect(secret.length).toBeGreaterThanOrEqual(16);
    await wizard.getByLabel("Authentication code").fill(await freshTotp(secret));
    await wizard.getByRole("button", { name: "Verify and turn on" }).click();
    const codeList = wizard.getByRole("list", { name: "Recovery codes" }).locator("li");
    await expect(codeList.first()).toBeVisible();
    const recoveryCodes = (await codeList.allInnerTexts()).map((c) => c.trim());
    expect(recoveryCodes.length).toBeGreaterThanOrEqual(8);
    await wizard.getByLabel("I saved these codes in a safe place").check();
    await wizard.getByRole("button", { name: "Done" }).click();
    await expect(mfaPage.getByText("On", { exact: true })).toBeVisible();

    // Password alone no longer signs in; a wrong code is refused; the right one works.
    // (Five code checks in this test: the API allows five per minute per account.)
    await signOut(mfaPage);
    await uiLogin(mfaPage, lawyer.email);
    await expect(mfaPage.getByRole("heading", { name: "Two-step verification" })).toBeVisible();
    await mfaPage.getByLabel("Authentication code").fill("000000");
    await mfaPage.getByRole("button", { name: "Verify" }).click();
    await expect(mfaPage.getByRole("alert").filter({ hasText: /isn't valid/i })).toBeVisible();
    const code = await freshTotp(secret, 15_000);
    await mfaPage.getByLabel("Authentication code").fill(code);
    await mfaPage.getByRole("button", { name: "Verify" }).click();
    await expect(mfaPage.locator('a[href="/cases"]')).toBeVisible();

    // The same code cannot be used twice.
    const passwordStep = await expectOk(await api.post(`${API_ORIGIN}/v1/auth/login`, { form: { username: lawyer.email, password: PASSWORD } }), "login");
    expect(passwordStep.mfa_required).toBe(true);
    const replay = await api.post(`${API_ORIGIN}/v1/auth/mfa/verify`, { data: { mfa_token: passwordStep.mfa_token, code } });
    expect(replay.status()).toBe(422);

    // A recovery code signs in once.
    await signOut(mfaPage);
    await uiLogin(mfaPage, lawyer.email);
    await mfaPage.getByRole("button", { name: "Use a recovery code" }).click();
    await mfaPage.getByLabel("Recovery code").fill(recoveryCodes[0]);
    await mfaPage.getByRole("button", { name: "Verify" }).click();
    await expect(mfaPage.locator('a[href="/cases"]')).toBeVisible();
    const again = await expectOk(await api.post(`${API_ORIGIN}/v1/auth/login`, { form: { username: lawyer.email, password: PASSWORD } }), "login");
    const reused = await api.post(`${API_ORIGIN}/v1/auth/mfa/verify`, { data: { mfa_token: again.mfa_token, code: recoveryCodes[0] } });
    expect(reused.status()).toBe(422);

    await mfaPage.context().close();
    run.checks.mfa = true;
  });

  test("SSO: only configured providers, forged callbacks refused", async () => {
    const providers = await expectOk(await api.get(`${API_ORIGIN}/v1/auth/providers`), "providers") as Record<string, boolean>;
    expect(Object.keys(providers).sort()).toEqual(["google", "microsoft"]);
    run.checks.ssoProviders = JSON.stringify(providers);

    const ssoPage = await newPage(page.context().browser()!);
    await ssoPage.goto("/login");
    await expect(ssoPage.locator("#login-email")).toBeVisible();
    for (const [provider, label] of [["google", "Continue with Google"], ["microsoft", "Continue with Microsoft"]] as const) {
      await expect(ssoPage.getByText(label)).toHaveCount(providers[provider] ? 1 : 0);

      const start = await api.get(`${API_ORIGIN}/v1/auth/login/${provider}`, { maxRedirects: 0 });
      if (providers[provider]) {
        expect(start.status()).toBe(307);
        const location = new URL(start.headers()["location"], API_ORIGIN);
        expect(location.hostname).toMatch(provider === "google" ? /accounts\.google\.com$/ : /login\.microsoftonline\.com$/);
        expect(location.searchParams.get("state")).toBeTruthy();
        expect(start.headers()["set-cookie"] || "").toMatch(/httponly/i);
      } else {
        expect(start.status()).toBe(501);
      }
    }
    expect((await api.get(`${API_ORIGIN}/v1/auth/login/github`, { maxRedirects: 0 })).status()).toBe(400);

    // A callback without the sign-in's state cookie is refused and explained, never signed in.
    const forged = await api.get(`${API_ORIGIN}/v1/auth/callback/google?code=forged&state=forged`, { maxRedirects: 0 });
    expect([302, 307]).toContain(forged.status());
    const target = new URL(forged.headers()["location"], UI);
    expect(target.pathname + target.search).toBe("/auth/callback?error=invalid_state");
    await ssoPage.goto("/auth/callback?error=invalid_state");
    await expect(ssoPage).toHaveURL(/\/login/);
    await expect(ssoPage.getByText(/sign-in request expired/i)).toBeVisible();
    await ssoPage.context().close();
    run.checks.sso = true;
  });

  test("platform admin console", async ({ browser }) => {
    const email = process.env.E2E_PLATFORM_ADMIN_EMAIL;
    const password = process.env.E2E_PLATFORM_ADMIN_PASSWORD;
    test.skip(!email || !password, "Set E2E_PLATFORM_ADMIN_EMAIL and E2E_PLATFORM_ADMIN_PASSWORD to cover /admin.");

    const adminPage = await newPage(browser);
    await adminPage.goto("/login");
    await adminPage.locator("#login-email").fill(email!);
    await adminPage.locator("#login-password").fill(password!);
    await adminPage.locator('form button[type="submit"]').click();
    await expect(adminPage).toHaveURL(/\/admin/);
    for (const screen of ["/admin", "/admin/organizations", "/admin/users", "/admin/ai-usage", "/admin/audit-logs"]) {
      const started = Date.now();
      await adminPage.goto(screen);
      await expect(adminPage.locator("h1").first()).toBeVisible();
      run.timingsMs[`admin${screen.replace(/\W/g, "_")}`] = Date.now() - started;
    }
    // The platform admin is kept out of a firm's workspace.
    await adminPage.goto("/cases");
    await expect(adminPage).toHaveURL(/\/admin/);

    const platformToken = await login(api, email!, password!);
    expect((await api.get(`${API_ORIGIN}/v1/admin/dashboard`, { headers: bearer(platformToken) })).status()).toBe(200);
    expect((await api.get(`${API_ORIGIN}/v1/admin/dashboard`, { headers: bearer(state.adminToken) })).status()).toBe(403);
    await adminPage.context().close();
    run.checks.platformAdmin = true;
  });

  test("the session survives a full browser restart, and sign-out ends it", async ({ playwright, browserName, channel, headless }) => {
    const profile = fs.mkdtempSync(path.join(os.tmpdir(), "lexflow-e2e-profile-"));
    const launch = () =>
      playwright[browserName].launchPersistentContext(profile, {
        channel, headless, baseURL: UI, locale: "en-US", viewport: { width: 1280, height: 860 },
      });

    let browserContext = await launch();
    let tab = browserContext.pages()[0] ?? (await browserContext.newPage());
    await tab.addInitScript(() => localStorage.setItem("lexflow_lang", "en"));
    await uiLogin(tab, state.lawyerA!.email);
    await expect(tab.locator('a[href="/cases"]')).toBeVisible();
    await browserContext.close(); // the whole browser process exits

    browserContext = await launch();
    tab = browserContext.pages()[0] ?? (await browserContext.newPage());
    const started = Date.now();
    await tab.goto("/");
    await expect(tab.locator('a[href="/cases"]')).toBeVisible();
    await expect(tab).not.toHaveURL(/\/login/);
    run.timingsMs.sessionRestoreAfterRestart = Date.now() - started;
    await signOut(tab);
    await browserContext.close();

    browserContext = await launch();
    tab = browserContext.pages()[0] ?? (await browserContext.newPage());
    await tab.goto("/");
    await expect(tab).toHaveURL(/\/login/);
    await browserContext.close();
    fs.rmSync(profile, { recursive: true, force: true });
    run.checks.sessionSurvivesRestart = true;
  });
});
