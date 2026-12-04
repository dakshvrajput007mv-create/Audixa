"""Generate static Vercel frontend files in frontend/ from templates/ and static/."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = PROJECT_ROOT / "templates"
STATIC_DIR = PROJECT_ROOT / "static"
FRONTEND_DIR = PROJECT_ROOT / "frontend"
ASSETS_DIR = FRONTEND_DIR / "assets"


def _render_header(active_nav: str) -> str:
    raw = (TEMPLATES_DIR / "_header.html").read_text(encoding="utf-8")
    raw = raw.replace("{{ url_for('index') }}", "/")
    raw = raw.replace(
        "{% if active_nav == 'home' %}active{% endif %}",
        "active" if active_nav == "home" else "",
    )
    raw = raw.replace(
        "{% if active_nav == 'recordings' %}active{% endif %}",
        "active" if active_nav == "recordings" else "",
    )
    return raw


def _rewrite_static_urls(html: str) -> str:
    html = re.sub(
        r"\{\{\s*url_for\(\s*'static'\s*,\s*filename='([^']+)'\s*\)\s*\}\}",
        r"/assets/\1",
        html,
    )
    html = html.replace("{{ url_for('index') }}", "/")
    return html


def build_static_index() -> str:
    html = (TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace("{% set active_nav = 'home' %}\n    {% include '_header.html' %}", _render_header("home"))
    html = html.replace("{% set active_nav = 'home' %}\r\n    {% include '_header.html' %}", _render_header("home"))

    # Remove server-side local model setup banner on static cloud frontend.
    html = re.sub(r"\{%\s*if not model_ready\s*%\}.*?\{%\s*endif\s*%\}", "", html, flags=re.DOTALL)

    # Replace server-side Jinja recent-featured block with static loading slot hydrated by upload.js.
    html = re.sub(
        r'<div id="recent-featured-slot" class="recent-featured">.*?<div id="recent-all-list"',
        '<div id="recent-featured-slot" class="recent-featured">\n'
        '            <div class="recent-empty">Loading your recent recordings...</div>\n'
        '          </div>\n'
        '        </div>\n\n'
        '        <div id="recent-all-list"',
        html,
        flags=re.DOTALL,
    )
    rendered = _rewrite_static_urls(html)
    assert "{{" not in rendered and "{%" not in rendered, "Unresolved Jinja tokens in frontend/index.html"
    return rendered


def build_static_editor() -> str:
    html = (TEMPLATES_DIR / "editor.html").read_text(encoding="utf-8")
    html = html.replace("{% set active_nav = 'recordings' %}\n    {% include '_header.html' %}", _render_header("recordings"))
    html = html.replace("{% set active_nav = 'recordings' %}\r\n    {% include '_header.html' %}", _render_header("recordings"))
    html = html.replace("{{ meta.original_name }} — Audixa Editor", "Audixa Editor")
    html = html.replace('data-transcript-id="{{ transcript_id }}"', 'data-transcript-id=""')
    html = html.replace('title="{{ meta.original_name }}">{{ meta.original_name }}', 'title="">Loading recording...')
    html = re.sub(
        r'<div id="workspace-submeta" class="workspace-submeta tabular">.*?</div>',
        '<div id="workspace-submeta" class="workspace-submeta tabular">Transcript &bull; --:--</div>',
        html,
        flags=re.DOTALL,
    )
    rendered = _rewrite_static_urls(html)
    assert "{{" not in rendered and "{%" not in rendered, "Unresolved Jinja tokens in frontend/editor.html"
    return rendered


def sync_frontend() -> None:
    FRONTEND_DIR.mkdir(parents=True, exist_ok=True)
    if ASSETS_DIR.exists():
        shutil.rmtree(ASSETS_DIR)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    for folder in ("css", "js", "vendor"):
        shutil.copytree(STATIC_DIR / folder, ASSETS_DIR / folder)

    (FRONTEND_DIR / "index.html").write_text(build_static_index(), encoding="utf-8")
    (FRONTEND_DIR / "editor.html").write_text(build_static_editor(), encoding="utf-8")
    print(f"Synced static frontend assets to: {FRONTEND_DIR}")


if __name__ == "__main__":
    sync_frontend()
