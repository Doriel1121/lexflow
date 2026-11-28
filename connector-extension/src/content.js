// LexFlow Connector — content script on Net HaMishpat pages.
//
// Runs inside the lawyer's own logged-in session. It never reads or stores credentials.
// What it does depends on the page type the adapter recognises:
//   case_page            → reports the case (hearings, documents) to LexFlow (passive sync)
//   filing_form          → shows the "LexFlow packages" panel: attach volumes, fill fields
//   filing_confirmation  → reads the reference number and records the filing in LexFlow
/* global LexAdapter */

(async () => {
  const send = (message) => chrome.runtime.sendMessage(message);
  const state = await send({ type: "state" });
  if (!state || !state.paired) return;

  const adapter = state.adapter || {};
  const pageType = LexAdapter.matchPage(adapter, location.href);
  const page = pageType ? adapter.pages[pageType] : null;
  const report = (ok, error) => send({ type: "telemetry", event: { page_type: pageType || "unknown", ok, error } });

  if (state.captureMode) {
    showBanner("מצב תיעוד פעיל — מבנה העמוד נשמר ללא תוכן אישי", "capture");
    await send({ type: "capture", page: { url_shape: location.pathname, captured_at: new Date().toISOString(), tree: LexAdapter.capture() } });
  }
  if (!adapter.verified || !page) return;

  if (pageType === "case_page") {
    const data = LexAdapter.extractCasePage(page);
    if (!data) return report(false, "case_number not found");
    const result = await send({ type: "sync-case", case: data });
    report(!!result && !result.error, result && result.error);
    if (result && result.documents_needed && result.documents_needed.length) {
      showBanner(`LexFlow מסנכרן ${result.documents_needed.length} מסמכים חדשים מהתיק`, "info");
    }
  }

  if (pageType === "filing_form" && LexAdapter.ready(page, ["case_number", "file_input"])) {
    const caseNumber = LexAdapter.text(document, page.fields.case_number);
    const pending = await send({ type: "pending-filings", caseNumber });
    if (pending && pending.filings && pending.filings.length) renderFilingPanel(page, pending.filings);
  }

  if (pageType === "filing_confirmation" && LexAdapter.ready(page, ["reference"])) {
    const reference = LexAdapter.text(document, page.fields.reference);
    const filedAt = LexAdapter.text(document, page.fields.filed_at);
    const result = await send({ type: "confirm-filing", reference, filedAt });
    if (result && result.status === "filed") showBanner(`ההגשה נרשמה ב-LexFlow (אסמכתא ${reference})`, "success");
    report(!!result && result.status === "filed", result && result.error);
  }

  function showBanner(message, kind) {
    const el = document.createElement("div");
    el.className = `lexflow-banner lexflow-${kind}`;
    el.dir = "rtl";
    el.textContent = message;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 8000);
  }

  function renderFilingPanel(formPage, filings) {
    const panel = document.createElement("aside");
    panel.className = "lexflow-panel";
    panel.dir = "rtl";
    const title = document.createElement("h2");
    title.textContent = "חבילות מוכנות להגשה — LexFlow";
    panel.appendChild(title);
    for (const filing of filings) {
      const card = document.createElement("div");
      card.className = "lexflow-card";
      const name = document.createElement("strong");
      name.textContent = `${filing.title || "מסמך"} · ${filing.pages || "?"} עמ'`;
      card.appendChild(name);
      const list = document.createElement("ul");
      for (const volume of filing.volumes) {
        const item = document.createElement("li");
        item.textContent = volume.filename;
        list.appendChild(item);
      }
      card.appendChild(list);
      const button = document.createElement("button");
      button.textContent = "צרף לטופס";
      button.addEventListener("click", () => attach(formPage, filing, button));
      card.appendChild(button);
      const note = document.createElement("p");
      note.textContent = "הקבצים יצורפו והתיאור ימולא. בדקו ולחצו על הגשה בעצמכם.";
      card.appendChild(note);
      panel.appendChild(card);
    }
    document.body.appendChild(panel);
  }

  async function attach(formPage, filing, button) {
    button.disabled = true;
    button.textContent = "מצרף…";
    try {
      const input = document.querySelector(formPage.fields.file_input);
      if (!input) throw new Error("file input not found");
      const transfer = new DataTransfer();
      for (const volume of filing.volumes) {
        const response = await fetch(volume.download_url);
        if (!response.ok) throw new Error(`download failed (${response.status})`);
        const blob = await response.blob();
        transfer.items.add(new File([blob], volume.filename, { type: "application/pdf" }));
      }
      input.files = transfer.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
      if (formPage.fields.description) {
        const description = document.querySelector(formPage.fields.description);
        if (description) {
          description.value = filing.title || "";
          description.dispatchEvent(new Event("input", { bubbles: true }));
        }
      }
      await send({ type: "remember-filing", workflowId: filing.workflow_id });
      button.textContent = "צורף — לחצו על הגשה";
      report(true);
    } catch (error) {
      button.disabled = false;
      button.textContent = "צרף לטופס";
      showBanner("הצירוף נכשל — צרפו ידנית את הקבצים מ-LexFlow", "error");
      report(false, String(error && error.message || error));
    }
  }
})();
