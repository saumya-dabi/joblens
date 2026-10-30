/* JobLens Sync parser: Naukri search results and recommended jobs.
 *
 * Anchors: data-job-id on the job tuple (srp-jobtuple-wrapper / article.jobTuple), the title link (a.title,
 * /job-listings-...-<id>), then text patterns ("3-6 Yrs", "Lacs PA", "Days Ago") on the card's lines.
 */
(function (root, factory) {
  const common = typeof module === "object" && module.exports ? require("./common.js") : root.JobLensCommon;
  const mod = factory(common);
  if (typeof module === "object" && module.exports) module.exports = mod;
  else (root.JobLensParsers = root.JobLensParsers || {}).naukri = mod;
})(typeof globalThis !== "undefined" ? globalThis : this, function (C) {
  "use strict";

  const PLATFORM = "naukri";
  const CARD_SEL = ".srp-jobtuple-wrapper[data-job-id], article.jobTuple[data-job-id], .cust-job-tuple[data-job-id], [data-job-id]";
  const EXP_RX = /^\d+\s*-\s*\d+\s*yrs?$|^\d+\+?\s*yrs?$/i;

  function idFromHref(href) {
    const m = /\/job-listings-[^?#]*?-(\d{9,})(?:[?#/]|$)/.exec(href || "");
    return m ? m[1] : "";
  }

  function attr(el, name) {
    return el ? C.squash(el.getAttribute(name)) : "";
  }

  function parseCard(card, location) {
    const link = C.first(card, ["a.title", 'a[href*="/job-listings-"]']);
    const href = C.absUrl(link && link.getAttribute("href"), location);
    const id = C.squash(card.getAttribute("data-job-id")) || idFromHref(href);
    const title = attr(link, "title") || C.text(link);
    const compEl = C.first(card, ["a.comp-name", ".comp-name", "a.subTitle", ".subTitle", ".companyInfo a"]);
    const lines = C.lines(card);
    const rest = lines.slice(lines.indexOf(title) + 1);
    const company = attr(compEl, "title") || C.text(compEl) || rest[0] || "";
    const exp = C.textOf(card, [".exp-wrap .expwdth", ".expwdth", ".experience span", ".exp-wrap"]) || rest.find((l) => EXP_RX.test(l)) || "";
    let salary = C.textOf(card, [".sal-wrap span[title]", ".sal-wrap", ".salary span", ".salary"]);
    if (!salary) salary = rest.find((l) => C.RX.salary.test(l)) || "";
    if (/not disclosed/i.test(salary)) salary = "";
    const loc = C.textOf(card, [".loc-wrap .locWdth", ".locWdth", ".loc-wrap", ".location span", ".location"]);
    const snippet = C.textOf(card, [".job-desc", ".job-description", ".job-desc-wrap"]);
    const tags = C.all(card, ".tags-gt li, ul.tags li, .tag-li").map(C.text).filter(Boolean);
    const postedEl = C.textOf(card, [".job-post-day", ".jobTupleFooter .type span", ".jobTupleFooter .type", ".type span"]);
    const postedLine = postedEl || lines.find((l) => C.RX.posted.test(l)) || "";
    const posted = (C.RX.posted.exec(postedLine) || [postedLine])[0];
    const description = [snippet, exp && `Experience: ${exp}`, tags.length ? `Skills: ${tags.join(", ")}` : ""]
      .filter(Boolean)
      .join("\n");
    return {
      external_id: id,
      title,
      company,
      location: C.squash(loc.replace(/^(hybrid|remote|work from home)\s*-\s*/i, "")),
      url: href ? href.split(/[?#]/)[0] : "",
      posted_text: posted,
      description,
      salary_text: salary,
      workplace: C.workplaceOf(loc, title),
    };
  }

  function parse(document, location) {
    const cards = [];
    const seen = new Set();
    for (const el of C.all(document, CARD_SEL)) {
      if (cards.some((c) => c.contains(el))) continue; // nested tuple markup: keep the outermost
      cards.push(el);
      seen.add(C.squash(el.getAttribute("data-job-id")));
    }
    // Fallback: title links with a numeric job id whose card had no data-job-id.
    for (const a of C.all(document, 'a[href*="/job-listings-"]')) {
      const id = idFromHref(a.getAttribute("href"));
      if (!id || seen.has(id) || cards.some((c) => c.contains(a))) continue;
      seen.add(id);
      cards.push(C.isolateCard(a, (x) => idFromHref(x.getAttribute("href")), null, 6));
    }
    const jobs = cards.map((c) => parseCard(c, location)).filter((j) => j.title);
    return C.finalize(PLATFORM, jobs.length ? jobs : C.jsonLdJobs(document, location));
  }

  return { platform: PLATFORM, parse };
});
