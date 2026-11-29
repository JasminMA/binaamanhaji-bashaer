#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Linux/macOS/Windows port of tools/check-site.ps1 (no PowerShell needed; Python 3.8+, standard library only).

Checks every page of the site: structure, RTL/accessibility, links, orphans, CSS and security.
Exit code 1 if any ERROR is found (warnings do not fail the run), 2 if the checker itself crashes.

  python3 tools/check_site.py

Keep it in sync with check-site.ps1: every rule there has the same message and meaning here.
(PowerShell's -match is case-insensitive, hence re.I wherever the original used -match / -notmatch;
 [regex]::Match without options is case-sensitive, hence no flag there.)
"""
import io
import json
import os
import re
import subprocess
import sys
from urllib.parse import unquote, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IN_CI = os.environ.get('GITHUB_ACTIONS') == 'true'
I, S = re.I, re.S

errors = 0
warnings = 0


def add_issue(level, file, line, msg):
    global errors, warnings
    if level == 'error':
        errors += 1
    else:
        warnings += 1
    where = '%s:%d' % (file, line) if line > 0 else file
    if IN_CI:
        ann = 'error' if level == 'error' else 'warning'
        line_arg = ',line=%d' % line if line > 0 else ''
        print('::%s file=%s%s::%s' % (ann, file, line_arg, msg))
    else:
        print('%-7s %s  %s' % (level.upper(), where, msg))


def fail(file, line, msg):
    add_issue('error', file, line, msg)


def warn(file, line, msg):
    add_issue('warning', file, line, msg)


def read_text(path):
    with io.open(path, 'rb') as f:
        return f.read().decode('utf-8').replace('\r\n', '\n')


def line_of(text, index):
    if index <= 0:
        return 1
    return text[:min(index, len(text))].count('\n') + 1


def rel_of(full):
    return os.path.relpath(full, ROOT).replace(os.sep, '/')


def blank_out(text, pattern):
    # Replace matches with the same number of newlines so line numbers of what remains stay right.
    return re.sub(pattern, lambda m: '\n' * m.group(0).count('\n'), text, flags=I | S)


def resolve_link(from_dir, href):
    parts = from_dir.split('/') if from_dir != '' else []
    for seg in href.split('/'):
        if seg in ('', '.'):
            continue
        if seg == '..':
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(seg)
    return '/'.join(parts)


def search(pattern, text, flags=0):
    return re.search(pattern, text, flags)


def main():
    skip_dirs = ('/.git/', '/src/', '/.claude/', '/node_modules/')
    all_files = []
    for d, dirs, files in os.walk(ROOT):
        dirs.sort()
        for f in sorted(files):
            full = os.path.join(d, f)
            r = '/' + rel_of(full)
            if any(s in r for s in skip_dirs):
                continue
            all_files.append(full)
    pages = [f for f in all_files if f.lower().endswith('.html')]
    css_files = [f for f in all_files if f.lower().endswith('.css')]
    if not pages:
        raise RuntimeError('No .html pages found - wrong folder?')

    file_exists = {rel_of(f): True for f in all_files}
    page_info = {}

    # ----------------------------------------------------------------------------------
    # 0. Generated pages are up to date
    # ----------------------------------------------------------------------------------
    build_script = os.path.join(ROOT, 'build.py')
    if os.path.isfile(build_script):
        p = subprocess.run([sys.executable, build_script, '--check'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = ' | '.join(p.stdout.decode('utf-8', 'replace').splitlines())
        if p.returncode != 0:
            fail('build.py', 0, 'generated pages are stale or the build failed. Run build.py and commit the result. (%s)' % out)

    # ----------------------------------------------------------------------------------
    # 1. Per-page checks
    # ----------------------------------------------------------------------------------
    balance_tags = ('div', 'section', 'nav', 'header', 'footer', 'main', 'svg', 'g', 'defs', 'marker', 'pattern',
                    'text', 'tspan', 'details', 'summary', 'ul', 'ol', 'table', 'thead', 'tbody', 'form', 'label',
                    'button', 'a', 'span', 'b', 'strong', 'em', 'h1', 'h2', 'h3', 'h4')
    embed_hosts = ('www.youtube-nocookie.com',)
    font_hosts = ()
    trackers = (r'google-analytics|googletagmanager|gtag\(|doubleclick|facebook\.net|connect\.facebook|hotjar|clarity\.ms|'
                r'mixpanel|segment\.(io|com)|plausible\.io|matomo|fullstory|sentry\.io|statcounter|yandex\.ru/metrika')
    sinks = (r'innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\s*\(|new\s+Function|\bsrcdoc\b|javascript:|'
             r'setTimeout\s*\(\s*[\'"`]|setInterval\s*\(\s*[\'"`]')
    untrusted_sources = r'location\.(search|hash)|document\.referrer|localStorage|sessionStorage'
    network = r'\bfetch\s*\(|XMLHttpRequest|sendBeacon|WebSocket|EventSource|new\s+Image\s*\('

    def test_script_code(rel, code, line):
        m = search(sinks, code, I)
        if m:
            fail(rel, line, 'HTML-injection sink in script (%s); use textContent/classList/dataset instead' % m.group(0))
        net_code = code
        if rel == 'sw.js':
            if not search('security-reviewed:network', code, I):
                fail(rel, line, 'sw.js must carry the security-reviewed:network marker (it is the only script allowed to call fetch)')
            net_code = re.sub(r'/\*.*?\*/', '', code, flags=S)
            net_code = re.sub(r'(?m)//[^\r\n]*', '', net_code)
            net_code = re.sub(r'\bfetch\s*\(\s*event\.request\s*\)', '', net_code)
        m = search(network, net_code, I)
        if m:
            fail(rel, line, 'network call in script (%s); this static site must not send or load data from scripts' % m.group(0))
        if search(r'addEventListener\(\s*[\'"]message[\'"]|postMessage', code, I):
            fail(rel, line, 'postMessage/message listener needs a manual security review (event.origin check)')
        code_only = re.sub(r'/\*.*?\*/', '', code, flags=S)
        code_only = re.sub(r'(?m)//[^\r\n]*', '', code_only)
        storage_reviewed = bool(search('security-reviewed:storage', code, I) and search(r'\btry\s*\{', code_only, I) and search(r'\bcatch\b', code_only, I))
        reported = {}
        for mm in re.finditer(untrusted_sources, code):
            what = mm.group(0)
            if what in reported:
                continue
            reported[what] = True
            if search(r'Storage$', what, I) and storage_reviewed:
                continue
            warn(rel, line, 'script reads %s; make sure the value is never used as HTML, a URL or a class name, and storage access is in try/catch' % what)

    site_json = os.path.join(ROOT, 'src', 'site.json')
    base_url = ''
    if os.path.isfile(site_json):
        base_url = str(json.loads(read_text(site_json)).get('baseUrl', ''))
    og_images = {}

    def test_no_outline_removal(rel, css_text):
        plain = re.sub(r'/\*.*?\*/', '', css_text, flags=S)
        for rule in re.finditer(r'([^{}]+)\{([^{}]*)\}', plain):
            if search(r'outline\s*:\s*(none|0)\b', rule.group(2), I) and not search('tabindex="-1"', rule.group(1), I):
                fail(rel, 0, "CSS rule '%s' removes the focus outline; keyboard users need to see where they are" % rule.group(1).strip())

    def get_meta(html, attr, name):
        m = re.search(r'<meta\s+%s="%s"\s+content="([^"]*)"' % (attr, re.escape(name)), html, I)
        return m.group(1) if m else None

    for pf in pages:
        rel = rel_of(pf)
        name = os.path.basename(pf)
        d = rel[:rel.rindex('/')] if '/' in rel else ''
        depth = len(d.split('/')) if d != '' else 0
        up = '../' * depth
        raw = read_text(pf)

        scripts = list(re.finditer(r'<script\b([^>]*)>(.*?)</script>', raw, I | S))
        styles = list(re.finditer(r'<style\b[^>]*>(.*?)</style>', raw, I | S))
        body = blank_out(raw, r'<!--.*?-->')
        body = blank_out(body, r'<script\b[^>]*>.*?</script>')
        body = blank_out(body, r'<style\b[^>]*>.*?</style>')

        is_lecture = bool(re.match(r'^lecture\d+\.html$', name, I))
        is_index = name.lower() == 'index.html'

        # --- structure ---
        if not search(r'^\s*<!doctype html>', raw, I):
            fail(rel, 1, 'page must start with <!doctype html>')
        if not search(r'<html\b[^>]*\blang="ar"', raw, I):
            fail(rel, 0, 'missing <html lang="ar">')
        if not search(r'<html\b[^>]*\bdir="rtl"', raw, I):
            fail(rel, 0, 'missing <html dir="rtl">')
        if not search(r'<meta\s+charset="utf-8"', raw, I):
            fail(rel, 0, 'missing <meta charset="utf-8">')
        if not search(r'<meta\s+name="viewport"[^>]*width=device-width', raw, I):
            fail(rel, 0, 'missing viewport meta (width=device-width)')
        t = re.search(r'<title>(.*?)</title>', raw, S)
        if not t or t.group(1).strip() == '':
            fail(rel, 0, 'missing or empty <title>')

        desc = get_meta(raw, 'name', 'description')
        if desc is None or len(desc.strip()) < 20:
            fail(rel, 0, 'missing or too short <meta name="description"> (at least 20 characters)')
        elif len(desc) > 300:
            warn(rel, 0, 'meta description is %d characters; search and chat apps cut it, keep it under about 300' % len(desc))
        for prop in ('og:title', 'og:description', 'og:type', 'og:url', 'og:image', 'og:site_name'):
            if get_meta(raw, 'property', prop) is None:
                fail(rel, 0, 'missing <meta property="%s"> (share preview)' % prop)
        if not search(r'<link\s+rel="icon"', raw, I):
            fail(rel, 0, 'missing <link rel="icon"> (favicon)')
        if not search(r'<link\s+rel="apple-touch-icon"', raw, I):
            fail(rel, 0, 'missing <link rel="apple-touch-icon">')
        if base_url != '':
            expected_url = base_url + rel
            if rel == 'index.html':
                expected_url = base_url
            elif rel.endswith('/index.html'):
                expected_url = base_url + rel[:len(rel) - len('index.html')]
            og_url = get_meta(raw, 'property', 'og:url')
            if og_url is not None and og_url != expected_url:
                fail(rel, 0, 'og:url is %s but this page lives at %s' % (og_url, expected_url))
            og_img = get_meta(raw, 'property', 'og:image')
            if og_img is not None:
                if not og_img.startswith(base_url):
                    fail(rel, 0, 'og:image must be an absolute address under %s (chat apps cannot read relative ones)' % base_url)
                else:
                    img_rel = og_img[len(base_url):]
                    og_images.setdefault(img_rel, rel)

        cur = len(re.findall('aria-current="page"', body))
        if cur != 1:
            fail(rel, 0, 'expected exactly one aria-current="page" (the current breadcrumb item), found %d' % cur)

        if not search(r'<body\b[^>]*>\s*<a class="skip" href="#main">', body, I):
            fail(rel, 0, 'the first thing in <body> must be the skip link: <a class="skip" href="#main">...</a>')
        main_ids = len(re.findall(r'\bid="main"', body))
        if main_ids != 1:
            fail(rel, 0, 'expected exactly one id="main" (the skip-link target), found %d' % main_ids)
        elif not search(r'<[a-z0-9]+\b[^>]*\bid="main"[^>]*\btabindex="-1"', body, I):
            fail(rel, 0, 'the id="main" element needs tabindex="-1" so the browser moves keyboard focus there')
        if not search(r'<main\b', body, I):
            fail(rel, 0, 'missing a <main> landmark (screen-reader users jump to it)')
        for sm in styles:
            test_no_outline_removal(rel, sm.group(1))
        for am in re.finditer(r'\bstyle="([^"]*)"', body):
            if search(r'outline\s*:\s*(none|0)\b', am.group(1), I):
                fail(rel, line_of(body, am.start()), 'inline style removes the focus outline; keyboard users need to see where they are')
        if is_lecture:
            h1 = len(re.findall(r'<h1\b', body))
            if h1 != 1:
                fail(rel, 0, 'lecture page needs exactly one <h1>, found %d' % h1)

        for tag in balance_tags:
            opens = len(re.findall(r'<%s(?=[\s>/])(?:[^>"\']|"[^"]*"|\'[^\']*\')*(?<!/)>' % tag, body, I))
            closes = len(re.findall(r'</%s\s*>' % tag, body, I))
            if opens != closes:
                fail(rel, 0, 'unbalanced <%s>: %d opening vs %d closing' % (tag, opens, closes))

        for m in re.finditer(r'<svg\b[^>]*>', body, I):
            tag = m.group(0)
            hidden = bool(search('aria-hidden="true"', tag, I))
            labelled = bool(search('role="img"', tag, I) and search(r'aria-label="[^"]+"', tag, I))
            if not hidden and not labelled:
                fail(rel, line_of(body, m.start()), '<svg> needs role="img" + aria-label, or aria-hidden="true" if decorative')

        quiz_names = set()
        for q in re.finditer(r'<div class="mcq">(.*?)(?=<div class="mcq">|</form>|</section>|\Z)', body, S):
            q_line = line_of(body, q.start())
            qb = q.group(1)
            ok_count = len(re.findall('class="opt ok"', qb))
            if ok_count != 1:
                fail(rel, q_line, 'quiz question must have exactly one right answer (class="opt ok"), found %d' % ok_count)
            names = []
            for nm in re.finditer(r'<input\b[^>]*type="radio"[^>]*\bname="([^"]+)"', qb):
                if nm.group(1) not in names:
                    names.append(nm.group(1))
            radio_count = len(re.findall('type="radio"', qb))
            if radio_count < 2:
                fail(rel, q_line, 'quiz question needs at least 2 radio options, found %d' % radio_count)
            if len(names) != 1:
                fail(rel, q_line, 'all options of one quiz question must share one radio name')
            elif names[0] in quiz_names:
                fail(rel, q_line, 'radio name "%s" is used by two questions, so they would interfere' % names[0])
            else:
                quiz_names.add(names[0])
            if not search('class="exp"', qb, I):
                warn(rel, q_line, 'quiz question has no explanation (class="exp")')

        if search(r'<a\s+class="card"[^>]*href="lecture\d+\.html"', body, I) and not search(r'<script\s+src="[^"]*assets/progress\.js"', raw, I):
            fail(rel, 0, 'course page has lesson cards but does not load assets/progress.js (progress bar and done badges)')

        for sec in re.finditer(r'<section\b([^>]*)>', body):
            if not search(r'\bid="[^"]+"', sec.group(1), I):
                fail(rel, line_of(body, sec.start()), '<section> without an id (search results link to the section; hand-written pages: add id="sec-N", lessons get it from the build)')
        if rel != 'search/index.html' and not search('href="' + re.escape(up) + r'search/index\.html"', raw, I):
            fail(rel, 0, 'page must link to the search page (%ssearch/index.html) from its top bar' % up)
        if rel != 'review/index.html' and not search('href="' + re.escape(up) + r'review/index\.html"', raw, I):
            fail(rel, 0, 'page must link to the flashcard review page (%sreview/index.html) from its top bar' % up)

        if not search(r'<link\s+rel="manifest"\s+href="' + re.escape(up) + r'manifest\.webmanifest">', raw, I):
            fail(rel, 0, 'page must link the web app manifest: <link rel="manifest" href="%smanifest.webmanifest">' % up)
        if not search(r'<script\s+src="' + re.escape(up) + r'assets/offline\.js"', raw, I):
            fail(rel, 0, 'page must load %sassets/offline.js (registers the offline service worker)' % up)

        outside_dia = blank_out(body, r'<div class="dia">.*?</svg>')
        for m in re.finditer(r'<svg\b[^>]*>.*?</svg>', outside_dia, I | S):
            if search('aria-hidden="true"', m.group(0), I):
                continue
            without_white = re.sub(r'<text\b[^>]*\bfill="#fff"[^>]*>', '', m.group(0))
            if search(r'(?:fill|stroke)="#[0-9A-Fa-f]{3,8}"', without_white, I):
                warn(rel, line_of(outside_dia, m.start()), 'svg uses fixed hex colours outside a .dia panel, so it will not follow dark mode. Use var(--...) colours, or wrap it in <div class="dia">.')

        # --- stylesheet ---
        linked_css = [m.group(1) for m in re.finditer(r'<link\b[^>]*\brel="stylesheet"[^>]*\bhref="([^"]+)"', body, I)]
        if (up + 'assets/fonts.css') not in linked_css:
            fail(rel, 0, 'page must link the self-hosted fonts: <link rel="stylesheet" href="%sassets/fonts.css">' % up)
        if is_index and (up + 'assets/site.css') not in linked_css:
            fail(rel, 0, 'index page must link %sassets/site.css' % up)
        if is_lecture:
            if (up + 'assets/lecture.css') not in linked_css:
                fail(rel, 0, 'lecture page must link %sassets/lecture.css' % up)
            for s in styles:
                if search(':root', s.group(1), I):
                    fail(rel, line_of(raw, s.start()), 'lecture page carries its own copy of the shared styles (:root); keep styles in assets/lecture.css')

        # --- ids and references ---
        ids = set()
        for m in re.finditer(r'[\s"\'<]id="([^"]+)"', body):
            if m.group(1) in ids:
                fail(rel, line_of(body, m.start()), 'duplicate id="%s" (SVG url(#id) references would hit the wrong element)' % m.group(1))
            ids.add(m.group(1))
        for m in re.finditer(r'url\(\s*#([^)\s]+)\s*\)', body):
            if m.group(1) not in ids:
                fail(rel, line_of(body, m.start()), 'url(#%s) points to no element' % m.group(1))

        # --- links ---
        links = []
        for m in re.finditer(r'<(\w+)\b((?:[^>"\']|"[^"]*"|\'[^\']*\')*)>', body, I):
            tag_name = m.group(1).lower()
            attrs = m.group(2)
            line = line_of(body, m.start())

            if search(r'(?:^|\s)on[a-z]+\s*=', attrs, I):
                fail(rel, line, 'inline event handler in <%s>; use addEventListener in a script instead' % tag_name)
            if search('target="_blank"', attrs, I):
                rel_attr = ''
                rm = re.search(r'rel="([^"]*)"', attrs)
                if rm:
                    rel_attr = rm.group(1)
                if not search('noopener', rel_attr, I) or not search('noreferrer', rel_attr, I):
                    fail(rel, line, 'target="_blank" needs rel="noopener noreferrer"')
            if tag_name == 'iframe' and not search(r'\ssandbox', attrs, I):
                fail(rel, line, '<iframe> without sandbox')

            for am in re.finditer(r'(?:^|\s)(href|src|xlink:href)\s*=\s*"([^"]*)"', attrs):
                attr = am.group(1)
                href = am.group(2).strip()
                if href == '' or href == '#':
                    continue
                if search(r'^(mailto:|tel:|data:image/)', href, I):
                    continue
                if search(r'^javascript:', href, I):
                    fail(rel, line, 'javascript: URL')
                    continue
                if search(r'^http://', href, I):
                    fail(rel, line, 'insecure http:// URL (%s)' % href)
                    continue
                if href.startswith('//'):
                    fail(rel, line, 'protocol-relative URL (%s)' % href)
                    continue
                if search(r'^https://', href, I):
                    h = (urlparse(href).hostname or '').lower()
                    if tag_name == 'iframe' and h in embed_hosts:
                        continue
                    if tag_name == 'link' and search(r'rel="canonical"', attrs, I):
                        continue
                    if tag_name != 'a' and h not in font_hosts:
                        fail(rel, line, 'external resource from %s (everything is self-hosted, fonts included; an <a> link is fine)' % h)
                    continue
                if href.startswith('/'):
                    fail(rel, line, 'root-absolute link (%s) breaks on a GitHub Pages project site; use a relative path' % href)
                    continue
                if search(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', href, I):
                    fail(rel, line, 'unexpected URL scheme (%s)' % href)
                    continue
                if search(r'(^|/)refs(/|$)', href, I):
                    fail(rel, line, 'link into refs/ (%s): source PDFs and transcripts are for the authors only and must not be offered for download; name the source as plain text instead' % href)
                    continue
                frag = ''
                path_part = href
                if '#' in href:
                    path_part = href[:href.index('#')]
                    frag = href[href.index('#') + 1:]
                if '?' in path_part:
                    path_part = path_part[:path_part.index('?')]
                links.append({'line': line, 'path': path_part, 'frag': frag, 'attr': attr, 'tag': tag_name, 'href': href})

        # --- scripts ---
        for s in scripts:
            attrs = s.group(1)
            code = s.group(2)
            line = line_of(raw, s.start())
            src_m = re.search(r'\bsrc\s*=\s*"([^"]*)"', attrs)
            if src_m and search(r'^(https?:)?//', src_m.group(1), I):
                fail(rel, line, 'external script (%s); scripts must be inline or a local file under assets/' % src_m.group(1))
            elif src_m and src_m.group(1).strip() != '':
                sp = src_m.group(1).strip()
                if sp.startswith('/'):
                    fail(rel, line, 'root-absolute script path (%s); use a relative path' % sp)
                else:
                    links.append({'line': line, 'path': sp.split('?')[0], 'frag': '', 'attr': 'src', 'tag': 'script', 'href': sp})
            test_script_code(rel, code, line)

        # --- trackers ---
        tm = search(trackers, raw, I)
        if tm:
            fail(rel, 0, 'tracking/analytics reference (%s)' % tm.group(0))

        page_info[rel] = {'ids': ids, 'links': links, 'dir': d}

    # ----------------------------------------------------------------------------------
    # 2. Cross-page: links resolve, fragments exist, no orphans
    # ----------------------------------------------------------------------------------
    edges = {}
    for rel in sorted(page_info):
        info = page_info[rel]
        edges[rel] = []
        for l in info['links']:
            target = rel
            if l['path'] != '':
                decoded = unquote(l['path'])
                target = resolve_link(info['dir'], decoded)
                if target is None:
                    fail(rel, l['line'], 'link climbs above the repository root (%s)' % l['href'])
                    continue
                if decoded.endswith('/') or target == '':
                    target = (target + '/index.html').lstrip('/')
                if target not in file_exists:
                    as_dir = target + '/index.html'
                    if as_dir in file_exists:
                        target = as_dir
                    else:
                        fail(rel, l['line'], 'broken link: %s (no such file: %s)' % (l['href'], target))
                        continue
            if target.endswith('.html') and target in page_info:
                if target != rel:
                    edges[rel].append(target)
                if l['frag'] != '':
                    f = unquote(l['frag'])
                    if f not in page_info[target]['ids']:
                        fail(rel, l['line'], 'link to #%s, but %s has no element with that id' % (f, target))

    specialty_dirs = [r[:r.index('/')] for r in page_info if re.match(r'^[^/]+/index\.html$', r, I)]
    for rel in sorted(page_info):
        if re.match(r'^(level|stage)\d*/', rel, I):
            fail(rel, 0, 'level/stage folders no longer exist: courses live under <specialty>/<course>/')
        m = re.match(r'^([^/]+)/([^/]+)/index\.html$', rel, I)
        if m:
            spec = m.group(1) + '/index.html'
            if spec not in page_info:
                fail(rel, 0, 'specialty page %s is missing' % spec)
            elif rel not in edges[spec]:
                fail(spec, 0, 'does not link to the course page %s (add its card)' % rel)
    for d in specialty_dirs:
        if 'index.html' in page_info and ('%s/index.html' % d) not in edges['index.html']:
            fail('index.html', 0, 'home page does not link to the specialty page %s/index.html' % d)

    brand_re = 'البناء المنهجي|البشائر'
    for rel in sorted(page_info):
        if re.search(r'(^|/)refs/', rel, I):
            continue
        txt = read_text(os.path.join(ROOT, rel))
        if search(brand_re, txt, I):
            fail(rel, 0, 'mentions the old program/cohort name; the site is branded only with its own name (src/site.json siteName)')

    home = 'index.html'
    if home not in page_info:
        fail(home, 0, 'home page index.html is missing')
    else:
        seen = {home}
        queue = [home]
        while queue:
            p = queue.pop(0)
            for n in edges[p]:
                if n not in seen:
                    seen.add(n)
                    queue.append(n)
        for rel in sorted(page_info):
            if rel not in seen:
                fail(rel, 0, 'orphan page: no link path leads to it from index.html')

    for k in og_images:
        img_path = os.path.join(ROOT, k)
        if not os.path.exists(img_path):
            fail(og_images[k], 0, 'og:image points to %s, which does not exist in the repository' % k)
            continue
        with io.open(img_path, 'rb') as f:
            b = f.read()
        is_png = len(b) > 24 and b[0] == 0x89 and b[1] == 0x50 and b[2] == 0x4E and b[3] == 0x47
        if not is_png:
            fail(k, 0, 'share-preview image must be a PNG')
            continue
        w = int.from_bytes(b[16:20], 'big')
        h = int.from_bytes(b[20:24], 'big')
        if w != 1200 or h != 630:
            fail(k, 0, 'share-preview image is %dx%d; the og:image tags declare 1200x630' % (w, h))
        if len(b) > 5 * 1024 * 1024:
            warn(k, 0, 'share-preview image is over 5 MB; WhatsApp may skip it')

    # ----------------------------------------------------------------------------------
    # 3. Shared CSS
    # ----------------------------------------------------------------------------------
    for cf in css_files:
        rel = rel_of(cf)
        css = read_text(cf)
        no_comments = re.sub(r'/\*.*?\*/', '', css, flags=S)
        if '/*' in no_comments:
            fail(rel, 0, 'unclosed /* comment: everything after it is ignored by browsers')
        if '*/' in no_comments:
            fail(rel, 0, 'stray */ (a comment closed early, so the rule right after it is silently dropped; do not put */ inside comment text)')
        opn = no_comments.count('{')
        cls = no_comments.count('}')
        if opn != cls:
            fail(rel, 0, 'unbalanced braces: %d { vs %d }' % (opn, cls))
        if rel == 'assets/fonts.css':
            if not search('@font-face', no_comments, I):
                fail(rel, 0, 'fonts.css has no @font-face rules')
            for fam in ('IBM Plex Sans Arabic', 'Reem Kufi'):
                if not search('font-family:"' + re.escape(fam) + '"', no_comments, I):
                    fail(rel, 0, 'no @font-face for %s (the pages ask for it)' % fam)
            for m in re.finditer(r'url\(([^)]*)\)', no_comments):
                u = m.group(1).strip('"\' ')
                if search(r'^(https?:)?//', u, I):
                    continue
                if not u.endswith('.woff2'):
                    fail(rel, 0, 'font file %s is not .woff2' % u)
                if ('assets/' + u) not in file_exists:
                    fail(rel, 0, 'font file assets/%s does not exist' % u)
        else:
            if not search(r':root\s*\{', no_comments, I):
                fail(rel, 0, 'no :root{...} colour variables')
            if not search(r'prefers-color-scheme:\s*dark', no_comments, I):
                fail(rel, 0, 'no dark mode (@media (prefers-color-scheme: dark))')
            if not search(r':root\[data-theme="dark"\]', no_comments, I):
                fail(rel, 0, 'no :root[data-theme="dark"] rule')
            if not search(r'(?m)^\s*:focus-visible\s*\{', no_comments, I):
                fail(rel, 0, 'no global :focus-visible rule (visible focus ring for keyboard users)')
            if not search(r'\.skip:focus\s*\{', no_comments, I):
                fail(rel, 0, 'no .skip / .skip:focus rules (skip-to-content link)')
            test_no_outline_removal(rel, css)
        for m in re.finditer(r'(?:url\(\s*[\'"]?|@import\s+[\'"]?)(https?:)?//([^/\'")\s]+)', no_comments):
            if m.group(2).lower() not in font_hosts:
                fail(rel, 0, 'CSS loads from external host %s' % m.group(2))
        if search('http://', css, I):
            fail(rel, 0, 'insecure http:// URL in CSS')

    # 3b. Shared scripts
    js_files = [f for f in all_files if f.lower().endswith('.js')]
    for jf in js_files:
        test_script_code(rel_of(jf), read_text(jf), 0)

    # 3d. Search
    search_rel = 'search/index.html'
    if search_rel not in file_exists:
        fail(search_rel, 0, 'missing: the search page every page links to')
    else:
        sp = read_text(os.path.join(ROOT, search_rel))
        i_pos = sp.find('assets/search-index.js')
        j_pos = sp.find('assets/search.js')
        if i_pos < 0 or j_pos < 0:
            fail(search_rel, 0, 'must load assets/search-index.js and then assets/search.js')
        elif i_pos > j_pos:
            fail(search_rel, 0, 'search-index.js must be loaded before search.js')
        for need in ('search-form', 'q', 'results', 'status'):
            if not search(r'\bid="' + need + '"', sp, I):
                fail(search_rel, 0, 'missing id="%s" (search.js needs it)' % need)
    index_file = os.path.join(ROOT, 'assets', 'search-index.js')
    if not os.path.isfile(index_file):
        fail('assets/search-index.js', 0, 'missing: run build.py (it generates the search index)')
    else:
        index_text = read_text(index_file)
        json_text = None
        im = re.search(r'window\.BM_SEARCH=(\[.*\]);\s*$', index_text, S)
        if im:
            json_text = im.group(1)
        else:
            fail('assets/search-index.js', 0, 'does not look like window.BM_SEARCH=[...]; (regenerate with build.py)')
        if json_text is not None:
            entries = None
            try:
                entries = json.loads(json_text)
            except Exception as e:  # noqa
                fail('assets/search-index.js', 0, 'is not valid JSON data: %s' % e)
            if entries is not None:
                if len(entries) < 50:
                    fail('assets/search-index.js', 0, 'only %d entries; expected the text of every page' % len(entries))
                seen_anchors = {}
                for en in entries:
                    ep = str(en['p'])
                    if ep not in page_info:
                        fail('assets/search-index.js', 0, 'entry points to %s, which is not a page of the site' % ep)
                        continue
                    if ep == search_rel:
                        fail('assets/search-index.js', 0, 'the search page must not index itself')
                    ea = str(en['a'])
                    if ea != '' and ea not in page_info[ep]['ids']:
                        fail('assets/search-index.js', 0, 'entry points to %s#%s, but that page has no such id' % (ep, ea))
                    if ea != '':
                        key = ep + '#' + ea
                        if key in seen_anchors:
                            fail('assets/search-index.js', 0, 'two entries for %s' % key)
                        else:
                            seen_anchors[key] = True
                    if re.search(r'<[a-zA-Z]', str(en['x'])):
                        fail('assets/search-index.js', 0, 'entry for %s still contains HTML tags' % ep)
                indexed = {str(en['p']) for en in entries}
                for rp in page_info:
                    if rp == search_rel:
                        continue
                    if rp not in indexed:
                        fail(rp, 0, 'has no entry in assets/search-index.js (regenerate with build.py)')

    # 3e. Flashcards
    review_rel = 'review/index.html'
    if review_rel not in file_exists:
        fail(review_rel, 0, 'missing: the flashcard review page every page links to')
    else:
        rp0 = read_text(os.path.join(ROOT, review_rel))
        d_pos = rp0.find('assets/cards-data.js')
        r_pos = rp0.find('assets/review.js')
        if d_pos < 0 or r_pos < 0:
            fail(review_rel, 0, 'must load assets/cards-data.js and then assets/review.js')
        elif d_pos > r_pos:
            fail(review_rel, 0, 'cards-data.js must be loaded before review.js')
        for need in ('rv-setup', 'rv-course', 'rv-lesson', 'rv-all', 'rv-stats', 'rv-clear', 'rv-nostore', 'rv-start', 'rv-study',
                     'rv-progress', 'rv-kind', 'rv-front', 'rv-answer', 'rv-back', 'rv-extra', 'rv-open', 'rv-show', 'rv-yes',
                     'rv-no', 'rv-stop', 'rv-done', 'rv-summary', 'rv-again'):
            if not search(r'\bid="' + need + '"', rp0, I):
                fail(review_rel, 0, 'missing id="%s" (review.js needs it)' % need)
    review_js = os.path.join(ROOT, 'assets', 'review.js')
    if not os.path.isfile(review_js):
        fail('assets/review.js', 0, 'missing: the script of the flashcard review page')
    else:
        rjs = read_text(review_js)
        if not search('security-reviewed:storage', rjs, I):
            fail('assets/review.js', 0, 'stores data in the browser, so it must carry the security-reviewed:storage marker')
        if not search(r'bm\.review\.v1', rjs, I):
            fail('assets/review.js', 0, "storage key bm.review.v1 not found (a different key would silently drop everyone's review history)")
    cards_file = os.path.join(ROOT, 'assets', 'cards-data.js')
    if not os.path.isfile(cards_file):
        fail('assets/cards-data.js', 0, 'missing: run build.py (it generates the flashcard deck)')
    else:
        cards_text = read_text(cards_file)
        cm = re.search(r'window\.BM_CARDS=(\{.*\});\s*$', cards_text, S)
        if not cm:
            fail('assets/cards-data.js', 0, 'does not look like window.BM_CARDS={...}; (regenerate with build.py)')
        else:
            deck = None
            try:
                deck = json.loads(cm.group(1))
            except Exception as e:  # noqa
                fail('assets/cards-data.js', 0, 'is not valid JSON data: %s' % e)
            if deck is not None:
                seen_ids = {}
                lessons_with_cards = {}
                card_count = 0
                for dc in deck.get('courses', []):
                    for dl in dc.get('lessons', []):
                        lp = str(dl['p'])
                        if lp not in page_info:
                            fail('assets/cards-data.js', 0, 'lesson points to %s, which is not a page of the site' % lp)
                            continue
                        lessons_with_cards[lp] = 0
                        for card in dl.get('c', []):
                            card_count += 1
                            lessons_with_cards[lp] += 1
                            cid = str(card['i'])
                            if not re.match(r'^[0-9a-f]{8}$', cid, I):
                                fail('assets/cards-data.js', 0, "card id '%s' is not 8 hex digits (review.js only accepts those)" % cid)
                            if cid in seen_ids:
                                fail('assets/cards-data.js', 0, 'two cards share id %s' % cid)
                            else:
                                seen_ids[cid] = True
                            if str(card['k']) not in ('q', 'o', 's', 'z'):
                                fail('assets/cards-data.js', 0, "card %s has unknown kind '%s'" % (cid, card['k']))
                            if str(card['f']).strip() == '' or str(card['b']).strip() == '':
                                fail('assets/cards-data.js', 0, 'card %s has an empty front or back (%s)' % (cid, lp))
                            for part in ('f', 'b', 'x'):
                                if re.search(r'<[a-zA-Z/]', str(card.get(part, ''))):
                                    fail('assets/cards-data.js', 0, 'card %s still contains HTML in its text (%s)' % (cid, lp))
                            ca = str(card['a'])
                            if ca != '' and ca not in page_info[lp]['ids']:
                                fail('assets/cards-data.js', 0, 'card %s points to %s#%s, but that page has no such id' % (cid, lp, ca))
                if card_count < 50:
                    fail('assets/cards-data.js', 0, 'only %d cards; expected the review questions and summaries of every lesson' % card_count)
                for pk in page_info:
                    if re.search(r'(^|/)lecture\d+\.html$', pk, I) and pk not in lessons_with_cards:
                        fail(pk, 0, 'has no flashcards in assets/cards-data.js (regenerate with build.py)')

    # 3c. Offline support
    def png_size(path):
        with io.open(path, 'rb') as f:
            b = f.read()
        if not (len(b) > 24 and b[0] == 0x89 and b[1] == 0x50 and b[2] == 0x4E and b[3] == 0x47):
            return None
        return int.from_bytes(b[16:20], 'big'), int.from_bytes(b[20:24], 'big')

    manifest_path = os.path.join(ROOT, 'manifest.webmanifest')
    if not os.path.isfile(manifest_path):
        fail('manifest.webmanifest', 0, 'missing (every page links it)')
    else:
        mf = None
        try:
            mf = json.loads(read_text(manifest_path))
        except Exception as e:  # noqa
            fail('manifest.webmanifest', 0, 'is not valid JSON: %s' % e)
        if mf is not None:
            for key in ('name', 'short_name', 'start_url', 'scope', 'display', 'lang', 'dir', 'background_color', 'theme_color', 'icons'):
                if key not in mf:
                    fail('manifest.webmanifest', 0, 'missing "%s"' % key)
            if 'lang' in mf and mf['lang'] != 'ar':
                fail('manifest.webmanifest', 0, 'lang must be "ar"')
            if 'dir' in mf and mf['dir'] != 'rtl':
                fail('manifest.webmanifest', 0, 'dir must be "rtl"')
            for key in ('start_url', 'scope'):
                if key in mf and not str(mf[key]).startswith('.'):
                    fail('manifest.webmanifest', 0, '%s must be relative ("./"): the site lives in a sub-folder on GitHub Pages' % key)
            sizes_seen = {}
            if 'icons' in mf:
                for ic in mf['icons']:
                    src = str(ic['src'])
                    icon_path = os.path.join(ROOT, *src.split('/'))
                    if src.startswith('/') or not os.path.exists(icon_path):
                        fail('manifest.webmanifest', 0, 'icon %s does not exist (use a relative path)' % src)
                        continue
                    dim = png_size(icon_path)
                    declared = str(ic.get('sizes', ''))
                    if dim is None:
                        fail('manifest.webmanifest', 0, 'icon %s is not a PNG' % src)
                    elif '%dx%d' % dim != declared:
                        fail('manifest.webmanifest', 0, 'icon %s is %dx%d but the manifest says %s' % (src, dim[0], dim[1], declared))
                    sizes_seen[declared] = True
                for need in ('192x192', '512x512'):
                    if need not in sizes_seen:
                        fail('manifest.webmanifest', 0, 'needs a %s PNG icon (browsers require 192 and 512 to offer installing the site)' % need)
    if os.path.isfile(os.path.join(ROOT, 'src', 'sw.template.js')):
        sw_path = os.path.join(ROOT, 'sw.js')
        if not os.path.isfile(sw_path):
            fail('sw.js', 0, 'missing: run build.py (it generates the service worker)')
        else:
            sw_text = read_text(sw_path)
            if not search(r"var VERSION = '[0-9a-f]{12}';", sw_text, I):
                fail('sw.js', 0, 'no content-hash VERSION (regenerate with build.py)')
            if not search(r"addEventListener\('fetch'", sw_text, I):
                fail('sw.js', 0, 'has no fetch handler, so nothing would work offline')
            if not search(r"addEventListener\('activate'", sw_text, I):
                fail('sw.js', 0, 'has no activate handler, so old caches are never deleted')
            if search('importScripts', sw_text, I):
                fail('sw.js', 0, 'importScripts loads more code into the worker; keep it self-contained')
            if search('skipWaiting', sw_text, I) and not search(r'clients\.claim', sw_text, I):
                warn('sw.js', 0, 'skipWaiting without clients.claim leaves open pages on the old worker')

    # ----------------------------------------------------------------------------------
    # 4. Secrets and local paths in anything that gets published
    # ----------------------------------------------------------------------------------
    secret_patterns = [
        (r'[A-Za-z]:\\(Users|projects|Documents)\\', 'Windows local path', 0),
        (r'/(Users|home)/[A-Za-z0-9._-]+/', 'local home path', 0),
        (r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}', 'email address', 0),
        (r'AKIA[0-9A-Z]{16}', 'AWS access key', 0),
        (r'gh[pousr]_[A-Za-z0-9]{30,}', 'GitHub token', 0),
        (r'sk-[A-Za-z0-9]{20,}', 'API key', 0),
        (r'-----BEGIN [A-Z ]*PRIVATE KEY', 'private key', 0),
        (r'(?i)\bapi[_-]?key\s*[:=]\s*["\'][^"\']{8,}', 'API key assignment', 0),
    ]
    text_ext = ('.html', '.css', '.js', '.json', '.yml', '.yaml', '.svg', '.txt', '.xml')
    for f in all_files:
        if os.path.splitext(f)[1].lower() not in text_ext:
            continue
        rel = rel_of(f)
        text = read_text(f)
        for pat, what, _ in secret_patterns:
            m = re.search(pat, text)
            if m:
                fail(rel, line_of(text, m.start()), '%s in a published file (%s)' % (what, m.group(0)))

    print()
    print('Checked %d pages, %d stylesheets, %d script file(s): %d error(s), %d warning(s).' % (len(pages), len(css_files), len(js_files), errors, warnings))
    if errors > 0:
        return 1
    print('All checks passed.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:  # noqa
        import traceback
        print('check_site.py crashed: %s' % e)
        traceback.print_exc()
        sys.exit(2)
