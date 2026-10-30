/* JobLens Sync parser: Indeed search results (any *.indeed.com country site).
 *
 * Anchors: data-jk on the title link (a.jcs-JobTitle), job links carrying jk= (/rc/clk, /viewjob, /pagead/clk),
 * data-testid attributes (company-name, text-location, attribute_snippet_testid, myJobsStateDate,
 * belowJobSnippet), older class names, then text patterns. The open job's full text comes from #jobDescriptionText
 * when the URL's vjk matches a card.
 */
(function (root, factory) {
  const common = typeof module === "object" && module.exports ? require("./common.js") : root.JobLensCommon;
  const mod = factory(common);
  if (typeof module === "object" && module.exports) module.exports = mod;
  else (root.JobLensParsers = root.JobLensParsers || {}).indeed = mod;
})(typeof globalThis !== "undefined" ? globalThis : this, function (C) {
  "use strict";

  const PLATFORM = "indeed";
  const JK_RX = /[?&](?:jk|vjk)=([0-9a-f]{8,32})\b/i;
  const JOB_TYPE_RX = /^(full[- ]time|part[- ]time|contract|internship|temporary|permanent|fresher|freelance)/i;

  function jkOf(el) {
    const jk = el.getAttribute && el.getAttribute("data-jk");
    if (jk && /^[0-9a-f]{8,32}$/i.test(jk)) return jk.toLowerCase();
    const m = JK_RX.exec((el.getAttribute && el.getAttribute("href")) || "");
    return m ? m[1].toLowerCase() : "";
  }

  function cardFor(a) {
    return (
      a.closest(".job_seen_beacon") ||
      a.closest('[class*="cardOutline"]') ||
      a.closest("li") ||
      C.isolateCard(a, jkOf, null, 8)
    );
  }

  function parseCard(jk, link, card, location, currentJk, document) {
    const titleEl = C.first(link, ["span[title]"]);
    const title =
      C.squash(titleEl && titleEl.getAttribute("title")) ||
      C.text(titleEl) ||
      C.text(link) ||
      C.textOf(card, ["h2.jobTitle", ".jobTitle"]);
    const company = C.textOf(card, ['[data-testid="company-name"]', ".companyName", ".company"]);
    const loc = C.textOf(card, ['[data-testid="text-location"]', ".companyLocation", ".location"]);
    const attrs = C.all(card, '[data-testid="attribute_snippet_testid"], .salary-snippet-container, .estimated-salary, .attribute_snippet').map(C.text);
    const salary = attrs.find((t) => C.RX.salary.test(t) && !JOB_TYPE_RX.test(t)) || "";
    const dateText =
      C.textOf(card, ['[data-testid="myJobsStateDate"]', "span.date", ".date"]) ||
      C.lines(card).find((l) => C.RX.posted.test(l)) ||
      "";
    const posted = (C.RX.posted.exec(dateText) || [""])[0];
    const snippet = C.textOf(card, ['[data-testid="belowJobSnippet"]', ".job-snippet", '[data-testid="jobsnippet_footer"]']);
    const full = jk === currentJk ? C.textOf(document, ["#jobDescriptionText", ".jobsearch-jobDescriptionText"]) : "";
    const origin = location && location.origin ? location.origin : "https://www.indeed.com";
    return {
      external_id: jk,
      title,
      company,
      location: C.squash(loc.replace(/^(hybrid work in|remote in|hybrid remote in|temporarily remote in)\s+/i, "")),
      url: `${origin}/viewjob?jk=${jk}`,
      posted_text: posted,
      description: full || snippet,
      salary_text: salary,
      workplace: C.workplaceOf(loc, ...attrs),
    };
  }

  function parse(document, location) {
    const currentJk = (C.queryParam(location, "vjk") || C.queryParam(location, "jk")).toLowerCase();
    const byJk = new Map();
    const links = C.all(document, "a[data-jk], a.jcs-JobTitle, h2.jobTitle a, a[href*='jk=']");
    for (const a of links) {
      const jk = jkOf(a);
      if (!jk || byJk.has(jk)) continue;
      byJk.set(jk, a);
    }
    const jobs = [];
    for (const [jk, a] of byJk) {
      if (jk === currentJk && a.closest("#jobsearch-ViewjobPaneWrapper, .jobsearch-ViewJobLayout")) continue;
      jobs.push(parseCard(jk, a, cardFor(a), location, currentJk, document));
    }
    return C.finalize(PLATFORM, jobs.length ? jobs : C.jsonLdJobs(document, location));
  }

  return { platform: PLATFORM, parse };
});
