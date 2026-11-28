// Multi-tenant platform load test — measures the launch SLOs in PRODUCTION_READINESS_PLAN.md §8.
//
//   k6 run -e BASE_URL=https://staging-api.example.com \
//          -e USERS='[{"email":"a@firm1.co.il","password":"..."},{"email":"b@firm2.co.il","password":"..."}]' \
//          scripts/load/k6_platform.js
//
// Use accounts from SEVERAL firms (tenant isolation + per-firm fairness are part of the
// test) on a STAGING environment with production-like data — never production.
// Ask AI calls cost money: ASK_RATE controls them (default: 1 per 20 iterations).
import http from "k6/http";
import { check, group, sleep } from "k6";
import { Trend, Rate } from "k6/metrics";

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
const USERS = JSON.parse(__ENV.USERS || "[]");
const ASK_RATE = Number(__ENV.ASK_RATE || 0.05);
const UPLOAD_RATE = Number(__ENV.UPLOAD_RATE || 0.05);
const QUERIES = ["הסכם שכירות", "מועד הגשת כתב הגנה", "פיצוי מוסכם", "termination clause", "תצהיר"];

const askFirstByte = new Trend("ask_ai_time_to_first_byte", true);
const crossTenantLeak = new Rate("cross_tenant_leak");

export const options = {
  scenarios: {
    browse: {
      executor: "ramping-vus",
      stages: [
        { duration: "2m", target: 20 },
        { duration: "5m", target: 100 },
        { duration: "5m", target: 200 },
        { duration: "2m", target: 0 },
      ],
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    "http_req_duration{kind:list}": ["p(95)<300"],
    "http_req_duration{kind:detail}": ["p(95)<300"],
    "http_req_duration{kind:search}": ["p(95)<1500"],
    ask_ai_time_to_first_byte: ["p(95)<3000"],
    cross_tenant_leak: ["rate==0"],
  },
};

export function setup() {
  if (USERS.length < 2) throw new Error("Provide USERS with accounts from at least two firms.");
  return USERS.map((u) => {
    const res = http.post(`${BASE_URL}/v1/auth/login`, { username: u.email, password: u.password });
    check(res, { "login ok": (r) => r.status === 200 && !!r.json("access_token") });
    return { token: res.json("access_token") };
  });
}

function headers(token, kind) {
  return { headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, tags: { kind } };
}

export default function (sessions) {
  const me = sessions[__VU % sessions.length];
  const other = sessions[(__VU + 1) % sessions.length];

  group("documents", () => {
    const list = http.get(`${BASE_URL}/v1/documents/?limit=50`, headers(me.token, "list"));
    check(list, { "list 200": (r) => r.status === 200 });
    const docs = list.status === 200 ? list.json() : [];
    if (docs.length) {
      const doc = docs[Math.floor(Math.random() * docs.length)];
      const detail = http.get(`${BASE_URL}/v1/documents/${doc.id}`, headers(me.token, "detail"));
      check(detail, { "detail 200": (r) => r.status === 200 });
      // Isolation probe: another firm must never read this document.
      const probe = http.get(`${BASE_URL}/v1/documents/${doc.id}`, headers(other.token, "detail"));
      crossTenantLeak.add(probe.status === 200 && other.token !== me.token);
    }
  });

  group("cases & deadlines", () => {
    check(http.get(`${BASE_URL}/v1/cases/?limit=50`, headers(me.token, "list")), { "cases 200": (r) => r.status === 200 });
    check(http.get(`${BASE_URL}/v1/deadlines/summary`, headers(me.token, "list")), { "summary 200": (r) => r.status === 200 });
  });

  group("search", () => {
    const q = encodeURIComponent(QUERIES[Math.floor(Math.random() * QUERIES.length)]);
    const res = http.get(`${BASE_URL}/v1/documents/semantic-search?query=${q}&limit=10`, headers(me.token, "search"));
    check(res, { "search ok": (r) => r.status === 200 || r.status === 503 });
  });

  if (Math.random() < ASK_RATE) {
    group("ask ai (stream)", () => {
      const res = http.post(
        `${BASE_URL}/v1/ai/ask/stream`,
        JSON.stringify({ question: QUERIES[Math.floor(Math.random() * QUERIES.length)], top_k: 6 }),
        headers(me.token, "ai")
      );
      askFirstByte.add(res.timings.waiting);
      check(res, { "ask stream 200": (r) => r.status === 200 && r.body.includes("event: done") });
    });
  }

  if (Math.random() < UPLOAD_RATE) {
    group("upload", () => {
      const body = { file: http.file(`load test ${Date.now()} הסכם לדוגמה`, `load-${__VU}-${__ITER}.txt`, "text/plain") };
      const res = http.post(`${BASE_URL}/v1/documents/`, body, {
        headers: { Authorization: `Bearer ${me.token}` },
        tags: { kind: "upload" },
      });
      check(res, { "upload accepted": (r) => r.status === 201 || r.status === 429 });
    });
  }

  sleep(1 + Math.random() * 2);
}
