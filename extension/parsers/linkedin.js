/* JobLens Sync parser: LinkedIn job search (/jobs/search/) and recommendation collections (/jobs/collections/...).
 *
 * Anchors, most stable first: data-occludable-job-id / data-job-id attributes on the list cards, job links
 * (/jobs/view/<id>/ or ?currentJobId=<id>), the link's aria-label, then text patterns on the card's lines.
 * LinkedIn virtualises long lists: cards scrolled far out of view are empty shells and are skipped.
 */
(function (root, factory) {
  const common = typeof module === "object" && module.exports ? require("./common.js") : root.JobLensCommon;
  const mod = factory(common);
  if (typeof module === "object" && module.exports) module.exports = mod;
  else (root.JobLensParsers = root.JobLensParsers || {}).linkedin = mod;
})(typeof globalThis !== "undefined" ? globalThis : this, function (C) {
  "use strict";

  const PLATFORM = "linkedin";
  const TITLE_SEL = [
    ".job-card-list__title--link strong",
    ".job-card-list__title strong",
    ".artdeco-entity-lockup__title strong",
    ".job-card-job-posting-card-wrapper__title strong",
    ".job-card-list__title--link",
    ".artdeco-entity-lockup__title",
  ];
  const COMPANY_SEL = [
    ".artdeco-entity-lockup__subtitle",
    ".job-card-container__primary-description",
    ".job-card-container__company-name",
    ".job-card-job-posting-card-wrapper__subtitle",
  ];
  const LOCATION_SEL = [
    ".artdeco-entity-lockup__caption",
    ".job-card-container__metadata-item",
    ".job-card-job-posting-card-wrapper__caption",
  ];
  const DETAIL_SEL = ["#job-details", ".jobs-description__content", ".jobs-description-content__text", ".jobs-box__html-content"];
  const NOISE =
    /^(promoted|easy apply|viewed|applied|saved|actively recruiting|actively reviewing applicants|be an early applicant|top applicant|new|verified|with verification|dismiss.*|save|how you match|\d+\+? applicants?|over \d+ applicants|\d+ (school )?alumni works? here|\d+ connections? works? here|\d+ benefits?|your profile matches.*|response insights.*|.*\bresponds\b.*)$/i;
  const LOC_HINT = /,|\((remote|hybrid|on-site)\)|^(remote|india|united states|united kingdom|canada|germany|singapore|australia)\b/i;

  function idFromAttr(v) {
    const m = /(\d{6,})/.exec(v || "");
    return m ? m[1] : "";
  }

  function idFromHref(href) {
    let m = /\/jobs\/view\/(?:[^/?#]*-)?(\d{6,})/.exec(href || "");
    if (m) return m[1];
    m = /[?&]currentJobId=(\d{6,})/.exec(href || "");
    return m ? m[1] : "";
  }

  function cleanTitle(s) {
    return C.squash(s).replace(/\s+with verification$/i, "");
  }

  function collectCards(document) {
    const cards = new Map();
    for (const el of C.all(document, "[data-occludable-job-id], [data-job-id]")) {
      const id = idFromAttr(el.getAttribute("data-occludable-job-id") || el.getAttribute("data-job-id"));
      if (!id) continue;
      const prev = cards.get(id);
      if (!prev || el.contains(prev)) cards.set(id, el); // keep the outermost element of each card
    }
    for (const a of C.all(document, 'a[href*="/jobs/view/"], a[href*="currentJobId="]')) {
      const id = idFromHref(a.getAttribute("href"));
      if (!id || cards.has(id)) continue;
      const holder = a.closest('li, [data-view-name="job-card"]'); // list cards only, not the detail pane
      if (holder) cards.set(id, holder);
    }
    return cards;
  }

  function parseCard(id, card, location, currentId, document) {
    if (!C.text(card)) return null; // an occluded (not yet rendered) placeholder
    const link = C.first(card, [
      "a.job-card-list__title--link",
      "a.job-card-container__link",
      'a[href*="/jobs/view/"]',
      'a[href*="currentJobId="]',
    ]);
    const title =
      cleanTitle(link && link.getAttribute("aria-label")) || cleanTitle(C.textOf(card, TITLE_SEL)) || cleanTitle(C.text(link));
    const lines = C.lines(card);
    const at = lines.findIndex((l) => cleanTitle(l) === title);
    const rest = lines.slice(at + 1).filter((l) => cleanTitle(l) !== title && !NOISE.test(l));
    const company = C.textOf(card, COMPANY_SEL) || rest[0] || "";
    let loc = C.textOf(card, LOCATION_SEL);
    if (!loc) {
      loc = rest.find((l) => l !== company && LOC_HINT.test(l) && !C.RX.salary.test(l) && !C.RX.posted.test(l)) || "";
    }
    const salary = rest.find((l) => C.RX.salary.test(l) && l !== loc) || "";
    const time = card.querySelector("time");
    const postedLine = (time && C.text(time)) || rest.find((l) => C.RX.posted.test(l)) || "";
    const posted = (C.RX.posted.exec(postedLine) || [""])[0];
    const workplace = C.workplaceOf(loc);
    const description = id === currentId ? C.textOf(document, DETAIL_SEL) : "";
    return {
      external_id: id,
      title,
      company,
      location: C.squash(loc.replace(/\((remote|hybrid|on-site)\)/i, "")),
      url: `https://www.linkedin.com/jobs/view/${id}`,
      posted_text: posted,
      description,
      salary_text: salary,
      workplace,
    };
  }

  function parse(document, location) {
    const currentId = C.queryParam(location, "currentJobId") || idFromHref((location && location.pathname) || "");
    const jobs = [];
    for (const [id, card] of collectCards(document)) {
      const job = parseCard(id, card, location, currentId, document);
      if (job) jobs.push(job);
    }
    return C.finalize(PLATFORM, jobs.length ? jobs : C.jsonLdJobs(document, location));
  }

  return { platform: PLATFORM, parse };
});
