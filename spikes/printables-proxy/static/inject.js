// HS-04 spike: injected into every proxied Printables HTML page.
// Turns "Download" into a message to the parent app instead of a file save.
//
// Two layers, because Printables' DOM is not a stable contract:
//  1. Network layer: the front end asks Printables' GraphQL API for a signed
//     link with the `getDownloadLink` mutation (variables: id, modelId,
//     fileType, source). fileType "pack" = download all. We catch that call,
//     report the IDs and answer it locally so nothing is downloaded.
//  2. DOM layer (fallback): capture clicks on elements that look like
//     download buttons/links and report the model ID from the URL.
(() => {
  if (window.__hsInjected) return;
  window.__hsInjected = true;
  const embedded = window.parent !== window;

  const modelIdFromPath = () => {
    const m = location.pathname.match(/\/model\/(\d+)/);
    return m ? m[1] : null;
  };

  const report = (detail) => {
    const msg = { type: "hs:download", at: new Date().toISOString(), ...detail };
    console.info("[hs] intercepted download", msg);
    if (embedded) window.parent.postMessage(msg, "*");
  };

  // ---- 1. Network layer -------------------------------------------------
  const parseDownloadMutation = (body) => {
    if (typeof body !== "string" || !body.includes("getDownloadLink")) return null;
    let payload;
    try { payload = JSON.parse(body); } catch { return null; }
    const ops = Array.isArray(payload) ? payload : [payload];
    for (const op of ops) {
      if (!op || typeof op.query !== "string" || !op.query.includes("getDownloadLink")) continue;
      const v = op.variables || {};
      const fileType = v.fileType || null;
      return {
        via: "graphql",
        modelId: String(v.modelId ?? v.printId ?? modelIdFromPath() ?? ""),
        fileIds: fileType === "pack" ? [] : [String(v.id)],
        fileType,
        all: fileType === "pack",
      };
    }
    return null;
  };

  const interceptedResponse = () =>
    JSON.stringify({
      data: {
        getDownloadLink: {
          ok: false,
          errors: [{ field: "non_field_error", messages: ["intercepted_by_headless_slicer"] }],
          output: null,
        },
      },
    });

  const origFetch = window.fetch;
  window.fetch = async function (input, init) {
    const url = typeof input === "string" ? input : input && input.url;
    if (url && url.includes("graphql")) {
      let body = init && init.body;
      if (body === undefined && input instanceof Request) body = await input.clone().text();
      const hit = parseDownloadMutation(body);
      if (hit) {
        report(hit);
        return new Response(interceptedResponse(), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
    }
    return origFetch.apply(this, arguments);
  };

  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    this.__hsUrl = String(url);
    return origOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function (body) {
    if (this.__hsUrl && this.__hsUrl.includes("graphql")) {
      const hit = parseDownloadMutation(body);
      if (hit) {
        report(hit);
        // Answer locally: pretend the request completed.
        Object.defineProperty(this, "readyState", { value: 4 });
        Object.defineProperty(this, "status", { value: 200 });
        Object.defineProperty(this, "responseText", { value: interceptedResponse() });
        Object.defineProperty(this, "response", { value: interceptedResponse() });
        setTimeout(() => {
          this.dispatchEvent(new Event("readystatechange"));
          this.dispatchEvent(new Event("load"));
          this.dispatchEvent(new Event("loadend"));
        });
        return;
      }
    }
    return origSend.apply(this, arguments);
  };

  // ---- 2. DOM layer (fallback) -----------------------------------------
  // Unverified against the live Printables DOM (pages are challenged, see
  // FINDINGS.md). Selectors are heuristics, kept deliberately loose.
  document.addEventListener(
    "click",
    (ev) => {
      const el = ev.target instanceof Element && ev.target.closest("a, button");
      if (!el) return;
      const label = (el.textContent || el.getAttribute("aria-label") || "").trim().toLowerCase();
      const href = el.getAttribute("href") || "";
      const isDownload =
        el.hasAttribute("download") ||
        /^download( all( model files)?)?\b/.test(label) ||
        /\/files\b|files\.printables\.com/.test(href);
      if (!isDownload) return;
      // Let the network layer handle buttons that trigger getDownloadLink;
      // only stop plain links that would navigate/save directly.
      if (el.tagName === "A" && href && !href.startsWith("#")) {
        ev.preventDefault();
        ev.stopPropagation();
      }
      report({
        via: "dom",
        modelId: modelIdFromPath(),
        fileIds: el.dataset.fileId ? [el.dataset.fileId] : [],
        all: /all/.test(label),
        label,
      });
    },
    true,
  );
})();
