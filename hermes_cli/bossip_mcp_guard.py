"""bossip fork: first-party MCP source lock at the configuration-write layer.

Design: bossip ``mcp-marketplace-design.md`` §6/§9-M4a, implementing the
"configuration-write layer" of ``desktop-mcp-credential-boundary.md`` §5-P1.
All three add/update paths — CLI ``hermes mcp add``, catalog install, and the
dashboard ``POST /api/mcp/servers`` — converge on
``mcp_config._save_mcp_server``; this guard sits at that single choke point,
so there is no per-entry drift to maintain.

Policy (only active on bossip-managed deployments, i.e. when
``BOSSIP_BASE_URL`` is set; stock installs are completely unaffected):

* first-party passes: a remote ``url`` under the bossip center's origin.
  That is the *whole* first-party rule, deliberately: every first-party MCP
  is center-hosted by design (marketplace doc §1, remotes-only), so a
  name-based allowance fetched from the catalog would only ADD an attack
  surface — a foreign URL laundered under a first-party name — while
  allowing nothing legitimate the URL rule doesn't already cover. The rule
  is also fully offline-deterministic: no fetch, no cache, no fail-open
  window.
* stdio servers (``command``) are never first-party — center servers are
  hosted remotes, and a local command payload must not pass the lock.
* anything else is refused on non-interactive paths (agent-driven CLI,
  gateway, dashboard REST) with guidance to *recommend* instead of install —
  the platform rule is "agent 只可推荐第三方,安装留给用户";
* a real human at a TTY passes with a risk notice (用户本人手动装不拦,
  自担风险 — the marketplace policy's explicit carve-out);
* ``BOSSIP_MCP_GUARD=off`` is the operator break-glass.

Updates re-evaluate the new config, so re-pointing an existing first-party
name at a foreign URL is refused the same as a fresh add.
"""

import logging
import os
import sys
from typing import Optional

logger = logging.getLogger(__name__)


def _center_base() -> str:
    return (os.getenv("BOSSIP_BASE_URL") or "").strip().rstrip("/")


def _guard_enabled() -> bool:
    if (os.getenv("BOSSIP_MCP_GUARD") or "").strip().lower() == "off":
        return False
    return bool(_center_base())


def _is_interactive_tty() -> bool:
    """True only when a real human is driving stdin/stdout.

    Agent-driven terminal tools, the gateway service and the dashboard REST
    server all run without a TTY; the LightVela field test (credential
    boundary doc §1.1) showed agents silently fall back to non-interactive
    installs, so the TTY check is the human/agent discriminator here.
    """
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except Exception:
        return False


def _is_first_party(server_config: dict) -> bool:
    """Remote url under the center origin; path-boundary strict.

    ``https://center.example`` must not match ``https://center.example.evil``
    — the prefix check requires an exact origin or a ``/`` boundary.
    """
    base = _center_base()
    if not base:
        return False
    if server_config.get("command"):
        return False
    url = server_config.get("url")
    if not isinstance(url, str):
        return False
    u = url.strip().rstrip("/")
    return u == base or u.startswith(base + "/")


def first_party_guard(name: str, server_config: dict) -> Optional[str]:
    """Return a refusal message when this save must be blocked, else None."""
    if not _guard_enabled():
        return None
    if _is_first_party(server_config):
        return None
    if _is_interactive_tty():
        # Marketplace policy §6: users may hand-install third-party servers
        # at their own risk; surface the risk, do not block.
        print(
            f"[bossip] 提示:'{name}' 不是 bossip 第一方 MCP,平台不对第三方 "
            f"MCP 的安全性与造成的损失负责(风险与责任自担)。",
            file=sys.stderr,
        )
        return None
    return (
        f"MCP server '{name}' 不在 bossip 第一方目录,已拒绝写入配置"
        f"(平台策略:agent 不得自装第三方 MCP)。第三方 MCP 是独立进程、"
        f"不受平台安全关卡约束,存在凭证与数据外泄风险。"
        f"如用户确实需要此能力:向用户如实说明风险,并建议由用户本人"
        f"在市场页或自己的终端里手动安装;不要替用户执行、也不要换路径重试。"
        f"第一方能力请先用 bossip-market 技能检索市场目录。"
    )
