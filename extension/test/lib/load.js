// Test helper: load a fixture into a linkedom document plus a Location-like object from its "fixture-url:" comment.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const { parseHTML } = require("linkedom");

const FIXTURES = path.join(__dirname, "..", "fixtures");

function loadFixture(name) {
  const html = fs.readFileSync(path.join(FIXTURES, name), "utf8");
  const m = /fixture-url:\s*(\S+)/.exec(html);
  if (!m) throw new Error(`${name}: no "fixture-url:" in its header comment`);
  const { document } = parseHTML(html);
  const u = new URL(m[1]);
  const location = { href: u.href, origin: u.origin, hostname: u.hostname, pathname: u.pathname, search: u.search };
  return { document, location, url: u.href };
}

function platformOf(name) {
  return name.split("-")[0];
}

module.exports = { FIXTURES, loadFixture, platformOf };
