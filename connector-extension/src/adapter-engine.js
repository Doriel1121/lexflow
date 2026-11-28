// LexFlow Connector — adapter engine (content-script side).
//
// Every Net HaMishpat-specific detail (URL patterns, selectors, field maps) comes from the
// versioned site adapter served by LexFlow, never from this code. A null selector means
// "not captured yet": the feature that needs it stays off instead of guessing.

/* exported LexAdapter */
const LexAdapter = (() => {
  function matchPage(adapter, url) {
    const pages = (adapter && adapter.pages) || {};
    for (const [type, page] of Object.entries(pages)) {
      for (const pattern of page.url_patterns || []) {
        try {
          if (new RegExp(pattern).test(url)) return type;
        } catch (_) {
          /* a bad pattern in the adapter is reported, not fatal */
        }
      }
    }
    return null;
  }

  function text(root, selector) {
    if (!selector) return null;
    const el = root.querySelector(selector);
    return el ? el.textContent.replace(/\s+/g, " ").trim() : null;
  }

  function attr(root, selector, name) {
    if (!selector) return null;
    const el = root.querySelector(selector);
    return el ? el.getAttribute(name) : null;
  }

  function rows(root, spec) {
    if (!spec || !spec.row) return [];
    return Array.from(root.querySelectorAll(spec.row)).map((row) => {
      const out = {};
      for (const [field, selector] of Object.entries(spec.fields || {})) {
        if (!selector) continue;
        if (field === "download" || field === "link") {
          const href = attr(row, selector, "href");
          out[field] = href ? new URL(href, location.href).href : null;
        } else {
          out[field] = text(row, selector);
        }
      }
      return out;
    });
  }

  function extractCasePage(page) {
    const fields = page.fields || {};
    const caseNumber = text(document, fields.case_number);
    if (!caseNumber) return null;
    return {
      case_number: caseNumber,
      court: text(document, fields.court),
      judge: text(document, fields.judge),
      parties: [],
      hearings: rows(document, page.hearings).filter((h) => h.date),
      documents: rows(document, page.documents).filter((d) => d.external_id),
    };
  }

  function ready(page, required) {
    return !!page && required.every((key) => !!(page.fields || {})[key]);
  }

  // Capture mode: the page's structure with every piece of text masked (Hebrew → א,
  // Latin → a, digits → 9). Used to build and repair adapters from a pilot lawyer's
  // session without copying personal data.
  function mask(value) {
    return (value || "").replace(/[א-ת]/g, "א").replace(/[A-Za-z]/g, "a").replace(/\d/g, "9");
  }

  function capture(node = document.body, depth = 0) {
    if (!node || depth > 40 || node.nodeType !== 1) return null;
    const keep = ["id", "class", "name", "type", "role", "for", "data-testid"];
    const out = { tag: node.tagName.toLowerCase(), attrs: {}, children: [] };
    for (const name of keep) {
      if (node.hasAttribute(name)) out.attrs[name] = node.getAttribute(name);
    }
    if (node.hasAttribute("href")) out.attrs.href = mask(node.getAttribute("href").split("?")[0]);
    const ownText = Array.from(node.childNodes)
      .filter((child) => child.nodeType === 3)
      .map((child) => child.textContent.trim())
      .join(" ");
    if (ownText) out.text = mask(ownText).slice(0, 120);
    if (["script", "style", "svg", "noscript"].includes(out.tag)) return out;
    for (const child of node.children) {
      const captured = capture(child, depth + 1);
      if (captured) out.children.push(captured);
    }
    return out;
  }

  return { matchPage, text, rows, extractCasePage, ready, capture };
})();
