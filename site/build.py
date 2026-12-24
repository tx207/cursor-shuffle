"""Build the website into ``site/dist`` (standard library only).

    python site/build.py
    python -m http.server -d site/dist 8000
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
from pathlib import Path

from content import EN, REPO, VI

HERE = Path(__file__).resolve().parent
DIST = HERE / "dist"
BASE_URL = "https://tx207.github.io/cursor-shuffle/"
VERSION_FILE = HERE.parent / "cursor_shuffle" / "__init__.py"
# Keep one source icon for both the application packages and the website.
APP_ICON = (
    HERE.parent
    / "data"
    / "icons"
    / "hicolor"
    / "scalable"
    / "apps"
    / "io.github.tx207.cursor-shuffle.svg"
)
ROLES = ["default", "help", "progress", "wait", "crosshair", "text", "pencil", "not-allowed",
         "size_ver", "size_hor", "size_fdiag", "size_bdiag", "fleur", "up-arrow", "pointer"]
# Floating cursors in the hero: role, width, left, top, stacking, float delay.
HERO = [("not-allowed", 35, 64, 1, 1, -2), ("fleur", 27, 35, -7, 1, -4), ("default", 78, 9, 9, 3, 0),
        ("pencil", 34, 71, 38, 2, -5), ("wait", 37, 3, 60, 4, -3), ("pointer", 43, 49, 58, 4, -1)]
LOOKS = ["light", "dark", "corporate", "retro"]


def fragments(c: dict, root: str) -> dict[str, str]:
    """Render the repeated parts of the page."""
    lang = c["lang"]
    looks = list(zip(LOOKS, c["looks"]))
    return {
        "hero_images": "\n".join(
            f'<img src="{root}assets/cursors/cherry-{role}.webp" data-hero="{role}" width="520" height="520" alt="" '
            f'style="--w:{w}%;--x:{x}%;--y:{y}%;--z:{z};--d:{d}s">' for role, w, x, y, z, d in HERO),
        "tiles": "\n".join(
            f'<li><button type="button" class="tile" data-role="{role}" aria-pressed="false">'
            f'<i class="sprite" aria-hidden="true"></i><span>{name}</span></button></li>'
            for role, name in zip(ROLES, c["roles"], strict=True)),
        "trigger_rows": "\n".join(
            f"<div><dt>{name}</dt><dd>{text}</dd></div>" for name, text in c["triggers"]),
        "look_inputs": "\n".join(
            f'<label><input type="radio" name="look" value="{key}"{" checked" if key == "light" else ""}>'
            f"<span>{name}</span></label>" for key, name in looks),
        "look_images": "\n".join(
            f'<img class="look-{key}" src="{root}assets/img/app-{lang}-{key}.webp" width="1920" height="1200" '
            f'loading="lazy" decoding="async" alt="{html.escape(c["look_alt"].format(name=name))}">'
            for key, name in looks),
        "compat_rows": "\n".join(
            f'<tr><th scope="row">{name}</th><td data-os="Windows">{win}</td><td data-os="Linux">{linux}</td></tr>'
            for name, win, linux in c["compat"]),
        "file_rows": "\n".join(
            f'<li><div><h3>{os} <span>{kind}</span></h3><p>{note}</p></div>'
            f'<a class="btn" data-file="{key}" href="{REPO}/releases/latest" data-fallback="{c["dl_fallback"]}" '
            f'aria-label="{c["dl_button"]}: {os} {kind}">{c["dl_button"]}<small></small></a></li>'
            for key, os, kind, note in c["files"]),
        "faq_rows": "\n".join(
            f"<details><summary>{q}</summary><p>{a}</p></details>" for q, a in c["faq"]),
        "js_strings": json.dumps(
            {k: c[k] for k in ("cta_for", "cursor_off", "cursor_on", "copy", "copied",
                               "pinned", "pin_hint", "dl_fallback")},
            ensure_ascii=False),
        "json_ld": json.dumps({
            "@context": "https://schema.org", "@type": "SoftwareApplication",
            "name": "Cursor Shuffle", "description": c["description"], "url": page_url(lang),
            "applicationCategory": "UtilitiesApplication", "operatingSystem": "Windows, Linux",
            "license": "https://spdx.org/licenses/GPL-3.0-only.html",
            "downloadUrl": f"{REPO}/releases/latest",
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        }, ensure_ascii=False),
    }


def page_url(lang: str) -> str:
    return BASE_URL + ("" if lang == "en" else f"{lang}/")


def appimage_name() -> str:
    """The AppImage file the current release publishes, named as the build script names it.

    ``cursor_shuffle/__init__.py`` owns the version; the copy renames itself once the
    release API answers, so this only has to be right until the fetch resolves.
    """
    source = VERSION_FILE.read_text(encoding="utf-8")
    found = dict(re.findall(r'(_RELEASE_VERSION|_FALLBACK_VERSION) = "([^"]*)"', source))
    version = found.get("_RELEASE_VERSION") or found["_FALLBACK_VERSION"]
    return f"Cursor_Shuffle-{version.lstrip('v')}-x86_64.AppImage"


def digest(*files: Path) -> str:
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()[:10]


def asset_path(name: str) -> Path:
    """Resolve an asset, including the app icon stored with the packages."""
    return APP_ICON if name == "icon.svg" else HERE / "assets" / name


def stamp(page: str) -> str:
    """Add a content hash to asset links, so new HTML never meets cached old files.

    Fonts are left alone: their preload link must match the URL in the stylesheet.
    """
    return re.sub(
        r'((?:src|href)="(?:\.\./)?assets/)((?!fonts/)[^"?]+)"',
        lambda m: f'{m[1]}{m[2]}?v={digest(asset_path(m[2]))}"', page)


def render(template: str, c: dict) -> str:
    root = "" if c["lang"] == "en" else "../"
    values = {k: v for k, v in c.items() if isinstance(v, str)}
    values |= fragments(c, root)
    values |= {
        "sprite_version": digest(*sorted((HERE / "assets" / "cursors").glob("*.webp"))),
        "root": root, "repo": REPO, "base_url": BASE_URL, "url": page_url(c["lang"]),
        "other_href": "vi/" if c["lang"] == "en" else "../",
        "appimage": appimage_name(),
    }
    # A missing key raises KeyError, so an untranslated string fails the build.
    return stamp(re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], template))


def main() -> None:
    if EN.keys() != VI.keys():
        raise SystemExit(f"Untranslated keys: {EN.keys() ^ VI.keys()}")
    shutil.rmtree(DIST, ignore_errors=True)
    shutil.copytree(HERE / "assets", DIST / "assets")
    shutil.copy2(APP_ICON, DIST / "assets" / "icon.svg")
    template = (HERE / "template.html").read_text(encoding="utf-8")
    for content in (EN, VI):
        folder = DIST if content["lang"] == "en" else DIST / content["lang"]
        folder.mkdir(exist_ok=True)
        (folder / "index.html").write_text(render(template, content), encoding="utf-8")
    urls = "".join(f"<url><loc>{page_url(lang)}</loc></url>" for lang in ("en", "vi"))
    (DIST / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n', encoding="utf-8")
    print(f"Built {DIST}")


if __name__ == "__main__":
    main()
