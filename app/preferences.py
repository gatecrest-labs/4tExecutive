"""View-preference cookies (theme, Trend Board filters, ADOM filter).

A preference cookie only ever holds a value the app itself knows: the route
resolves the request's value against its allow-list first and then stores the
allow-list's own copy of it, never the raw query-string or form text. A value
the app does not recognise clears the cookie instead, which is what an
unknown value already did on the next page load.

The cookies are read only by the server (templates and route handlers), so
they are ``HttpOnly``; ``Secure`` follows the session cookie's setting
(``COOKIE_SECURE`` / TLS auto-detection in ``app/__init__.py``).
"""

from __future__ import annotations

from collections.abc import Iterable

from flask import current_app

PREFERENCE_MAX_AGE = 60 * 60 * 24 * 365


def pick_allowed(value: str | None, allowed: Iterable[str]) -> str | None:
    """Return the allow-list's own copy of ``value``, or None if it isn't listed."""
    if not value:
        return None
    for candidate in allowed:
        if candidate == value:
            return candidate
    return None


def set_preference_cookie(response, name: str, value: str) -> None:
    response.set_cookie(
        name,
        value,
        max_age=PREFERENCE_MAX_AGE,
        samesite="Lax",
        httponly=True,
        secure=bool(current_app.config.get("SESSION_COOKIE_SECURE", False)),
    )


def update_preference_cookie(response, name: str, value: str | None) -> None:
    """Store an already-validated ``value``, or clear the cookie when it's None."""
    if value is None:
        response.delete_cookie(name, samesite="Lax", httponly=True)
    else:
        set_preference_cookie(response, name, value)
