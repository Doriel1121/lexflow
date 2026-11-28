// LexFlow Connector — service worker.
//
// Holds the paired device token (chrome.storage.local) and talks to the LexFlow API.
// Court documents are downloaded with the lawyer's own Net HaMishpat session (cookies of
// the browser), then uploaded to LexFlow. No court credential is ever stored or sent.

const DEFAULTS = { apiBase: "http://localhost:8000", token: null, adapter: null, captureMode: false, captures: [] };

// One-click connect: which LexFlow API belongs to which LexFlow app origin. The extension
// decides the API from the page's origin — a page can never point the token (or the court
// documents synced later) at another server. Keep in step with the manifest's bridge matches.
const APP_TO_API = {
  "http://localhost:5173": "http://localhost:8000",
  "https://app.lexflow.co.il": "https://api.lexflow.co.il",
};

async function settings() {
  return { ...DEFAULTS, ...(await chrome.storage.local.get(Object.keys(DEFAULTS))) };
}

async function api(path, { method = "GET", body, form } = {}) {
  const { apiBase, token } = await settings();
  if (!token) throw new Error("not paired");
  const headers = { "X-LexFlow-Connector": token };
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(`${apiBase}/v1/connector/netlaw${path}`, {
    method,
    headers,
    body: form || (body ? JSON.stringify(body) : undefined),
  });
  if (response.status === 401) {
    await chrome.storage.local.set({ token: null });
    throw new Error("token revoked — pair again");
  }
  if (!response.ok) throw new Error(`LexFlow ${response.status}`);
  return response.json();
}

async function refreshAdapter() {
  try {
    const adapter = await api("/adapter");
    await chrome.storage.local.set({ adapter, adapterFetchedAt: Date.now() });
    return adapter;
  } catch (error) {
    return (await settings()).adapter;
  }
}

// The browser's name for the device list in LexFlow ("Edge · Connector"). Chromium lists its
// brands in random order with a decoy entry ("Not?A_Brand"), so pick the known ones by name.
function browserName() {
  const brands = (navigator.userAgentData?.brands || []).map((b) => b.brand);
  const known = ["Microsoft Edge", "Google Chrome", "Brave", "Opera", "Vivaldi"].find((name) => brands.includes(name));
  if (known) return known.replace(/^(Microsoft|Google) /, "");
  return /\bEdg\//.test(navigator.userAgent) ? "Edge" : "Chrome";
}

async function pair(apiBase, code) {
  const response = await fetch(`${apiBase}/v1/connector/netlaw/pair`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code, device_label: `${browserName()} · Connector` }),
  });
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "pairing failed");
  const { token } = await response.json();
  await chrome.storage.local.set({ apiBase, token });
  await refreshAdapter();
  return { paired: true };
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function syncCase(caseData) {
  const { adapter } = await settings();
  const result = await api("/sync", { method: "POST", body: { adapter_version: adapter?.version, cases: [caseData] } });
  const byId = Object.fromEntries((caseData.documents || []).map((d) => [d.external_id, d]));
  const delay = adapter?.pacing?.min_delay_ms || 1500;
  for (const needed of result.documents_needed || []) {
    const doc = byId[needed.external_id];
    if (!doc || !doc.download) continue;
    try {
      // The lawyer's own session downloads it (same browser, same cookies).
      const response = await fetch(doc.download, { credentials: "include" });
      if (!response.ok) continue;
      const blob = await response.blob();
      const form = new FormData();
      const extension = (blob.type || "").includes("pdf") ? ".pdf" : "";
      form.append("file", blob, `${(doc.title || needed.external_id).slice(0, 80)}${extension}`);
      form.append("external_id", needed.external_id);
      form.append("case_number", needed.case_number);
      if (doc.title) form.append("title", doc.title);
      if (doc.kind) form.append("kind", doc.kind);
      if (doc.filed_at) form.append("filed_at", doc.filed_at);
      await api("/documents", { method: "POST", form });
    } catch (_) {
      /* reported by the content script's telemetry; next sync retries */
    }
    await pause(delay); // human pace, never a burst
  }
  return result;
}

const handlers = {
  async state() {
    const s = await settings();
    const adapter = s.token ? (s.adapter || (await refreshAdapter())) : null;
    return { paired: !!s.token, apiBase: s.apiBase, adapter, captureMode: s.captureMode, captures: s.captures.length };
  },
  pair: ({ apiBase, code }) => pair(apiBase, code),
  async "pair-from-app"({ code }, sender) {
    const origin = sender && (sender.origin || (sender.url && new URL(sender.url).origin));
    const apiBase = APP_TO_API[origin];
    if (!apiBase || sender.id !== chrome.runtime.id) throw new Error("not a LexFlow page");
    return pair(apiBase, String(code).trim().toUpperCase());
  },
  async unpair() {
    await chrome.storage.local.set({ token: null, adapter: null });
    return { paired: false };
  },
  "refresh-adapter": () => refreshAdapter(),
  "sync-case": ({ case: caseData }) => syncCase(caseData),
  "pending-filings": ({ caseNumber }) => api(`/filings/pending?case_number=${encodeURIComponent(caseNumber || "")}`),
  async "remember-filing"({ workflowId }) {
    await chrome.storage.session.set({ pendingWorkflowId: workflowId });
    return { ok: true };
  },
  async "confirm-filing"({ reference, filedAt }) {
    const { pendingWorkflowId } = await chrome.storage.session.get("pendingWorkflowId");
    if (!pendingWorkflowId) return { status: "no-pending-filing" };
    const result = await api(`/filings/${pendingWorkflowId}/confirm`, {
      method: "POST",
      body: { reference, filed_at: filedAt },
    });
    await chrome.storage.session.remove("pendingWorkflowId");
    return result;
  },
  async telemetry({ event }) {
    const { adapter } = await settings();
    await api("/telemetry", { method: "POST", body: [{ adapter_version: adapter?.version, ...event }] }).catch(() => null);
    return { ok: true };
  },
  async "set-capture"({ enabled }) {
    await chrome.storage.local.set({ captureMode: !!enabled });
    return { captureMode: !!enabled };
  },
  async capture({ page }) {
    const { captures } = await settings();
    await chrome.storage.local.set({ captures: [...captures.slice(-49), page] });
    return { ok: true };
  },
  async "export-captures"() {
    const { captures } = await settings();
    const url = `data:application/json;charset=utf-8,${encodeURIComponent(JSON.stringify(captures, null, 1))}`;
    await chrome.downloads.download({ url, filename: `lexflow-netlaw-capture-${Date.now()}.json` });
    await chrome.storage.local.set({ captures: [] });
    return { exported: captures.length };
  },
};

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  const handler = handlers[message && message.type];
  if (!handler) return false;
  Promise.resolve(handler(message, sender))
    .then(reply)
    .catch((error) => reply({ error: String(error && error.message || error) }));
  return true; // async reply
});

chrome.runtime.onInstalled.addListener(() => chrome.alarms.create("adapter-refresh", { periodInMinutes: 60 }));
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "adapter-refresh") refreshAdapter();
});
