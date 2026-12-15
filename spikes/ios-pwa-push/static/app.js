// HS-05 spike page logic. Plain JS, no build step.
"use strict";

const $ = (id) => document.getElementById(id);
const logEl = $("log");
function log(...args) {
  const line = `${new Date().toLocaleTimeString()} ${args.join(" ")}`;
  console.log("[hs05]", line);
  logEl.textContent = `${line}\n${logEl.textContent}`.slice(0, 4000);
}
function set(id, text, ok) {
  const el = $(id);
  el.textContent = text;
  el.className = ok === undefined ? "" : ok ? "ok" : "bad";
}

const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
  (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const isStandalone = window.matchMedia("(display-mode: standalone)").matches ||
  window.navigator.standalone === true;
const pushSupported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

let registration = null;
let vapidKey = null; // fetched up front so the click handler can call requestPermission immediately

function urlB64ToUint8Array(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

function sameKey(buf, arr) {
  const a = new Uint8Array(buf);
  return a.length === arr.length && a.every((v, i) => v === arr[i]);
}

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  if (!res.ok) throw new Error(`${path}: HTTP ${res.status} ${await res.text()}`);
  return res.json();
}

async function refresh() {
  set("s-secure", window.isSecureContext ? "yes" : "NO (needs https or localhost)", window.isSecureContext);
  set("s-standalone", isStandalone ? "yes" : "no (opened in a browser tab)", isStandalone);
  set("s-push", pushSupported ? "available" : "not available here", pushSupported);
  set("s-perm", "Notification" in window ? Notification.permission : "n/a",
      "Notification" in window ? Notification.permission === "granted" : false);

  const hint = $("hint");
  if (isIOS && !isStandalone) {
    hint.style.display = "block";
    hint.textContent = "On iPhone, Web Push only works in the home-screen app: tap Share → Add to Home Screen, " +
      "then open HS Push from the home screen and enable notifications there.";
  } else if (!pushSupported) {
    hint.style.display = "block";
    hint.textContent = "This browser has no Push API here. On iPhone you need iOS 16.4+ and the home-screen app.";
  } else {
    hint.style.display = "none";
  }

  let sub = null;
  if (registration) sub = await registration.pushManager.getSubscription();
  if (sub) {
    set("s-sub", `yes (${new URL(sub.endpoint).host})`, true);
  } else {
    set("s-sub", "none", false);
  }
  try {
    const st = await api(`/api/status${sub ? `?endpoint=${encodeURIComponent(sub.endpoint)}` : ""}`);
    set("s-server", `${st.count} subscription(s)${sub ? (st.known ? ", this device known" : ", this device NOT known") : ""}`,
        sub ? st.known : undefined);
  } catch (e) {
    set("s-server", `unreachable: ${e.message}`, false);
  }
  $("btn-enable").disabled = !pushSupported;
  $("btn-disable").disabled = !sub;
  await loadReceipts();
}

async function loadReceipts() {
  try {
    const items = (await api("/api/receipts")).slice(-5).reverse();
    $("receipts").innerHTML = items.length ? items.map((r) => {
      const lag = r.sent_at ? `${(r.server_received_at - r.sent_at).toFixed(1)} s` : "?";
      const when = new Date(r.server_received_at * 1000).toLocaleTimeString();
      const state = r.visible_clients ? "app open" : "app closed";
      return `<div>${when}: <b>${r.id}</b> after ${lag} (${state})</div>`;
    }).join("") : "none yet";
  } catch (e) { /* server down: shown in status */ }
}

// One subscribe at a time: two concurrent pushManager.subscribe() calls (page-load
// self-heal + button tap) can create two subscriptions, the first of which goes stale.
let subscribing = null;
function subscribe() {
  subscribing ??= doSubscribe().finally(() => { subscribing = null; });
  return subscribing;
}

async function doSubscribe() {
  if (!vapidKey) vapidKey = (await api("/api/vapid-public-key")).publicKey;
  const sub = await registration.pushManager.subscribe({
    userVisibleOnly: true, // required by Chrome and Safari: every push must show a notification
    applicationServerKey: urlB64ToUint8Array(vapidKey),
  });
  await api("/api/subscribe", sub.toJSON());
  log("subscribed:", new URL(sub.endpoint).host);
  return sub;
}

// Must run directly from the tap: iOS only shows the permission prompt for a user gesture,
// so nothing (no fetch) may be awaited before requestPermission().
$("btn-enable").addEventListener("click", async () => {
  try {
    const perm = await Notification.requestPermission();
    log("permission:", perm);
    if (perm !== "granted") {
      log("permission not granted. iPhone: Settings → Notifications → HS Push to change it.");
      return refresh();
    }
    await subscribe();
  } catch (e) {
    log("enable failed:", e.name || "", e.message);
  }
  refresh();
});

async function sendTest(delay) {
  try {
    const r = await api("/api/send-test", { delay });
    if (r.scheduled) {
      log(`push ${r.id} scheduled in ${delay}s to ${r.count} subscription(s). Close the app now.`);
    } else {
      for (const x of r.results) log(`push ${r.id} -> ${x.push_service}: ${x.status}${x.removed ? " (removed)" : ""}${x.error ? ` ${x.error}` : ""}`);
      if (!r.results.length) log("no subscriptions on the server");
    }
  } catch (e) {
    log("send failed:", e.message);
  }
  setTimeout(refresh, 1500);
}
$("btn-send").addEventListener("click", () => sendTest(0));
$("btn-send-delay").addEventListener("click", () => sendTest(10));

$("btn-disable").addEventListener("click", async () => {
  const sub = await registration.pushManager.getSubscription();
  if (sub) {
    await api("/api/unsubscribe", { endpoint: sub.endpoint }).catch((e) => log(e.message));
    await sub.unsubscribe();
    log("unsubscribed");
  }
  refresh();
});

navigator.serviceWorker?.addEventListener("message", (ev) => {
  if (ev.data?.type === "push") { log("push received while open:", ev.data.id); loadReceipts(); }
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

(async function init() {
  log(`ua: ${navigator.userAgent}`);
  if (!("serviceWorker" in navigator)) {
    set("s-sw", "not supported", false);
    return refresh();
  }
  try {
    await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    registration = await navigator.serviceWorker.ready;
    set("s-sw", `active (scope ${new URL(registration.scope).pathname})`, true);
  } catch (e) {
    set("s-sw", `failed: ${e.message}`, false);
  }
  try { vapidKey = (await api("/api/vapid-public-key")).publicKey; } catch (e) { /* shown by refresh */ }

  // Self-heal on every open (PRD edge case: 410 → removed server-side → re-subscribe on next open).
  if (registration && pushSupported && Notification.permission === "granted") {
    try {
      let sub = await registration.pushManager.getSubscription();
      const subKey = sub?.options?.applicationServerKey;
      if (sub && vapidKey && subKey && !sameKey(subKey, urlB64ToUint8Array(vapidKey))) {
        log("server VAPID key changed: re-subscribing");
        await sub.unsubscribe();
        sub = null;
      }
      if (sub) await api("/api/subscribe", sub.toJSON());
      else { log("permission granted but no subscription: re-subscribing"); await subscribe(); }
    } catch (e) {
      log("re-sync failed (tap Enable notifications):", e.message);
    }
  }
  refresh();
})();
