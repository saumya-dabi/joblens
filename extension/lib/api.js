/* JobLens Sync: talking to the JobLens API. Pure functions over an injected fetch, so the Node tests can run them.
 *
 * Only two endpoints are ever called, both on the JobLens URL the user set:
 *   POST /api/ext/pair  {code, label}          -> {token, expires_at}
 *   POST /api/ext/jobs  Bearer token, batches  -> {seen, added, linked_public, skipped}
 *   DELETE /api/ext/pair  Bearer token         (unpair: revokes this token on the server)
 * No cookies are sent (credentials: "omit"); no platform data other than the parsed job cards.
 */
(function (root, factory) {
  const mod = factory();
  if (typeof module === "object" && module.exports) module.exports = mod;
  else root.JobLensApi = mod;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DEFAULT_BASE = "https://getjoblens.vercel.app";
  const BATCH = 100; // the server's per-call cap

  class ApiError extends Error {
    constructor(status, message) {
      super(message);
      this.status = status;
    }
  }

  /** "https://x.example/" -> "https://x.example". https only, except http://localhost / 127.0.0.1 for development. */
  function normalizeBase(input) {
    const raw = String(input || "").trim() || DEFAULT_BASE;
    let u;
    try {
      u = new URL(raw);
    } catch (_e) {
      throw new ApiError(0, "That isn't a valid URL.");
    }
    const local = u.hostname === "localhost" || u.hostname === "127.0.0.1";
    if (u.protocol !== "https:" && !(u.protocol === "http:" && local)) {
      throw new ApiError(0, "The JobLens URL must start with https://");
    }
    return (u.origin + u.pathname).replace(/\/+$/, "");
  }

  function chunk(list, size) {
    const out = [];
    for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size));
    return out;
  }

  async function call(fetchFn, url, init) {
    let res;
    try {
      res = await fetchFn(url, Object.assign({ credentials: "omit", cache: "no-store" }, init));
    } catch (_e) {
      throw new ApiError(0, "Can't reach JobLens. Check the URL and your connection.");
    }
    let body = null;
    try {
      body = await res.json();
    } catch (_e) {
      body = null;
    }
    if (!res.ok) {
      let detail = body && body.detail;
      if (Array.isArray(detail)) detail = "JobLens rejected the data (" + (detail[0] && detail[0].msg) + ").";
      throw new ApiError(res.status, detail || `JobLens answered HTTP ${res.status}.`);
    }
    return body || {};
  }

  async function pair(fetchFn, base, code, label) {
    return call(fetchFn, normalizeBase(base) + "/api/ext/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: String(code || "").trim(), label: label || "Chrome extension" }),
    });
  }

  async function unpair(fetchFn, base, token) {
    return call(fetchFn, normalizeBase(base) + "/api/ext/pair", {
      method: "DELETE",
      headers: { Authorization: "Bearer " + token },
    });
  }

  /** Send jobs in batches of 100. Stops at the first error (401 unpaired, 429 daily cap), keeping what was sent. */
  async function syncJobs(fetchFn, base, token, platform, pageUrl, jobs) {
    const totals = { seen: 0, added: 0, linked_public: 0, skipped: 0, batches: 0 };
    for (const part of chunk(jobs, BATCH)) {
      const r = await call(fetchFn, normalizeBase(base) + "/api/ext/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + token },
        body: JSON.stringify({ platform, page_url: pageUrl, jobs: part }),
      });
      for (const k of ["seen", "added", "linked_public", "skipped"]) totals[k] += Number(r[k] || 0);
      totals.batches += 1;
    }
    return totals;
  }

  return { DEFAULT_BASE, BATCH, ApiError, normalizeBase, chunk, pair, unpair, syncJobs };
});
