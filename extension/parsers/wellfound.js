/* JobLens Sync parser: Wellfound (formerly AngelList Talent) job search, where jobs are grouped by startup.
 *
 * Anchors: data-test="StartupResult" blocks, job links /jobs/<id>-<slug>, company links /company/<slug>, then text
 * patterns on each job row (currency for pay, "ago"/"Recently posted" for dates; the rest is location).
 */
(function (root, factory) {
  const common = typeof module === "object" && module.exports ? require("./common.js") : root.JobLensCommon;
  const mod = factory(common);
  if (typeof module === "object" && module.exports) module.exports = mod;
  else (root.JobLensParsers = root.JobLensParsers || {}).wellfound = mod;
})(typeof globalThis !== "undefined" ? globalThis : this, function (C) {
  "use strict";

  const PLATFORM = "wellfound";
  const JOB_RX = /^\/jobs\/(\d+)-[a-z0-9-]+\/?$/i;
  const NOISE = /^(save|saved|apply|applied|hide|new|hiring|actively hiring|promoted|easy apply|learn more|view job|\d+\s*-\s*\d+ employees|\d+\+? employees)$/i;

  function jobIdOf(el) {
    const href = (el.getAttribute && el.getAttribute("href")) || "";
    let path = href;
    try {
      path = new URL(href, "https://wellfound.com").pathname;
    } catch (_e) {
      /* keep the raw href */
    }
    const m = JOB_RX.exec(path);
    return m ? m[1] : "";
  }

  function companyOf(el) {
    // The nearest ancestor holding a company link names the company: its heading, else the link text or logo alt.
    for (let p = el; p && p.tagName !== "BODY"; p = p.parentElement) {
      const link = p.querySelector && p.querySelector('a[href^="/company/"]');
      if (!link) continue;
      const named = C.textOf(p, ["h2", "h3"]) || C.text(link);
      if (named) return named;
      const img = link.querySelector("img[alt]");
      return img ? C.squash(img.getAttribute("alt")) : "";
    }
    return "";
  }

  function parseRow(a, row, location) {
    const id = jobIdOf(a);
    const title = C.text(a);
    const lines = C.lines(row).filter((l) => l !== title && !NOISE.test(l));
    const payLine = lines.find((l) => C.RX.salary.test(l)) || "";
    const salary = C.squash(payLine.split("•")[0]);
    const postedLine = lines.find((l) => C.RX.posted.test(l)) || "";
    const places = lines.filter((l) => l !== payLine && l !== postedLine && !/%/.test(l));
    const workplace = C.workplaceOf(...places);
    const locText = places.filter((l) => !/^(in[- ]?office|on-?site|hybrid)$/i.test(l)).join(", ");
    const url = C.absUrl(a.getAttribute("href"), location || { href: "https://wellfound.com/jobs" });
    return {
      external_id: id,
      title,
      company: companyOf(row),
      location: locText,
      url: url ? url.split(/[?#]/)[0] : "",
      posted_text: (C.RX.posted.exec(postedLine) || [""])[0],
      description: "",
      salary_text: salary,
      workplace,
    };
  }

  function parse(document, location) {
    const jobs = [];
    const seen = new Set();
    const hasCompanyLink = (p) => !!(p.querySelector && p.querySelector('a[href^="/company/"]'));
    for (const a of C.all(document, 'a[href*="/jobs/"]')) {
      const id = jobIdOf(a);
      if (!id || seen.has(id)) continue;
      seen.add(id);
      const row = C.isolateCard(a, jobIdOf, hasCompanyLink, 6);
      jobs.push(parseRow(a, row, location));
    }
    return C.finalize(PLATFORM, jobs.length ? jobs : C.jsonLdJobs(document, location));
  }

  return { platform: PLATFORM, parse };
});
