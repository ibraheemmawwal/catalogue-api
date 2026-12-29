"""The "Who says?" page.

Static files and one substitution. Everything the page shows comes from
``/mcp/page`` or from an example recorded beforehand, so opening the page costs
no database connection: a visitor who only looks, or a crawler, never wakes a
suspended database.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from api.deps import StateDep

STATIC = Path(__file__).resolve().parent.parent / "page" / "static"

# The Android app is reached over a WebSocket on the phone's own loopback, on
# one of these ports. Listed one by one because a wildcard would let the page
# reach every other service on that phone.
_LOCAL_APP = " ".join(f"ws://127.0.0.1:{port}" for port in range(47760, 47770))

CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'none'",
        "script-src 'self' https://cdn.jsdelivr.net/npm/@tensorpass/",
        # The chat writes its own styles into the page and its shadow root.
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        f"connect-src 'self' https://openrouter.ai https://plan.tensorpass.app {_LOCAL_APP}",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    )
)

router = APIRouter()

_INDEX = (STATIC / "index.html").read_text(encoding="utf-8")


@router.get("/", include_in_schema=False)
async def index(state: StateDep) -> HTMLResponse:
    """The page, carrying this deployment's public site key."""
    # Safe to write into an attribute because Settings only accepts a key made
    # of letters, digits, hyphens and underscores.
    html = _INDEX.replace("{{site_key}}", state.settings.tensorpass_site_key)
    return HTMLResponse(
        html,
        headers={
            "Content-Security-Policy": CONTENT_SECURITY_POLICY,
            "Referrer-Policy": "strict-origin-when-cross-origin",
            "X-Content-Type-Options": "nosniff",
        },
    )
