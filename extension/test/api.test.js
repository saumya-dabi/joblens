// lib/api.js against a fake fetch: base URL rules, batching by 100, error mapping, no cookies sent.
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const Api = require("../lib/api.js");

function fakeFetch(handler) {
  const calls = [];
  const fn = async (url, init) => {
    calls.push({ url, init, body: init.body ? JSON.parse(init.body) : null });
    const [status, body] = handler(url, init, calls.length);
    return { ok: status >= 200 && status < 300, status, json: async () => body };
  };
  fn.calls = calls;
  return fn;
}

test("normalizeBase", () => {
  assert.equal(Api.normalizeBase(""), "https://getjoblens.vercel.app");
  assert.equal(Api.normalizeBase(" https://getjoblens.vercel.app/ "), "https://getjoblens.vercel.app");
  assert.equal(Api.normalizeBase("http://127.0.0.1:8740"), "http://127.0.0.1:8740");
  assert.equal(Api.normalizeBase("http://localhost:8710/"), "http://localhost:8710");
  assert.throws(() => Api.normalizeBase("http://joblens.example"), /https/);
  assert.throws(() => Api.normalizeBase("not a url"), /valid URL/);
});

test("pair posts the code and label without credentials", async () => {
  const f = fakeFetch(() => [201, { token: "t0k", expires_at: "2026-11-29T00:00:00Z" }]);
  const r = await Api.pair(f, "https://getjoblens.vercel.app", " abcd-2345 ", "Laptop");
  assert.equal(r.token, "t0k");
  assert.equal(f.calls[0].url, "https://getjoblens.vercel.app/api/ext/pair");
  assert.equal(f.calls[0].init.credentials, "omit");
  assert.deepEqual(f.calls[0].body, { code: "abcd-2345", label: "Laptop" });
});

test("syncJobs sends batches of 100 with the bearer token and sums the counts", async () => {
  const jobs = Array.from({ length: 250 }, (_, i) => ({ external_id: String(i), title: "T", company: "C" }));
  const f = fakeFetch((url, init) => {
    const n = JSON.parse(init.body).jobs.length;
    return [200, { seen: n, added: n - 1, linked_public: 1, skipped: 0 }];
  });
  const r = await Api.syncJobs(f, "https://getjoblens.vercel.app", "tok", "naukri", "https://www.naukri.com/x", jobs);
  assert.deepEqual(r, { seen: 250, added: 247, linked_public: 3, skipped: 0, batches: 3 });
  assert.deepEqual(
    f.calls.map((c) => c.body.jobs.length),
    [100, 100, 50],
  );
  for (const c of f.calls) {
    assert.equal(c.url, "https://getjoblens.vercel.app/api/ext/jobs");
    assert.equal(c.init.headers.Authorization, "Bearer tok");
    assert.equal(c.init.credentials, "omit");
    assert.equal(c.body.platform, "naukri");
    assert.equal(c.body.page_url, "https://www.naukri.com/x");
  }
});

test("errors carry the status and the server's message; sync stops at the first error", async () => {
  const f = fakeFetch((url, init, n) => (n === 1 ? [200, { seen: 100, added: 100 }] : [429, { detail: "Daily limit reached" }]));
  const jobs = Array.from({ length: 150 }, (_, i) => ({ external_id: String(i) }));
  await assert.rejects(Api.syncJobs(f, "https://getjoblens.vercel.app", "tok", "indeed", "", jobs), (e) => {
    assert.equal(e.status, 429);
    assert.equal(e.message, "Daily limit reached");
    return true;
  });
  const bad = fakeFetch(() => [422, { detail: [{ msg: "String should have at most 300 characters" }] }]);
  await assert.rejects(Api.pair(bad, "https://getjoblens.vercel.app", "x"), /rejected the data/);
  const offline = async () => {
    throw new TypeError("Failed to fetch");
  };
  await assert.rejects(Api.pair(offline, "https://getjoblens.vercel.app", "x"), (e) => e.status === 0);
});
