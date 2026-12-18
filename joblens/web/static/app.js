/* JobLens progressive enhancement. Every page works without this file: forms post normally. */
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  var announcer = function (msg) {
    var el = document.getElementById("announcer");
    if (el) { el.textContent = ""; window.setTimeout(function () { el.textContent = msg; }, 30); }
  };

  /* ---------- chips: one-per-line textarea -> removable chips + an input ---------- */
  var X_ICON = '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true" focusable="false"><path d="M6 6l12 12M18 6 6 18"/></svg>';

  function enhanceChips(root) {
    var areas = root.querySelectorAll ? root.querySelectorAll("textarea[data-chips]:not([data-enhanced])") : [];
    Array.prototype.forEach.call(areas, function (ta) {
      ta.setAttribute("data-enhanced", "1");
      var splitRe = ta.getAttribute("data-split") ? /[\n\r,;]+/ : /[\n\r]+/;
      var disabled = ta.matches(":disabled");
      var values = ta.value.split(/[\n\r]+/).map(function (s) { return s.trim(); }).filter(Boolean);
      var box = document.createElement("div");
      box.className = "chips";
      var list = document.createElement("span");
      list.setAttribute("role", "list");
      list.style.display = "contents";
      var input = document.createElement("input");
      input.type = "text";
      input.id = ta.id + "-input";
      input.autocomplete = "off";
      input.placeholder = ta.getAttribute("data-placeholder") || "Add";
      var described = ta.getAttribute("aria-describedby");
      if (described) input.setAttribute("aria-describedby", described);
      if (ta.getAttribute("aria-invalid")) input.setAttribute("aria-invalid", "true");
      if (disabled) { input.disabled = true; box.setAttribute("aria-disabled", "true"); }
      var label = document.querySelector('label[for="' + ta.id + '"]');
      if (label) label.htmlFor = input.id;

      function sync() { ta.value = values.join("\n"); }
      function render() {
        list.innerHTML = "";
        values.forEach(function (v, i) {
          var chip = document.createElement("span");
          chip.className = "chip";
          chip.setAttribute("role", "listitem");
          var text = document.createElement("span");
          text.textContent = v;
          chip.appendChild(text);
          if (!disabled) {
            var b = document.createElement("button");
            b.type = "button";
            b.innerHTML = X_ICON;
            b.setAttribute("aria-label", "Remove " + v);
            b.addEventListener("click", function () {
              values.splice(i, 1); sync(); render(); input.focus(); announcer("Removed " + v);
            });
            chip.appendChild(b);
          }
          list.appendChild(chip);
        });
      }
      function add(raw) {
        var added = [];
        raw.split(splitRe).forEach(function (part) {
          var v = part.replace(/\s+/g, " ").trim();
          if (!v) return;
          var exists = values.some(function (x) { return x.toLowerCase() === v.toLowerCase(); });
          if (!exists) { values.push(v); added.push(v); }
        });
        if (added.length) { sync(); render(); announcer("Added " + added.join(", ")); }
      }
      input.addEventListener("keydown", function (e) {
        if (e.key === "Enter" || (e.key === "," && ta.getAttribute("data-split"))) {
          if (input.value.trim()) { e.preventDefault(); add(input.value); input.value = ""; }
          else if (e.key === "Enter") { e.preventDefault(); }
        } else if (e.key === "Backspace" && !input.value && values.length) {
          var gone = values.pop(); sync(); render(); announcer("Removed " + gone);
        }
      });
      input.addEventListener("input", function () {
        if (splitRe.test(input.value) && /[\n\r,;]/.test(input.value)) { add(input.value); input.value = ""; }
      });
      input.addEventListener("blur", function () { if (input.value.trim()) { add(input.value); input.value = ""; } });
      box.addEventListener("click", function (e) { if (e.target === box) input.focus(); });
      if (ta.form) ta.form.addEventListener("submit", function () { if (input.value.trim()) { add(input.value); input.value = ""; } }, true);

      box.appendChild(list);
      box.appendChild(input);
      ta.hidden = true;
      ta.parentNode.insertBefore(box, ta.nextSibling);
      render();
    });
  }

  /* ---------- upload: drag and drop, client checks, XHR with progress, redirect ---------- */
  function enhanceUpload() {
    var form = document.getElementById("upload-form");
    if (!form || form.getAttribute("data-enhanced")) return;
    form.setAttribute("data-enhanced", "1");
    /* The feed is next: ask the server to load what a first feed needs while the file is picked and read. */
    try { if (window.fetch) window.fetch("/api/warm", { credentials: "omit" }).catch(function () {}); } catch (e) {}
    var input = document.getElementById("resume-file");
    var dz = document.getElementById("dropzone");
    var nameEl = document.getElementById("file-name");
    var err = document.getElementById("upload-error");
    var prog = document.getElementById("upload-progress");
    var bar = document.getElementById("upload-bar");
    var status = document.getElementById("upload-status");
    var submit = document.getElementById("upload-submit");
    var maxMb = parseInt(form.getAttribute("data-max-mb") || "5", 10);
    var okExt = /\.(pdf|docx|txt)$/i;

    function setErr(msg) {
      err.textContent = msg || ""; err.hidden = !msg;
      if (msg) input.setAttribute("aria-invalid", "true"); else input.removeAttribute("aria-invalid");
    }
    function size(n) { return n < 1048576 ? Math.max(1, Math.round(n / 1024)) + " KB" : (n / 1048576).toFixed(1) + " MB"; }
    function check(f) {
      if (!f) return "No file chosen yet. Press Upload your resume and pick a PDF, DOCX or TXT file, or paste the text below.";
      if (!okExt.test(f.name)) return "That file type isn't supported. Upload a PDF, DOCX or TXT resume.";
      if (f.size === 0) return "This file is empty. Upload a PDF, DOCX or TXT resume with text in it.";
      if (f.size > maxMb * 1048576) return "This file is " + size(f.size) + ", over " + maxMb + " MB. Upload a PDF, DOCX or TXT under " + maxMb + " MB.";
      return "";
    }
    function show(f) {
      nameEl.textContent = f ? f.name + " · " + size(f.size) : "";
      nameEl.hidden = !f;
      var problem = f ? check(f) : "";
      dz.classList.toggle("has-file", !!f && !problem);
      setErr(problem);
      return problem;
    }
    // Picking a file is the action (DESIGN.md: one primary, "Upload your resume"): a valid file submits at once.
    function pick(f) { if (f && !show(f)) { if (form.requestSubmit) form.requestSubmit(); else submit.click(); } }
    input.addEventListener("change", function () { pick(input.files[0]); });
    ["dragenter", "dragover"].forEach(function (ev) {
      dz.addEventListener(ev, function (e) { e.preventDefault(); dz.classList.add("is-over"); });
    });
    ["dragleave", "drop"].forEach(function (ev) {
      dz.addEventListener(ev, function (e) { e.preventDefault(); dz.classList.remove("is-over"); });
    });
    dz.addEventListener("drop", function (e) {
      var files = e.dataTransfer && e.dataTransfer.files;
      if (files && files.length) {
        try { var dt = new DataTransfer(); dt.items.add(files[0]); input.files = dt.files; } catch (_) { /* old browsers */ }
        pick(files[0]);
      }
    });
    window.addEventListener("dragover", function (e) { e.preventDefault(); });
    window.addEventListener("drop", function (e) { e.preventDefault(); });

    function fail(msg) {
      prog.hidden = true; submit.disabled = false; setErr(msg); err.focus && err.setAttribute("tabindex", "-1"); err.focus();
    }
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var f = input.files[0];
      /* DR-040: no file chosen but text pasted: send the text as a plain-text resume. */
      var pasted = document.getElementById("resume-text");
      if (!f && pasted && pasted.value.trim()) {
        try { f = new File([pasted.value], "pasted-resume.txt", { type: "text/plain" }); } catch (_) { f = null; }
      }
      var problem = check(f);
      if (problem) { setErr(problem); input.focus(); return; }
      setErr("");
      var fd = new FormData();
      fd.append("file", f);
      fd.append("use_llm", document.getElementById("use-llm").checked ? "1" : "0");
      var xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/profile");
      xhr.responseType = "json";
      prog.hidden = false; submit.disabled = true; bar.value = 0; status.textContent = "Uploading " + f.name + "…";
      xhr.upload.onprogress = function (ev) { if (ev.lengthComputable) bar.value = Math.round((ev.loaded / ev.total) * 100); };
      xhr.upload.onload = function () { bar.removeAttribute("value"); status.textContent = "Reading your resume…"; };
      xhr.onload = function () {
        var body = xhr.response || {};
        if (xhr.status === 201 && body.profile_id) {
          bar.value = 100; status.textContent = "Done. Opening your ranked jobs…";
          window.location.assign("/p/" + body.profile_id + "/feed" + (body.read_limited ? "?read=rules" : ""));
          return;
        }
        var detail = body.detail;
        if (Array.isArray(detail)) detail = detail.map(function (d) { return d.msg; }).join("; ");
        fail(detail || "We couldn't read that file (error " + xhr.status + "). Upload it again, or try it as a PDF, DOCX or TXT.");
      };
      xhr.onerror = function () { fail("The upload didn't go through. Check your connection and try again."); };
      xhr.send(fd);
    });
  }

  /* ---------- landing: the hero's file input sits over "Upload your resume"; choosing a file sends it ----------
     Without JS a <noscript> submit button does the same. The POST goes to /start, which re-renders with the error
     (wrong type, too big, no text layer) or redirects to the feed. */
  function enhanceHeroUpload() {
    var form = document.querySelector("form[data-autosubmit]");
    if (!form || form.getAttribute("data-enhanced")) return;
    form.setAttribute("data-enhanced", "1");
    var input = form.querySelector('input[type="file"]');
    var label = form.querySelector(".upload-label");
    var wrap = form.querySelector(".upload-btn");
    var status = document.getElementById("hero-status");
    if (!input) return;
    /* DR-039: warm the server for the first feed while the visitor reads the hero, as /start already does. */
    try { if (window.fetch) window.fetch("/api/warm", { credentials: "omit" }).catch(function () {}); } catch (e) {}
    var okExt = /\.(pdf|docx|txt)$/i;
    function setErr(msg) {
      var err = form.querySelector(".form-error");
      if (!msg) { if (err) err.remove(); return; }
      if (!err) { err = document.createElement("p"); err.className = "form-error"; err.setAttribute("role", "alert"); form.insertBefore(err, form.querySelector(".fineprint")); }
      err.textContent = msg;
    }
    input.addEventListener("change", function () {
      var f = input.files && input.files[0];
      if (!f) return;
      if (!okExt.test(f.name)) { setErr("That file type isn't supported. Use a PDF, DOCX or TXT file."); return; }
      if (f.size > 5 * 1048576) { setErr("That file is " + (f.size / 1048576).toFixed(1) + " MB. The limit is 5 MB."); return; }
      setErr("");
      if (label) label.textContent = "Reading your resume\u2026";
      if (wrap) { wrap.classList.add("is-busy"); wrap.setAttribute("aria-busy", "true"); }
      /* DR-039: the hero uploads like /start (XHR to /api/profile, real progress, honest timing), so the visitor sees
         each stage instead of a frozen page; without XHR or FormData it falls back to the plain POST to /start. */
      if (!window.XMLHttpRequest || !window.FormData) { if (form.requestSubmit) form.requestSubmit(); else form.submit(); return; }
      var llm = form.querySelector('input[type="checkbox"][name="use_llm"]');
      var fd = new FormData();
      fd.append("file", f);
      fd.append("use_llm", llm && !llm.checked ? "0" : "1");
      var xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/profile");
      xhr.responseType = "json";
      say("Uploading " + f.name + "\u2026");
      xhr.upload.onload = function () { say("Reading your resume and ranking open jobs. This usually takes 5 to 15 seconds."); };
      xhr.onload = function () {
        var body = xhr.response || {};
        if (xhr.status === 201 && body.profile_id) {
          say("Done. Opening your ranked jobs\u2026");
          window.location.assign("/p/" + body.profile_id + "/feed" + (body.read_limited ? "?read=rules" : ""));
          return;
        }
        var detail = body.detail;
        if (Array.isArray(detail)) detail = detail.map(function (d) { return d.msg; }).join("; ");
        reset();
        setErr(detail || "We couldn't read that file (error " + xhr.status + "). Try it as a PDF, DOCX or TXT, or paste the text on the upload page.");
      };
      xhr.onerror = function () { reset(); setErr("The upload didn't go through. Check your connection and try again."); };
      xhr.send(fd);
    });
    function say(msg) {
      if (status) { status.hidden = false; status.textContent = msg; }
    }
    function reset() {
      if (label) label.textContent = "Upload your resume";
      if (wrap) { wrap.classList.remove("is-busy"); wrap.removeAttribute("aria-busy"); }
      if (status) { status.hidden = true; status.textContent = ""; }
      input.value = "";
    }
  }

  /* ---------- feed filters open beside the list on wide screens (closed and usable on phones) ---------- */
  function openWideDetails(root) {
    if (!window.matchMedia("(min-width: 861px)").matches) return;
    var d = root.querySelectorAll ? root.querySelectorAll("details[data-open-wide]") : [];
    Array.prototype.forEach.call(d, function (el) { el.open = true; });
  }

  function focusRequested() {
    var el = document.querySelector("[data-autofocus]");
    if (el) { el.removeAttribute("data-autofocus"); el.focus(); return true; }
    return false;
  }

  var lastSaveForm = null;
  /* ---------- busy state: a slow HTMX action (e.g. "Save and see my jobs" re-ranks for seconds) shows a spinner on
     the button that started it, and stays busy while the browser follows an HX-Redirect. ---------- */
  var lastSubmitter = null;
  document.addEventListener("click", function (e) {
    var b = e.target && e.target.closest ? e.target.closest("button, input[type=submit]") : null;
    lastSubmitter = b && b.form ? b : null;
  }, true);
  function busyTarget(elt) {
    if (!elt || elt.hasAttribute("hx-indicator") || elt.hasAttribute("hx-trigger") && /every/.test(elt.getAttribute("hx-trigger"))) return null;
    if (elt.tagName === "FORM") {
      if (lastSubmitter && lastSubmitter.form === elt) return lastSubmitter;
      return elt.querySelector("button[type=submit], button:not([type])");
    }
    if (elt.tagName === "A" || elt.tagName === "BUTTON") return elt;
    return null;
  }
  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail && e.detail.elt;
    var b = busyTarget(elt);
    if (!b) return;
    b.classList.add("is-busy");
    b.setAttribute("aria-busy", "true");
    elt.__busy = b;
  });
  document.addEventListener("htmx:afterRequest", function (e) {
    var elt = e.detail && e.detail.elt;
    var b = elt && elt.__busy;
    if (!b) return;
    var xhr = e.detail.xhr;
    if (e.detail.successful && xhr && xhr.getResponseHeader && xhr.getResponseHeader("HX-Redirect")) return;
    elt.__busy = null;
    b.classList.remove("is-busy");
    b.removeAttribute("aria-busy");
  });

  /* steps mode (DR-034): on serverless hosting no work runs between requests, so an active fit report or fit check
     carries data-tick and this loop posts to it. Each tick runs one bounded step on the server (up to about 70 s);
     200 means "still running, tick again", anything else ends the loop. One loop per URL; a failed request ends its
     loop and the panel's next 2 s poll swap starts a new one. */
  var ticking = {};
  /* The work must not stop when its page is left (2026-12-05: a fit check stalled the moment its owner opened
     another page). Active tick URLs are kept for the tab in sessionStorage and every JobLens page resumes them,
     until the server answers anything but 200. Only same-origin paths this script stored are ever posted to. */
  var TICK_KEY = "jl_ticks";
  function savedTicks() {
    try {
      var v = JSON.parse(window.sessionStorage.getItem(TICK_KEY) || "[]");
      return Array.isArray(v) ? v.filter(function (u) { return typeof u === "string" && /^\/[a-z0-9\/_-]+\/tick$/i.test(u); }).slice(0, 8) : [];
    } catch (e) { return []; }
  }
  function keepTick(url, on) {
    try {
      var v = savedTicks().filter(function (u) { return u !== url; });
      if (on) v.push(url);
      window.sessionStorage.setItem(TICK_KEY, JSON.stringify(v));
    } catch (e) { /* private mode: the loop still runs on this page */ }
  }
  function tickLoop(url) {
    if (ticking[url] || !window.fetch) return;
    ticking[url] = true;
    keepTick(url, true);
    var fails = 0;
    (function next() {
      var t0 = Date.now();
      window.fetch(url, { method: "POST", credentials: "same-origin" }).then(function (r) {
        // a quick 200 means another request holds the step (or it is waiting): ask again in 3 s, not at once
        if (r.status === 200) { fails = 0; window.setTimeout(next, Date.now() - t0 < 1500 ? 3000 : 600); return; }
        if (r.status >= 500 && ++fails < 4) { window.setTimeout(next, 3000); return; }  // a step killed by the platform
        delete ticking[url];
        keepTick(url, false);
      }, function () {
        if (++fails < 4) { window.setTimeout(next, 3000); return; }  // offline for a moment: the next page resumes it
        delete ticking[url];
      });
    })();
  }
  function scanTicks() {
    var els = document.querySelectorAll("[data-tick]");
    for (var i = 0; i < els.length; i++) tickLoop(els[i].getAttribute("data-tick"));
  }
  (function resumeTicks() { var v = savedTicks(); for (var i = 0; i < v.length; i++) tickLoop(v[i]); })();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", scanTicks); else scanTicks();
  document.addEventListener("htmx:afterSettle", scanTicks);

  /* the deep-check panel swaps itself (start, then every poll): keep keyboard focus inside it instead of on <body> */
  var deepHadFocus = false;
  document.addEventListener("htmx:beforeSwap", function (e) {
    var t = e.detail && e.detail.target;
    if (t && t.id === "deep-check") deepHadFocus = t.contains(document.activeElement);
  });
  function restoreDeepFocus() {
    if (!deepHadFocus) return;
    deepHadFocus = false;
    var a = document.activeElement;
    if (a && a !== document.body) return;
    var panel = document.getElementById("deep-check");
    if (!panel) return;
    var btn = panel.querySelector("button");
    if (btn) { btn.focus(); return; }
    panel.setAttribute("tabindex", "-1");
    panel.focus();
  }

  document.addEventListener("htmx:beforeRequest", function (e) {
    var f = e.detail && e.detail.elt && e.detail.elt.closest ? e.detail.elt.closest(".save-form") : null;
    lastSaveForm = f ? f.getAttribute("action") : lastSaveForm;
  });
  document.addEventListener("htmx:afterSettle", function () {
    if (focusRequested()) return;
    restoreDeepFocus();
    if (lastSaveForm) {
      var b = document.querySelector('.save-form[action="' + lastSaveForm + '"] [data-autofocus-target], .save-form[action="' + lastSaveForm + '"] .btn');
      lastSaveForm = null;
      if (b) { b.focus(); announcer(b.textContent.indexOf("Saved") >= 0 ? "Saved." : "Removed from saved jobs."); }
    }
  });

  /* ---------- connect page (P6): paste, alert import, pairing, sign-in + Gmail, your jobs ----------
     Every tool calls its JSON API from the browser. A 404/405/501 means the API isn't live yet: say so calmly. */
  function enhanceConnect() {
    var root = document.getElementById("connect");
    if (!root || root.getAttribute("data-enhanced")) return;
    root.setAttribute("data-enhanced", "1");
    var profileId = root.getAttribute("data-profile-id") || "";
    var hasSession = root.getAttribute("data-has-session") !== "0";
    var pq = profileId ? "?p=" + encodeURIComponent(profileId) : "";
    var NOT_YET = "This isn't available yet. It's being built; check back soon.";
    var PLATFORMS = { linkedin: "LinkedIn", naukri: "Naukri", indeed: "Indeed", glassdoor: "Glassdoor", wellfound: "Wellfound", instahyre: "Instahyre", foundit: "foundit" };

    function $(id) { return document.getElementById(id); }
    function el(tag, attrs, kids) {
      var n = document.createElement(tag);
      Object.keys(attrs || {}).forEach(function (k) {
        if (k === "text") n.textContent = attrs[k];
        else if (k === "cls") n.className = attrs[k];
        else n.setAttribute(k, attrs[k]);
      });
      (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
      return n;
    }
    function unavailable(status) { return status === 404 || status === 405 || status === 501; }
    function api(method, url, body, isForm) {
      var opts = { method: method, credentials: "same-origin", headers: { "Accept": "application/json" } };
      if (body !== undefined && body !== null) {
        if (isForm) { opts.body = body; } else { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
      }
      var ctl = window.AbortController ? new AbortController() : null;
      var timer = null;
      if (ctl) { opts.signal = ctl.signal; timer = window.setTimeout(function () { ctl.abort(); }, 35000); }
      return fetch(url, opts).then(function (r) {
        return r.text().then(function (t) {
          var data = null;
          try { data = t ? JSON.parse(t) : null; } catch (_) { data = null; }
          return { status: r.status, ok: r.ok, data: data || {} };
        });
      }, function () { return { status: 0, ok: false, data: {} }; }).then(function (res) { if (timer) window.clearTimeout(timer); return res; });
    }
    function show(box, kind, nodes) {
      box.className = "connect-result" + (kind === "error" ? " is-error" : kind === "calm" ? " is-calm" : "");
      box.innerHTML = "";
      (Array.isArray(nodes) ? nodes : [nodes]).forEach(function (n) { if (n) box.appendChild(typeof n === "string" ? el("p", { text: n }) : n); });
    }
    /* No guest session yet (no cookie): these tools all answer 401, so say so without a failing request. */
    function NO_SESSION() {
      return el("p", {}, ["Start a guest session first: ", el("a", { href: "/start", text: "upload your resume" }), " or ",
        el("a", { href: "/demo", rel: "nofollow", text: "try the sample resume" }), ", then come back here."]);
    }
    function pill(name, text, live) {
      var p = document.querySelector('[data-pill="' + name + '"]');
      if (!p) return;
      p.textContent = text; p.hidden = !text;
      p.classList.toggle("status-live", !!live);
    }
    function detail(res, fallback) {
      var d = res.data && (res.data.detail || res.data.error);
      if (Array.isArray(d)) d = d.map(function (x) { return x.msg; }).join("; ");
      return typeof d === "string" && d ? d : fallback;
    }
    function common(res) {
      if (unavailable(res.status)) return NOT_YET;
      if (res.status === 0) return "We couldn't reach JobLens. Check your connection and try again.";
      if (res.status === 401) return "Start a guest session first: upload your resume, then come back here.";
      if (res.status === 413) return "That is too large. The limit is 2 MB.";
      if (res.status === 429) return "Too many requests right now. Try again in a minute.";
      return null;
    }
    function yoursLabel(j) {
      if (j.via === "gmail" || j.via === "email") { var p = PLATFORMS[(j.platform || "").toLowerCase()]; return p ? "From your " + p + " alert" : "From your job alert"; }
      if (j.via === "extension") return "Synced by extension";
      if (j.via === "paste") return "Pasted link";
      return "Added by you";
    }
    function jobLink(id, title) { return el("a", { cls: "result-title", href: "/jobs/" + id + pq, text: title || "Untitled job" }); }

    /* your jobs */
    function refreshMyJobs() {
      return api("GET", "/api/my-jobs").then(function (res) {
        if (!res.ok) return;
        var list = $("my-jobs"), empty = $("my-jobs-empty");
        list.innerHTML = "";
        (res.data.jobs || []).forEach(function (j) {
          list.appendChild(el("li", {}, [
            jobLink(j.job_id, j.title),
            el("span", { cls: "meta-item", text: (j.company || "") + (j.location ? " · " + j.location : "") }),
            el("span", { cls: "badge badge-yours", text: yoursLabel(j) })
          ]));
        });
        empty.hidden = list.children.length > 0;
      });
    }

    /* paste a link */
    var PASTE_ERRORS = {
      unsupported_url: "That link doesn't look like a job posting we can read. Try the job's own page on the company's site.",
      blocked_host: "We can't fetch pages from that address.",
      fetch_failed: "The site didn't answer, or it blocks automated reads. Try again later, or import the job's alert email instead.",
      no_job_found: "We found no job posting on that page. Try the link of the job itself rather than a search or list page."
    };
    var pasteForm = $("paste-form");
    if (pasteForm) pasteForm.addEventListener("submit", function (e) {
      e.preventDefault();
      var input = $("paste-url"), box = $("paste-result"), btn = $("paste-submit");
      var url = (input.value || "").trim();
      if (!/^https?:\/\/\S+$/i.test(url)) {
        input.setAttribute("aria-invalid", "true");
        show(box, "error", "Paste a full link that starts with https://");
        input.focus();
        return;
      }
      input.removeAttribute("aria-invalid");
      if (!hasSession) { show(box, "calm", NO_SESSION()); return; }
      btn.disabled = true;
      show(box, "", el("p", {}, [el("span", { cls: "spinner", "aria-hidden": "true" }), " Fetching and reading the posting…"]));
      var body = { url: url };
      if (profileId) body.profile_id = parseInt(profileId, 10);
      api("POST", "/api/paste", body).then(function (res) {
        btn.disabled = false;
        var d = res.data || {};
        if (res.ok && d.job_id) {
          var meta = [d.company, d.location].filter(Boolean).join(" · ");
          var bits = [el("p", {}, [jobLink(d.job_id, d.title)]), meta ? el("p", { text: meta }) : null];
          var notes = [];
          if (d.match && typeof d.match.score === "number") notes.push("Match score " + Math.round(d.match.score));
          notes.push(d.public ? "Already in our index; linked to your feed" : "Added to your feed, private to you");
          if (d.method) notes.push("read via " + d.method);
          bits.push(el("p", { cls: "hint", text: notes.join(" · ") + "." }));
          bits.push(el("p", {}, [el("a", { cls: "btn btn-secondary btn-sm", href: "/jobs/" + d.job_id + pq, text: "Open the job" })]));
          show(box, "", bits);
          input.value = "";
          pill("paste", "Live", true);
          announcer("Added " + (d.title || "the job") + ".");
          refreshMyJobs();
          return;
        }
        var msg = common(res);
        if (unavailable(res.status)) { show(box, "calm", msg); pill("paste", "Coming soon"); return; }
        if (!msg) msg = PASTE_ERRORS[d.error] || (res.status === 422 ? detail(res, "Check the link and try again.") : "Something went wrong (error " + res.status + "). Try again.");
        show(box, "error", msg);
      });
    });

    /* import an alert email */
    var alertForm = $("alert-form");
    if (alertForm) alertForm.addEventListener("submit", function (e) {
      e.preventDefault();
      var file = $("alert-file").files[0], raw = ($("alert-raw").value || "").trim(), box = $("alert-result"), btn = $("alert-submit");
      if (!file && !raw) { show(box, "error", "Choose an alert email file or paste its text first."); $("alert-file").focus(); return; }
      if (file && file.size > 2 * 1048576) { show(box, "error", "That file is larger than 2 MB."); return; }
      if (!hasSession) { show(box, "calm", NO_SESSION()); return; }
      var req;
      if (file) { var fd = new FormData(); fd.append("file", file); req = api("POST", "/api/alerts/import", fd, true); }
      else req = api("POST", "/api/alerts/import", { raw: raw });
      btn.disabled = true;
      show(box, "", el("p", {}, [el("span", { cls: "spinner", "aria-hidden": "true" }), " Reading the alert…"]));
      req.then(function (res) {
        btn.disabled = false;
        var d = res.data || {};
        if (res.ok) {
          var p = PLATFORMS[(d.platform || "").toLowerCase()] || "job";
          var head = "Read a " + p + " alert: " + (d.seen || 0) + " job" + (d.seen === 1 ? "" : "s") + " found, " + (d.added || 0) + " new in your feed.";
          var list = el("ul", {}, (d.jobs || []).map(function (j) {
            return el("li", {}, [jobLink(j.job_id, j.title), " " + [j.company, j.location].filter(Boolean).join(" · ")]);
          }));
          show(box, "", [el("p", { cls: "result-title", text: head }), (d.jobs || []).length ? list : null]);
          alertForm.reset();
          pill("alerts", "Live", true);
          announcer(head);
          refreshMyJobs();
          return;
        }
        var msg = common(res);
        if (unavailable(res.status)) { show(box, "calm", msg); pill("alerts", "Coming soon"); return; }
        if (!msg && d.error === "unrecognized_alert") msg = "We didn't recognise that as a job-alert email. LinkedIn alerts work today; more senders are coming.";
        show(box, "error", msg || detail(res, "Something went wrong (error " + res.status + "). Try again."));
      });
    });

    /* browser extension pairing */
    function fmtTime(iso) {
      if (!iso) return "";
      var d = new Date(iso);
      return isNaN(d.getTime()) ? iso : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    }
    function refreshDevices() {
      if (!hasSession) { $("devices").hidden = true; return Promise.resolve(); }
      return api("GET", "/api/pairing").then(function (res) {
        var wrap = $("devices"), list = $("device-list"), status = $("device-status");
        if (unavailable(res.status)) { wrap.hidden = true; pill("pairing", "Coming soon"); return; }
        if (!res.ok) { wrap.hidden = true; return; }
        pill("pairing", "Live", true);
        var devs = res.data.devices || [];
        list.innerHTML = "";
        devs.forEach(function (dv) {
          list.appendChild(el("li", {}, [
            el("span", { cls: "result-title", text: dv.label || "Browser" }),
            el("span", { cls: "meta-item", text: "Paired " + fmtTime(dv.created_at) + (dv.last_used_at ? " · last synced " + fmtTime(dv.last_used_at) : " · not used yet") })
          ]));
        });
        wrap.hidden = devs.length === 0;
        status.textContent = devs.length ? "" : "No browsers paired yet.";
      });
    }
    var pairBtn = $("pair-btn");
    if (pairBtn) pairBtn.addEventListener("click", function () {
      var box = $("pair-result");
      if (!hasSession) { show(box, "calm", NO_SESSION()); return; }
      pairBtn.disabled = true;
      api("POST", "/api/pairing").then(function (res) {
        pairBtn.disabled = false;
        var d = res.data || {};
        if (res.ok && d.code) {
          var exp = d.expires_at ? new Date(d.expires_at) : null;
          var mins = exp && !isNaN(exp.getTime()) ? Math.max(1, Math.round((exp.getTime() - Date.now()) / 60000)) : 10;
          show(box, "", [
            el("p", { text: "Your one-time pairing code:" }),
            el("p", { cls: "pair-code", text: d.code }),
            el("p", { cls: "hint", text: "Enter it in the JobLens extension's popup. It works once and expires in about " + mins + " minute" + (mins === 1 ? "" : "s") + (exp ? " (" + exp.toLocaleTimeString([], { timeStyle: "short" }) + ")." : ".") })
          ]);
          pill("pairing", "Live", true);
          announcer("Pairing code " + d.code.split("").join(" "));
          refreshDevices();
          return;
        }
        var msg = common(res);
        show(box, unavailable(res.status) ? "calm" : "error", msg || detail(res, "Couldn't create a code (error " + res.status + ")."));
        if (unavailable(res.status)) pill("pairing", "Coming soon");
      });
    });
    var unpairBtn = $("unpair-btn");
    if (unpairBtn) unpairBtn.addEventListener("click", function () {
      if (!window.confirm("Unpair every browser? The extension will need a new pairing code to sync again.")) return;
      unpairBtn.disabled = true;
      api("DELETE", "/api/pairing").then(function (res) {
        unpairBtn.disabled = false;
        var status = $("device-status");
        if (res.ok) { status.textContent = "All browsers unpaired."; refreshDevices(); $("pair-btn").focus(); }
        else status.textContent = common(res) || "Couldn't unpair (error " + res.status + ").";
      });
    });

    /* sign-in providers + Gmail sync */
    function renderProviders(d) {
      // v3: the provider buttons live in the sign-in popup (the card's one Sign in button opens it); this card only
      // shows who is signed in and the Gmail alert connect/sync controls.
      var list = $("providers"), status = $("signin-status");
      var user = d.user;
      var google = (d.providers || []).filter(function (p) { return p.id === "google"; })[0];
      var anyOn = (d.providers || []).some(function (p) { return p.enabled; });
      var gmailOn = !!(google && google.enabled && google.gmail);
      pill("auth", gmailOn ? "Live" : "Coming soon", gmailOn);
      if (user) {
        status.innerHTML = "";
        status.appendChild(document.createTextNode("Signed in as " + (user.display_name || user.email || "you") + ". "));
        var out = el("form", { method: "post", action: "/auth/logout", style: "display:inline" }, [el("button", { cls: "btn-link", type: "submit", text: "Sign out" })]);
        status.appendChild(out);
      } else {
        status.textContent = anyOn ? "" : "Sign-in isn't switched on yet. Guest mode keeps working; your data stays for 24 hours.";
        if (!anyOn) { var gt = $("gmail-tool"); if (gt) gt.hidden = false; }
      }
      var gbox = $("gmail-box"), gtool = $("gmail-tool");
      if (user && user.google_gmail) { gbox.hidden = false; if (gtool) gtool.hidden = false; }
      else if (user && gmailOn && !list.querySelector("[data-gmail-connect]")) {
        gbox.hidden = true;
        list.appendChild(el("li", { "data-gmail-connect": "1" }, [el("a", { cls: "btn btn-secondary", href: "/auth/login/google?gmail=1&next=/connect", text: "Connect Gmail alerts (read-only)" })]));
      }
    }
    function loadProviders() {
      api("GET", "/api/auth/providers").then(function (res) {
        if (res.ok && res.data && res.data.providers) { renderProviders(res.data); return; }
        // The server already rendered a working provider button (in the sign-in popup): never contradict it.
        if (document.querySelector("#signin-dialog a[data-provider]")) { pill("auth", "Live", true); return; }
        // A signed-in user (the account menu is there) never gets the guest "Coming soon" copy.
        if (document.body.querySelector(".acct")) { pill("auth", "Live", true); return; }
        pill("auth", "Coming soon");
        $("signin-status").textContent = unavailable(res.status) || res.status === 0 ? "Sign-in isn't available yet. Guest mode keeps working." : "Couldn't load the sign-in options (error " + res.status + ").";
        var gt = $("gmail-tool"); if (gt) gt.hidden = false;
      });
    }
    var gmailBtn = $("gmail-sync"), pollTimer = null;
    function pollGmail(runId, started) {
      var box = $("gmail-result");
      api("GET", "/api/gmail/sync/" + encodeURIComponent(runId)).then(function (res) {
        var d = res.data || {};
        if (res.ok && d.status === "running" && Date.now() - started < 180000) {
          show(box, "", el("p", {}, [el("span", { cls: "spinner", "aria-hidden": "true" }), " Reading your job alerts… " + (d.items_seen || 0) + " seen, " + (d.items_new || 0) + " new."]));
          pollTimer = window.setTimeout(function () { pollGmail(runId, started); }, 2000);
          return;
        }
        gmailBtn.disabled = false;
        if (res.ok && d.status === "ok") {
          var msg = "Done: " + (d.items_seen || 0) + " alert job" + (d.items_seen === 1 ? "" : "s") + " read, " + (d.items_new || 0) + " new in your feed.";
          show(box, "", msg); announcer(msg); refreshMyJobs(); return;
        }
        if (res.ok && d.status === "running") { show(box, "calm", "Still syncing in the background. Check your feed in a few minutes."); return; }
        show(box, "error", (res.ok ? "The sync stopped: " + (d.error || "unknown error") + "." : common(res) || "Couldn't check the sync (error " + res.status + ")."));
      });
    }
    if (gmailBtn) gmailBtn.addEventListener("click", function () {
      var box = $("gmail-result");
      gmailBtn.disabled = true;
      if (pollTimer) window.clearTimeout(pollTimer);
      api("POST", "/api/gmail/sync").then(function (res) {
        var d = res.data || {};
        if ((res.status === 202 || res.ok) && d.run_id !== undefined) { pollGmail(d.run_id, Date.now()); return; }
        gmailBtn.disabled = false;
        if (res.status === 403 && d.error === "connect_google") {
          show(box, "error", el("p", {}, ["Connect Google with Gmail access first. ", el("a", { href: "/auth/login/google?gmail=1&next=/connect", text: "Connect Gmail" })]));
          return;
        }
        show(box, unavailable(res.status) ? "calm" : "error", common(res) || detail(res, "Couldn't start the sync (error " + res.status + ")."));
      });
    });

    /* alerts inbox (DR-030) */
    /* The forwarding-address card (connect.html renders the owner's first paint). Turn on / Turn off / "I've
       confirmed it", Copy, and a GET every 10 s (at most 10 minutes) while the card waits for Gmail's confirmation.
       textContent only; Google's link is set as an href, never opened by the script. */
    (function () {
      var box = $("inbox");
      if (!box) return;
      var result = $("inbox-result"), pollTimer = null, pollStart = 0;
      var POLL_MS = 10000, POLL_MAX = 600000, WAITING = ["waiting_confirmation", "pending"];
      function setText(id, t) { var n = $(id); if (n) n.textContent = t || ""; }
      function say(kind, msg) { if (msg) { show(result, kind, msg); announcer(msg); } else { result.innerHTML = ""; result.className = "connect-result"; } }
      function render(d, wasOn) {
        box.setAttribute("data-status", d ? d.status : "off");
        $("inbox-start").hidden = !!d;
        $("inbox-live").hidden = !d;
        $("inbox-off-confirm").hidden = true;
        pill("inbox", d ? "On" : "", !!d);
        if (!d) {
          $("inbox-off-note").hidden = !wasOn;
          $("inbox-on").textContent = wasOn ? "Turn on" : "Get my forwarding address";
          return;
        }
        setText("inbox-address", d.address);
        setText("inbox-filter", d.filter_query);
        $("inbox-pending").hidden = !d.pending_code;
        setText("inbox-code", d.pending_code);
        setText("inbox-from", d.pending_from);
        $("inbox-confirmed").setAttribute("data-from", d.pending_from || "");
        var line = $("inbox-link-line");
        line.innerHTML = "";
        if (d.pending_url && /^https:\/\//.test(d.pending_url)) {
          line.appendChild(el("a", { id: "inbox-link", href: d.pending_url, target: "_blank", rel: "noopener noreferrer", text: "Open Google's confirmation page" }));
        }
        line.hidden = !line.firstChild;
        $("inbox-confirmed-from").hidden = !d.confirmed_from;
        setText("inbox-confirmed-addr", d.confirmed_from);
        setText("inbox-status", d.status_line);
      }
      function waiting() { return WAITING.indexOf(box.getAttribute("data-status")) >= 0; }
      function stopPoll() { if (pollTimer) window.clearTimeout(pollTimer); pollTimer = null; }
      function schedule() {
        stopPoll();
        if (!waiting() || Date.now() - pollStart > POLL_MAX) return;
        pollTimer = window.setTimeout(function () {
          if (document.hidden) { schedule(); return; }
          refresh().then(schedule);
        }, POLL_MS);
      }
      function startPoll() { pollStart = Date.now(); schedule(); }
      function refresh() {
        return api("GET", "/api/alerts/inbox").then(function (res) {
          if (res.ok && res.data && res.data.address) { render(res.data); return res.data; }
          if (res.status === 404 && res.data && res.data.error === "no_inbox") render(null, !!res.data.was_on);
          return null;
        });
      }
      function failed(res, what) { return common(res) || detail(res, "Couldn't " + what + " (error " + res.status + ")."); }

      $("inbox-on").addEventListener("click", function () {
        var btn = this;
        btn.disabled = true;
        api("POST", "/api/alerts/inbox").then(function (res) {
          btn.disabled = false;
          if (res.ok && res.data && res.data.address) {
            render(res.data);
            say("", "Your forwarding address is ready. Copy it into Gmail (step 1).");
            var copy = box.querySelector('[data-copy="inbox-address"]'); if (copy) copy.focus();
            startPoll();
            return;
          }
          say("error", res.status === 401 ? "Sign in first: the address belongs to your account." : failed(res, "turn the address on"));
        });
      });
      $("inbox-off").addEventListener("click", function () {
        $("inbox-off-confirm").hidden = false;
        $("inbox-off-yes").focus();
      });
      $("inbox-off-no").addEventListener("click", function () {
        $("inbox-off-confirm").hidden = true;
        $("inbox-off").focus();
      });
      $("inbox-off-yes").addEventListener("click", function () {
        var btn = this;
        btn.disabled = true;
        api("DELETE", "/api/alerts/inbox").then(function (res) {
          btn.disabled = false;
          if (res.ok) {
            stopPoll();
            render(null, true);
            say("", "The address is off. Remove the Gmail filter and the forwarding address in Gmail too.");
            $("inbox-on").focus();
            return;
          }
          say("error", failed(res, "turn the address off"));
        });
      });
      $("inbox-confirmed").addEventListener("click", function () {
        var btn = this;
        btn.disabled = true;
        api("POST", "/api/alerts/inbox/confirmed", { pending_from: btn.getAttribute("data-from") || "" }).then(function (res) {
          btn.disabled = false;
          if (res.ok && res.data && res.data.address) {
            render(res.data);
            stopPoll();
            say("", "Forwarding confirmed. Now create the filter (step 3).");
            return;
          }
          if (res.status === 409) {
            refresh().then(function () { say("error", "Gmail sent a newer forwarding request. Check the code and the address that asked, then confirm again."); startPoll(); });
            return;
          }
          if (res.status === 404) {
            refresh().then(function () { say("calm", "There is no Gmail confirmation waiting any more."); });
            return;
          }
          say("error", failed(res, "save the confirmation"));
        });
      });
      Array.prototype.forEach.call(box.querySelectorAll("[data-copy]"), function (b) {
        b.addEventListener("click", function () {
          var src = $(b.getAttribute("data-copy"));
          var text = src ? (src.textContent || "").trim() : "";
          if (!text) return;
          function done(msg) { b.textContent = "Copied"; announcer(msg); window.setTimeout(function () { b.textContent = "Copy"; }, 2000); }
          function selectIt() {
            try { var sel = window.getSelection(), range = document.createRange(); range.selectNodeContents(src); sel.removeAllRanges(); sel.addRange(range); } catch (_) { /* nothing more */ }
            announcer("Couldn't copy automatically. The text is selected: press Ctrl+C, or Cmd+C on a Mac.");
          }
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(function () { done("Copied to the clipboard."); }, selectIt);
          } else selectIt();
        });
      });
      if (waiting()) startPoll();
    })();

    loadProviders();
    refreshDevices();
  }

  /* ---------- menus and citation popovers (DESIGN.md v2) ----------
     Both work without this file: the Menu and account menu are <details>, the popover opens on :hover/:focus-within.
     Here: Esc closes an open menu (focus back on its summary) or dismisses a popover (WCAG 1.4.13); a click outside
     closes a menu; a popover flips below its token when there is no room above and shifts to stay in the viewport. */
  var MENUS = "details.menu-m[open], details.acct[open]";
  function closeMenus(except) {
    Array.prototype.forEach.call(document.querySelectorAll(MENUS), function (d) {
      if (d === except) return;
      var hadFocus = d.contains(document.activeElement);
      d.open = false;
      if (hadFocus) { var s = d.querySelector("summary"); if (s) s.focus(); }
    });
  }
  function placePopover(wrap) {
    var pop = wrap.querySelector(".pop");
    if (!pop) return;
    wrap.classList.remove("pop-below");
    pop.style.removeProperty("--pop-dx");
    var r = pop.getBoundingClientRect();
    if (!r.width) return; // not open
    // S5: clientWidth, not innerWidth. On a phone (meta viewport) a popover that sticks out past the right edge widens
    // the layout viewport, so innerWidth read 570 at 390 and the clamp believed the box fit.
    var margin = 8, vw = document.documentElement.clientWidth || window.innerWidth;
    var bar = document.querySelector(".topbar"), barBottom = bar ? Math.max(bar.getBoundingClientRect().bottom, 0) : 0;
    if (r.top < barBottom + margin) { wrap.classList.add("pop-below"); r = pop.getBoundingClientRect(); }
    // S5 (2026-11-05): r was measured with the stylesheet's own offset (the phone rule anchors the box at the token's
    // left edge, so a token near the right edge pushed it 170+ px past the viewport). Shift by the full overflow:
    // first back inside the right edge, then (if that went too far) back inside the left edge. The box (<= 340 px,
    // 264 px on phones) is always wider than a token near either edge, so it still covers the token; the layout test
    // test_citation_popover_stays_attached_to_its_token checks that at 1440/768/390/320.
    var dx = 0;
    if (r.right > vw - margin) dx = vw - margin - r.right;
    if (r.left + dx < margin) dx = margin - r.left;
    if (dx) {
      pop.style.setProperty("--pop-dx", Math.round(dx) + "px");
      // the CSS variable is added to the stylesheet's own translate: re-measure, and correct any rounding remainder
      var r2 = pop.getBoundingClientRect(), fix = 0;
      if (r2.right > vw - margin) fix = vw - margin - r2.right;
      else if (r2.left < margin) fix = margin - r2.left;
      if (fix) pop.style.setProperty("--pop-dx", Math.round(dx + fix) + "px");
    }
  }
  function onPopoverEnter(e) {
    var wrap = e.target && e.target.closest ? e.target.closest(".tok-wrap") : null;
    if (!wrap) return;
    wrap.classList.remove("is-dismissed");
    // S5: the popover opens by CSS (:hover / :focus-within), so it may not be displayed yet when this runs (a tap
    // focuses the token after the synthetic mouseover; placePopover measured a 0-width box and returned, and the
    // popover then opened unplaced, 170+ px past a phone's right edge). Place it on the next frame and once more
    // after the open animation's first frames, whichever finds it displayed.
    window.requestAnimationFrame(function () { placePopover(wrap); });
    window.setTimeout(function () { placePopover(wrap); }, 30);
  }
  function onPopoverLeave(e) {
    var wrap = e.target && e.target.closest ? e.target.closest(".tok-wrap") : null;
    if (wrap && !(e.relatedTarget && wrap.contains(e.relatedTarget))) wrap.classList.remove("is-dismissed");
  }
  document.addEventListener("mouseover", onPopoverEnter);
  document.addEventListener("focusin", onPopoverEnter);
  document.addEventListener("mouseout", onPopoverLeave);
  document.addEventListener("focusout", onPopoverLeave);
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    if (document.querySelector(MENUS)) { closeMenus(null); return; }
    var focused = document.activeElement && document.activeElement.closest ? document.activeElement.closest(".tok-wrap") : null;
    var open = Array.prototype.slice.call(document.querySelectorAll(".tok-wrap:hover"));
    if (focused) open.push(focused);
    open.forEach(function (w) { w.classList.add("is-dismissed"); });
  });
  document.addEventListener("click", function (e) {
    var inside = e.target && e.target.closest ? e.target.closest("details.menu-m, details.acct") : null;
    closeMenus(inside);
  });

  /* ---------- copy passing bullets (fit report) ----------
     RA-30: the button is `hidden` in the markup (it can't work without this script) and shown here; the result is
     said in the polite #copy-status; when the clipboard API is missing or refuses, the bullets are selected instead
     so the reader can copy them by hand. textContent only, never innerHTML. */
  function showCopyButtons(root) {
    Array.prototype.forEach.call((root || document).querySelectorAll("[data-copy-bullets][hidden]"), function (b) {
      b.removeAttribute("hidden");
    });
  }
  document.addEventListener("click", function (e) {
    var btn = e.target && e.target.closest ? e.target.closest("[data-copy-bullets]") : null;
    if (!btn) return;
    var container = btn.closest(".panel") || document;
    var status = document.getElementById("copy-status");
    function say(msg) { if (status) { status.textContent = ""; window.setTimeout(function () { status.textContent = msg; }, 50); } }
    var nodes = [];
    Array.prototype.forEach.call(container.querySelectorAll(".bullets li"), function (li) {
      if (li.querySelector(".guard.pass")) {
        var t = li.querySelector(".text");
        if (t) nodes.push(t);
      }
    });
    var lines = [];
    nodes.forEach(function (el) {
      var s = (el.textContent || "").trim();
      if (s) lines.push(s);
    });
    if (!lines.length) { say("There are no passing bullets to copy."); return; }
    var text = lines.join("\n");
    var n = lines.length + (lines.length === 1 ? " bullet" : " bullets");
    function selectThem() {
      try {
        var sel = window.getSelection(), range = document.createRange();
        var list = nodes[0].closest(".bullets") || nodes[0];
        range.selectNodeContents(list);
        sel.removeAllRanges(); sel.addRange(range);
      } catch (_) { /* nothing more we can do */ }
      say("Couldn't copy automatically. The bullets are selected: press Ctrl+C, or Cmd+C on a Mac, to copy them.");
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        say("Copied " + n + " to the clipboard.");
      }, selectThem);
    } else {
      selectThem();
    }
  });

  /* ---------- /check: "Paste text | Use a link" tabs over the two alternatives, and a JD character count ---------- */
  function enhanceSourceTabs(root) {
    var groups = root.querySelectorAll ? root.querySelectorAll(".check-src:not([data-enhanced])") : [];
    Array.prototype.forEach.call(groups, function (box) {
      var bar = box.querySelector("[data-src-tabs]");
      if (!bar) return;
      box.setAttribute("data-enhanced", "1");
      var tabs = Array.prototype.slice.call(bar.querySelectorAll("button[data-pane]"));
      bar.setAttribute("role", "tablist");
      bar.setAttribute("aria-label", "Job posting source");
      function select(i, focus) {
        tabs.forEach(function (t, k) {
          var pane = document.getElementById(t.getAttribute("data-pane"));
          var on = k === i;
          t.setAttribute("aria-selected", on ? "true" : "false");
          t.tabIndex = on ? 0 : -1;
          if (pane) pane.hidden = !on;
        });
        box.setAttribute("data-src", i === 0 ? "paste" : "link");
        if (focus) tabs[i].focus();
      }
      tabs.forEach(function (t, i) {
        var pane = document.getElementById(t.getAttribute("data-pane"));
        t.setAttribute("role", "tab");
        t.setAttribute("aria-controls", t.getAttribute("data-pane"));
        if (pane) { pane.setAttribute("role", "tabpanel"); pane.setAttribute("aria-labelledby", t.id); }
        t.addEventListener("click", function () {
          select(i, false);
          var field = pane && pane.querySelector("textarea, input");
          if (field) field.focus();
        });
        t.addEventListener("keydown", function (e) {
          var n = tabs.length, j = null;
          if (e.key === "ArrowRight") j = (i + 1) % n;
          else if (e.key === "ArrowLeft") j = (i - 1 + n) % n;
          else if (e.key === "Home") j = 0;
          else if (e.key === "End") j = n - 1;
          if (j !== null) { e.preventDefault(); select(j, true); }
        });
      });
      /* the open tab decides: when its field is filled, the other pane's field is left out of the post */
      var form = box.closest("form");
      if (form) form.addEventListener("submit", function () {
        var open = tabs.filter(function (t) { return t.getAttribute("aria-selected") === "true"; })[0];
        var pane = open && document.getElementById(open.getAttribute("data-pane"));
        var field = pane && pane.querySelector("textarea, input");
        if (!field || !field.value.trim()) return;
        tabs.forEach(function (t) {
          var other = document.getElementById(t.getAttribute("data-pane"));
          if (other && other !== pane) Array.prototype.forEach.call(other.querySelectorAll("textarea, input"), function (f) { f.disabled = true; });
        });
      });
      window.addEventListener("pageshow", function () {
        Array.prototype.forEach.call(box.querySelectorAll("textarea:disabled, input:disabled"), function (f) { f.disabled = false; });
      });
      box.classList.add("is-tabs");
      bar.hidden = false;
      select(box.getAttribute("data-src") === "link" ? 1 : 0, false);
    });
    var areas = root.querySelectorAll ? root.querySelectorAll("#jd-text") : [];
    Array.prototype.forEach.call(areas, function (ta) {
      var out = ta.parentNode.querySelector(".jd-count");
      var max = parseInt(ta.getAttribute("maxlength"), 10) || 0;
      if (!out || !max) return;
      var timer = null;
      function show() {
        var n = ta.value.length;
        out.textContent = n ? n.toLocaleString("en-US") + " of " + max.toLocaleString("en-US") + " characters" : "";
      }
      ta.addEventListener("input", function () { window.clearTimeout(timer); timer = window.setTimeout(show, 400); });
      show();
    });
  }

  /* ===== v3 signin (lane A; only this lane edits between these markers; self-register with your own DOMContentLoaded / htmx.onLoad listeners here) ===== */
  /* The sign-in popup (spec "The sign-in popup", R2). A click on any [data-signin] link is the ONLY way it opens:
     no load, timer, scroll or HTMX-event opener. Without <dialog> support (or for a guest page without the dialog,
     e.g. /signin itself) the link simply goes to /signin?next=..., the same body as a page. */
  (function () {
    var opener = null;
    function signinNext(link) {
      var nxt = link.getAttribute("data-next");
      if (!nxt) {
        var m = /[?&]next=([^&#]*)/.exec(link.getAttribute("href") || "");
        nxt = m ? decodeURIComponent(m[1].replace(/\+/g, " ")) : "";
      }
      // same-site relative paths only (the server checks again in /auth/login)
      if (!nxt || nxt.charAt(0) !== "/" || nxt.charAt(1) === "/" || nxt.charAt(1) === "\\" || nxt.indexOf("/signin") === 0) return "";
      return nxt;
    }
    function setNext(dlg, nxt) {
      Array.prototype.forEach.call(dlg.querySelectorAll("a[data-provider]"), function (a) {
        var base = a.getAttribute("href").split("?")[0];
        a.setAttribute("href", base + "?next=" + encodeURIComponent(nxt).replace(/%2F/g, "/"));
      });
    }
    function setReason(dlg, reason) {
      var line = dlg.querySelector(".signin-reason");
      if (!line) return;
      var copy = reason ? dlg.getAttribute("data-copy-" + reason) : "";
      line.textContent = copy || "";
      line.hidden = !copy;
    }
    document.addEventListener("click", function (e) {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      var link = e.target.closest ? e.target.closest('[data-signin], a[href^="/signin"]') : null;
      var dlg = document.getElementById("signin-dialog");
      if (!link || !dlg) return;
      if (typeof dlg.showModal === "function") {
        e.preventDefault();
        var nxt = signinNext(link);
        if (nxt) setNext(dlg, nxt);
        setReason(dlg, link.getAttribute("data-signin-reason"));
        opener = link;
        if (!dlg.open) dlg.showModal();
        var first = dlg.querySelector("a[data-provider]") || dlg.querySelector(".signin-close button");
        if (first) first.focus();
      }
    });
    document.addEventListener("DOMContentLoaded", function () {
      var dlg = document.getElementById("signin-dialog");
      if (!dlg) return;
      // a click on the backdrop lands on the dialog element itself (the panel fills the rest)
      dlg.addEventListener("click", function (e) { if (e.target === dlg) dlg.close("backdrop"); });
      dlg.addEventListener("close", function () {
        var back = opener;
        opener = null;
        if (back && document.contains(back)) back.focus();
      });
    });
  })();
  /* ===== end v3 signin ===== */

  /* ===== v3 feed (lane C; only this lane edits between these markers; self-register with your own DOMContentLoaded / htmx.onLoad listeners here) ===== */
  /* The desktop detail pane (v3 R3): only while (min-width: 1061px) matches, a plain left click on a card title with
     data-pane loads /jobs/{id}/pane into #job-pane (the link's href stays the job page for no-JS, middle and modified
     clicks); the first card loads on page load and after the results swap; j/k move the selection, Enter opens the
     job page. Phones never request a pane. */
  var paneMQ = window.matchMedia ? window.matchMedia("(min-width: 1061px)") : null;
  var paneLast = null;
  function paneWide() { return !!(paneMQ && paneMQ.matches && window.htmx && document.getElementById("job-pane")); }
  function paneLinks() { return document.querySelectorAll(".job-list .job-title a[data-pane]"); }
  function paneSelect(a, focusPane) {
    if (!a || !paneWide()) return;
    var li = a.closest(".job");
    Array.prototype.forEach.call(document.querySelectorAll('.job-list .job[aria-current="true"]'), function (el) {
      if (el !== li) el.removeAttribute("aria-current");
    });
    if (li) li.setAttribute("aria-current", "true");
    var pane = document.getElementById("job-pane");
    paneLast = a.getAttribute("data-pane");
    pane.setAttribute("data-loaded", "1");
    pane.setAttribute("data-focus", focusPane ? "1" : "");
    /* the pane is not a live region (a wall of speech on every j/k): announce the title only, unless focus moves there */
    if (!focusPane) announcer("Showing " + a.textContent.trim());
    window.htmx.ajax("GET", paneLast, { target: "#job-pane", swap: "innerHTML" });
  }
  function paneLoadFirst() {
    if (!paneWide()) return;
    var pane = document.getElementById("job-pane");
    if (pane.getAttribute("data-loaded")) return;  /* a fresh #job-pane (page load, results swap) has none */
    var links = paneLinks();
    var a = null;
    Array.prototype.forEach.call(links, function (l) { if (!a && l.getAttribute("data-pane") === paneLast) a = l; });
    a = a || links[0];
    if (!a) return;
    pane.setAttribute("data-loaded", "1");
    paneSelect(a, false);
  }
  /* DR-044 (F7): a pane request that fails says so, with the job page as the way through, instead of an empty pane */
  function paneFailed(e) {
    var t = e.detail && e.detail.target;
    if (!t || t.id !== "job-pane") return;
    var href = paneLast ? paneLast.replace(/\/pane(\?|$)/, "$1") : "";
    t.innerHTML = '<div class="pane-state pane-empty"><h2 class="pane-h">This job didn\'t load</h2><p>Pick it again in the list' +
      (href ? ', or <a href="' + href + '">open its page</a>' : "") + ".</p></div>";
  }
  document.addEventListener("htmx:responseError", paneFailed);
  document.addEventListener("htmx:sendError", paneFailed);
  document.addEventListener("click", function (e) {
    var a = e.target && e.target.closest ? e.target.closest(".job-list .job-title a[data-pane]") : null;
    if (!a || !paneWide()) return;
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    paneSelect(a, true);
  });
  document.addEventListener("keydown", function (e) {
    if (!paneWide() || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key !== "j" && e.key !== "k" && e.key !== "Enter") return;
    var t = e.target;
    if (t && (t.closest("input, textarea, select, [contenteditable]") || t.isContentEditable)) return;
    if (document.querySelector("dialog[open]")) return;
    var links = Array.prototype.slice.call(paneLinks());
    if (!links.length) return;
    var cur = document.querySelector('.job-list .job[aria-current="true"] .job-title a[data-pane]');
    var i = links.indexOf(cur);
    if (e.key === "Enter") {
      /* Enter opens the job page only when focus is in the list (a focused title link already does this natively) */
      if (cur && t && t.closest && t.closest(".job-list") && !t.closest("a, button, form")) { window.location.href = cur.getAttribute("href"); }
      return;
    }
    var n = e.key === "j" ? Math.min(i + 1, links.length - 1) : Math.max(i - 1, 0);
    if (i < 0) n = 0;
    if (n === i) return;
    e.preventDefault();
    links[n].focus({ preventScroll: true });
    links[n].closest(".job").scrollIntoView({ block: "nearest" });
    paneSelect(links[n], false);
  });
  /* Save in the pane: its form posts to the same /saved/{id} as the card's toggle, so the shared save-focus code
     (lastSaveForm) would focus and announce the first match, the list card. Registered after that listener, this one
     runs after it: clear lastSaveForm and handle the pane's save here (focus stays in the pane, the announcement reads
     the pane's new state, and the card's toggle is set to the same state; no second request). */
  var paneSaving = false;
  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail && e.detail.elt;
    if (elt && elt.closest && elt.closest("#job-pane .save-form")) { lastSaveForm = null; paneSaving = true; }
  });
  document.addEventListener("htmx:afterRequest", function (e) {
    if (paneSaving && e.detail && !e.detail.successful) paneSaving = false;
  });
  function paneSyncCard(form) {
    var btn = form.querySelector("button[aria-pressed]");
    var card = document.querySelector('.job-list .save-form[action="' + form.getAttribute("action") + '"]');
    if (!btn || !card) return;
    var cb = card.querySelector("button[aria-pressed]");
    if (!cb) return;
    var on = btn.getAttribute("aria-pressed") === "true";
    cb.setAttribute("aria-pressed", on ? "true" : "false");
    cb.setAttribute("aria-label", btn.getAttribute("aria-label"));
    var act = card.querySelector('input[name="action"]');
    if (act) act.value = on ? "unsave" : "save";
    var svg = cb.querySelector("svg");
    if (svg) svg.setAttribute("fill", on ? "currentColor" : "none");
    var vh = cb.querySelector(".visually-hidden");
    if (vh) vh.textContent = on ? "Saved" : "Save";
  }
  document.addEventListener("htmx:afterSettle", function (e) {
    if (paneSaving) {
      paneSaving = false;
      var form = document.querySelector("#job-pane .save-form");
      var b = form && form.querySelector(".btn");
      if (b) {
        b.focus();
        if (!form.querySelector(".inline-error")) announcer(b.textContent.indexOf("Saved") >= 0 ? "Saved." : "Removed from saved jobs.");
        paneSyncCard(form);
      }
      return;
    }
    var tgt = e.detail && e.detail.target;
    if (!tgt) return;
    if (tgt.id === "job-pane") {
      if (tgt.getAttribute("data-focus") === "1") {
        tgt.setAttribute("data-focus", "");
        var h = tgt.querySelector("#pane-h");
        if (h) h.focus({ preventScroll: true });
      }
      tgt.scrollTop = 0;
      return;
    }
    paneLoadFirst();  /* no-op unless the results were swapped in (a new, empty pane) */
  });
  /* htmx 2 does not swap 4xx: let the pane's "This job isn't here" partial (a 404) replace the previous job */
  document.addEventListener("htmx:beforeSwap", function (e) {
    var d = e.detail, t = d && d.target;
    if (t && t.id === "job-pane" && d.xhr && d.xhr.status === 404) { d.shouldSwap = true; d.isError = false; }
  });
  /* one score per job (DR-022) during a deep-check run: a poll swaps the checked cards' fit slots out of band; when the
     SELECTED card's slot changes, re-fetch the pane so card and pane never show two scores for one job */
  document.addEventListener("htmx:oobAfterSwap", function (e) {
    var t = e.detail && e.detail.target;
    var cur = document.querySelector('.job-list .job[aria-current="true"]');
    if (!t || !cur || !paneLast || !paneWide()) return;
    if (t.id === "fit-" + cur.id.slice(4)) window.htmx.ajax("GET", paneLast, { target: "#job-pane", swap: "innerHTML" });
  });
  document.addEventListener("DOMContentLoaded", function () {
    paneLoadFirst();
    /* narrow-then-wide: the pane fills the first time the window grows past 1061 px; narrowing just hides it */
    if (paneMQ) {
      var onChange = function () { if (paneMQ.matches) paneLoadFirst(); };
      if (paneMQ.addEventListener) paneMQ.addEventListener("change", onChange); else if (paneMQ.addListener) paneMQ.addListener(onChange);
    }
  });
  /* ===== end v3 feed ===== */

  /* ===== v3 pages (lane D; only this lane edits between these markers; self-register with your own DOMContentLoaded / htmx.onLoad listeners here) ===== */
  /* ===== end v3 pages ===== */

  /* ===== layout pass: filter pills (feed_filter_form.html; PLAN R1) =====
     Without this file each pill is a <details> with an Apply button. Here: one panel open at a time, Esc and a click
     outside close it (focus back on its pill), a panel stays inside the viewport, picking a radio closes its panel,
     each pill names its value as soon as it changes (the results swap by HTMX), and on phones "Filters" opens every
     filter in one bottom sheet with a sticky "Show jobs". */
  var PHONE_MQ = window.matchMedia ? window.matchMedia("(max-width: 600px)") : null;
  function fbarOf(el) { return el && el.closest ? el.closest("form.fbar") : null; }
  function placeFilterPanel(d) {
    var panel = d.querySelector(".fp-panel");
    if (!panel) return;
    panel.style.removeProperty("--fp-dx");
    if (PHONE_MQ && PHONE_MQ.matches) return;
    // keep the panel inside the page's content column (the .wrap edges), else 12 px inside the viewport
    var r = panel.getBoundingClientRect(), margin = 12;
    var vw = document.documentElement.clientWidth || window.innerWidth, dx = 0;
    var wrap = d.closest(".wrap"), lo = margin, hi = vw - margin;
    if (wrap) {
      var wr = wrap.getBoundingClientRect(), cs = getComputedStyle(wrap);
      var wl = wr.left + parseFloat(cs.paddingLeft || 0), wrr = wr.right - parseFloat(cs.paddingRight || 0);
      if (wrr - wl >= r.width) { lo = Math.max(lo, wl); hi = Math.min(hi, wrr); }
    }
    if (r.right > hi) dx = hi - r.right;
    if (r.left + dx < lo) dx = lo - r.left;
    if (dx) panel.style.setProperty("--fp-dx", Math.round(dx) + "px");
  }
  function closeFilterPanels(form, except, refocus) {
    if (!form || form.classList.contains("is-sheet")) return;
    Array.prototype.forEach.call(form.querySelectorAll("details.fp[open]"), function (d) {
      if (d === except) return;
      var hadFocus = d.contains(document.activeElement);
      d.open = false;
      if (hadFocus || refocus) { var s = d.querySelector("summary"); if (s) s.focus(); }
    });
  }
  function filterSheet(form, open) {
    if (!form) return;
    var btn = form.querySelector(".fp-all");
    var pills = form.querySelectorAll("details.fp");
    if (open) {
      form.classList.add("is-sheet");
      var sh = form.querySelector(".fbar-pills");
      if (sh) { sh.setAttribute("role", "dialog"); sh.setAttribute("aria-modal", "true"); }
      Array.prototype.forEach.call(pills, function (d) { d.open = true; });
      if (btn) btn.setAttribute("aria-expanded", "true");
      var h = form.querySelector(".fsheet-h");
      if (h) h.focus();
    } else {
      form.classList.remove("is-sheet");
      var sh2 = form.querySelector(".fbar-pills");
      if (sh2) { sh2.removeAttribute("role"); sh2.removeAttribute("aria-modal"); }
      Array.prototype.forEach.call(pills, function (d) { d.open = false; });
      if (btn) { btn.setAttribute("aria-expanded", "false"); btn.focus(); }
    }
  }
  function updateFilterPills(form) {
    if (!form) return;
    var on = 0;
    Array.prototype.forEach.call(form.querySelectorAll("details.fp"), function (d) {
      var labels = Array.prototype.map.call(d.querySelectorAll("input:checked"), function (i) {
        return i.getAttribute("data-label") || "";
      }).filter(Boolean);
      var v = labels.length ? labels[0] + (labels.length > 1 ? " +" + (labels.length - 1) : "") : "";
      var span = d.querySelector(".fp-v");
      if (span) span.textContent = v ? ": " + v : "";
      if (v) { d.setAttribute("data-on", ""); on += 1; } else d.removeAttribute("data-on");
    });
    var remote = form.querySelector('input[name="remote"]');
    if (remote && remote.checked) on += 1;
    Array.prototype.forEach.call(form.querySelectorAll("[data-fp-clear]"), function (a) { a.hidden = !on; });
  }
  document.addEventListener("toggle", function (e) {
    var d = e.target;
    if (!d || !d.matches || !d.matches("details.fp")) return;
    var form = fbarOf(d);
    if (!d.open || !form || form.classList.contains("is-sheet")) return;
    closeFilterPanels(form, d, false);
    placeFilterPanel(d);
  }, true);
  var fpPointerPick = false;  // arrow keys in a radio group fire change too: only a click or tap closes the panel
  document.addEventListener("pointerdown", function (e) {
    fpPointerPick = !!(e.target && e.target.closest && e.target.closest(".fp .fopt"));
  }, true);
  document.addEventListener("keydown", function () { fpPointerPick = false; }, true);
  document.addEventListener("change", function (e) {
    var input = e.target, form = fbarOf(input);
    if (!form) return;
    updateFilterPills(form);
    if (input.type === "radio" && fpPointerPick && !form.classList.contains("is-sheet")) {
      var d = input.closest("details.fp");
      if (d) { d.open = false; var s = d.querySelector("summary"); if (s) s.focus(); }
    }
  });
  document.addEventListener("click", function (e) {
    var t = e.target;
    var all = t.closest ? t.closest(".fp-all") : null;
    if (all) { filterSheet(fbarOf(all), true); return; }
    var close = t.closest ? t.closest("[data-fsheet-close]") : null;
    if (close) { filterSheet(fbarOf(close), false); return; }
    var done = t.closest ? t.closest("[data-fp-done]") : null;
    if (done) {
      var dd = done.closest("details.fp");
      if (dd) { dd.open = false; var ds = dd.querySelector("summary"); if (ds) ds.focus(); }
      return;
    }
    Array.prototype.forEach.call(document.querySelectorAll("form.fbar"), function (form) {
      if (form.classList.contains("is-sheet")) {
        var sheet = form.querySelector(".fbar-pills");
        if (sheet && !sheet.contains(t)) filterSheet(form, false);
        return;
      }
      var inside = t.closest ? t.closest("details.fp") : null;
      closeFilterPanels(form, inside && form.contains(inside) ? inside : null, false);
    });
  });
  // the all-filters sheet is aria-modal: Tab and Shift+Tab wrap inside it instead of reaching the page behind the scrim
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Tab") return;
    var form = document.querySelector("form.fbar.is-sheet");
    var sheet = form && form.querySelector(".fbar-pills");
    if (!sheet) return;
    var items = Array.prototype.filter.call(
      sheet.querySelectorAll('a[href], button, input, select, textarea, summary, [tabindex]:not([tabindex="-1"])'),
      function (el) { return !el.disabled && el.getClientRects().length > 0; });
    if (!items.length) return;
    var first = items[0], last = items[items.length - 1], a = document.activeElement;
    if (!sheet.contains(a)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && (a === first || a === sheet.querySelector(".fsheet-h"))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && a === last) { e.preventDefault(); first.focus(); }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    Array.prototype.forEach.call(document.querySelectorAll("form.fbar"), function (form) {
      if (form.classList.contains("is-sheet")) { filterSheet(form, false); return; }
      if (form.querySelector("details.fp[open]")) closeFilterPanels(form, null, true);
    });
  });
  document.addEventListener("focusout", function (e) {
    var d = e.target && e.target.closest ? e.target.closest("details.fp[open]") : null;
    if (!d || (PHONE_MQ && PHONE_MQ.matches)) return;
    var form = fbarOf(d);
    if (!form || form.classList.contains("is-sheet")) return;
    if (e.relatedTarget && d.contains(e.relatedTarget)) return;
    if (!e.relatedTarget) return;  // a click on the page: the click handler decides
    d.open = false;
  });
  function markFilterOverflow(form) {
    var more = form.scrollWidth - form.clientWidth - form.scrollLeft > 4;
    form.classList.toggle("has-more", more);
  }
  document.addEventListener("scroll", function (e) {
    if (e.target && e.target.matches && e.target.matches("form.fbar")) markFilterOverflow(e.target);
  }, true);
  document.addEventListener("DOMContentLoaded", function () {
    Array.prototype.forEach.call(document.querySelectorAll("form.fbar"), markFilterOverflow);
  });
  window.addEventListener("resize", function () {
    Array.prototype.forEach.call(document.querySelectorAll("form.fbar"), function (form) {
      markFilterOverflow(form);
      if (form.classList.contains("is-sheet") && PHONE_MQ && !PHONE_MQ.matches) filterSheet(form, false);
      Array.prototype.forEach.call(form.querySelectorAll("details.fp[open]"), placeFilterPanel);
    });
  });
  /* ===== end layout pass ===== */

  /* ===== analytics beacon ===== */
  /* PostHog B6 (spec 6.1): the four actions only the browser sees go to the same-origin beacon POST /api/ux as
     {"e": name, "p": {...}}. The server keeps an allow-list, picks the id from the session cookie and always answers
     204; nothing here names a user or sends a URL or any text. Both listeners run in the capture phase so they see the
     click before any handler that cancels or navigates. */
  (function () {
    function ux(e, p) {
      var json = JSON.stringify({ e: e, p: p || {} });
      try {
        if (navigator.sendBeacon && navigator.sendBeacon("/api/ux", new Blob([json], { type: "application/json" }))) return;
      } catch (err) { /* fall through to fetch */ }
      try {
        if (window.fetch) {
          fetch("/api/ux", { method: "POST", body: json, headers: { "Content-Type": "application/json" }, credentials: "same-origin", keepalive: true }).catch(function () {});
        }
      } catch (err) { /* analytics never breaks a click */ }
    }
    function uxProps(el) {
      var p = {};
      Array.prototype.forEach.call(el.attributes, function (a) {
        if (a.name.indexOf("data-ux-") !== 0 || a.value === "") return;
        var key = a.name.slice(8).replace(/-/g, "_");
        p[key] = /^\d{1,9}$/.test(a.value) ? parseInt(a.value, 10) : a.value;
      });
      return p;
    }
    document.addEventListener("click", function (e) {
      var el = e.target && e.target.closest ? e.target.closest("[data-ux]") : null;
      if (!el) return;
      // a [data-ux] container (e.g. the copy-bullets row) counts only a click on a link or button inside it
      var hit = e.target.closest("a, button");
      if (!hit || !(hit === el || el.contains(hit))) return;
      ux(el.getAttribute("data-ux"), uxProps(el));
    }, true);
    document.addEventListener("click", function (e) {
      // the same conditions under which the v3 signin block opens the popup instead of following the link
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      var link = e.target && e.target.closest ? e.target.closest('[data-signin], a[href^="/signin"]') : null;
      var dlg = document.getElementById("signin-dialog");
      if (!link || !dlg || typeof dlg.showModal !== "function" || dlg.open) return;
      var reason = (link.getAttribute("data-signin-reason") || "none").replace(/-/g, "_");
      var m = /(?:^|\s)page-([a-z_-]+)/.exec(document.body ? document.body.className : "");
      ux("signin_prompt_opened", { reason: reason, page: m ? m[1] : "other" });
    }, true);
    function pageName() {
      var m = /(?:^|\s)page-([a-z_-]+)/.exec(document.body ? document.body.className : "");
      return m ? m[1] : "other";
    }
    /* DR-049: a page that ran this script, once per tab session; server pageviews also count clients without JS. */
    try {
      if (window.sessionStorage && !sessionStorage.getItem("jl_ready")) {
        sessionStorage.setItem("jl_ready", "1");
        ux("page_ready", { page: pageName() });
      }
    } catch (err) { /* storage off: skip, never break the page */ }
    /* DR-049: a resume file picked (landing or /start), before the upload starts: the type and size checks only. */
    document.addEventListener("change", function (e) {
      var input = e.target;
      if (!input || input.tagName !== "INPUT" || input.type !== "file" || input.name !== "file") return;
      var f = input.files && input.files[0];
      if (!f) return;
      var ext = /\.(pdf|docx|txt)$/i.exec(f.name || "");
      var tooBig = f.size > 5 * 1048576;
      ux("resume_file_chosen", { page: pageName(), kind: ext ? ext[1].toLowerCase() : "other", ok: !!ext && !tooBig, too_big: tooBig });
    }, true);
  })();
  /* ===== end analytics beacon ===== */

  /* ===== interview prep pack (DR-035 addendum): hide or show every hint, print, and the save line ===== */
  var HINTS_KEY = "jl_prep_hints";
  var each = function (sel, fn) { Array.prototype.forEach.call(document.querySelectorAll(sel), fn); };
  function prepHints(off) {
    each("details.prep-hints", function (d) { d.open = !off; });
    each("[data-prep-hints]", function (b) {
      b.setAttribute("data-off", off ? "1" : "0");
      b.textContent = off ? "Show hints" : "Hide hints";
    });
  }
  function enhancePrep() {
    if (!document.querySelector("[data-prep-tools]")) return;
    each("[data-prep-tools]", function (t) { t.hidden = false; });
    var off = false;
    try { off = window.localStorage.getItem(HINTS_KEY) === "off"; } catch (e) { /* private mode: hints stay open */ }
    if (off) prepHints(true);
  }
  document.addEventListener("click", function (e) {
    var b = e.target && e.target.closest ? e.target.closest("[data-prep-hints], [data-prep-print]") : null;
    if (!b) return;
    if (b.hasAttribute("data-prep-print")) { window.print(); return; }
    var off = b.getAttribute("data-off") !== "1";
    try { window.localStorage.setItem(HINTS_KEY, off ? "off" : "on"); } catch (err) { /* this page only */ }
    prepHints(off);
  });
  // typing again clears "Saved"; a save that failed says so (the note stays in the box)
  document.addEventListener("input", function (e) {
    var f = e.target && e.target.closest ? e.target.closest(".prep-qform") : null;
    var s = f && f.querySelector(".prep-saved");
    if (s) s.textContent = "";
  });
  document.addEventListener("htmx:afterRequest", function (e) {
    var f = e.detail && e.detail.elt && e.detail.elt.closest ? e.detail.elt.closest(".prep-qform") : null;
    var s = f && f.querySelector(".prep-saved");
    if (s && !e.detail.successful) s.textContent = "Not saved. Check your connection and try again.";
  });
  // print: every hint open, whatever the switch says; put back afterwards
  window.addEventListener("beforeprint", function () {
    each("details.prep-hints", function (d) { d.setAttribute("data-was", d.open ? "1" : "0"); d.open = true; });
  });
  window.addEventListener("afterprint", function () {
    each("details.prep-hints[data-was]", function (d) { d.open = d.getAttribute("data-was") === "1"; d.removeAttribute("data-was"); });
  });
  /* ===== end interview prep pack ===== */

  function init(root) { enhanceChips(root); openWideDetails(root); showCopyButtons(root); enhanceSourceTabs(root); enhancePrep(); }
  document.addEventListener("DOMContentLoaded", function () {
    enhanceUpload();
    enhanceHeroUpload();
    enhanceConnect();
    init(document);
    focusRequested();
    if (window.htmx) window.htmx.onLoad(function (el) {
      enhanceChips(el); showCopyButtons(el); enhancePrep();
      Array.prototype.forEach.call(document.querySelectorAll("form.fbar"), markFilterOverflow);
    });
  });
})();
