# Deploying the site on Cloudflare

The site is static and its generated pages are committed, so Cloudflare builds nothing: it serves the files of the
repository root. It runs as a **Cloudflare Worker with static assets** (the "Workers & Pages" flow that
runs `npx wrangler deploy`), connected to the GitHub repository. Every push to `main` deploys by itself.

---

## How it is wired

| File | What it does |
|---|---|
| `wrangler.jsonc` | Names the Worker (`mudarasat`) and says to upload the repository root (`"assets": {"directory": "."}`). The name must match the project name in Cloudflare. |
| `.assetsignore` | What is **not** uploaded (gitignore syntax): every `refs/` folder (source PDFs and transcripts, never to be served), `src/`, `tools/`, `.git`, `.github`, `.claude`, scripts and `*.md` files such as this one. |
| `_headers` | Response headers: `sw.js` and the manifest are always revalidated, so a fixed service worker reaches browsers at once. |
| `src/site.json` → `baseUrl` | The public address. It is written into every page's share-preview tags (`og:url`, `og:image`). |

Cloudflare settings that matter:

| Setting | Value |
|---|---|
| Production branch | `main` |
| Build command | empty (nothing to build) |
| Deploy command | `npx wrangler deploy` |
| Root directory | empty |
| Protect with Cloudflare Access | off, or visitors are asked to log in |

---

## First-time setup

1. Create a free account at <https://dash.cloudflare.com/sign-up> and verify the email.
2. **Workers & Pages → Create → Import a repository** (Connect to Git). Choose **GitHub**, install the
   **Cloudflare Workers and Pages** app on **only this repository**, then select it.
3. Use the settings from the table above and click **Deploy**. The first deployment takes about a minute.
4. Open the project's **Settings → Domains & Routes** and switch the **Production** `workers.dev` route **on**. Without it
   the site is not reachable.
5. Put the resulting address in `src/site.json` (`baseUrl`, keep the trailing slash), then rebuild and push:

   ```
   python3 build.py
   python3 tools/check_site.py
   git add -A && git commit -m "Set the site address" && git push
   ```

Then open the address and check: the home page, a course, a lecture, search, the review page, the embedded videos, and offline
mode (open a few pages, turn the network off in DevTools, reload).

---

## The address and your privacy

A `workers.dev` address is `<worker>.<account-subdomain>.workers.dev`. The **account subdomain is shared by every Worker on the
account** and is chosen under **Workers & Pages → Overview → Subdomain → Change**.

- Pick a neutral name that contains no personal name, because it appears in the public address and in every page's source.
- Changing it breaks the old address and links already shared. After a change, update `baseUrl`, run `python3 build.py`, and push.
- To avoid `workers.dev` altogether, add a custom domain (see [Custom domain](#custom-domain)).

Make the GitHub repository private once the site works (**Settings → General → Danger Zone → Change visibility**). The Cloudflare app keeps
access because it was granted per repository. Then check the live site: view the source of any page (Ctrl+U) and search it for any name
you want hidden. The only third-party hits expected are the YouTube embed addresses and the font licence links in `assets/fonts/`.

---

## Custom domain

A custom domain is better for search engines and trust than a `workers.dev` address, and it keeps your account name out of the URL.

1. **Get a domain.** Register it in Cloudflare (**Domain Registration → Register Domains**, sold at cost, DNS set up for you), or register it
   elsewhere, then **Add a domain** in Cloudflare and change the registrar's nameservers to the two Cloudflare gives you. The domain must use
   Cloudflare DNS before it can be attached to the Worker.
2. **Attach it.** **Workers & Pages → mudarasat → Settings → Domains & Routes → Add → Custom domain**, enter the domain (for example
   `example.com`) and confirm. Cloudflare creates the DNS record and the HTTPS certificate; it takes a few minutes. If you also add `www`,
   pick one address as the main one and redirect the other to it (a Redirect Rule), so the two are not seen as duplicate sites.
3. **Tell the site its new address.** Only after step 2 works, set `baseUrl` in `src/site.json` (keep the trailing slash), then rebuild and push:

   ```
   python3 build.py
   python3 tools/check_site.py
   git add -A && git commit -m "Set the custom domain" && git push
   ```

   The build rewrites the canonical links, the JSON-LD, `og:url`, `og:image`, `sitemap.xml`, `robots.txt` and `llms.txt`.
4. **Retire the old address.** Switch the `workers.dev` route off in **Domains & Routes** so the site is not served from two addresses (the
   canonical links already point to the new one).
5. **Search engines.** Add the new domain as a property in Google Search Console and Bing Webmaster Tools and submit
   `https://<domain>/sitemap.xml`.
6. **Check.** Open `/robots.txt` and `/sitemap.xml` on the new domain and view the source of a lecture: its canonical link must show the new
   domain. The offline cache is per address, so returning visitors on the new domain start with a fresh cache.

---

## Day-to-day updates

1. Edit in `src/`, then run `python3 build.py` and `python3 tools/check_site.py`.
2. Commit and push to `main`.
3. Cloudflare deploys within a minute or two (**Deployments** tab shows the status and build log).

Pages are always fetched from the network first; the offline service worker only falls back to its cache when the network fails or
takes more than four seconds. Returning visitors therefore see new pages straight away, and a bad cache can never lock anyone out.
`_headers` makes browsers re-check `sw.js` and the manifest on every visit.

Rollback: **Deployments →** pick an earlier deployment **→ Rollback to this deployment**.

Pushing another branch does not change the live site. Preview addresses for branches are optional; they need the **Preview** `workers.dev`
route switched on.

---

## Videos

Each lesson page embeds its YouTube video from `youtube-nocookie.com` (a sandboxed `<iframe>`), and keeps the plain "open on YouTube"
link as a fallback. The site check allows that one host for iframes and nothing else. Videos only play online, and a video whose owner has
disabled embedding shows an error in the player (the link still works).

---

## If the service worker breaks the site

The offline worker (`sw.js`, generated from `src/sw.template.js`) is the only script that can intercept every request, so a bug in it is the
one thing that could lock visitors out. Symptom seen once on Cloudflare: the first page opens, the next one fails with `ERR_FAILED` (a cached
redirected response was served for a navigation; fixed, and the worker now rebuilds such responses and goes network first for pages).

- **Before changing the worker**, run the regression test. It starts a local server that behaves like Cloudflare (it redirects
  `/folder/index.html` to `/folder/`) and checks navigation, offline use and a hanging network (needs Playwright and Chromium):

  ```
  node tools/test-service-worker.js
  ```

- **Emergency kill switch**: replace `sw.js` with the self-removing worker, then push to `main`. Every visitor's browser downloads it on
  its next visit, deletes all caches, unregisters the worker and reloads the tab, with no action on their side:

  ```
  cp tools/sw-killswitch.js sw.js
  git add sw.js && git commit -m "Remove the offline service worker" && git push
  ```

  While it is in place the site check and `build.py --check` report `sw.js` as out of date; that is expected. To bring offline mode back
  after fixing the worker, run `python3 build.py` (it regenerates `sw.js`) and push.

---

## Optional: a custom domain

1. Buy a domain (any registrar, or Cloudflare Registrar).
2. **Workers & Pages → your project → Settings → Domains & Routes → Add → Custom domain**, and follow the DNS steps. HTTPS is automatic.
3. Set `baseUrl` in `src/site.json` to the new domain, rebuild (`python3 build.py`), commit and push.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| The address shows an error or "not found" | The Production `workers.dev` route is off (setup step 4), or the last deployment failed: read its log under **Deployments**. |
| Deploy fails with a message about assets or a missing config | `wrangler.jsonc` must be in the repository root and its `name` must equal the Cloudflare project name. |
| A file from a `refs/` folder opens on the site | It is missing from `.assetsignore`. Keep the `refs/` line and redeploy. |
| Share previews show the wrong address | `baseUrl` was not updated, or the pages were not rebuilt. Run `python3 build.py` and push. |
| Old content after a push | Check **Deployments** for the latest commit, then hard-reload (the service worker may need one extra reload). |
| Cloudflare cannot see the repository | GitHub → **Settings → Applications → Cloudflare Workers and Pages → Configure**, and add the repository. |
| The site check fails on a page | Run `python3 tools/check_site.py`; every message names the page and the rule. |
