"""Tests for the ``gui`` / ``browser`` environment tags in agent.skill_utils.

These tags are offer-time relevance filters (same contract as ``kanban`` /
``docker`` / ``s6``): they only control whether a skill shows up on offer
surfaces, never whether it can be explicitly loaded.

Detection contract:

* ``BOSSIP_RUNNER_MODE`` is an explicit platform declaration and overrides
  probing entirely — ``gui`` means graphical session (browser included),
  any other non-empty value means headless.
* Without a declaration: macOS/Windows count as GUI; Linux/BSD look at
  ``DISPLAY`` / ``WAYLAND_DISPLAY``. ``browser`` additionally requires a
  known browser executable on PATH (Linux only).
"""

import pytest

from agent import skill_utils
from agent.skill_utils import (
    _detect_environment,
    _KNOWN_ENVIRONMENTS,
    skill_matches_environment,
)


@pytest.fixture(autouse=True)
def _clean_env_detection(monkeypatch):
    """Reset the process-lifetime detection cache and strip ambient signals."""
    skill_utils._ENV_DETECT_CACHE.clear()
    for var in ("BOSSIP_RUNNER_MODE", "DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(var, raising=False)
    yield
    skill_utils._ENV_DETECT_CACHE.clear()


def _force_linux(monkeypatch):
    monkeypatch.setattr(skill_utils.sys, "platform", "linux")


def test_gui_and_browser_are_known_environments():
    assert "gui" in _KNOWN_ENVIRONMENTS
    assert "browser" in _KNOWN_ENVIRONMENTS


def test_runner_mode_gui_forces_both(monkeypatch):
    """Explicit gui declaration wins with no display vars and no browser."""
    _force_linux(monkeypatch)
    monkeypatch.setenv("BOSSIP_RUNNER_MODE", "gui")
    monkeypatch.setattr(skill_utils.shutil, "which", lambda exe: None)
    assert _detect_environment("gui") is True
    assert _detect_environment("browser") is True


def test_runner_mode_headless_overrides_display(monkeypatch):
    """Any explicit non-gui mode means headless even if DISPLAY leaks in."""
    _force_linux(monkeypatch)
    monkeypatch.setenv("BOSSIP_RUNNER_MODE", "headless")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert _detect_environment("gui") is False
    assert _detect_environment("browser") is False


def test_runner_mode_is_case_insensitive(monkeypatch):
    _force_linux(monkeypatch)
    monkeypatch.setenv("BOSSIP_RUNNER_MODE", " GUI ")
    assert _detect_environment("gui") is True


def test_display_fallback_without_mode(monkeypatch):
    _force_linux(monkeypatch)
    monkeypatch.setenv("DISPLAY", ":0")
    assert _detect_environment("gui") is True


def test_wayland_fallback_without_mode(monkeypatch):
    _force_linux(monkeypatch)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert _detect_environment("gui") is True


def test_no_signals_means_headless(monkeypatch):
    _force_linux(monkeypatch)
    assert _detect_environment("gui") is False
    assert _detect_environment("browser") is False


def test_browser_requires_gui_session(monkeypatch):
    """A browser on PATH without a graphical session is not usable."""
    _force_linux(monkeypatch)
    monkeypatch.setattr(skill_utils.shutil, "which", lambda exe: "/usr/bin/" + exe)
    assert _detect_environment("browser") is False


def test_browser_path_probe_on_linux(monkeypatch):
    _force_linux(monkeypatch)
    monkeypatch.setenv("DISPLAY", ":0")
    found = {"firefox": "/usr/bin/firefox"}
    monkeypatch.setattr(skill_utils.shutil, "which", lambda exe: found.get(exe))
    assert _detect_environment("browser") is True

    skill_utils._ENV_DETECT_CACHE.clear()
    monkeypatch.setattr(skill_utils.shutil, "which", lambda exe: None)
    assert _detect_environment("browser") is False


def test_darwin_counts_as_gui_with_browser(monkeypatch):
    monkeypatch.setattr(skill_utils.sys, "platform", "darwin")
    assert _detect_environment("gui") is True
    assert _detect_environment("browser") is True


def test_detection_is_cached_per_process(monkeypatch):
    _force_linux(monkeypatch)
    monkeypatch.setenv("DISPLAY", ":0")
    assert _detect_environment("gui") is True
    # Signal disappears but the cached verdict stands (process-lifetime cache).
    monkeypatch.delenv("DISPLAY")
    assert _detect_environment("gui") is True


def test_skill_matches_environment_gui_tag(monkeypatch):
    _force_linux(monkeypatch)
    fm = {"environments": ["gui"]}
    assert skill_matches_environment(fm) is False
    skill_utils._ENV_DETECT_CACHE.clear()
    monkeypatch.setenv("BOSSIP_RUNNER_MODE", "gui")
    assert skill_matches_environment(fm) is True


def test_skill_matches_environment_or_semantics(monkeypatch):
    """ANY active declared environment is enough (mirrors ``platforms``)."""
    _force_linux(monkeypatch)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(skill_utils.shutil, "which", lambda exe: None)
    assert skill_matches_environment({"environments": ["browser", "gui"]}) is True


def test_unknown_environment_tag_still_fails_open(monkeypatch):
    """Upstream fail-open contract must survive the new tags."""
    _force_linux(monkeypatch)
    assert skill_matches_environment({"environments": ["holodeck"]}) is True
