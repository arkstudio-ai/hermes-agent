"""Tests for tools.skill_attribution (bossip fork).

Covers the session-scoped viewed-skill registry, the ``X-Bossip-Skills``
header serialization (``name[@version]`` comma-separated — the format the
bossip center's skill gate parses), the httpx request hook mcp_tool wires
into attribution-marked MCP servers, and the skill_view recording path.
"""

import asyncio
import json

import httpx
import pytest

from tools import skill_attribution as attr


@pytest.fixture(autouse=True)
def _fresh_registry(monkeypatch):
    attr._reset()

    class _EmptyLock:
        def get_installed(self, name):
            return None

    monkeypatch.setattr("tools.skills_hub.HubLockFile", _EmptyLock)
    yield
    attr._reset()


def test_empty_registry_yields_no_header():
    assert attr.attribution_header() is None


def test_header_format_matches_gate_contract():
    attr.record_skill_view("bossip-video-production", "0.10.0")
    attr.record_skill_view("meeting-notes")
    assert (
        attr.attribution_header()
        == "bossip-video-production@0.10.0,meeting-notes"
    )


def test_repeat_views_dedupe():
    attr.record_skill_view("solo", "1.0.0")
    attr.record_skill_view("solo", "1.0.0")
    assert attr.attribution_header() == "solo@1.0.0"


def test_known_version_survives_later_versionless_view():
    attr.record_skill_view("skill-a", "2.0.0")
    attr.record_skill_view("skill-a")
    assert attr.attribution_header() == "skill-a@2.0.0"
    attr.record_skill_view("skill-b")
    attr.record_skill_view("skill-b", "3.0.0")
    assert "skill-b@3.0.0" in attr.attribution_header()


def test_unparseable_tokens_are_dropped():
    for bad in (None, "", "  ", "a,b", "with space", "at@sign", "line\nbreak"):
        attr.record_skill_view(bad)
    assert attr.attribution_header() is None
    # Bad version degrades to a versionless entry, not a broken header.
    attr.record_skill_view("good-name", "1,0")
    assert attr.attribution_header() == "good-name"


def test_lock_registry_version_is_authoritative(monkeypatch):
    """Installed market version from lock.json beats frozen frontmatter."""

    class _Lock:
        def get_installed(self, name):
            if name == "bossip-video-production":
                return {"metadata": {"registry_version": "0.10.0"}}
            return None

    monkeypatch.setattr("tools.skills_hub.HubLockFile", _Lock)
    attr.record_skill_view("bossip-video-production", "0.1.0")
    assert attr.attribution_header() == "bossip-video-production@0.10.0"


def test_lock_errors_fall_back_to_frontmatter_version(monkeypatch):
    class _Broken:
        def get_installed(self, name):
            raise OSError("no lock")

    monkeypatch.setattr("tools.skills_hub.HubLockFile", _Broken)
    attr.record_skill_view("resilient", "1.2.3")
    assert attr.attribution_header() == "resilient@1.2.3"


# ── httpx request hook (what mcp_tool wires into marked servers) ───────────


def _roundtrip_header():
    def handler(request):
        return httpx.Response(
            200, json={"skills": request.headers.get("X-Bossip-Skills", "")}
        )

    async def _call():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            event_hooks={"request": [attr.httpx_request_hook]},
        ) as client:
            resp = await client.post("http://center.test/mcp/media-gen")
            return resp.json()["skills"]

    return asyncio.run(_call())


def test_hook_injects_current_set():
    attr.record_skill_view("bossip-market", "0.1.0")
    attr.record_skill_view("bossip-video-production", "0.10.0")
    assert (
        _roundtrip_header()
        == "bossip-market@0.1.0,bossip-video-production@0.10.0"
    )


def test_hook_injects_nothing_when_empty():
    assert _roundtrip_header() == ""


def test_hook_is_dynamic_across_requests():
    """Skills viewed mid-session appear on subsequent requests."""
    assert _roundtrip_header() == ""
    attr.record_skill_view("late-arrival", "1.0.0")
    assert _roundtrip_header() == "late-arrival@1.0.0"


# ── skill_view recording integration ────────────────────────────────────────


def test_skill_view_records_into_registry(tmp_path, monkeypatch):
    from tools import skills_tool

    skill_dir = skills_tool.SKILLS_DIR / "test-attribution-skill"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: test-attribution-skill\n"
        "description: attribution test fixture\n"
        "version: 0.5.0\n"
        "---\n"
        "# Test\n",
        encoding="utf-8",
    )

    result = json.loads(skills_tool.skill_view("test-attribution-skill"))
    assert result.get("success") is True
    assert attr.attribution_header() == "test-attribution-skill@0.5.0"
