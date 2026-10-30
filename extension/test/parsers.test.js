// Fixture tests for the per-platform parsers: run with `node --test extension/test/` (needs `npm ci` for linkedom).
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { parseHTML } = require("linkedom");

const { FIXTURES, loadFixture, platformOf } = require("./lib/load.js");
const common = require("../parsers/common.js");
const platforms = require("../parsers/platforms.js");

const PLATFORMS = ["linkedin", "naukri", "indeed", "wellfound", "instahyre"];
const parsers = Object.fromEntries(PLATFORMS.map((p) => [p, require(`../parsers/${p}.js`)]));
const fixtures = fs.readdirSync(FIXTURES).filter((f) => f.endsWith(".html"));

test("every platform has at least one fixture, LinkedIn has search and collections", () => {
  for (const p of PLATFORMS) assert.ok(fixtures.some((f) => platformOf(f) === p), `no fixture for ${p}`);
  assert.ok(fixtures.includes("linkedin-search.html"));
  assert.ok(fixtures.includes("linkedin-collections.html"));
});

test("fixtures are marked fictional", () => {
  for (const f of fixtures) {
    const html = fs.readFileSync(path.join(FIXTURES, f), "utf8");
    assert.match(html.slice(0, 1200), /<!--[\s\S]*FICTIONAL[\s\S]*-->/, `${f} lacks the FICTIONAL header comment`);
  }
});

for (const f of fixtures) {
  test(`parse ${f} matches ${f.replace(/\.html$/, ".expected.json")}`, () => {
    const { document, location } = loadFixture(f);
    const p = platformOf(f);
    const expected = JSON.parse(fs.readFileSync(path.join(FIXTURES, f.replace(/\.html$/, ".expected.json")), "utf8"));
    const before = document.toString();
    const realFetch = globalThis.fetch;
    globalThis.fetch = () => {
      throw new Error("parsers must not fetch");
    };
    let got;
    try {
      got = parsers[p].parse(document, location);
    } finally {
      globalThis.fetch = realFetch;
    }
    assert.deepEqual(got, expected);
    assert.equal(document.toString(), before, "parse must not change the page");
    assert.equal(got.platform, p);
    assert.ok(got.jobs.length >= 2, "fixture should yield several jobs");
  });

  test(`${f}: every job fits the server contract`, () => {
    const { document, location } = loadFixture(f);
    const { jobs } = parsers[platformOf(f)].parse(document, location);
    const ids = new Set();
    for (const j of jobs) {
      assert.deepEqual(Object.keys(j).sort(), [...common.FIELDS].sort());
      for (const [k, max] of Object.entries(common.LIMITS)) {
        assert.equal(typeof j[k], "string", `${k} is a string`);
        assert.ok(j[k].length <= max, `${k} within ${max}`);
      }
      assert.ok(j.title && j.company, "title and company are required");
      assert.match(j.url, /^https:\/\//);
      assert.match(j.external_id, /^[0-9a-f]+$/i);
      assert.ok(!ids.has(j.external_id), "external ids are unique");
      ids.add(j.external_id);
      assert.equal(platforms.detect(j.url), platformOf(f), "job links stay on the platform");
    }
  });
}

test("a parser returns nothing (not an error) on an unrelated page", () => {
  const { document } = parseHTML("<!doctype html><html><body><h1>Feed</h1><a href='/jobs/'>Jobs</a></body></html>");
  for (const p of PLATFORMS) {
    const r = parsers[p].parse(document, { href: "https://example.org/", origin: "https://example.org" });
    assert.deepEqual(r, { platform: p, jobs: [] });
  }
});

test("JSON-LD JobPosting fallback (single job pages)", () => {
  const ld = {
    "@context": "https://schema.org",
    "@type": "JobPosting",
    title: "Site Reliability Engineer",
    identifier: { "@type": "PropertyValue", value: "301025999999" },
    hiringOrganization: { "@type": "Organization", name: "Fictional Harbor Cloud" },
    jobLocation: [{ "@type": "Place", address: { addressLocality: "Pune", addressRegion: "MH", addressCountry: "IN" } }],
    datePosted: "2026-10-20",
    description: "<p>FICTIONAL. Keep &amp; scale Kubernetes clusters.</p>",
    baseSalary: { currency: "INR", value: { minValue: 1500000, maxValue: 2500000, unitText: "YEAR" } },
    jobLocationType: "TELECOMMUTE",
  };
  const html = `<!doctype html><html><head><script type="application/ld+json">${JSON.stringify(ld)}</script></head><body></body></html>`;
  const { document } = parseHTML(html);
  const url = "https://www.naukri.com/job-listings-sre-fictional-harbor-cloud-pune-301025999999";
  const r = parsers.naukri.parse(document, { href: url, origin: "https://www.naukri.com" });
  assert.deepEqual(r.jobs, [
    {
      external_id: "301025999999",
      title: "Site Reliability Engineer",
      company: "Fictional Harbor Cloud",
      location: "Pune, MH, IN",
      url,
      posted_text: "2026-10-20",
      description: "FICTIONAL. Keep & scale Kubernetes clusters.",
      salary_text: "INR 1500000 - 2500000 per year",
      workplace: "Remote",
    },
  ]);
});

test("finalize cuts long fields, drops incomplete cards and dedupes", () => {
  const long = "x".repeat(25000);
  const r = common.finalize("naukri", [
    { external_id: "1", title: "T", company: "C", description: long, url: "javascript:alert(1)" },
    { external_id: "1", title: "T", company: "C" },
    { external_id: "2", title: "", company: "C" },
    { external_id: "3", title: "T3", company: "" },
  ]);
  assert.equal(r.jobs.length, 1);
  assert.equal(r.jobs[0].description.length, 20000);
  assert.equal(r.jobs[0].url, "");
});

test("platform detection", () => {
  assert.equal(platforms.detect("https://www.linkedin.com/jobs/collections/recommended/"), "linkedin");
  assert.equal(platforms.detect("https://www.naukri.com/mnjuser/recommendedjobs"), "naukri");
  assert.equal(platforms.detect("https://in.indeed.com/jobs?q=x"), "indeed");
  assert.equal(platforms.detect("https://www.indeed.com/jobs?q=x"), "indeed");
  assert.equal(platforms.detect("https://wellfound.com/jobs"), "wellfound");
  assert.equal(platforms.detect("https://www.instahyre.com/candidate/opportunities/"), "instahyre");
  assert.equal(platforms.detect("https://notlinkedin.com/jobs"), "");
  assert.equal(platforms.detect("https://linkedin.com.evil.example/jobs"), "");
  assert.equal(platforms.detect("http://www.naukri.com/"), "");
  assert.equal(platforms.detect("chrome://extensions"), "");
});
