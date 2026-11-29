#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Linux/macOS/Windows port of build.ps1 (no PowerShell needed; Python 3.8+, standard library only).

Generates, byte for byte the same as build.ps1:
  - <specialty>/<course>/lectureN.html   from src/ (course.json + lessonN bodies + src/templates/)
  - assets/search-index.js               the text of every page, one entry per section
  - assets/cards-data.js                 the flashcard deck cut from the lessons
  - sw.js                                the offline service worker (file list + content hash)

Run from anywhere:
  python3 build.py            write the generated files
  python3 build.py --check    exit 1 if any generated file is out of date (writes nothing)

See build.ps1 for the full description of every step; keep the two in sync when one changes.
"""
import argparse
import hashlib
import html as _html
import io
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, 'src')
S = re.S


class BuildError(Exception):
    pass


def read_text(path):
    # UTF-8 in, LF line endings out (working copies may be CRLF because of git autocrlf).
    with io.open(path, 'rb') as f:
        return f.read().decode('utf-8').replace('\r\n', '\n')


def write_text(path, text):
    with io.open(path, 'wb') as f:
        f.write(text.encode('utf-8'))


def read_json(path):
    return json.loads(read_text(path))


def get_template(name):
    path = os.path.join(SRC, 'templates', name + '.html')
    if not os.path.isfile(path):
        raise BuildError('Missing template: src/templates/%s.html' % name)
    return read_text(path).rstrip('\n')


def esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


def render(template, variables, what):
    # Replaces {{token}} in one pass; inserted values are never scanned again.
    def ev(m):
        key = m.group(1)
        if key not in variables:
            raise BuildError("Template '%s' uses unknown token {{%s}}" % (what, key))
        return str(variables[key])
    return re.sub(r'\{\{(\w+)\}\}', ev, template)


def arabic_digits(n):
    return ''.join(chr(0x0660 + int(c)) for c in str(n))


def u16len(s):
    return len(s.encode('utf-16-le')) // 2


def json_str(s):
    # Same quirks as build.ps1's Json-Str: a backslash is written as one backslash (the corpus has none).
    out = ['"']
    for ch in s:
        c = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == '\\':
            out.append('\\')
        elif c < 32 or c in (8232, 8233):
            out.append('\\u%04x' % c)
        else:
            out.append(ch)
    out.append('"')
    return ''.join(out)


def html_text(h):
    t = re.sub(r'<[^>]*>', ' ', h)
    t = _html.unescape(t)
    return re.sub(r'\s+', ' ', t).strip()


def rel_of(path):
    return os.path.relpath(path, ROOT).replace(os.sep, '/')


def walk_files(base):
    for d, dirs, files in os.walk(base):
        dirs.sort()
        for f in sorted(files):
            yield os.path.join(d, f)


# ---------------------------------------------------------------------------------------
# SEO helpers (canonical link + schema.org JSON-LD). Cloudflare serves X.html as /X and index.html as a
# folder address, so the canonical address is that clean form (never an address that redirects).
# Keep in sync with the SEO helpers in build.ps1 (same bytes out).
# ---------------------------------------------------------------------------------------
SEO_BEGIN = '<!-- seo:begin -->'
SEO_END = '<!-- seo:end -->'


def canon_rel(rp):
    if rp == 'index.html':
        return ''
    if rp.endswith('/index.html'):
        return rp[:-len('index.html')]
    if rp.endswith('.html'):
        return rp[:-len('.html')]
    return rp


def ld_str(s):
    out = ['"']
    for ch in s:
        c = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == '\\':
            out.append('\\\\')
        elif c < 32:
            out.append('\\u%04x' % c)
        else:
            out.append(ch)
    out.append('"')
    return ''.join(out)


def ld_json(o):
    # Compact JSON, same bytes as build.ps1's Ld-Json (keys keep insertion order; "</" is written "<\\/").
    def enc(v):
        if isinstance(v, dict):
            return '{' + ','.join(ld_str(k) + ':' + enc(x) for k, x in v.items()) + '}'
        if isinstance(v, list):
            return '[' + ','.join(enc(x) for x in v) + ']'
        if isinstance(v, int):
            return str(v)
        return ld_str(v)
    return enc(o).replace('</', '<\\/')


def seo_block(url, graph):
    out = SEO_BEGIN + '\n<link rel="canonical" href="' + esc(url) + '">'
    if graph:
        out += '\n<script type="application/ld+json">' + ld_json({'@context': 'https://schema.org', '@graph': graph}) + '</script>'
    return out + '\n' + SEO_END


def breadcrumb_ld(items):
    return {'@type': 'BreadcrumbList', 'itemListElement': [
        {'@type': 'ListItem', 'position': i + 1, 'name': name, 'item': url} for i, (name, url) in enumerate(items)]}


def meta_content(raw, attr, name):
    m = re.search(r'<meta\s+%s="%s"\s+content="([^"]*)"' % (attr, re.escape(name)), raw)
    return html_text(m.group(1)) if m else ''


def main(check):
    site = read_json(os.path.join(SRC, 'site.json'))
    for field in ('baseUrl', 'siteName', 'ancestors', 'llmsIntro', 'llmsMoreLabel', 'sitemapLabel'):
        if field not in site:
            raise BuildError("src/site.json is missing '%s'" % field)
    base_url = str(site['baseUrl'])
    if not base_url.startswith('https://') or not base_url.endswith('/'):
        raise BuildError('src/site.json baseUrl must start with https:// and end with /')
    ancestor_label = {str(a['path']): str(a['label']) for a in site['ancestors']}

    tpl = {}
    for name in ('lecture', 'breadcrumb', 'crumb-link', 'crumb-sep', 'crumb-current', 'crumb-review',
                 'crumb-search', 'pager', 'pager-prev', 'pager-next'):
        tpl[name] = get_template(name)

    course_files = [p for p in walk_files(SRC) if os.path.basename(p) == 'course.json']
    if not course_files:
        raise BuildError('No course.json found under src/')

    stale = []
    written = unchanged = pages = 0
    deck_lessons = []
    generated = set()
    course_info = {}
    lecture_urls = []

    for cf in course_files:
        cdir = os.path.dirname(cf)
        rel = os.path.relpath(cdir, SRC).replace(os.sep, '/')
        segments = rel.split('/')
        depth = len(segments)
        up = '../' * depth

        course = read_json(cf)
        for field in ('name', 'titleSuffix', 'labels', 'lessons'):
            if field not in course:
                raise BuildError("%s/course.json is missing '%s'" % (rel, field))
        for field in ('lesson', 'all', 'prev', 'next'):
            if field not in course['labels']:
                raise BuildError('%s/course.json is missing labels.%s' % (rel, field))

        trail = []
        for i in range(depth):
            prefix = '/'.join(segments[:i]) if i > 0 else ''
            if prefix not in ancestor_label:
                raise BuildError("src/site.json has no ancestor label for '%s'" % prefix)
            trail.append({'href': '../' * (depth - i) + 'index.html', 'label': ancestor_label[prefix]})
        trail.append({'href': 'index.html', 'label': str(course['name'])})

        lessons = sorted(course['lessons'], key=lambda l: int(l['n']))
        course_info[rel] = str(course['name'])
        course_url = base_url + canon_rel(rel + '/index.html')
        org = {'@type': 'Organization', 'name': str(site['siteName']), 'url': base_url}
        wanted = ['lecture%s.html' % l['n'] for l in lessons]
        if len(set(wanted)) != len(wanted):
            raise BuildError('%s/course.json lists a lesson number twice' % rel)
        have = sorted(f for f in os.listdir(cdir) if re.fullmatch(r'lecture.*\.html', f))
        for w in wanted:
            if w not in have:
                raise BuildError('%s/course.json lists %s but src/%s/%s does not exist' % (rel, w, rel, w))
        for h in have:
            if h not in wanted:
                raise BuildError('src/%s/%s exists but is not listed in %s/course.json' % (rel, h, rel))

        for k, lesson in enumerate(lessons):
            file = 'lecture%s.html' % lesson['n']
            src_rel = 'src/%s/%s' % (rel, file)

            content = read_text(os.path.join(cdir, file)).strip('\n')
            # Every section gets an id (sec-1, sec-2...) so search results can open the exact section.
            parts = re.split('<section>', content, flags=re.I)
            content = parts[0]
            for si in range(1, len(parts)):
                content += '<section id="sec-%d">' % si + parts[si]
            deck_lessons.append({'course': segments[-1], 'courseName': str(course['name']), 'n': int(lesson['n']),
                                 'title': str(lesson['title']), 'path': '%s/%s' % (rel, file), 'content': content})
            if re.search(r'<!doctype|<html[\s>]|<head[\s>]|<body[\s>]|</body>|</html>', content, re.I):
                raise BuildError('%s must contain only the lesson body (no doctype/html/head/body); the template adds those.' % src_rel)
            if not re.match(r'<header id="main" tabindex="-1">', content, re.I):
                raise BuildError('%s should start with <header id="main" tabindex="-1"> (the skip-link target)' % src_rel)

            items = []
            for t in trail:
                items.append(render(tpl['crumb-link'], {'href': t['href'], 'label': esc(t['label'])}, 'crumb-link'))
                items.append(tpl['crumb-sep'])
            current_label = str(course['labels']['lesson']) + ' ' + arabic_digits(int(lesson['n']))
            items.append(render(tpl['crumb-current'], {'label': esc(current_label)}, 'crumb-current'))
            items.append(render(tpl['crumb-review'], {'href': up + 'review/index.html'}, 'crumb-review'))
            items.append(render(tpl['crumb-search'], {'href': up + 'search/index.html'}, 'crumb-search'))
            breadcrumb = render(tpl['breadcrumb'], {'items': ''.join(items)}, 'breadcrumb')

            links = ''
            if k > 0:
                links += render(tpl['pager-prev'], {'href': 'lecture%s.html' % lessons[k - 1]['n'],
                                                    'label': esc(str(course['labels']['prev']))}, 'pager-prev') + '\n'
            if k < len(lessons) - 1:
                links += render(tpl['pager-next'], {'href': 'lecture%s.html' % lessons[k + 1]['n'],
                                                    'label': esc(str(course['labels']['next']))}, 'pager-next') + '\n'
            pager = render(tpl['pager'], {'all': esc(str(course['labels']['all'])), 'links': links}, 'pager')

            if 'description' not in lesson or str(lesson['description']).strip() == '':
                raise BuildError('%s/course.json: lesson %s needs a non-empty description (used for search and share previews)' % (rel, lesson['n']))

            page_url = base_url + canon_rel('%s/%s' % (rel, file))
            lecture_urls.append(page_url)
            crumbs = [(t_label, base_url + canon_rel(t_path)) for t_label, t_path in
                      [(ancestor_label[('/'.join(segments[:i]) if i > 0 else '')],
                        ('/'.join(segments[:i]) + '/index.html') if i > 0 else 'index.html') for i in range(depth)]]
            crumbs.append((str(course['name']), course_url))
            crumbs.append((str(lesson['title']), page_url))
            seo = seo_block(page_url, [
                {'@type': 'Article', 'headline': str(lesson['title']), 'description': str(lesson['description']),
                 'inLanguage': 'ar', 'url': page_url, 'mainEntityOfPage': page_url,
                 'isPartOf': {'@type': 'Course', 'name': str(course['name']), 'url': course_url},
                 'author': org, 'publisher': org},
                breadcrumb_ld(crumbs)])

            page = render(tpl['lecture'], {
                'seo': seo,
                'source': src_rel,
                'title': esc(str(lesson['title']) + str(course['titleSuffix'])),
                'description': esc(str(lesson['description'])),
                'siteName': esc(str(site['siteName'])),
                'pageUrl': base_url + '%s/%s' % (rel, file),
                'imageUrl': base_url + 'assets/og-card.png',
                'root': up,
                'breadcrumb': breadcrumb,
                'pager': pager,
                'content': content,
            }, 'lecture')
            page += '\n'

            out_path = os.path.join(ROOT, *('%s/%s' % (rel, file)).split('/'))
            pages += 1
            generated.add('%s/%s' % (rel, file))
            current = read_text(out_path) if os.path.isfile(out_path) else None
            if current == page:
                unchanged += 1
                continue
            if check:
                stale.append('%s/%s' % (rel, file))
            else:
                write_text(out_path, page)
                written += 1

    # ---------------------------------------------------------------------------------------
    # SEO: canonical + JSON-LD on the hand-written pages, plus sitemap.xml, robots.txt, llms.txt
    # ---------------------------------------------------------------------------------------
    seo_skip = ('/.git/', '/.github/', '/.claude/', '/src/', '/tools/', '/node_modules/', '/refs/')
    org = {'@type': 'Organization', 'name': str(site['siteName']), 'url': base_url}
    hand_pages = []      # (rel, title, description)
    sitemap_urls = []
    for f in sorted(walk_files(ROOT), key=lambda x: rel_of(x).encode('utf-16-be')):
        if not f.endswith('.html'):
            continue
        rp = rel_of(f)
        if any(d in '/' + rp for d in seo_skip):
            continue
        if rp in generated:
            continue
        raw = read_text(f)
        url = base_url + canon_rel(rp)
        rdir = rp[:-len('/index.html')] if rp.endswith('/index.html') else ''
        title_m = re.search(r'<title>(.*?)</title>', raw, S)
        title = html_text(title_m.group(1)) if title_m else ''
        desc = meta_content(raw, 'name', 'description')
        graph = []
        if rp == 'index.html':
            graph = [{'@type': 'WebSite', 'name': str(site['siteName']), 'url': base_url, 'description': desc,
                      'inLanguage': 'ar', 'publisher': org}]
        elif rdir in ancestor_label and rdir:
            graph = [{'@type': 'CollectionPage', 'name': ancestor_label[rdir], 'description': desc,
                      'inLanguage': 'ar', 'url': url, 'isPartOf': {'@type': 'WebSite', 'name': str(site['siteName']), 'url': base_url}},
                     breadcrumb_ld([(ancestor_label[''], base_url), (ancestor_label[rdir], url)])]
        elif rdir in course_info:
            top = rdir.split('/')[0]
            graph = [{'@type': 'Course', 'name': course_info[rdir], 'description': desc, 'inLanguage': 'ar',
                      'url': url, 'provider': org},
                     breadcrumb_ld([(ancestor_label[''], base_url), (ancestor_label[top], base_url + top + '/'),
                                    (course_info[rdir], url)])]
        block = seo_block(url, graph)
        if SEO_BEGIN in raw:
            new = re.sub(re.escape(SEO_BEGIN) + r'.*?' + re.escape(SEO_END), lambda m: block, raw, count=1, flags=S)
        else:
            if '</head>' not in raw:
                raise BuildError('%s has no </head>' % rp)
            new = raw.replace('</head>', block + '\n</head>', 1)
        if new != raw:
            if check:
                stale.append(rp)
            else:
                write_text(f, new)
        hand_pages.append((rp, title, desc))
        if rp not in ('review/index.html', 'search/index.html'):
            sitemap_urls.append(url)
    sitemap_urls = sorted(set(sitemap_urls + lecture_urls), key=lambda u: u.encode('utf-16-be'))

    sitemap = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
               ''.join('  <url><loc>%s</loc></url>\n' % esc(u) for u in sitemap_urls) + '</urlset>\n')
    ai_bots = ['GPTBot', 'OAI-SearchBot', 'ChatGPT-User', 'ClaudeBot', 'Claude-SearchBot', 'Claude-User',
               'PerplexityBot', 'Perplexity-User', 'Google-Extended', 'Applebot-Extended', 'CCBot']
    robots = ('# Generated by build.py / build.ps1 - do not edit. Everything public may be crawled, search engines and AI assistants included.\n'
              'User-agent: *\nAllow: /\n\n' +
              ''.join('User-agent: %s\nAllow: /\n\n' % b for b in ai_bots) +
              'Sitemap: %ssitemap.xml\n' % base_url)
    home = next((d for (rp, t, d) in hand_pages if rp == 'index.html'), '')
    llms = '# %s\n\n> %s\n\n' % (site['siteName'], home)
    llms += str(site['llmsIntro']) + '\n\n'
    by_top = {}
    for (rp, t, d) in hand_pages:
        rdir = rp[:-len('/index.html')] if rp.endswith('/index.html') else ''
        if rdir in course_info:
            by_top.setdefault(rdir.split('/')[0], []).append((course_info[rdir], base_url + canon_rel(rp), d))
    for a in site['ancestors']:
        top = str(a['path'])
        if top and top in by_top:
            llms += '## %s\n\n' % a['label']
            for name, u, d in by_top[top]:
                llms += '- [%s](%s)%s\n' % (name, u, (': ' + d) if d else '')
            llms += '\n'
    llms += '## %s\n\n- [%s](%ssitemap.xml)\n' % (site['llmsMoreLabel'], site['sitemapLabel'], base_url)
    for fname, text in (('sitemap.xml', sitemap), ('robots.txt', robots), ('llms.txt', llms)):
        fpath = os.path.join(ROOT, fname)
        cur = read_text(fpath) if os.path.isfile(fpath) else None
        if cur != text:
            if check:
                stale.append(fname)
            else:
                write_text(fpath, text)

    # ---------------------------------------------------------------------------------------
    # Site search index
    # ---------------------------------------------------------------------------------------
    skip_dirs = ('/.git/', '/.github/', '/.claude/', '/src/', '/tools/', '/node_modules/', '/refs/')
    search_generated = False
    search_page = os.path.join(ROOT, 'search', 'index.html')
    if os.path.isfile(search_page):
        page_list = []
        for f in walk_files(ROOT):
            if not f.endswith('.html'):
                continue
            rp = rel_of(f)
            if any(d in '/' + rp for d in skip_dirs) or rp == 'search/index.html':
                continue
            page_list.append(rp)
        page_list.sort(key=lambda s: s.encode('utf-16-be'))

        lines = []
        entry_count = 0
        for p in page_list:
            h = read_text(os.path.join(ROOT, p))
            h = re.sub(r'<!--.*?-->', '', h, flags=S)
            h = re.sub(r'<script\b[^>]*>.*?</script>', '', h, flags=S)
            h = re.sub(r'<style\b[^>]*>.*?</style>', '', h, flags=S)
            h = re.sub(r'<form\b[^>]*class="quiz".*?</form>', '', h, flags=S)
            h = re.sub(r'<div class="quiz"[^>]*>.*?</div>', '', h, flags=S)
            tm = re.search(r'<title>(.*?)</title>', h, S)
            if not tm:
                raise BuildError('%s has no <title>; the search index needs it' % p)
            page_title = html_text(tm.group(1))
            body_start = h.find('<body')
            if body_start < 0:
                raise BuildError('%s has no <body>' % p)
            body = h[body_start:]

            hm = re.search(r'<header\b.*?</header>', body, S)
            chunks = []
            if hm:
                chunks.append(('', '', hm.group(0)))
            for sm in re.finditer(r'<section\b([^>]*)>(.*?)</section>', body, S):
                inner = sm.group(2)
                if '<section' in inner:
                    raise BuildError('%s has nested <section> elements; the search index needs them flat' % p)
                anchor = ''
                im = re.search(r'\bid="([^"]+)"', sm.group(1))
                if im:
                    anchor = im.group(1)
                heading = ''
                h2 = re.search(r'<h2\b[^>]*>(.*?)</h2>', inner, S)
                if h2:
                    heading = html_text(re.sub(r'<span class="tag">.*?</span>', '', h2.group(1), flags=S))
                    inner = inner[:h2.start()] + inner[h2.end():]
                chunks.append((heading, anchor, inner))
            for heading, anchor, chunk_html in chunks:
                text = html_text(chunk_html)
                if u16len(text) < 3:
                    continue
                lines.append('{"p":' + json_str(p) + ',"t":' + json_str(page_title) + ',"s":' + json_str(heading) +
                             ',"a":' + json_str(anchor) + ',"x":' + json_str(text) + '}')
                entry_count += 1
        index_js = ('/* Generated by build.ps1 - do not edit this file. Search index: one entry per page section '
                    '(p = page, t = page title, s = section heading, a = section id, x = text). */\n' +
                    'window.BM_SEARCH=[' + '\n' + ',\n'.join(lines) + '\n' + '];' + '\n')
        index_path = os.path.join(ROOT, 'assets', 'search-index.js')
        index_current = read_text(index_path) if os.path.isfile(index_path) else None
        if index_current != index_js:
            if check:
                stale.append('assets/search-index.js')
            else:
                write_text(index_path, index_js)
                search_generated = True
        print('search index: %d entries from %d pages (%d KB)' % (entry_count, len(page_list), len(index_js.encode('utf-8')) // 1024))

    # ---------------------------------------------------------------------------------------
    # Flashcards
    # ---------------------------------------------------------------------------------------
    card_sets = []
    card_total = 0
    card_seen = {}
    khulasa = 'خلاص'

    for dl in deck_lessons:
        cards = []

        def add_card(kind, front, back, extra, anchor):
            if u16len(front) < 2 or u16len(back) < 1:
                raise BuildError('%s: empty flashcard (%s) near section %s' % (dl['path'], kind, anchor))
            digest = hashlib.sha1(('%s|%d|%s|%s|%s' % (dl['course'], dl['n'], kind, front, back)).encode('utf-8')).hexdigest()
            cid = digest[:8]
            if cid in card_seen:
                raise BuildError('%s: two flashcards with the same text (id %s): %s | %s' % (dl['path'], cid, front, back))
            card_seen[cid] = True
            cards.append({'i': cid, 'k': kind, 'f': front, 'b': back, 'x': extra, 'a': anchor})

        for sm in re.finditer(r'<section id="(sec-\d+)">(.*?)</section>', dl['content'], S):
            anchor = sm.group(1)
            inner = sm.group(2)
            for mm in re.finditer(r'<div class="mcq">(.*?)</div>', inner, S):
                mb = mm.group(1)
                qm = re.search(r'<p class="q">(.*?)</p>', mb, S)
                em = re.search(r'<p class="exp">(.*?)</p>', mb, S)
                oks = list(re.finditer(r'<label class="opt ok">.*?<span class="t">(.*?)</span>', mb, S))
                if not qm or len(oks) != 1:
                    raise BuildError('%s: a multiple-choice question needs a <p class="q"> and exactly one \'opt ok\' option (section %s)' % (dl['path'], anchor))
                extra = html_text(em.group(1)) if em else ''
                add_card('q', html_text(qm.group(1)), html_text(oks[0].group(1)), extra, anchor)
            for qb in re.finditer(r'<div class="quiz"[^>]*>(.*?)</div>', inner, S):
                for dm in re.finditer(r'<details>\s*<summary>(.*?)</summary>\s*<p>(.*?)</p>\s*</details>', qb.group(1), S):
                    add_card('o', html_text(dm.group(1)), html_text(dm.group(2)), '', anchor)
            h2 = re.search(r'<h2\b[^>]*>(.*?)</h2>', inner, S)
            if h2 and re.search(khulasa, html_text(h2.group(1)), re.I):
                for lm in re.finditer(r'<li>(.*?)</li>', inner, S):
                    li = lm.group(1).strip()
                    bolds = list(re.finditer(r'<b>(.*?)</b>', li, S))
                    if not bolds:
                        continue
                    full = html_text(li)
                    if li.startswith('<b>'):
                        label = html_text(bolds[0].group(1)).rstrip(':؛ ')
                        rest = html_text(li[bolds[0].end() - bolds[0].start():]).lstrip(': ')
                        if u16len(label) >= 2 and u16len(rest) >= 12:
                            add_card('s', label, rest, '', anchor)
                            continue
                    answers = [html_text(bm.group(1)) for bm in bolds]
                    blanked = re.sub(r'<b>.*?</b>', '[ ... ]', li, flags=S)
                    front = html_text(blanked)
                    if u16len(front) < 25:
                        continue
                    add_card('z', front, ' / '.join(answers), full, anchor)
        if not cards:
            raise BuildError('%s: no flashcards could be cut from this lesson' % dl['path'])
        card_total += len(cards)
        card_sets.append({'dl': dl, 'cards': cards})

    course_ids = sorted({cs['dl']['path'][:cs['dl']['path'].rindex('/')] for cs in card_sets})
    card_json = []
    for course_id in course_ids:
        mine = sorted((cs for cs in card_sets if cs['dl']['path'].startswith(course_id + '/')), key=lambda cs: cs['dl']['n'])
        lesson_json = []
        for ls in mine:
            cj = ['{"i":' + json_str(c['i']) + ',"k":' + json_str(c['k']) + ',"f":' + json_str(c['f']) + ',"b":' + json_str(c['b']) +
                  ',"x":' + json_str(c['x']) + ',"a":' + json_str(c['a']) + '}' for c in ls['cards']]
            lesson_json.append('{"n":' + str(ls['dl']['n']) + ',"t":' + json_str(ls['dl']['title']) + ',"p":' + json_str(ls['dl']['path']) +
                               ',"c":[' + '\n' + ',\n'.join(cj) + '\n' + ']}')
        card_json.append('{"id":' + json_str(mine[0]['dl']['course']) + ',"name":' + json_str(mine[0]['dl']['courseName']) +
                         ',"lessons":[' + '\n' + ',\n'.join(lesson_json) + '\n' + ']}')
    cards_js = ('/* Generated by build.ps1 - do not edit this file. Flashcards cut from the lessons '
                '(i = id, k = kind q/o/s/z, f = front, b = back, x = extra, a = section id). */\n' +
                'window.BM_CARDS={"courses":[' + '\n' + ',\n'.join(card_json) + '\n' + ']};' + '\n')
    cards_path = os.path.join(ROOT, 'assets', 'cards-data.js')
    cards_current = read_text(cards_path) if os.path.isfile(cards_path) else None
    cards_generated = False
    if cards_current != cards_js:
        if check:
            stale.append('assets/cards-data.js')
        else:
            write_text(cards_path, cards_js)
            cards_generated = True
    print('flashcards: %d cards from %d lessons (%d KB)' % (card_total, len(deck_lessons), len(cards_js.encode('utf-8')) // 1024))

    # ---------------------------------------------------------------------------------------
    # Offline support: sw.js
    # ---------------------------------------------------------------------------------------
    sw_generated = False
    sw_template = os.path.join(SRC, 'sw.template.js')
    if os.path.isfile(sw_template):
        keep_ext = ('.html', '.css', '.js', '.svg', '.png', '.woff2', '.webmanifest')
        text_ext = ('.html', '.css', '.js', '.svg', '.webmanifest')
        cache_files = []
        for f in walk_files(ROOT):
            rp = rel_of(f)
            if any(d in '/' + rp for d in skip_dirs):
                continue
            ext = os.path.splitext(f)[1].lower()
            if ext not in keep_ext:
                continue
            if rp in ('sw.js', 'assets/og-card.png'):
                continue
            if not re.fullmatch(r'[A-Za-z0-9_./-]+', rp):
                raise BuildError('%s: file names that are cached for offline use must use only letters, digits and _ . / -' % rp)
            cache_files.append(rp)
        cache_files.sort(key=lambda s: s.encode('utf-16-be'))

        h = hashlib.sha256()
        for p in cache_files:
            with io.open(os.path.join(ROOT, p), 'rb') as f:
                data = f.read()
            if os.path.splitext(p)[1].lower() in text_ext:
                data = data.decode('utf-8').replace('\r\n', '\n').encode('utf-8')
            h.update(p.encode('utf-8') + b'\0' + data)
        version = h.hexdigest()[:12]

        listing = '[\n' + ',\n'.join('  "%s"' % p for p in cache_files) + '\n]'
        sw = read_text(sw_template).replace('{{version}}', version).replace('{{files}}', listing)
        if not sw.endswith('\n'):
            sw += '\n'
        sw_path = os.path.join(ROOT, 'sw.js')
        sw_current = read_text(sw_path) if os.path.isfile(sw_path) else None
        if sw_current != sw:
            if check:
                stale.append('sw.js')
            else:
                write_text(sw_path, sw)
                sw_generated = True
        print('offline cache: %d files, version %s' % (len(cache_files), version))

    if check:
        if stale:
            print('Out of date: %d generated file(s) (of %d pages plus the search index, the flashcard deck and sw.js). Run build.py and commit the result:' % (len(stale), pages))
            for s in stale:
                print('  ' + s)
            return 1
        print('All %d generated pages, the search index, the flashcard deck and sw.js are up to date.' % pages)
        return 0
    note = ''
    if search_generated:
        note += '; search index rewritten'
    if cards_generated:
        note += '; flashcard deck rewritten'
    if sw_generated:
        note += '; sw.js rewritten'
    print('%d pages: %d written, %d already up to date%s.' % (pages, written, unchanged, note))
    return 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Generate the lecture pages, search index, flashcards and sw.js.')
    ap.add_argument('--check', '-c', action='store_true', help='exit 1 if any generated file is out of date')
    args = ap.parse_args()
    try:
        sys.exit(main(args.check))
    except BuildError as e:
        print('build.py failed: %s' % e)
        sys.exit(1)
