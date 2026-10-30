/* JobLens Sync popup. Sync = inject the platform's parser into the active tab (chrome.scripting, allowed by
 * activeTab when the user opens the popup), read the job cards that are already rendered, and hand them to the
 * service worker, which posts them to JobLens. Nothing is clicked, scrolled, fetched or submitted on the page. */
"use strict";

const $ = (id) => document.getElementById(id);
const Platforms = globalThis.JobLensPlatforms;

function send(msg) {
  return chrome.runtime.sendMessage(msg);
}

function say(text, kind) {
  const el = $("msg");
  el.textContent = text || "";
  el.className = kind || "";
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function showResult(r) {
  const el = $("result");
  el.hidden = false;
  el.textContent = "";
  const lines = [
    `Found ${plural(r.seen, "job")} on this page.`,
    `${r.added} new in your JobLens feed` + (r.linked_public ? ` (${r.linked_public} already in the public index).` : "."),
  ];
  if (r.skipped) lines.push(`${r.skipped} skipped (missing title or company).`);
  for (const t of lines) {
    const p = document.createElement("p");
    p.textContent = t;
    el.appendChild(p);
  }
}

async function render() {
  const st = await send({ type: "status" });
  if (!st || !st.ok) return say("The extension's background worker didn't answer. Reload the extension.", "error");
  $("base").value = st.baseUrl;
  $("privacy-link").href = st.baseUrl + "/privacy";
  $("pair-view").hidden = st.paired;
  $("sync-view").hidden = !st.paired;
  if (!st.paired) return;
  const tab = await activeTab();
  const platform = tab && tab.url ? Platforms.detect(tab.url) : "";
  $("sync-btn").disabled = !platform;
  $("page-info").textContent = platform
    ? `This is a ${Platforms.NAMES[platform]} page.`
    : "Open a job search or recommended-jobs page on LinkedIn, Naukri, Indeed, Wellfound or Instahyre.";
  const last = st.lastSync;
  $("last").textContent = last
    ? `Last sync: ${new Date(last.at).toLocaleString()} (${Platforms.NAMES[last.platform] || last.platform}), ${plural(last.seen, "job")}, ${last.added} new.`
    : "";
}

async function onPair(ev) {
  ev.preventDefault();
  say("Pairing…");
  const r = await send({ type: "pair", code: $("code").value, label: $("label").value.trim() });
  if (!r.ok) return say(r.error, "error");
  $("code").value = "";
  say("Paired. Open a jobs page and press Sync.", "ok");
  render();
}

async function onSync() {
  const tab = await activeTab();
  const platform = tab && tab.url ? Platforms.detect(tab.url) : "";
  if (!platform) return say("This page isn't a supported jobs page.", "error");
  $("sync-btn").disabled = true;
  say("Reading this page…");
  try {
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ["parsers/common.js", `parsers/${platform}.js`],
    });
    const [res] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (name) => globalThis.JobLensParsers[name].parse(document, location),
      args: [platform],
    });
    const jobs = (res && res.result && res.result.jobs) || [];
    if (!jobs.length) {
      say("No job cards found on this page. Open a search or recommended-jobs list and try again.", "error");
      return;
    }
    say(`Sending ${plural(jobs.length, "job")} to JobLens…`);
    const r = await send({ type: "sync", platform, pageUrl: tab.url, jobs });
    if (!r.ok) {
      say(r.error, "error");
      if (r.status === 401) render();
      return;
    }
    say("Done.", "ok");
    showResult(r);
    render();
  } catch (e) {
    say("Couldn't read this page: " + ((e && e.message) || e), "error");
  } finally {
    $("sync-btn").disabled = false;
  }
}

async function onUnpair() {
  await send({ type: "unpair" });
  $("result").hidden = true;
  say("Unpaired. JobLens no longer accepts jobs from this browser.", "ok");
  render();
}

async function onBase(ev) {
  ev.preventDefault();
  const r = await send({ type: "setBase", baseUrl: $("base").value });
  if (!r.ok) return say(r.error, "error");
  say("Saved.", "ok");
  render();
}

$("pair-form").addEventListener("submit", onPair);
$("sync-btn").addEventListener("click", onSync);
$("unpair-btn").addEventListener("click", onUnpair);
$("base-form").addEventListener("submit", onBase);
render();
