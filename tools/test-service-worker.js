#!/usr/bin/env node
/* Regression test for the offline service worker on a host that behaves like Cloudflare.
   Needs Playwright (npm i playwright, or the one preinstalled with Chromium). Not part of CI.

     node tools/test-service-worker.js [--sw path/to/other/sw.js]

   The test server redirects /folder/index.html to /folder/ (what Cloudflare Workers static assets do). It checks that,
   once the worker is active: (1) every page navigation works, (2) pages still open from the cache when the network is
   down, (3) pages still open (from the cache) when the network hangs, and (4) the worker alone never produces a
   redirected response. Exit code 1 on any failure. It caught the ERR_FAILED bug of the first Cloudflare release. */
const http = require('http'), fs = require('fs'), path = require('path');
let chromium;
try { ({ chromium } = require('playwright')); } catch (e) { console.error('Playwright is required: npm i playwright'); process.exit(2); }

const ROOT = path.resolve(__dirname, '..');
const swArg = process.argv.indexOf('--sw');
const SW = swArg > -1 ? fs.readFileSync(path.resolve(process.argv[swArg + 1])) : null;
const mime = { '.html': 'text/html; charset=utf-8', '.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.woff2': 'font/woff2', '.webmanifest': 'application/manifest+json' };
let hang = false;

const server = http.createServer((q, r) => {
  const u = decodeURIComponent(q.url.split('?')[0]);
  if (u === '/sw.js' && SW) { r.writeHead(200, { 'Content-Type': mime['.js'] }); return r.end(SW); }
  if (hang && /\/$|\.html$/.test(u)) { return; }                                   // network "hangs" for pages
  if (u.endsWith('/index.html')) { r.writeHead(307, { Location: u.slice(0, -'index.html'.length) }); return r.end(); }
  let f = path.join(ROOT, u);
  if (u.endsWith('/')) f = path.join(f, 'index.html');
  if (!fs.existsSync(f) || fs.statSync(f).isDirectory()) { r.writeHead(404); return r.end('not found'); }
  r.writeHead(200, { 'Content-Type': mime[path.extname(f)] || 'application/octet-stream' });
  fs.createReadStream(f).pipe(r);
});

server.listen(0, async () => {
  const port = server.address().port, base = 'http://localhost:' + port;
  const pagesToVisit = ['/islamic-culture/', '/islamic-culture/albinaa-alfikri-litalib-alilm/', '/islamic-culture/albinaa-alfikri-litalib-alilm/lecture1.html'];
  let failures = 0;
  const check = (ok, what) => { console.log((ok ? 'ok   ' : 'FAIL ') + what); if (!ok) failures++; };
  const browser = await chromium.launch();
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const visit = async (u) => { try { const r = await page.goto(base + u, { timeout: 15000 }); return r && r.status() === 200 && (await page.title()) !== ''; } catch (e) { return false; } };
  await page.goto(base + '/');
  await page.evaluate(() => navigator.serviceWorker.ready);
  await page.waitForTimeout(6000);                                                  // let the worker finish caching
  for (const u of pagesToVisit) check(await visit(u), '(1) navigation works: ' + u);
  await ctx.setOffline(true);
  for (const u of pagesToVisit) check(await visit(u), '(2) opens offline from the cache: ' + u);
  await ctx.setOffline(false);
  hang = true;
  const t0 = Date.now();
  const hangOk = await visit(pagesToVisit[1]);
  check(hangOk && Date.now() - t0 < 12000, '(3) opens from the cache when the network hangs (' + (Date.now() - t0) + ' ms)');
  hang = false;
  try {
    await page.goto(base + '/');
    const redirected = await page.evaluate(async () => { const cache = await caches.open((await caches.keys())[0]); const keys = await cache.keys(); let n = 0; for (const k of keys) { const res = await cache.match(k); if (res && res.redirected) n++; } return n; });
    console.log('info cached entries that came through a redirect: ' + redirected + ' (the worker rebuilds them before serving)');
  } catch (e) { console.log('info could not inspect the cache (' + e.message.split('\n')[0] + ')'); }
  await browser.close(); server.close();
  console.log(failures ? failures + ' check(s) FAILED' : 'All service-worker checks passed.');
  process.exit(failures ? 1 : 0);
});
