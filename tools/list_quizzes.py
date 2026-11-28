#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Linux/macOS/Windows port of tools/list-quizzes.ps1 (Python 3.8+, standard library only).

Lists every quiz question on the site with its marked answer and explanation, plus mechanical red flags,
so the answers can be re-checked against the lesson text and the transcript (see the quiz-answer-check skill).
It only READS files; it reads the published pages, not src/.

  python3 tools/list_quizzes.py                                   whole site
  python3 tools/list_quizzes.py --path hadith-sciences/nazm-almuaeen
  python3 tools/list_quizzes.py --path hadith-sciences/nazm-almuaeen/lecture2.html
  python3 tools/list_quizzes.py --summary                         only the per-page counts and red flags
"""
import argparse
import html as _html
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = re.S


def clean(h):
    t = re.sub(r'<[^>]*>', ' ', h)
    t = _html.unescape(t)
    return re.sub(r'\s+', ' ', t).strip()


def rel_of(full):
    return os.path.relpath(full, ROOT).replace(os.sep, '/')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--path', '-p', default='.')
    ap.add_argument('--summary', '-s', action='store_true')
    args = ap.parse_args()

    target = args.path if os.path.isabs(args.path) else os.path.join(ROOT, args.path)
    if not os.path.exists(target):
        print('Path not found: %s' % args.path)
        return 1
    skip = ('/.git/', '/.github/', '/.claude/', '/src/', '/tools/', '/node_modules/', '/refs/')
    if os.path.isfile(target):
        files = [target]
    else:
        files = []
        for d, _, fs in os.walk(target):
            for f in fs:
                if f.endswith('.html'):
                    files.append(os.path.join(d, f))
    files = sorted(f for f in files if not any(s in '/' + rel_of(f) for s in skip))

    total_q = total_open = total_flags = 0
    position_totals = [0] * 6
    longest_total = pages_with_quiz = 0
    out = []

    for f in files:
        rel = rel_of(f)
        with io.open(f, 'rb') as fh:
            html = fh.read().decode('utf-8')
        html = re.sub(r'<!--.*?-->', '', html, flags=S)
        questions = list(re.finditer(r'<div class="mcq">(.*?)</div>\s*(?=<div class="mcq">|<button\b|</form>)', html, S))
        if not questions:
            qa = re.search(r'<div class="quiz"[^>]*>(.*?)</div>', html, S)
            if not qa:
                continue
            pairs = list(re.finditer(r'<details[^>]*>\s*<summary>(.*?)</summary>(.*?)</details>', qa.group(1), S))
            if not pairs:
                continue
            pages_with_quiz += 1
            total_open += len(pairs)
            out.append('=== %s (%d open questions, answer shown on click) ===' % (rel, len(pairs)))
            for k, pm in enumerate(pairs, 1):
                a = clean(pm.group(2))
                if not args.summary:
                    out.append('Q%d. %s' % (k, clean(pm.group(1))))
                    out.append('  Answer: %s' % a)
                    out.append('')
                if len(a) < 5:
                    total_flags += 1
                    out.append('  FLAG: Q%d has no real answer text' % k)
            out.append('')
            continue
        pages_with_quiz += 1

        lines, flags = [], []
        positions = [0] * 6
        longest = 0
        for qn, qm in enumerate(questions, 1):
            block = qm.group(1)
            q_text = ''
            q = re.search(r'<p class="q">(.*?)</p>', block, S)
            if q:
                q_text = clean(q.group(1))
            else:
                flags.append('Q%d has no question text (<p class="q">)' % qn)
            opts = []
            for om in re.finditer(r'<label class="opt( ok)?"[^>]*>(.*?)</label>', block, S):
                t = re.search(r'<span class="t">(.*?)</span>', om.group(2), S)
                text = clean(t.group(1)) if t else clean(om.group(2))
                opts.append({'text': text, 'ok': om.group(1) is not None and om.group(1) != ''})
            exp = ''
            e = re.search(r'<p class="exp">(.*?)</p>', block, S)
            if e:
                exp = clean(e.group(1))
            else:
                flags.append('Q%d has no explanation' % qn)

            ok_idx = [i + 1 for i, o in enumerate(opts) if o['ok']]
            if len(ok_idx) != 1:
                flags.append('Q%d has %d options marked correct (needs exactly 1)' % (qn, len(ok_idx)))
            if len(opts) < 3:
                flags.append('Q%d has only %d options' % (qn, len(opts)))
            texts = [o['text'] for o in opts]
            if len(set(texts)) != len(texts):
                flags.append('Q%d has two identical options' % qn)
            if len(ok_idx) == 1:
                ok_text = opts[ok_idx[0] - 1]['text']
                positions[min(ok_idx[0], 5)] += 1
                max_len = max(len(t) for t in texts)
                if len(ok_text) == max_len and sum(1 for t in texts if len(t) == max_len) == 1:
                    longest += 1
                if exp != '' and len(ok_text) > 12:
                    for i, o in enumerate(opts):
                        if i != ok_idx[0] - 1 and ok_text in o['text']:
                            flags.append('Q%d option %d contains the whole text of the marked answer' % (qn, i + 1))
            lines.append('Q%d. %s' % (qn, q_text))
            for i, o in enumerate(opts):
                tag = '[CORRECT]' if o['ok'] else '   '
                lines.append('  %d) %s %s' % (i + 1, tag, o['text']))
            lines.append('  Explanation: %s' % exp)
            lines.append('')

        total = len(questions)
        total_q += total
        total_flags += len(flags)
        longest_total += longest
        for i in range(1, 6):
            position_totals[i] += positions[i]
        out.append('=== %s (%d questions) ===' % (rel, total))
        if not args.summary:
            out.extend(lines)
        out.append('  marked answer position: 1st=%d 2nd=%d 3rd=%d 4th=%d   longest option is the answer: %d of %d' %
                   (positions[1], positions[2], positions[3], positions[4], longest, total))
        for fl in flags:
            out.append('  FLAG: %s' % fl)
        out.append('')

    out.append('=== TOTAL: %d multiple-choice and %d open questions on %d pages ===' % (total_q, total_open, pages_with_quiz))
    out.append('  marked answer position overall: 1st=%d 2nd=%d 3rd=%d 4th=%d' % tuple(position_totals[1:5]))
    if total_q > 0:
        out.append('  the longest option is the marked answer in %d of %d questions (%d%%)' % (longest_total, total_q, int(100 * longest_total / total_q)))
    out.append('  mechanical red flags: %d' % total_flags)
    out.append('  (A passing run only means the quizzes are well-formed. Whether each marked answer is TRUE still has to be checked against the lesson and the transcript.)')
    sys.stdout.buffer.write(('\n'.join(out) + '\n').encode('utf-8'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
