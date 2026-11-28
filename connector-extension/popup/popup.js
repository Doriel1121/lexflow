const $ = (id) => document.getElementById(id);
const send = (message) => chrome.runtime.sendMessage(message);

function say(text, isError = false) {
  $("message").textContent = text || "";
  $("message").className = isError ? "error" : "";
}

async function render() {
  const state = await send({ type: "state" });
  $("pair").hidden = !!state.paired;
  $("paired").hidden = !state.paired;
  $("apiBase").value = state.apiBase || "";
  if (state.paired) {
    $("apiShown").textContent = state.apiBase;
    const adapter = state.adapter || {};
    $("adapterLine").textContent = adapter.verified
      ? `מתאם נט המשפט ${adapter.version} פעיל`
      : `מתאם ${adapter.version || "?"} — במצב תיעוד בלבד עד להשלמת הכיול`;
    $("capture").checked = !!state.captureMode;
    $("captureCount").textContent = state.captures || 0;
  }
}

$("pairButton").addEventListener("click", async () => {
  const apiBase = $("apiBase").value.trim().replace(/\/+$/, "");
  const code = $("code").value.trim().toUpperCase();
  if (!apiBase || !code) return say("יש למלא כתובת וקוד", true);
  try {
    // Ask for access to this LexFlow address only (optional host permission).
    const granted = await chrome.permissions.request({ origins: [`${new URL(apiBase).origin}/*`] });
    if (!granted) return say("נדרשת הרשאה לכתובת LexFlow", true);
    const result = await send({ type: "pair", apiBase, code });
    if (result.error) return say(result.error, true);
    say("החיבור הושלם");
    render();
  } catch (error) {
    say(String(error.message || error), true);
  }
});

$("unpair").addEventListener("click", async () => {
  await send({ type: "unpair" });
  say("נותק. ניתן גם לבטל את המכשיר ב-LexFlow → הגדרות.");
  render();
});

$("capture").addEventListener("change", async (event) => {
  await send({ type: "set-capture", enabled: event.target.checked });
  say(event.target.checked ? "מצב תיעוד הופעל — דפדפו בעמודי נט המשפט" : "מצב תיעוד כובה");
});

$("exportCaptures").addEventListener("click", async () => {
  const result = await send({ type: "export-captures" });
  say(result.error ? result.error : `יוצאו ${result.exported} עמודים`, !!result.error);
  render();
});

render();
