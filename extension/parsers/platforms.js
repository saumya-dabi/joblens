/* JobLens Sync: which supported platform a tab is on (by hostname), or "" when unsupported. */
(function (root, factory) {
  const mod = factory();
  if (typeof module === "object" && module.exports) module.exports = mod;
  else root.JobLensPlatforms = mod;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const HOSTS = [
    ["linkedin", /(^|\.)linkedin\.com$/i],
    ["naukri", /(^|\.)naukri\.com$/i],
    ["indeed", /(^|\.)indeed\.com$/i],
    ["wellfound", /(^|\.)wellfound\.com$/i],
    ["instahyre", /(^|\.)instahyre\.com$/i],
  ];
  const NAMES = { linkedin: "LinkedIn", naukri: "Naukri", indeed: "Indeed", wellfound: "Wellfound", instahyre: "Instahyre" };

  function detect(url) {
    let u;
    try {
      u = new URL(url);
    } catch (_e) {
      return "";
    }
    if (u.protocol !== "https:") return "";
    for (const [name, rx] of HOSTS) if (rx.test(u.hostname)) return name;
    return "";
  }

  return { detect, NAMES, PLATFORMS: HOSTS.map((h) => h[0]) };
});
