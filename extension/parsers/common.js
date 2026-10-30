/* JobLens Sync: helpers shared by the per-platform parsers.
 *
 * Every parser is a PURE function parse(document, location) -> {platform, jobs[]}: it only reads the DOM that is
 * already rendered in the tab, never fetches, scrolls, clicks or changes anything.
 *
 * Loaded two ways (no build step): as a classic script injected with chrome.scripting.executeScript (it then sets
 * globalThis.JobLensCommon), and with require() in the Node fixture tests.
 */
(function (root, factory) {
  const mod = factory();
  if (typeof module === "object" && module.exports) module.exports = mod;
  else root.JobLensCommon = mod;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // Same limits as the server (joblens/pairing/api.py ExtJob); longer values are cut here, never rejected there.
  const LIMITS = {
    external_id: 200,
    title: 300,
    company: 200,
    location: 300,
    url: 2048,
    posted_text: 100,
    description: 20000,
    salary_text: 200,
    workplace: 60,
  };
  const FIELDS = Object.keys(LIMITS);

  const HIDDEN = ".visually-hidden, .sr-only, .a11y-text, .screen-reader-text, .artdeco-button__text--hidden";
  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "SVG", "BUTTON", "IMG", "INPUT", "SELECT"]);
  const SEPARATORS = new Set(["•", "·", "|", "-", "–", ",", "/"]);

  function squash(s) {
    return (s || "").replace(/[\u00a0\u2007\u202f]/g, " ").replace(/\s+/g, " ").trim();
  }

  function skipEl(el) {
    if (SKIP_TAGS.has((el.tagName || "").toUpperCase())) return true;
    if (el.hasAttribute && el.hasAttribute("hidden")) return true;
    try {
      return !!(el.matches && el.matches(HIDDEN));
    } catch (_e) {
      return false;
    }
  }

  /** Visible text of an element, whitespace-squashed, skipping screen-reader-only duplicates and buttons. */
  function text(el) {
    if (!el) return "";
    const parts = [];
    (function walk(n) {
      for (const c of n.childNodes || []) {
        if (c.nodeType === 3) parts.push(c.textContent);
        else if (c.nodeType === 1 && !skipEl(c)) walk(c);
      }
    })(el);
    return squash(parts.join(" "));
  }

  /** The element's visible text split into lines (one per text node), separators and duplicates dropped. */
  function lines(el) {
    const out = [];
    if (!el) return out;
    (function walk(n) {
      for (const c of n.childNodes || []) {
        if (c.nodeType === 3) {
          const t = squash(c.textContent);
          if (t && !SEPARATORS.has(t) && out[out.length - 1] !== t) out.push(t);
        } else if (c.nodeType === 1 && !skipEl(c)) walk(c);
      }
    })(el);
    return out;
  }

  function first(root, selectors) {
    if (!root) return null;
    for (const sel of [].concat(selectors)) {
      try {
        const el = root.querySelector(sel);
        if (el) return el;
      } catch (_e) {
        /* a selector the DOM engine doesn't support: try the next one */
      }
    }
    return null;
  }

  function textOf(root, selectors) {
    for (const sel of [].concat(selectors)) {
      const el = first(root, sel);
      const t = text(el);
      if (t) return t;
    }
    return "";
  }

  function all(root, selector) {
    try {
      return Array.from(root.querySelectorAll(selector));
    } catch (_e) {
      return [];
    }
  }

  function absUrl(href, location) {
    if (!href) return "";
    try {
      const u = new URL(href, location && location.href ? location.href : undefined);
      return u.protocol === "https:" || u.protocol === "http:" ? u.href : "";
    } catch (_e) {
      return "";
    }
  }

  /** Climb from a job link to the largest ancestor that still holds only this one job (the card). `stop` is an
   * element or a predicate on the next parent that ends the climb. */
  function isolateCard(el, jobIdOf, stop, maxDepth) {
    const id = jobIdOf(el);
    let card = el;
    for (let i = 0; i < (maxDepth || 8); i++) {
      const p = card.parentElement;
      if (!p || p.tagName === "BODY" || p.tagName === "HTML") break;
      if (stop && (typeof stop === "function" ? stop(p) : p === stop)) break;
      const ids = new Set(all(p, "a[href]").map(jobIdOf).filter(Boolean));
      ids.add(id);
      if (ids.size > 1) break;
      card = p;
    }
    return card;
  }

  const RX = {
    posted: /\b(\d+\+?\s*(minute|min|hour|hr|day|week|wk|month|mo)s?\s+ago|just now|just posted|today|yesterday|recently posted|few hours ago|reposted\b.*)/i,
    salary: /(₹|\$|€|£|\bINR\b|\bUSD\b|\bLPA\b|\blacs?\b|\blakhs?\b|\/yr\b|\/hr\b|\/mo\b|a year\b|an hour\b|per (annum|year|month|hour))/i,
    workplace: /\b(remote|hybrid|on-?site|in[- ]?office|work from home|wfh)\b/i,
  };

  function workplaceOf(...texts) {
    for (const t of texts) {
      const m = RX.workplace.exec(t || "");
      if (!m) continue;
      const w = m[1].toLowerCase().replace("-", "");
      if (w === "remote" || w === "work from home" || w === "wfh") return "Remote";
      if (w === "hybrid") return "Hybrid";
      return "On-site";
    }
    return "";
  }

  function cut(v, n) {
    if (v === null || v === undefined) return "";
    const s = String(v).trim();
    return s.length > n ? s.slice(0, n).trim() : s;
  }

  /** Trim, cut to the server limits, drop cards without a title or company, dedupe by id/url. */
  function finalize(platform, jobs) {
    const seen = new Set();
    const out = [];
    for (const j of jobs) {
      const job = {};
      for (const f of FIELDS) job[f] = cut(j[f], LIMITS[f]);
      if (job.url && !/^https?:\/\//i.test(job.url)) job.url = "";
      if (!job.title || !job.company) continue;
      const key = job.external_id || job.url || `${job.company}|${job.title}|${job.location}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(job);
    }
    return { platform, jobs: out };
  }

  function stripTags(html) {
    return squash(
      String(html || "")
        .replace(/<(br|\/p|\/li|\/div|\/h\d)[^>]*>/gi, "\n")
        .replace(/<[^>]+>/g, " ")
        .replace(/&nbsp;/g, " ")
        .replace(/&amp;/g, "&")
        .replace(/&lt;/g, "<")
        .replace(/&gt;/g, ">")
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'"),
    );
  }

  /** Jobs from schema.org JobPosting JSON-LD (single job pages on several platforms). */
  function jsonLdJobs(document, location) {
    const out = [];
    for (const s of all(document, 'script[type="application/ld+json"]')) {
      let data;
      try {
        data = JSON.parse(s.textContent);
      } catch (_e) {
        continue;
      }
      const items = [].concat(data && data["@graph"] ? data["@graph"] : data);
      for (const d of items) {
        if (!d || typeof d !== "object") continue;
        const type = [].concat(d["@type"] || []);
        if (!type.includes("JobPosting")) continue;
        const org = d.hiringOrganization || {};
        const locs = [].concat(d.jobLocation || []).map((l) => {
          const a = (l && l.address) || {};
          return [a.addressLocality, a.addressRegion, a.addressCountry && (a.addressCountry.name || a.addressCountry)]
            .filter((x) => typeof x === "string" && x)
            .join(", ");
        });
        const sal = d.baseSalary && d.baseSalary.value ? d.baseSalary.value : null;
        const salary =
          sal && (sal.minValue || sal.maxValue || sal.value)
            ? `${d.baseSalary.currency || ""} ${sal.minValue || sal.value || ""}${sal.maxValue ? " - " + sal.maxValue : ""} ${sal.unitText ? "per " + String(sal.unitText).toLowerCase() : ""}`
            : "";
        const remote = String(d.jobLocationType || "").toUpperCase() === "TELECOMMUTE";
        out.push({
          external_id: String(d.identifier && (d.identifier.value || d.identifier) ? d.identifier.value || d.identifier : ""),
          title: squash(d.title),
          company: squash(typeof org === "string" ? org : org.name),
          location: locs.filter(Boolean).join("; "),
          url: absUrl(d.url || (location && location.href), location),
          posted_text: d.datePosted ? String(d.datePosted) : "",
          description: stripTags(d.description),
          salary_text: squash(salary),
          workplace: remote ? "Remote" : "",
        });
      }
    }
    return out;
  }

  function queryParam(location, name) {
    try {
      return new URL(location.href).searchParams.get(name) || "";
    } catch (_e) {
      return "";
    }
  }

  return {
    LIMITS,
    FIELDS,
    RX,
    squash,
    text,
    lines,
    first,
    textOf,
    all,
    absUrl,
    isolateCard,
    workplaceOf,
    finalize,
    stripTags,
    jsonLdJobs,
    queryParam,
  };
});
