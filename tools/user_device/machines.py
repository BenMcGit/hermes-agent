"""Saved SSH machines the agent may run tools on via ``device="<id>"``.

Reads the shared machine registry (``hermes_cli.gateway_connections``) and exposes only ``kind="ssh"``
entries explicitly opted in with ``agentExec: true``. Pinned onto ``agent.agent_machines`` on first
read (matching :func:`tools.user_device.descriptor.agent_user_device`) so mid-session registry edits
never mutate the agent's tool schemas or cached system prompt.
"""
from __future__ import annotations

import logging
from typing import Any, Mapping, Optional

from hermes_cli.gateway_connections import read_registry

logger = logging.getLogger(__name__)

RESERVED_DEVICE_NAMES = frozenset({"agent", "user"})


def _machine_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    port = entry.get("port")
    return {
        "id": str(entry["id"]),
        "label": str(entry.get("label") or entry["id"]),
        "host": str(entry["host"]),
        "user": str(entry.get("user") or ""),
        "port": int(port) if isinstance(port, int) and 0 < port <= 65535 else 22,
        "key_path": str(entry.get("keyPath") or ""),
    }


def list_agent_machines() -> tuple[dict[str, Any], ...]:
    """Enabled SSH machines from the shared gateway-connections registry, sorted by id."""
    try:
        registry = read_registry()
    except Exception:
        logger.debug("Could not read saved machines for agent device list", exc_info=True)
        return ()
    rows = [
        _machine_entry(entry)
        for entry in registry.get("connections") or ()
        if (isinstance(entry, Mapping) and entry.get("kind") == "ssh" and entry.get("agentExec") is True
            and entry.get("host") and entry.get("id") and entry.get("id") not in RESERVED_DEVICE_NAMES)
    ]
    rows.sort(key=lambda item: item["id"])
    return tuple(rows)


def agent_machines(agent: Any) -> tuple[dict[str, Any], ...]:
    """The enabled SSH machines *agent* was built with, pinned on first read."""
    if "agent_machines" not in getattr(agent, "__dict__", {}):
        machines = list_agent_machines()
        try:
            agent.agent_machines = machines
        except AttributeError:
            return machines
    raw = getattr(agent, "agent_machines", ())
    return tuple(raw) if isinstance(raw, (list, tuple)) else ()


def find_agent_machine(device_id: str) -> Optional[dict[str, Any]]:
    """The enabled SSH machine matching *device_id*, else None."""
    for machine in list_agent_machines():
        if machine["id"] == device_id:
            return machine
    return None


def machine_target(machine: Mapping[str, Any]) -> str:
    """Human-readable ``[user@]host[:port]`` summary for *machine*."""
    host = str(machine.get("host") or "")
    user = str(machine.get("user") or "")
    port = int(machine.get("port") or 22)
    base = f"{user}@{host}" if user else host
    return f"{base}:{port}" if port != 22 else base


def ssh_machine_overrides(machine: Mapping[str, Any]) -> dict[str, Any]:
    """Per-task terminal overrides that bind a task to *machine* over SSH without syncing local Hermes state."""
    return {
        "env_type": "ssh",
        "ssh_host": str(machine["host"]),
        "ssh_user": str(machine.get("user") or ""),
        "ssh_port": int(machine.get("port") or 22),
        "ssh_key": str(machine.get("key_path") or ""),
        "ssh_sync_files": False,
        "ssh_passthrough_env": False,
        "ssh_allow_empty_user": True,
    }
