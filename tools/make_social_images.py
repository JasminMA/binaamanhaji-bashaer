#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Share-preview images generator (needs Pillow and a Chromium browser).

Regenerates the share-preview images from their sources:
  assets/og-card.png          (1200x630)  from src/social/card.html
  assets/apple-touch-icon.png (180x180), icon-192.png, icon-512.png   from assets/favicon.svg

Needs a Chromium-based browser (used headless to render) and Pillow (pip install pillow):
  Ubuntu:  sudo apt install chromium-browser   (or google-chrome / chromium on PATH, or set CHROME=/path/to/chrome)
Run only when the look changes:
  python3 tools/make_social_images.py [--out-dir DIR]     (default DIR = assets/)
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find_browser():
    env = os.environ.get('CHROME')
    if env and os.path.exists(env):
        return env
    for name in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'microsoft-edge', 'msedge', 'chrome'):
        p = shutil.which(name)
        if p:
            return p
    for p in ('/opt/pw-browsers/chromium/chrome-linux/chrome',
              r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
              r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
              '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'):
        if os.path.exists(p):
            return p
    raise SystemExit('No Chromium-based browser found. Install one or set CHROME=/path/to/chrome.')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out-dir', default=os.path.join(ROOT, 'assets'))
    args = ap.parse_args()
    try:
        from PIL import Image
    except ImportError:
        raise SystemExit('Pillow is required: pip install pillow')
    browser = find_browser()
    tmp = tempfile.mkdtemp(prefix='social-')
    os.makedirs(args.out_dir, exist_ok=True)

    def render_crop(html_path, win_w, win_h, w, h, out_png):
        shot = os.path.join(tmp, 'shot-%d.png' % len(os.listdir(tmp)))
        uri = 'file://' + os.path.abspath(html_path).replace(os.sep, '/')
        if not uri.startswith('file:///'):
            uri = uri.replace('file://', 'file:///', 1)
        cmd = [browser, '--headless=new', '--disable-gpu', '--no-sandbox', '--hide-scrollbars', '--virtual-time-budget=8000',
               '--window-size=%d,%d' % (win_w, win_h), '--screenshot=' + shot, uri]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        img = Image.open(shot).convert('RGBA')
        img.crop((0, 0, w, h)).save(out_png, 'PNG')
        print('wrote %s (%d x %d)' % (out_png, w, h))

    try:
        # 1. share card
        render_crop(os.path.join(ROOT, 'src', 'social', 'card.html'), 1300, 800, 1200, 630, os.path.join(args.out_dir, 'og-card.png'))
        # 2. app icons: the favicon on a full-bleed square (iOS rounds the corners itself)
        with open(os.path.join(ROOT, 'assets', 'favicon.svg'), 'r', encoding='utf-8') as f:
            svg_source = f.read()
        for size, name in ((180, 'apple-touch-icon.png'), (192, 'icon-192.png'), (512, 'icon-512.png')):
            svg = svg_source.replace('rx="14"', 'rx="0"').replace('<svg ', '<svg width="%d" height="%d" style="display:block" ' % (size, size))
            icon_html = os.path.join(tmp, 'icon%d.html' % size)
            with open(icon_html, 'w', encoding='utf-8', newline='') as f:
                f.write("<!doctype html><meta charset=utf-8><body style='margin:0;background:#0F2A2E'>%s</body>" % svg)
            render_crop(icon_html, size + 420, size + 420, size, size, os.path.join(args.out_dir, name))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
