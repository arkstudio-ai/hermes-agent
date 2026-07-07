"""Tests for the bossip market-provenance guard in tools.skill_manager_tool.

The guard refuses agent mutations (edit/patch/delete/write_file/remove_file)
of skills whose lock.json provenance marks them as managed by the bossip
market sync. Semantics mirror ``isManagedRecord`` in bossip's
``desktop-skills-sync.util.ts``:

* ``metadata.managed_by == "bossip-sync"``, or
* ``source == "well-known"`` and the identifier points at this center's
  ``/.well-known/skills`` registry (center resolved via BOSSIP_BASE_URL).

Everything else — user/agent-created skills, other hub sources, unreadable
lock files — passes through untouched (fail-open, same discipline as the
upstream ``_pinned_guard``).
"""

import json

import pytest

from tools import skill_manager_tool as smt
from tools.skill_manager_tool import (
    _is_market_managed_record,
    _market_managed_guard,
    skill_manage,
)

CENTER = "https://center.bossip.example"
BASE = f"{CENTER}/.well-known/skills"


def _managed_record(**overrides):
    rec = {
        "source": "well-known",
        "identifier": f"well-known:{BASE}/bossip-video-production",
        "trust_level": "community",
        "scan_verdict": "safe",
        "metadata": {"managed_by": "bossip-sync", "registry_version": "0.10.0"},
    }
    rec.update(overrides)
    return rec


class _FakeLock:
    """Stands in for tools.skills_hub.HubLockFile."""

    records = {}
    raises = False

    def get_installed(self, name):
        if self.raises:
            raise OSError("boom")
        return self.records.get(name)


@pytest.fixture(autouse=True)
def _fake_lock(monkeypatch):
    _FakeLock.records = {}
    _FakeLock.raises = False
    monkeypatch.setattr("tools.skills_hub.HubLockFile", _FakeLock)
    monkeypatch.delenv("BOSSIP_BASE_URL", raising=False)
    yield


# ── _is_market_managed_record semantics (parity with isManagedRecord) ──────


def test_managed_by_metadata_wins_without_center_url():
    rec = _managed_record(source="github", identifier="github:whatever")
    assert _is_market_managed_record(rec, "") is True


def test_well_known_identifier_pointing_at_center():
    rec = _managed_record(metadata={})
    assert _is_market_managed_record(rec, CENTER) is True


def test_well_known_from_other_center_is_not_managed():
    rec = _managed_record(
        metadata={},
        identifier="well-known:https://other.example/.well-known/skills/foo",
    )
    assert _is_market_managed_record(rec, CENTER) is False


def test_well_known_without_center_url_is_not_managed():
    """No BOSSIP_BASE_URL → cannot claim a well-known install as ours."""
    rec = _managed_record(metadata={})
    assert _is_market_managed_record(rec, "") is False


def test_other_sources_are_not_managed():
    rec = _managed_record(source="github", metadata={})
    assert _is_market_managed_record(rec, CENTER) is False


def test_malformed_record_is_not_managed():
    assert _is_market_managed_record("not-a-dict", CENTER) is False
    assert _is_market_managed_record(None, CENTER) is False
    assert _is_market_managed_record({"metadata": "oops"}, CENTER) is False


# ── _market_managed_guard ───────────────────────────────────────────────────


def test_guard_refuses_managed_skill():
    _FakeLock.records["bossip-video-production"] = _managed_record()
    msg = _market_managed_guard("bossip-video-production")
    assert msg is not None
    assert "bossip 市场" in msg
    assert "保鲜同步" in msg


def test_guard_uses_bossip_base_url_for_well_known(monkeypatch):
    _FakeLock.records["some-skill"] = _managed_record(metadata={})
    assert _market_managed_guard("some-skill") is None  # no center configured
    monkeypatch.setenv("BOSSIP_BASE_URL", CENTER + "/")  # trailing slash ok
    assert _market_managed_guard("some-skill") is not None


def test_guard_ignores_unmanaged_and_uninstalled():
    _FakeLock.records["github-skill"] = _managed_record(
        source="github", metadata={}
    )
    assert _market_managed_guard("github-skill") is None
    assert _market_managed_guard("never-installed") is None


def test_guard_fails_open_on_lock_errors():
    _FakeLock.raises = True
    assert _market_managed_guard("anything") is None


# ── skill_manage dispatch integration ──────────────────────────────────────


def _manage(action, **kwargs):
    return json.loads(skill_manage(action=action, **kwargs))


def test_mutating_actions_are_refused_on_managed_skill():
    _FakeLock.records["bossip-video-production"] = _managed_record()
    for action, kwargs in [
        ("edit", {"content": "---\nname: x\ndescription: y\n---\nbody"}),
        ("patch", {"old_string": "a", "new_string": "b"}),
        ("delete", {}),
        ("write_file", {"file_path": "references/x.md", "file_content": "hi"}),
        ("remove_file", {"file_path": "references/x.md"}),
    ]:
        result = _manage(action, name="bossip-video-production", **kwargs)
        assert result["success"] is False, action
        assert "bossip 市场" in result["error"], action


def test_unmanaged_skill_passes_the_guard():
    """Guard lets the action through — it then fails on 'not found', which
    proves refusal did not come from the market guard."""
    result = _manage(
        "patch", name="my-own-skill", old_string="a", new_string="b"
    )
    assert result["success"] is False
    assert "bossip 市场" not in result["error"]


def test_create_is_not_market_guarded():
    """Creating a brand-new name never hits the market guard (collisions are
    _create_skill's job)."""
    _FakeLock.records["fresh-skill"] = _managed_record()
    result = _manage(
        "create",
        name="fresh-skill",
        content="---\nname: fresh-skill\ndescription: test skill\n---\nbody",
    )
    # Whatever _create_skill decides, the market guard must not be the actor.
    if result["success"] is False:
        assert "bossip 市场" not in result["error"]
