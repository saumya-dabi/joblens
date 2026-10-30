/* JobLens Sync service worker: holds the pairing token and talks to the JobLens API.
 *
 * Messages from the popup (chrome.runtime.sendMessage):
 *   {type: "status"}                                  -> {baseUrl, paired, label, expiresAt, lastSync}
 *   {type: "setBase", baseUrl}                        -> {ok, baseUrl}
 *   {type: "pair", code, label}                       -> {ok, expiresAt}
 *   {type: "sync", platform, pageUrl, jobs}           -> {ok, seen, added, linked_public, skipped}
 *   {type: "unpair"}                                  -> {ok}
 * Errors come back as {ok: false, status, error}. The token lives in chrome.storage.local only and is sent only to
 * the JobLens URL the user set. Nothing runs in the background: the worker acts only on these popup messages.
 */
importScripts("lib/api.js");

const Api = self.JobLensApi;
const KEYS = ["baseUrl", "token", "label", "expiresAt", "lastSync"];

async function state() {
  const s = await chrome.storage.local.get(KEYS);
  s.baseUrl = s.baseUrl || Api.DEFAULT_BASE;
  if (s.token && s.expiresAt && Date.parse(s.expiresAt) <= Date.now()) {
    await chrome.storage.local.remove(["token", "expiresAt"]);
    delete s.token;
  }
  return s;
}

function fail(e) {
  return { ok: false, status: e && e.status ? e.status : 0, error: (e && e.message) || "Something went wrong." };
}

async function handle(msg) {
  const s = await state();
  switch (msg && msg.type) {
    case "status":
      return {
        ok: true,
        baseUrl: s.baseUrl,
        paired: !!s.token,
        label: s.label || "",
        expiresAt: s.token ? s.expiresAt || "" : "",
        lastSync: s.lastSync || null,
      };
    case "setBase": {
      const baseUrl = Api.normalizeBase(msg.baseUrl);
      if (baseUrl !== s.baseUrl) {
        // A token belongs to one JobLens server: changing the URL forgets it.
        await chrome.storage.local.remove(["token", "expiresAt", "label", "lastSync"]);
      }
      await chrome.storage.local.set({ baseUrl });
      return { ok: true, baseUrl };
    }
    case "pair": {
      const label = String(msg.label || "Chrome extension").slice(0, 60);
      const r = await Api.pair(fetch, s.baseUrl, msg.code, label);
      await chrome.storage.local.set({ token: r.token, expiresAt: r.expires_at, label });
      return { ok: true, expiresAt: r.expires_at };
    }
    case "sync": {
      if (!s.token) return { ok: false, status: 401, error: "Not paired yet. Enter a pairing code first." };
      const jobs = Array.isArray(msg.jobs) ? msg.jobs : [];
      if (!jobs.length) return { ok: true, seen: 0, added: 0, linked_public: 0, skipped: 0 };
      try {
        const r = await Api.syncJobs(fetch, s.baseUrl, s.token, msg.platform, msg.pageUrl, jobs);
        const lastSync = { at: new Date().toISOString(), platform: msg.platform, ...r };
        await chrome.storage.local.set({ lastSync });
        return { ok: true, ...r };
      } catch (e) {
        if (e.status === 401) await chrome.storage.local.remove(["token", "expiresAt"]);
        throw e;
      }
    }
    case "unpair": {
      if (s.token) {
        try {
          await Api.unpair(fetch, s.baseUrl, s.token);
        } catch (_e) {
          /* already revoked or offline: forget it locally anyway */
        }
      }
      await chrome.storage.local.remove(["token", "expiresAt", "label", "lastSync"]);
      return { ok: true };
    }
    default:
      return { ok: false, error: "unknown message" };
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  // Only our own extension pages (the popup, also when opened in a tab); never content scripts or web pages.
  if (sender.id !== chrome.runtime.id || !String(sender.url || "").startsWith(chrome.runtime.getURL(""))) return false;
  handle(msg).then(sendResponse, (e) => sendResponse(fail(e)));
  return true; // async response
});
