"""Session-scoped skill attribution registry (bossip fork).

Records which skills the agent has loaded via ``skill_view`` (including
``--skills`` preloading, which routes through the same function) during this
process, and serializes the set as the ``X-Bossip-Skills`` header value —
``name[@version]``, comma-separated — matching what the bossip center's
skill gate parses (``skill-gate.interceptor.ts``).

``tools.mcp_tool`` injects the header via an httpx request hook, but ONLY
into MCP servers whose config entry is explicitly marked
``skill_attribution: true`` (the bossip center's own servers). The set is
never sent to any other server, and an empty set injects nothing.

The registry is additive for the process lifetime: a skill viewed earlier
in the session legitimately attributes later MCP calls, and the hook reads
the current set on every request so views made mid-session appear on
subsequent calls.
"""

import logging
import threading
from typing import Dict, Optional

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
# name -> version (or None when unknown); insertion-ordered by first view.
_VIEWED: Dict[str, Optional[str]] = {}

# Header values must stay parseable as ``name[@version],name[@version],...``.
_FORBIDDEN = (",", "@", "\r", "\n")


def _clean_token(value) -> Optional[str]:
    if not isinstance(value, str):
        return None
    token = value.strip()
    if not token or any(ch in token for ch in _FORBIDDEN) or " " in token:
        return None
    return token


def _lock_registry_version(name: str) -> Optional[str]:
    """Installed market version from lock.json provenance, if any.

    The registry version stamped by the bossip sync (or a well-known
    install) is authoritative over the frontmatter ``version`` field,
    which is frozen at skill-creation time by the bossip standard.
    """
    try:
        from tools.skills_hub import HubLockFile

        rec = HubLockFile().get_installed(name)
        if isinstance(rec, dict):
            meta = rec.get("metadata")
            if isinstance(meta, dict):
                return _clean_token(meta.get("registry_version"))
    except Exception:
        logger.debug("lock version lookup failed for %s", name, exc_info=True)
    return None


def record_skill_view(name: str, version=None) -> None:
    """Record that the agent loaded *name* this session. Never raises."""
    try:
        clean_name = _clean_token(name)
        if clean_name is None:
            return
        resolved = _lock_registry_version(clean_name) or _clean_token(version)
        with _LOCK:
            # Keep a known version over a later None (e.g. a follow-up
            # file_path view that didn't carry frontmatter).
            if resolved is not None or clean_name not in _VIEWED:
                _VIEWED[clean_name] = resolved
    except Exception:
        logger.debug("record_skill_view failed for %r", name, exc_info=True)


def attribution_header() -> Optional[str]:
    """Current ``X-Bossip-Skills`` value, or None when nothing was viewed."""
    with _LOCK:
        items = sorted(_VIEWED.items())
    if not items:
        return None
    return ",".join(f"{n}@{v}" if v else n for n, v in items)


async def httpx_request_hook(request) -> None:
    """httpx request event hook injecting the ``X-Bossip-Skills`` header.

    Wired by ``tools.mcp_tool`` into clients of MCP servers marked
    ``skill_attribution: true`` only. Fail-open: an error here must never
    break the MCP request, and an empty set injects nothing.
    """
    try:
        value = attribution_header()
        if value:
            request.headers["X-Bossip-Skills"] = value
    except Exception:
        logger.debug("attribution request hook failed", exc_info=True)


def _reset() -> None:
    """Test hook — drop all recorded views."""
    with _LOCK:
        _VIEWED.clear()
