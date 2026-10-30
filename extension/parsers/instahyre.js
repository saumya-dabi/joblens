/* JobLens Sync parser: Instahyre opportunities ("matching jobs") list.
 *
 * Anchors: .employer-block cards, ".company-name" holding "Company - Job title", job links
 * /job-<id>-<title-slug>-at-<company-slug>[-<city>]/, and the slug itself to recognise the title and company lines
 * when class names change.
 */
(function (root, factory) {
  const common = typeof module === "object" && module.exports ? require("./common.js") : root.JobLensCommon;
  const mod = factory(common);
  if (typeof module === "object" && module.exports) module.exports = mod;
  else (root.JobLensParsers = root.JobLensParsers || {}).instahyre = mod;
})(typeof globalThis !== "undefined" ? globalThis : this, function (C) {
  "use strict";

  const PLATFORM = "instahyre";
  const JOB_RX = /\/job-(\d+)-([a-z0-9-]+?)-at-([a-z0-9-]+?)\/?(?:[?#]|$)/i;
  const EXP_RX = /^\d+\s*-\s*\d+\s*(yrs?|years?)$/i;
  const NOISE = /^(view|view job|interested|not interested|apply|applied|save|share|new|hot)$/i;

  function slug(s) {
    return C.squash(s)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "");
  }

  function linkInfo(a) {
    const m = JOB_RX.exec((a && a.getAttribute("href")) || "");
    return m ? { id: m[1], titleSlug: m[2].toLowerCase(), restSlug: m[3].toLowerCase() } : null;
  }

  function jobIdOf(el) {
    const i = linkInfo(el);
    return i ? i.id : "";
  }

  function parseCard(card, a, location) {
    const info = linkInfo(a);
    const lines = C.lines(card).filter((l) => !NOISE.test(l));
    let title = C.textOf(card, [".employer-job-name", ".job-title", ".opportunity-title"]);
    let company = C.textOf(card, [".employer-company-name", ".company-title"]);
    const head = C.textOf(card, [".company-name", ".employer-name"]);
    if ((!title || !company) && head && head.includes(" - ")) {
      const i = head.indexOf(" - ");
      company = company || head.slice(0, i).trim();
      title = title || head.slice(i + 3).trim();
    }
    if (info && !title) title = lines.find((l) => slug(l) === info.titleSlug) || "";
    if (info && !company) company = lines.find((l) => slug(l) && info.restSlug.startsWith(slug(l)) && slug(l) !== info.titleSlug) || "";
    const loc =
      C.textOf(card, [".employer-locations", ".job-locations", ".location"]) ||
      lines.find((l) => l !== title && l !== company && info && slug(l) && info.restSlug.endsWith(slug(l).split("-")[0])) ||
      "";
    const exp = C.textOf(card, [".employer-job-exp", ".employer-experience", ".experience"]) || lines.find((l) => EXP_RX.test(l)) || "";
    const skills = C.all(card, ".employer-skills li, .job-skills li, .skills li").map(C.text).filter(Boolean);
    const about = C.textOf(card, [".employer-company-desc", ".job-description", ".company-desc"]);
    const salary = lines.find((l) => C.RX.salary.test(l)) || "";
    const url = C.absUrl(a.getAttribute("href"), location || { href: "https://www.instahyre.com/" });
    return {
      external_id: info ? info.id : "",
      title,
      company,
      location: loc,
      url: url ? url.split(/[?#]/)[0] : "",
      posted_text: (C.RX.posted.exec(lines.find((l) => C.RX.posted.test(l)) || "") || [""])[0],
      description: [about, exp && `Experience: ${exp}`, skills.length ? `Skills: ${skills.join(", ")}` : ""]
        .filter(Boolean)
        .join("\n"),
      salary_text: salary,
      workplace: C.workplaceOf(loc),
    };
  }

  function parse(document, location) {
    const jobs = [];
    const seen = new Set();
    for (const a of C.all(document, 'a[href*="/job-"]')) {
      const info = linkInfo(a);
      if (!info || seen.has(info.id)) continue;
      seen.add(info.id);
      const card = a.closest(".employer-block") || C.isolateCard(a, jobIdOf, null, 8);
      jobs.push(parseCard(card, a, location));
    }
    return C.finalize(PLATFORM, jobs.length ? jobs : C.jsonLdJobs(document, location));
  }

  return { platform: PLATFORM, parse };
});
