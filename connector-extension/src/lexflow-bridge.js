// LexFlow Connector — bridge on LexFlow's own pages (one-click connect).
//
// A lawyer who is logged in to LexFlow clicks "Connect this browser" in Settings. The page
// creates a one-time pairing code with the lawyer's session and hands it to the extension
// here, so nothing is copied or typed. Only LexFlow origins listed in the manifest load this
// script, the API address is chosen by the extension from the page's origin (never taken
// from the page), and the device token never goes back to the page.
(() => {
  const reply = (message) =>
    window.postMessage({ source: "lexflow-connector", version: chrome.runtime.getManifest().version, ...message },
      location.origin);

  window.addEventListener("message", async (event) => {
    if (event.source !== window || event.origin !== location.origin) return;
    const message = event.data;
    if (!message || message.source !== "lexflow-app") return;

    if (message.type === "ping") {
      const state = await chrome.runtime.sendMessage({ type: "state" }).catch(() => null);
      reply({ type: "ready", paired: !!(state && state.paired) });
    }
    if (message.type === "pair" && typeof message.code === "string" && message.code.length <= 32) {
      const result = await chrome.runtime
        .sendMessage({ type: "pair-from-app", code: message.code })
        .catch((error) => ({ error: String(error && error.message || error) }));
      reply({ type: "pair-result", paired: !!(result && result.paired), error: result && result.error });
    }
  });

  reply({ type: "ready" });
})();
