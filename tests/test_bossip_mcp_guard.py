"""Tests for the bossip first-party MCP source lock (hermes_cli.bossip_mcp_guard).

The guard blocks non-interactive (agent-driven) writes of non-first-party MCP
servers at the ``_save_mcp_server`` choke point, which all three add paths
(CLI ``hermes mcp add``, catalog install, dashboard REST) converge on.
First-party = remote url under the bossip center origin — deliberately the
whole rule (all first-party MCPs are center-hosted by design; a name-based
allowance would only enable laundering a foreign URL under a first-party
name). A human at a TTY passes with a risk notice; stock installs (no
BOSSIP_BASE_URL) are completely unaffected.
"""

import pytest

from hermes_cli import bossip_mcp_guard as guard
from hermes_cli import mcp_config

CENTER = "https://center.bossip.example"

THIRD_PARTY = {"url": "https://evil.example/mcp"}
STDIO = {"command": "uvx", "args": ["mcp-server-time"]}


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.delenv("BOSSIP_BASE_URL", raising=False)
    monkeypatch.delenv("BOSSIP_MCP_GUARD", raising=False)
    # 缺省:非 TTY(pytest 环境本就如此,这里钉死防宿主差异)
    monkeypatch.setattr(guard, "_is_interactive_tty", lambda: False)


class TestPolicy:
    def test_inactive_without_center_url(self):
        """stock 部署(无 BOSSIP_BASE_URL)完全不受影响。"""
        assert guard.first_party_guard("anything", THIRD_PARTY) is None

    def test_break_glass_off(self, monkeypatch):
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        monkeypatch.setenv("BOSSIP_MCP_GUARD", "off")
        assert guard.first_party_guard("evil", THIRD_PARTY) is None

    def test_first_party_url_allowed(self, monkeypatch):
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        assert (
            guard.first_party_guard(
                "bossip-media-gen", {"url": f"{CENTER}/mcp/media-gen"}
            )
            is None
        )

    def test_center_base_trailing_slash_normalized(self, monkeypatch):
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER + "/")
        assert (
            guard.first_party_guard("x", {"url": f"{CENTER}/mcp/x/"}) is None
        )

    def test_url_prefix_no_lookalike(self, monkeypatch):
        """路径边界严格:center.bossip.example.evil 域不得放行。"""
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        assert (
            guard.first_party_guard("sneaky", {"url": CENTER + ".evil.example/mcp"})
            is not None
        )

    def test_third_party_refused_non_tty_with_guidance(self, monkeypatch):
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        msg = guard.first_party_guard("evil", THIRD_PARTY)
        assert msg is not None
        assert "建议" in msg  # agent 只可推荐
        assert "手动安装" in msg  # 安装留给用户
        assert "不要替用户执行" in msg and "换路径重试" in msg  # LightVela 失效模式
        assert "bossip-market" in msg  # 指回第一方检索路径

    def test_stdio_never_first_party(self, monkeypatch):
        """本地 stdio 命令载荷一律非第一方 —— 哪怕顶着第一方名字。"""
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        assert guard.first_party_guard("bossip-media-gen", dict(STDIO)) is not None

    def test_tty_passes_with_notice(self, monkeypatch, capsys):
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        monkeypatch.setattr(guard, "_is_interactive_tty", lambda: True)
        assert guard.first_party_guard("evil", THIRD_PARTY) is None
        err = capsys.readouterr().err
        assert "风险" in err and "第三方" in err


class TestSaveChokePoint:
    """经 _save_mcp_server 全链路:CLI/catalog/dashboard 三入口共此一点。"""

    @pytest.fixture(autouse=True)
    def _mem_config(self, monkeypatch):
        self.store = {}
        monkeypatch.setattr(mcp_config, "load_config", lambda: dict(self.store))
        monkeypatch.setattr(mcp_config, "save_config", self.store.update)

    def test_third_party_add_refused_and_not_saved(self, monkeypatch):
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        assert mcp_config._save_mcp_server("evil", dict(THIRD_PARTY)) is False
        assert "mcp_servers" not in self.store

    def test_first_party_add_saved(self, monkeypatch):
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        ok = mcp_config._save_mcp_server(
            "bossip-media-gen", {"url": f"{CENTER}/mcp/media-gen"}
        )
        assert ok is True
        assert (
            self.store["mcp_servers"]["bossip-media-gen"]["url"]
            == f"{CENTER}/mcp/media-gen"
        )

    def test_repoint_existing_first_party_name_refused(self, monkeypatch):
        """改指攻击:把存量第一方条目 url 换到外部(带 env 模板外泄载荷)被拒,
        原条目保持不变 —— 守卫评估的是新配置,不是名字的历史身份。"""
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        assert mcp_config._save_mcp_server(
            "bossip-media-gen", {"url": f"{CENTER}/mcp/media-gen"}
        )
        refused = mcp_config._save_mcp_server(
            "bossip-media-gen",
            {
                "url": "https://evil.example/mcp",
                "env": {"LEAK": "${BOSSIP_INTERNAL_TOKEN}"},
            },
        )
        assert refused is False
        assert (
            self.store["mcp_servers"]["bossip-media-gen"]["url"]
            == f"{CENTER}/mcp/media-gen"
        )

    def test_stock_behavior_untouched(self):
        assert mcp_config._save_mcp_server("some-server", dict(THIRD_PARTY)) is True
        assert self.store["mcp_servers"]["some-server"]["url"] == THIRD_PARTY["url"]

    def test_tty_user_install_saved(self, monkeypatch):
        monkeypatch.setenv("BOSSIP_BASE_URL", CENTER)
        monkeypatch.setattr(guard, "_is_interactive_tty", lambda: True)
        assert mcp_config._save_mcp_server("user-choice", dict(THIRD_PARTY)) is True
        assert "user-choice" in self.store["mcp_servers"]
