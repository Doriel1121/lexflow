import type { APIRequestContext, APIResponse } from "@playwright/test";

export const API_ORIGIN = process.env.E2E_API_URL || "http://localhost:8000";
export const PASSWORD = "Lexflow-E2e-2026!";

export const VOLUME = {
  clients: 100,
  cases: 200,
  notes: 30,
  deadlines: 30,
  documents: 9,
  /**
   * Extra accounts created through invite acceptance.
   * Acceptance is limited to 20 per hour per IP, and the visible viewer invite uses one of those.
   */
  apiUsers: 8,
} as const;

const ROLES = ["lawyer", "assistant", "viewer", "org_admin"] as const;

export type Session = { email: string; token: string; role: string };

type Json = Record<string, unknown>;

async function readBody(res: APIResponse): Promise<string> {
  try {
    return (await res.text()).slice(0, 600);
  } catch {
    return "";
  }
}

export async function expectOk(res: APIResponse, label: string): Promise<Json> {
  if (!res.ok()) {
    throw new Error(`${label} failed (${res.status()}): ${await readBody(res)}`);
  }
  const text = await res.text();
  if (!text) return {};
  return JSON.parse(text) as Json;
}

export async function login(
  request: APIRequestContext,
  email: string,
  password = PASSWORD,
): Promise<string> {
  const res = await request.post(`${API_ORIGIN}/v1/auth/login`, {
    form: { username: email, password },
  });
  const body = await expectOk(res, `login ${email}`);
  if (typeof body.access_token !== "string") {
    throw new Error(`login ${email} did not return an access token`);
  }
  return body.access_token;
}

export function bearer(token: string): { Authorization: string } {
  return { Authorization: `Bearer ${token}` };
}

/** A new firm through the public registration endpoint; returns its org admin. */
export async function registerFirm(
  request: APIRequestContext,
  email: string,
  organizationName: string,
): Promise<string> {
  const res = await request.post(`${API_ORIGIN}/v1/auth/register`, {
    data: { email, password: PASSWORD, full_name: "E2E Admin", organization_name: organizationName, accept_terms: true },
  });
  const body = await expectOk(res, `register ${email}`);
  if (typeof body.access_token !== "string") throw new Error(`register ${email} did not return an access token`);
  return body.access_token;
}

/**
 * Invite a member and accept the invitation as them. Acceptance is limited to 20 per hour
 * per IP, so every member a suite creates counts against that budget.
 */
export async function addMember(
  request: APIRequestContext,
  adminToken: string,
  email: string,
  role: string,
  fullName = `E2E ${role}`,
): Promise<Session> {
  const invite = await request.post(`${API_ORIGIN}/v1/invitations/`, {
    headers: bearer(adminToken),
    data: { email, role },
  });
  const inviteBody = await expectOk(invite, `invite ${email}`);
  const token = new URL(String(inviteBody.invite_link || "")).searchParams.get("token");
  if (!token) throw new Error(`invite ${email} did not return a token`);
  const accepted = await request.post(`${API_ORIGIN}/v1/invitations/accept`, {
    data: { token, password: PASSWORD, full_name: fullName, accept_terms: true },
  });
  await expectOk(accepted, `accept ${email}`);
  return { email, token: await login(request, email), role };
}

async function mapPool<T>(
  count: number,
  concurrency: number,
  worker: (index: number) => Promise<T>,
): Promise<T[]> {
  const results = new Array<T>(count);
  let cursor = 0;
  const runners = Array.from({ length: Math.min(concurrency, count) }, async () => {
    while (cursor < count) {
      const index = cursor;
      cursor += 1;
      results[index] = await worker(index);
    }
  });
  await Promise.all(runners);
  return results;
}

export async function seedVolume(
  request: APIRequestContext,
  adminToken: string,
  stamp: string,
): Promise<{
  needleClient: string;
  needleCase: string;
  needleCaseId: number;
  documentName: string;
  users: Session[];
  created: { clients: number; cases: number; notes: number; deadlines: number; documents: number; users: number };
}> {
  const headers = bearer(adminToken);
  const needleClient = `NEEDLE-CLIENT-${stamp}`;
  const needleCase = `NEEDLE-CASE-${stamp}`;

  const clientIds = await mapPool(VOLUME.clients, 8, async (i) => {
    const name = i === VOLUME.clients - 1 ? needleClient : `E2E Client ${stamp}-${i}`;
    const res = await request.post(`${API_ORIGIN}/v1/clients/`, {
      headers,
      data: {
        name,
        contact_person: `Contact ${i}`,
        contact_email: `client.${stamp}.${i}@example.com`,
        phone_number: `050${String(1000000 + i).slice(0, 7)}`,
        address: `${i} Rothschild Blvd, Tel Aviv`,
        is_high_risk: i % 17 === 0,
      },
    });
    const body = await expectOk(res, `create client ${i}`);
    return Number(body.id);
  });

  const caseIds = await mapPool(VOLUME.cases, 8, async (i) => {
    const title = i === 0 ? needleCase : `E2E Matter ${stamp}-${i}`;
    const res = await request.post(`${API_ORIGIN}/v1/cases/`, {
      headers,
      data: {
        title,
        description: `Synthetic matter ${i} for load test ${stamp}. Contract review, filings, and correspondence.`,
        status: i % 11 === 0 ? "PENDING" : i % 9 === 0 ? "CLOSED" : "OPEN",
        client_id: clientIds[i % clientIds.length],
      },
    });
    const body = await expectOk(res, `create case ${i}`);
    return Number(body.id);
  });

  await mapPool(VOLUME.notes, 6, async (i) => {
    const caseId = caseIds[i % caseIds.length];
    const res = await request.post(`${API_ORIGIN}/v1/cases/${caseId}/notes`, {
      headers,
      data: { content: `Load-test note ${i} on matter ${caseId}. Follow up with the client before the hearing.` },
    });
    await expectOk(res, `create note ${i}`);
  });

  await mapPool(VOLUME.deadlines, 6, async (i) => {
    const res = await request.post(`${API_ORIGIN}/v1/deadlines/`, {
      headers,
      data: {
        title: `Filing window ${stamp}-${i}`,
        deadline_type: i % 2 === 0 ? "filing" : "hearing",
        description: "Seeded deadline for volume coverage.",
        case_id: caseIds[i % caseIds.length],
        deadline_date: new Date(Date.UTC(2026, 11, 10 + (i % 15), 8, 0, 0)).toISOString(),
      },
    });
    await expectOk(res, `create deadline ${i}`);
  });

  let documentName = "";
  await mapPool(VOLUME.documents, 3, async (i) => {
    const name = `e2e-volume-${stamp}-${i}.txt`;
    if (i === 0) documentName = name;
    const res = await request.post(`${API_ORIGIN}/v1/documents/`, {
      headers,
      multipart: {
        file: {
          name,
          mimeType: "text/plain",
          buffer: Buffer.from(
            `LexFlow volume document ${i}. הסכם עקרונות ${stamp}. This text is searchable by filename only until processing finishes.\n`,
            "utf8",
          ),
        },
      },
    });
    await expectOk(res, `upload document ${i}`);
  });

  const users = await mapPool(VOLUME.apiUsers, 4, async (i) => {
    const role = ROLES[i % ROLES.length];
    const email = `e2e.${stamp}.${role}.${i}@example.com`;
    return addMember(request, adminToken, email, role, `E2E ${role} ${i}`);
  });

  return {
    needleClient,
    needleCase,
    needleCaseId: caseIds[0],
    documentName,
    users,
    created: {
      clients: clientIds.length,
      cases: caseIds.length,
      notes: VOLUME.notes,
      deadlines: VOLUME.deadlines,
      documents: VOLUME.documents,
      users: users.length,
    },
  };
}

export async function statusOf(
  request: APIRequestContext,
  token: string,
  method: "GET" | "POST",
  path: string,
  data?: Json,
): Promise<number> {
  const res = await request.fetch(`${API_ORIGIN}${path}`, {
    method,
    headers: bearer(token),
    data,
  });
  return res.status();
}
