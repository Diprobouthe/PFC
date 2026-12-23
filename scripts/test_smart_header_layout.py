#!/usr/bin/env python3
"""Offline Chromium geometry regression using the real shared header and CSS.

The fixture supplies only Bootstrap's mobile navbar/container geometry and
omits the collapsed menu contents. No server, player data or CDN is required.
Run from the repository root with Playwright and Chromium/Chrome installed.
"""
import os
import re
import shutil
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
WIDTHS = (320, 360, 375, 390, 412, 480, 576, 768, 991)
BOOTSTRAP_GEOMETRY = """
* { box-sizing: border-box; }
body { margin: 0; }
.navbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; }
.container { width: 100%; margin-right: auto; margin-left: auto; }
@media (min-width: 576px) { .container { max-width: 540px; } }
@media (min-width: 768px) { .container { max-width: 720px; } }
.collapse:not(.show) { display: none; }
"""


def fixture(app_mode, has_bottom_nav):
    source = (ROOT / "templates/base.html").read_text()
    start = source.index("<style>", source.index("<!-- Navigation -->"))
    end = source.index("</style>", start) + len("</style>")
    header_css = source[start:end]
    start = source.index('<nav class="pfc-navbar')
    end = source.index('<div class="collapse navbar-collapse"', start)
    header = re.sub(r"{%.*?%}", "", source[start:end])
    header += '<div class="collapse navbar-collapse" id="navbarNav"></div></div></nav>'
    styles = (ROOT / "static/css/styles.css").read_text()
    navigation = (ROOT / "static/css/pwa_navigation.css").read_text()
    return (
        '<!doctype html><html class="' + ("pfc-app-mode" if app_mode else "") +
        '"><head><meta name="viewport" content="width=device-width, initial-scale=1">'
        '<style>' + BOOTSTRAP_GEOMETRY + styles + navigation + '</style>' +
        header_css + '</head><body class="' +
        ("pfc-has-bottom-nav" if has_bottom_nav else "") + '">' +
        header + '<main style="height:1200px"></main></body></html>'
    )


def measure(page, width, mode):
    rects = page.evaluate("""() => {
        const rect = selector => {
            const r = document.querySelector(selector).getBoundingClientRect();
            return {left:r.left, right:r.right, top:r.top, width:r.width};
        };
        return {
            viewport: document.documentElement.clientWidth,
            ball: rect('#pfc-smart-cta'),
            left: rect('.pfc-left-group'),
            right: rect('.pfc-actions'),
            invite: getComputedStyle(document.querySelector('.pfc-invite-wrap')).display
        };
    }""")
    ball = rects["ball"]
    offset = ball["left"] + ball["width"] / 2 - rects["viewport"] / 2
    assert abs(offset) <= 0.5, (width, mode, offset, rects)
    assert rects["left"]["right"] <= ball["left"], (width, mode, rects)
    assert ball["right"] <= rects["right"]["left"], (width, mode, rects)
    return offset


def main():
    executable = (os.environ.get("CHROMIUM_PATH") or shutil.which("google-chrome")
                  or shutil.which("chromium") or shutil.which("chromium-browser"))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={"width": 390, "height": 800})
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 800})
            for app_mode, has_nav in ((False, False), (True, False), (True, True)):
                mode = (app_mode, has_nav)
                page.set_content(fixture(*mode))
                page.mouse.move(0, 0)
                offset = measure(page, width, mode)
                assert page.locator(".pfc-invite-wrap").is_visible() == (not (app_mode and has_nav))
                assert abs(page.locator("#pfc-smart-cta").bounding_box()["y"] - 12) <= 0.5
                page.locator("#pfc-smart-cta").hover()
                page.wait_for_timeout(180)
                measure(page, width, mode)
                page.mouse.down()
                page.wait_for_timeout(180)
                measure(page, width, mode)
                page.mouse.move(0, 200)
                page.mouse.up()
                print(f"{width}px app={app_mode} bottom_nav={has_nav}: offset={offset:.2f}px")
        browser.close()


if __name__ == "__main__":
    main()
