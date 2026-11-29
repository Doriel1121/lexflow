import { expect, request as playwrightRequest, test, type APIRequestContext, type APIResponse, type Browser, type Page } from "@playwright/test";
import { API_ORIGIN, PASSWORD, addMember, bearer, expectOk, login, registerFirm, type Session } from "../helpers/api";
import { newRunMetrics, writeResults } from "../helpers/metrics";

/**
 * Edge cases and the reliability of the core workspace. One firm, plus a second firm
 * used only to prove isolation (two registrations, two invite acceptances).
 *
 * Catalog
 *  1. Bad input is rejected and never crashes the API
 *  2. One firm cannot read another's cases, clients, documents, or search hits
 *  3. Viewer, assistant, and org admin match the API's role rules
 *  4. Global search by case title stays 200 and returns the light case row
 *  5. Repeated reads and parallel writes stay consistent
 *  6. Documents: rejected types, a file attached to a case, download requires a session
 *  7. Case list filters, odd titles, and a missing case
 *  8. The new-client form tells the truth about the risk check, in English and Hebrew
 *  9. The client form is usable on a phone
 * 10. A viewer has no write controls and cannot open clients
 * 11. An assistant can write, can open clients, and cannot assign a lawyer
 * 12. Intake, collections, audit, and a wrong password change
 * 13. Changing a password retires the old one
 */

const UI = process.env.E2E_BASE_URL || "http://localhost:5173";
const run = newRunMetrics();

const state = {
  stamp: "",
  adminEmail: "",
  adminToken: "",
  viewer: null as Session | null,
  assistant: null as Session | null,
  openCaseId: 0,
  closedCaseId: 0,
  clientId: 0,
  documentId: 0,
  openTitle: "",
  closedTitle: "",
  hebrewTitle: "",
  quoteTitle: "",
  clientName: "",
};

let api: APIRequestContext;
let page: Page;

function futureIso(days: number): string {
  const date = new Date(Date.now() + days * 86_400_000);
  date.setUTCHours(9, 0, 0, 0);
  return date.toISOString();
}

async function post(token: string, url: string, data: Record<string, unknown>): Promise<APIResponse> {
  return api.post(`${API_ORIGIN}${url}`, { headers: bearer(token), data });
}

async function json<T>(res: APIResponse, label: string): Promise<T> {
  return (await expectOk(res, label)) as T;
}

async function newPage(browser: Browser, viewport = { width: 1440, height: 900 }): Promise<Page> {
  const context = await browser.newContext({ baseURL: UI, locale: "en-US", viewport });
  await context.addInitScript(() => {
    if (!localStorage.getItem("lexflow_lang")) localStorage.setItem("lexflow_lang", "en");
  });
  return context.newPage();
}

async function uiLogin(target: Page, email: string): Promise<void> {
  await target.goto("/login");
  await target.locator("#login-email").fill(email);
  await target.locator("#login-password").fill(PASSWORD);
  await target.locator('form button[type="submit"]').click();
  await expect(target.locator('a[href="/cases"]')).toBeVisible();
}

test.describe("LexFlow reliability", () => {
  test.describe.configure({ mode: "serial" });

  test.beforeAll(async ({ browser }) => {
    api = await playwrightRequest.newContext();
    state.stamp = String(Date.now());
    run.stamp = state.stamp;
    state.adminEmail = `e2e.${state.stamp}.rel.admin@example.com`;
    state.openTitle = `EDGE-OPEN-${state.stamp}`;
    state.closedTitle = `EDGE-CLOSED-${state.stamp}`;
    state.hebrewTitle = `תיק בדיקה ${state.stamp}`;
    state.quoteTitle = `O'Brien "quote" % ${state.stamp}`;
    state.clientName = `EDGE-CLIENT-${state.stamp}`;

    state.adminToken = await registerFirm(api, state.adminEmail, `E2E Reliability ${state.stamp}`);
    state.viewer = await addMember(api, state.adminToken, `e2e.${state.stamp}.rel.viewer@example.com`, "viewer", "Ruth Viewer");
    state.assistant = await addMember(api, state.adminToken, `e2e.${state.stamp}.rel.assistant@example.com`, "assistant", "Amit Assistant");

    const client = await json<{ id: number }>(
      await post(state.adminToken, "/v1/clients/", { name: state.clientName, is_high_risk: false }),
      "seed client",
    );
    state.clientId = client.id;
    const open = await json<{ id: number }>(
      await post(state.adminToken, "/v1/cases/", {
        title: state.openTitle,
        description: "open matter",
        status: "OPEN",
        client_id: client.id,
      }),
      "seed open case",
    );
    state.openCaseId = open.id;
    const closed = await json<{ id: number }>(
      await post(state.adminToken, "/v1/cases/", { title: state.closedTitle, description: "closed matter", status: "CLOSED" }),
      "seed closed case",
    );
    state.closedCaseId = closed.id;
    await json(await post(state.adminToken, "/v1/cases/", { title: state.hebrewTitle, description: "עברית", status: "OPEN" }), "hebrew case");
    await json(await post(state.adminToken, "/v1/cases/", { title: state.quoteTitle, description: "punctuation", status: "OPEN" }), "quote case");

    const uploaded = await json<{ id: number }>(
      await api.post(`${API_ORIGIN}/v1/documents/?case_id=${open.id}`, {
        headers: bearer(state.adminToken),
        multipart: {
          file: {
            name: `edge-attached-${state.stamp}.txt`,
            mimeType: "text/plain",
            buffer: Buffer.from(`Attached to case ${open.id}.\n`, "utf8"),
          },
        },
      }),
      "seed document",
    );
    state.documentId = uploaded.id;
    page = await newPage(browser);
  });

  test.afterAll(async () => {
    writeResults("metrics-reliability.json", run);
    await api?.dispose();
    await page?.context().close();
  });

  test("bad input is rejected without taking the API down", async () => {
    const anon = await api.get(`${API_ORIGIN}/v1/cases/?limit=1`);
    expect(anon.status()).toBe(401);

    expect((await post(state.adminToken, "/v1/cases/", { description: "no title" })).status()).toBe(422);
    expect((await post(state.adminToken, "/v1/cases/", { title: "bad status", status: "ARCHIVED" })).status()).toBe(422);
    expect((await api.get(`${API_ORIGIN}/v1/search?query=x`, { headers: bearer(state.adminToken) })).status()).toBe(422);
    expect((await api.get(`${API_ORIGIN}/v1/cases/999999999`, { headers: bearer(state.adminToken) })).status()).toBe(404);
    expect((await post(state.adminToken, "/v1/cases/999999999/notes", { content: "orphan" })).status()).toBe(404);
    expect((await post(state.adminToken, "/v1/deadlines/", { title: "bad", deadline_type: "not-a-type", deadline_date: futureIso(3) })).status()).toBe(422);
    expect((await post(state.adminToken, "/v1/cases/bulk-update", { case_ids: [] })).status()).toBe(400);
    expect((await post(state.assistant!.token, "/v1/cases/bulk-update", { case_ids: [state.openCaseId], status: "CLOSED" })).status()).toBe(403);

    const hostile = "'; DROP TABLE cases;--";
    const hostileCase = await json<{ id: number; title: string }>(
      await post(state.adminToken, "/v1/cases/", { title: `${hostile} ${state.stamp}`, status: "OPEN" }),
      "hostile title",
    );
    expect(hostileCase.title).toContain("DROP TABLE");
    const stillThere = await api.get(`${API_ORIGIN}/v1/cases/${state.openCaseId}`, { headers: bearer(state.adminToken) });
    expect(stillThere.status()).toBe(200);

    const huge = await post(state.adminToken, "/v1/cases/", { title: "A".repeat(4000), status: "OPEN" });
    expect([201, 422]).toContain(huge.status());
    expect(huge.status()).not.toBe(500);

    expect((await api.post(`${API_ORIGIN}/v1/auth/register`, {
      data: { email: `short.${state.stamp}@example.com`, password: "short", full_name: "Short", organization_name: "Short Firm", accept_terms: true },
    })).status()).toBe(400);
    expect((await api.post(`${API_ORIGIN}/v1/auth/register`, {
      data: { email: `noterms.${state.stamp}@example.com`, password: PASSWORD, full_name: "No Terms", organization_name: "No Terms Firm", accept_terms: false },
    })).status()).toBe(400);
    expect((await api.post(`${API_ORIGIN}/v1/auth/register`, {
      data: { email: state.adminEmail, password: PASSWORD, full_name: "Dup", organization_name: "Dup Firm", accept_terms: true },
    })).status()).toBe(400);

    expect((await post(state.adminToken, "/v1/invitations/", { email: `e2e.${state.stamp}.platform@example.com`, role: "admin" })).status()).toBe(403);
    expect((await post(state.adminToken, "/v1/invitations/", { email: state.viewer!.email, role: "lawyer" })).status()).toBe(400);

    const wrongPassword = await api.post(`${API_ORIGIN}/v1/auth/login`, { form: { username: state.adminEmail, password: "not-the-password" } });
    expect(wrongPassword.status()).toBe(401);
    const stillWorks = await api.post(`${API_ORIGIN}/v1/auth/login`, { form: { username: state.adminEmail, password: PASSWORD } });
    expect(stillWorks.status()).toBe(200);

    run.checks.badInputRejected = true;
  });

  test("a second firm cannot see the first firm's data", async () => {
    const otherEmail = `e2e.${state.stamp}.rel.other@example.com`;
    const otherToken = await registerFirm(api, otherEmail, `E2E Other ${state.stamp}`);

    const denied = async (path: string) =>
      (await api.get(`${API_ORIGIN}${path}`, { headers: bearer(otherToken) })).status();
    expect(await denied(`/v1/cases/${state.openCaseId}`)).toBe(404);
    expect([403, 404]).toContain(await denied(`/v1/clients/${state.clientId}`));
    expect([403, 404]).toContain(await denied(`/v1/documents/${state.documentId}`));
    expect((await post(otherToken, `/v1/cases/${state.openCaseId}/notes`, { content: "cross tenant" })).status()).toBe(404);

    const search = await json<{ cases: Array<{ title: string }>; clients: Array<{ name: string }> }>(
      await api.get(`${API_ORIGIN}/v1/search?query=${encodeURIComponent(state.openTitle)}`, { headers: bearer(otherToken) }),
      "other firm search",
    );
    expect(search.cases.map((row) => row.title)).not.toContain(state.openTitle);
    expect(search.clients.map((row) => row.name)).not.toContain(state.clientName);

    const list = await json<Array<{ title: string }>>(
      await api.get(`${API_ORIGIN}/v1/cases/?limit=100&search=${encodeURIComponent("EDGE-")}`, { headers: bearer(otherToken) }),
      "other firm list",
    );
    expect(list.map((row) => row.title)).not.toContain(state.openTitle);
    run.checks.tenantIsolation = true;
  });

  test("roles match the API", async () => {
    const viewer = state.viewer!.token;
    const assistant = state.assistant!.token;

    expect((await post(viewer, "/v1/cases/", { title: "viewer case", status: "OPEN" })).status()).toBe(403);
    expect((await post(viewer, "/v1/clients/", { name: "viewer client" })).status()).toBe(403);
    expect((await api.get(`${API_ORIGIN}/v1/clients/?limit=5`, { headers: bearer(viewer) })).status()).toBe(403);
    expect((await post(viewer, `/v1/cases/${state.openCaseId}/notes`, { content: "viewer note" })).status()).toBe(403);
    expect((await api.patch(`${API_ORIGIN}/v1/cases/${state.openCaseId}/assign-lawyer`, { headers: bearer(viewer), data: { lawyer_id: null } })).status()).toBe(403);
    expect((await api.get(`${API_ORIGIN}/v1/organizations/audit-logs`, { headers: bearer(viewer) })).status()).toBe(403);
    const viewerUpload = await api.post(`${API_ORIGIN}/v1/documents/`, {
      headers: bearer(viewer),
      multipart: { file: { name: "viewer.txt", mimeType: "text/plain", buffer: Buffer.from("no\n") } },
    });
    expect(viewerUpload.status()).toBe(403);
    expect((await api.get(`${API_ORIGIN}/v1/cases/${state.openCaseId}`, { headers: bearer(viewer) })).status()).toBe(200);

    const assistantCase = await post(assistant, "/v1/cases/", { title: `Assistant edge ${state.stamp}`, status: "OPEN" });
    expect(assistantCase.status()).toBe(201);
    expect((await api.get(`${API_ORIGIN}/v1/clients/?limit=5`, { headers: bearer(assistant) })).status()).toBe(200);
    expect((await api.patch(`${API_ORIGIN}/v1/cases/${state.openCaseId}/assign-lawyer`, {
      headers: bearer(assistant),
      data: { lawyer_id: null },
    })).status()).toBe(403);
    expect((await api.get(`${API_ORIGIN}/v1/organizations/audit-logs`, { headers: bearer(assistant) })).status()).toBe(403);
    expect((await api.get(`${API_ORIGIN}/v1/organizations/audit-logs`, { headers: bearer(state.adminToken) })).status()).toBe(200);

    run.checks.roleMatrix = true;
  });

  test("global search by case title returns the light row", async () => {
    const started = Date.now();
    const res = await api.get(`${API_ORIGIN}/v1/search?query=${encodeURIComponent(state.openTitle)}`, { headers: bearer(state.adminToken) });
    run.timingsMs.globalCaseSearch = Date.now() - started;
    expect(res.status()).toBe(200);
    const body = await res.json();
    const match = body.cases.find((row: { title: string }) => row.title === state.openTitle);
    expect(match).toBeTruthy();
    expect(typeof match.documents_count).toBe("number");
    expect(typeof match.notes_count).toBe("number");
    expect(match.client_name).toBe(state.clientName);
    expect(match.notes).toBeUndefined();
    expect(match.deadlines).toBeUndefined();

    const hebrew = await json<{ cases: Array<{ title: string }> }>(
      await api.get(`${API_ORIGIN}/v1/search?query=${encodeURIComponent("תיק בדיקה")}`, { headers: bearer(state.adminToken) }),
      "hebrew search",
    );
    expect(hebrew.cases.some((row) => row.title === state.hebrewTitle)).toBeTruthy();

    const quoted = await json<{ cases: Array<{ title: string }> }>(
      await api.get(`${API_ORIGIN}/v1/search?query=${encodeURIComponent("O'Brien")}`, { headers: bearer(state.adminToken) }),
      "quoted search",
    );
    expect(quoted.cases.some((row) => row.title === state.quoteTitle)).toBeTruthy();
    run.checks.globalCaseSearch = 200;
  });

  test("repeated reads and parallel writes stay consistent", async () => {
    const reads = await Promise.all(
      Array.from({ length: 12 }, () => api.get(`${API_ORIGIN}/v1/cases/${state.openCaseId}`, { headers: bearer(state.adminToken) })),
    );
    expect(reads.every((res) => res.status() === 200)).toBeTruthy();
    const titles = await Promise.all(reads.map(async (res) => (await res.json()).title as string));
    expect(new Set(titles).size).toBe(1);

    const noteWrites = await Promise.all(
      Array.from({ length: 8 }, (_, i) => post(state.adminToken, `/v1/cases/${state.openCaseId}/notes`, { content: `consistent note ${i}` })),
    );
    expect(noteWrites.every((res) => res.status() === 201)).toBeTruthy();
    const [listed] = await json<Array<{ notes_count: number }>>(
      await api.get(`${API_ORIGIN}/v1/cases/?limit=5&search=${encodeURIComponent(state.openTitle)}`, { headers: bearer(state.adminToken) }),
      "notes count",
    );
    expect(listed.notes_count).toBe(8);

    const [firstEdit, secondEdit] = await Promise.all([
      api.put(`${API_ORIGIN}/v1/cases/${state.closedCaseId}`, { headers: bearer(state.adminToken), data: { title: state.closedTitle, status: "CLOSED" } }),
      api.put(`${API_ORIGIN}/v1/cases/${state.closedCaseId}`, { headers: bearer(state.adminToken), data: { title: state.closedTitle, status: "PENDING" } }),
    ]);
    expect([firstEdit.status(), secondEdit.status()].every((code) => code === 200)).toBeTruthy();
    const after = await json<{ status: string }>(
      await api.get(`${API_ORIGIN}/v1/cases/${state.closedCaseId}`, { headers: bearer(state.adminToken) }),
      "after parallel edit",
    );
    expect(["CLOSED", "PENDING"]).toContain(after.status);
    await json(
      await api.put(`${API_ORIGIN}/v1/cases/${state.closedCaseId}`, { headers: bearer(state.adminToken), data: { title: state.closedTitle, status: "CLOSED" } }),
      "restore closed",
    );

    const page0 = await json<Array<{ id: number }>>(
      await api.get(`${API_ORIGIN}/v1/cases/?limit=1&skip=0`, { headers: bearer(state.adminToken) }),
      "page 0",
    );
    const pastEnd = await json<unknown[]>(
      await api.get(`${API_ORIGIN}/v1/cases/?limit=50&skip=5000`, { headers: bearer(state.adminToken) }),
      "past end",
    );
    expect(page0).toHaveLength(1);
    expect(pastEnd).toHaveLength(0);

    const closedOnly = await json<Array<{ title: string; status: string }>>(
      await api.get(`${API_ORIGIN}/v1/cases/?limit=50&search=${encodeURIComponent("EDGE-")}&status_filter=CLOSED`, { headers: bearer(state.adminToken) }),
      "closed filter",
    );
    expect(closedOnly.every((row) => row.status === "CLOSED")).toBeTruthy();
    expect(closedOnly.some((row) => row.title === state.closedTitle)).toBeTruthy();
    expect(closedOnly.some((row) => row.title === state.openTitle)).toBeFalsy();
    run.checks.consistency = true;
  });

  test("documents follow their rules", async () => {
    const rejected = await api.post(`${API_ORIGIN}/v1/documents/`, {
      headers: bearer(state.adminToken),
      multipart: { file: { name: "payload.exe", mimeType: "application/octet-stream", buffer: Buffer.from("MZ") } },
    });
    expect(rejected.status()).toBe(400);

    const detail = await json<{ documents: Array<{ id: number; filename: string }> }>(
      await api.get(`${API_ORIGIN}/v1/cases/${state.openCaseId}`, { headers: bearer(state.adminToken) }),
      "case documents",
    );
    expect(detail.documents.some((doc) => doc.id === state.documentId)).toBeTruthy();

    expect((await api.get(`${API_ORIGIN}/v1/documents/${state.documentId}/download-url`)).status()).toBe(401);
    const own = await api.get(`${API_ORIGIN}/v1/documents/${state.documentId}/download-url`, { headers: bearer(state.viewer!.token) });
    expect(own.status()).toBe(200);
    run.checks.documents = true;
  });

  test("the case list filters odd titles and a missing case", async () => {
    await uiLogin(page, state.adminEmail);
    await page.goto("/cases");
    await page.getByPlaceholder("Search cases...").fill("EDGE-");
    await page.getByLabel("Status").selectOption("closed");
    await expect(page.getByRole("row", { name: new RegExp(state.closedTitle) })).toBeVisible();
    await expect(page.getByRole("row", { name: new RegExp(state.openTitle) })).toHaveCount(0);
    await page.getByLabel("Status").selectOption("open");
    await expect(page.getByRole("row", { name: new RegExp(state.openTitle) })).toBeVisible();
    await expect(page.getByRole("row", { name: new RegExp(state.closedTitle) })).toHaveCount(0);

    await page.getByLabel("Status").selectOption("all");
    await page.getByPlaceholder("Search cases...").fill("תיק בדיקה");
    await expect(page.getByText(state.hebrewTitle).first()).toBeVisible();
    await page.getByPlaceholder("Search cases...").fill("O'Brien");
    await expect(page.getByText(state.quoteTitle).first()).toBeVisible();

    await page.goto("/cases/999999999");
    await expect(page.getByRole("heading", { name: "Error Loading Case" })).toBeVisible();

    await page.goto(`/cases/${state.openCaseId}`);
    await page.locator("section:has(#case-notes-title)").getByRole("button").click();
    await page.getByRole("button", { name: "Add Note" }).click();
    await expect(page.getByRole("dialog", { name: "Add Case Note" })).toBeVisible();
    await page.getByRole("button", { name: "Cancel" }).click();
    run.checks.caseListEdges = true;
  });

  test("the client form reports the risk check honestly", async () => {
    await page.goto("/clients/new");
    await expect(page.getByRole("heading", { name: "New client" })).toBeVisible();
    await expect(page.getByText("Not checked", { exact: true })).toBeVisible();
    await expect(page.getByText("No risk found", { exact: true })).toHaveCount(0);
    await page.getByRole("button", { name: "Save client" }).click();
    await expect(page).toHaveURL(/\/clients\/new/);
    expect(await page.locator("#client-name").evaluate((el: HTMLInputElement) => el.validity.valueMissing)).toBe(true);

    await page.locator("#client-name").fill("   ");
    await page.getByRole("button", { name: "Save client" }).click();
    await expect(page.getByRole("alert").filter({ hasText: /enter the entity/i })).toBeVisible();

    const uncheckedName = `Unchecked ${state.stamp}`;
    await page.locator("#client-name").fill(uncheckedName);
    await page.getByRole("button", { name: "Save client" }).click();
    await expect(page).toHaveURL(/\/clients\/?$/);
    await expect(page.getByRole("row", { name: new RegExp(uncheckedName) })).toBeVisible();
    const listed = await json<Array<{ name: string; is_high_risk: boolean }>>(
      await api.get(`${API_ORIGIN}/v1/clients/?limit=100`, { headers: bearer(state.adminToken) }),
      "clients after unchecked save",
    );
    const saved = listed.find((row) => row.name === uncheckedName);
    expect(saved?.is_high_risk).toBe(false);

    await page.goto("/clients/new");
    const query = `E2E Entity ${state.stamp}`;
    const verdict = await api.get(`${API_ORIGIN}/v1/risk/verify?query=${encodeURIComponent(query)}`, { headers: bearer(state.adminToken) });
    await page.getByLabel("Risk check and auto-fill").fill(query);
    await page.getByRole("button", { name: "Check entity" }).click();
    if (verdict.status() !== 200) {
      await expect(page.getByRole("alert").filter({ hasText: /isn't available/i })).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText("Not checked", { exact: true })).toBeVisible();
      run.checks.riskCheck = "unavailable";
    } else {
      const body = await verdict.json();
      const badge = body.is_high_risk ? "High risk" : "No risk found";
      await expect(page.getByText(badge, { exact: true }).first()).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText("Not checked", { exact: true })).toHaveCount(0);
      if (!body.auto_fill_name) await page.locator("#client-name").fill(query);
      await page.getByRole("button", { name: "Save client" }).click();
      await expect(page).toHaveURL(/\/clients\/?$/);
      const after = await json<Array<{ name: string; is_high_risk: boolean; risk_notes: string | null }>>(
        await api.get(`${API_ORIGIN}/v1/clients/?limit=100`, { headers: bearer(state.adminToken) }),
        "clients after check",
      );
      const checked = after.find((row) => row.name === (body.auto_fill_name || query));
      expect(checked).toBeTruthy();
      expect(checked?.is_high_risk).toBe(!!body.is_high_risk);
      if (body.is_high_risk) expect((checked?.risk_notes || "").length).toBeGreaterThan(0);
      run.checks.riskCheck = body.is_high_risk ? "high" : "clear";
    }

    await page.getByRole("button", { name: "Toggle language" }).click();
    await page.goto("/clients/new");
    await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
    await expect(page.getByRole("heading", { name: "לקוח חדש" })).toBeVisible();
    await expect(page.getByText("לא נבדק", { exact: true })).toBeVisible();
    await expect(page.getByLabel("שם הישות הרשמי *")).toBeVisible();
    await page.getByRole("button", { name: "החלף שפה" }).click();
    await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
    run.checks.clientFormHonest = true;
  });

  test("the client form works on a phone", async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/clients/new");
    const name = page.locator("#client-name");
    const phone = page.locator("#client-phone_number");
    await expect(name).toBeVisible();
    await expect(page.getByRole("button", { name: "Save client" })).toBeVisible();
    const nameBox = await name.boundingBox();
    const phoneBox = await phone.boundingBox();
    expect(nameBox && phoneBox).toBeTruthy();
    expect(nameBox!.width).toBeGreaterThan(200);
    expect(phoneBox!.y).toBeGreaterThan(nameBox!.y + nameBox!.height);
    await page.setViewportSize({ width: 1440, height: 900 });
    run.checks.phoneLayout = true;
  });

  test("a viewer has no write controls and cannot open clients", async ({ browser }) => {
    const viewerPage = await newPage(browser);
    await uiLogin(viewerPage, state.viewer!.email);
    await viewerPage.goto("/");
    await expect(viewerPage.getByRole("link", { name: /New Case/ })).toHaveCount(0);
    await expect(viewerPage.locator('a[href="/clients"]')).toHaveCount(0);
    await viewerPage.goto("/cases");
    await expect(viewerPage.getByRole("button", { name: "New Case" })).toHaveCount(0);
    await viewerPage.goto("/cases?newCase=true");
    await expect(viewerPage.locator("#create-case-title")).toHaveCount(0);
    await viewerPage.goto(`/cases/${state.openCaseId}`);
    await expect(viewerPage.getByRole("button", { name: "Add New Deadline" })).toHaveCount(0);
    await expect(viewerPage.locator("section:has(#case-notes-title)").getByRole("button")).toHaveCount(0);
    await viewerPage.goto("/clients");
    await expect(viewerPage).not.toHaveURL(/\/clients/);
    await viewerPage.goto("/team");
    await expect(viewerPage).not.toHaveURL(/\/team/);
    await viewerPage.context().close();
    run.checks.viewerUi = true;
  });

  test("an assistant can write and open clients, and cannot assign a lawyer", async ({ browser }) => {
    const assistantPage = await newPage(browser);
    await uiLogin(assistantPage, state.assistant!.email);
    await assistantPage.goto("/cases");
    await expect(assistantPage.locator("#main-content").getByRole("button", { name: "New Case" })).toBeVisible();
    await expect(assistantPage.locator('a[href="/clients"]')).toBeVisible();
    await assistantPage.goto("/clients");
    await expect(assistantPage).toHaveURL(/\/clients/);
    await expect(assistantPage.getByRole("heading", { name: "Clients" })).toBeVisible();
    await expect(assistantPage.getByText(state.clientName).first()).toBeVisible();
    await assistantPage.goto(`/cases/${state.openCaseId}`);
    await expect(assistantPage.getByRole("button", { name: "Add New Deadline" })).toBeVisible();
    await expect(assistantPage.getByRole("button", { name: "Unassigned" })).toHaveCount(0);
    await expect(assistantPage.getByText("Unassigned", { exact: true })).toBeVisible();
    await assistantPage.goto("/settings/audit-logs");
    await expect(assistantPage).not.toHaveURL(/audit-logs/);
    await assistantPage.context().close();
    run.checks.assistantUi = true;
  });

  test("intake, collections, audit, and a rejected password change", async () => {
    await page.goto("/email");
    await expect(page.getByRole("heading", { name: "Intake" })).toBeVisible();
    await page.goto("/collections");
    await expect(page.getByRole("heading", { name: "Collections" })).toBeVisible();
    await page.goto("/settings/audit-logs");
    await expect(page.getByRole("heading", { name: /Audit Logs/ })).toBeVisible();
    await page.getByPlaceholder("Search events or resources…").fill("case_create");
    await expect(page.getByText("case_create").first()).toBeVisible();

    await page.goto("/settings");
    await page.locator("#current-password").fill("wrong-password");
    await page.locator("#new-password").fill("Lexflow-E2e-Rotate-2026!");
    await page.locator("#confirm-new-password").fill("Lexflow-E2e-Rotate-2026!");
    await page.getByRole("button", { name: "Update password" }).click();
    await expect(page.getByRole("alert").filter({ hasText: /current password is incorrect/i })).toBeVisible();
    const still = await api.post(`${API_ORIGIN}/v1/auth/login`, { form: { username: state.adminEmail, password: PASSWORD } });
    expect(still.status()).toBe(200);
    run.checks.secondaryScreens = true;
  });

  test("changing a password retires the old one", async () => {
    const next = "Lexflow-E2e-Rotate-2026!";
    const changed = await api.post(`${API_ORIGIN}/v1/auth/change-password`, {
      headers: bearer(state.assistant!.token),
      data: { current_password: PASSWORD, new_password: next },
    });
    expect(changed.status()).toBe(200);
    expect((await api.post(`${API_ORIGIN}/v1/auth/login`, { form: { username: state.assistant!.email, password: PASSWORD } })).status()).toBe(401);
    expect((await api.post(`${API_ORIGIN}/v1/auth/login`, { form: { username: state.assistant!.email, password: next } })).status()).toBe(200);
    const wrongCurrent = await api.post(`${API_ORIGIN}/v1/auth/change-password`, {
      headers: bearer((await changed.json()).access_token),
      data: { current_password: PASSWORD, new_password: "Lexflow-E2e-Again-2026!" },
    });
    expect(wrongCurrent.status()).toBe(400);
    run.checks.passwordRotation = true;
  });

  test("a LIKE wildcard search does not return every case", async () => {
    const res = await api.get(`${API_ORIGIN}/v1/search?query=${encodeURIComponent("%_")}`, { headers: bearer(state.adminToken) });
    expect(res.status()).toBe(200);
    const body = await res.json();
    const titles = (body.cases as Array<{ title: string }>).map((row) => row.title);
    expect(titles).not.toContain(state.openTitle);
    run.checks.likeWildcardsEscaped = true;
  });
});
