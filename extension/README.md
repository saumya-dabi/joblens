# JobLens Sync (Chrome extension)

This extension sends the job cards you are looking at on **LinkedIn, Naukri, Indeed, Wellfound or Instahyre** to
your JobLens feed. It runs in your own logged-in browser. No password or cookie ever leaves it.

Full documentation: [`docs/extension.md`](../docs/extension.md).

## Install (unpacked)

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Click **Load unpacked** and select this `extension/` folder. No build step and no `npm install` are needed.

## Pair

1. On JobLens, go to **Connect**, then **Browser extension**, to get a one-time code (`ABCD-2345`, valid for
   10 minutes).
2. In the extension popup, enter the code and click **Pair**. To use a different JobLens server, change the URL
   under **Settings** first. The default is `https://getjoblens.vercel.app`.

## Sync

Open a job search or recommended-jobs list, scroll so the cards are loaded, then click the extension icon and
**Sync this page**. The popup shows how many jobs it found and how many were new.

## Privacy

- **Reads:** only the job cards already shown in the active tab, and only when you press Sync.
- **Sends:** the parsed job fields (title, company, location, link and id, posted text, salary text, workplace,
  snippet or description), the platform name and the page URL. It sends them only to your JobLens URL, with a
  bearer token and no cookies.
- **Never:** no passwords or cookies, no background activity, no crawling or pagination, no clicking, applying or
  submitting anything.
- **Unpair:** revokes the token on the server and forgets it locally.

## Files

| Path | What |
|---|---|
| `manifest.json` | MV3 manifest: `storage`, `activeTab`, `scripting`, and host access to the five platforms and JobLens only |
| `popup.html`, `popup.js`, `popup.css` | Popup with the URL setting, pairing, Sync, results and Unpair |
| `background.js` | Service worker: keeps the token and calls the JobLens API through `lib/api.js` |
| `lib/api.js` | API client: pairing, sync in batches of 100, unpair |
| `parsers/<platform>.js` | One pure `parse(document, location) -> {platform, jobs[]}` per platform |
| `parsers/common.js`, `parsers/platforms.js` | Shared text and selector helpers; platform detection |
| `test/` | Node fixture tests with synthetic, fictional pages and their expected JSON |

## Tests

```sh
make ext-test            # runs npm ci --prefix extension if needed, then node --test extension/test/
```

To add a platform layout, save a synthetic page to `test/fixtures/<platform>-<page>.html`. It must have a
`FICTIONAL` header comment and a `fixture-url:` line. Add the expected `<name>.expected.json`, then update the parser
until the test passes.
