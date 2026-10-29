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

    function setErr(msg) { err.textContent = msg || ""; err.hidden = !msg; }
    function size(n) { return n < 1048576 ? Math.max(1, Math.round(n / 1024)) + " KB" : (n / 1048576).toFixed(1) + " MB"; }
    function check(f) {
      if (!f) return "Choose a resume file first.";
      if (!okExt.test(f.name)) return "That file type isn't supported. Use a PDF, DOCX or TXT file.";
      if (f.size === 0) return "That file is empty.";
      if (f.size > maxMb * 1048576) return "That file is " + size(f.size) + "; the limit is " + maxMb + " MB.";
      return "";
    }
    function show(f) {
      nameEl.textContent = f ? f.name + " · " + size(f.size) : "";
      nameEl.hidden = !f;
      var problem = f ? check(f) : "";
      dz.classList.toggle("has-file", !!f && !problem);
      setErr(problem);
    }
    input.addEventListener("change", function () { show(input.files[0]); });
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
        show(files[0]);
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
          bar.value = 100; status.textContent = "Done. Opening your profile…";
          window.location.assign("/p/" + body.profile_id);
          return;
        }
        var detail = body.detail;
        if (Array.isArray(detail)) detail = detail.map(function (d) { return d.msg; }).join("; ");
        fail(detail || "We couldn't read that file (error " + xhr.status + "). Try another format.");
      };
      xhr.onerror = function () { fail("The upload didn't go through. Check your connection and try again."); };
      xhr.send(fd);
    });
  }

  /* ---------- feed filters open beside the list on wide screens ---------- */
  function openWideDetails(root) {
    if (!window.matchMedia("(min-width: 961px)").matches) return;
    var d = root.querySelectorAll ? root.querySelectorAll("details[data-open-wide]") : [];
    Array.prototype.forEach.call(d, function (el) { el.open = true; });
  }

  function focusRequested() {
    var el = document.querySelector("[data-autofocus]");
    if (el) { el.removeAttribute("data-autofocus"); el.focus(); return true; }
    return false;
  }

  var lastSaveForm = null;
  document.addEventListener("htmx:beforeRequest", function (e) {
    var f = e.detail && e.detail.elt && e.detail.elt.closest ? e.detail.elt.closest(".save-form") : null;
    lastSaveForm = f ? f.getAttribute("action") : lastSaveForm;
  });
  document.addEventListener("htmx:afterSettle", function () {
    if (focusRequested()) return;
    if (lastSaveForm) {
      var b = document.querySelector('.save-form[action="' + lastSaveForm + '"] [data-autofocus-target], .save-form[action="' + lastSaveForm + '"] .btn');
      lastSaveForm = null;
      if (b) { b.focus(); announcer(b.textContent.indexOf("Saved") >= 0 ? "Saved." : "Removed from saved jobs."); }
    }
  });

  function init(root) { enhanceChips(root); openWideDetails(root); }
  document.addEventListener("DOMContentLoaded", function () {
    enhanceUpload();
    init(document);
    focusRequested();
    if (window.htmx) window.htmx.onLoad(function (el) { enhanceChips(el); });
  });
})();
