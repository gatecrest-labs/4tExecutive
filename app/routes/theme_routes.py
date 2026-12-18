"""Light/dark theme toggle, persisted as a cookie so the server renders the
correct data-theme attribute on the very first response — no client-side
flash of the wrong theme."""

from __future__ import annotations

from urllib.parse import urlsplit

from flask import Blueprint, redirect, request

from app.preferences import set_preference_cookie

bp = Blueprint("theme", __name__)

VALID_THEMES = ("light", "dark")
DEFAULT_THEME = "light"


def _safe_next_path(destination: str | None) -> str:
    """Return a path on this site to send the browser back to, or "/".

    The theme forms post ``next`` as the current page's path. Anything else is
    refused: absolute URLs, protocol-relative ``//host`` and ``/\\host``
    (browsers treat a backslash like a slash), control characters, and
    anything that isn't a path starting with "/". The result is rebuilt from
    the parsed path and query, with exactly one leading "/", so it can only
    ever point at this site.
    """
    if not destination:
        return "/"
    if "\\" in destination or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in destination):
        return "/"
    if not destination.startswith("/") or destination.startswith("//"):
        return "/"
    parts = urlsplit(destination)
    if parts.scheme or parts.netloc:
        return "/"
    rest = parts.path.lstrip("/")
    if parts.query:
        rest = f"{rest}?{parts.query}"
    return "/" + rest


@bp.route("/theme", methods=["POST"])
def set_theme():
    requested = request.form.get("theme")
    theme = next((t for t in VALID_THEMES if t == requested), DEFAULT_THEME)
    response = redirect(_safe_next_path(request.form.get("next")))
    set_preference_cookie(response, "theme", theme)
    return response
