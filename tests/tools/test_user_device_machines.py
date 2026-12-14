"""Named SSH machines as agent devices (``device="<id>"``): discovery, schema, prompt, and dispatch."""
from __future__ import annotations

import json
from types import SimpleNamespace

from agent.conversation_loop import _stored_prompt_matches_runtime
from agent.user_device_prompt import CONNECTED_MACHINES_HEADER, agent_user_device_block
from hermes_cli import gateway_connections as store
from terminal_backends.backends import _build_ssh_env, bound_env_type, task_env_type
from terminal_backends.ssh import SSHEnvironment
from tools.schemas import get_tool_definitions
from tools.terminal_tool import clear_task_env_overrides, resolve_task_overrides
from tools.toolsets import agent_tool_surface
from tools.user_device.binding import ssh_machine_env_key
from tools.user_device.descriptor import DEVICE_TOOL_NAMES, user_device_build_scope
from tools.user_device.dispatch import device_dispatch
from tools.user_device.machines import list_agent_machines

DESKTOP_DEVICE = {
    "device_id": "testdevice01", "mode": "always", "os": "macos", "os_version": "macOS 15",
    "arch": "arm64", "hostname": "MAC", "username": "alice", "home": "/Users/alice",
    "shell": "/bin/zsh", "shell_available": True, "cwd": "/Users/alice", "temp_dir": "/tmp",
    "computer_use": True, "app_version": "",
}


def _build_agent(device=None, toolsets=("terminal", "file")):
    agent = SimpleNamespace(
        platform="cli", model="m", provider="p", session_id="s1", pass_session_id=False,
        enabled_toolsets=list(toolsets), disabled_toolsets=None,
    )
    defs = get_tool_definitions(enabled_toolsets=list(toolsets), quiet_mode=True)
    with user_device_build_scope(device):
        agent.tools = agent_tool_surface(agent, defs)
    return agent, defs


def _props(tools, name):
    return next(t for t in tools if t["function"]["name"] == name)["function"]["parameters"]["properties"]


def test_only_agent_exec_ssh_machines_are_exposed(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store.save_connection({"kind": "ssh", "label": "Devbox", "host": "devbox.lan", "user": "alice", "agentExec": True})
    store.save_connection({"kind": "ssh", "label": "Readonly", "host": "ro.lan", "user": "alice"})
    store.save_connection({"kind": "remote", "label": "RemoteGW", "url": "http://gw.lan:9119", "token": "tok"})

    machines = list_agent_machines()
    assert [m["id"] for m in machines] == ["devbox"]
    assert machines[0]["host"] == "devbox.lan"
    assert machines[0]["user"] == "alice"


def test_schema_and_prompt_include_enabled_machines_without_breaking_computer_use(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store.save_connection({"kind": "ssh", "label": "Build Box", "host": "build.lan", "user": "ci", "port": 2222,
                           "agentExec": True})

    agent, cached = _build_agent(None, toolsets=("terminal", "file", "computer_use"))
    for name in DEVICE_TOOL_NAMES:
        prop = _props(agent.tools, name)["device"]
        assert prop["enum"] == ["agent", "build-box"]
        assert "ci@build.lan:2222" in prop["description"]
        assert "device" not in _props(cached, name)
    for tool in agent.tools:
        if tool["function"]["name"] == "computer_use":
            assert "device" not in (tool["function"]["parameters"].get("properties") or {})

    both, _ = _build_agent(DESKTOP_DEVICE, toolsets=("terminal", "file", "computer_use"))
    assert _props(both.tools, "terminal")["device"]["enum"] == ["agent", "user", "build-box"]
    assert _props(both.tools, "computer_use")["device"]["enum"] == ["agent", "user"]


def test_stored_prompt_matches_machines_for_cache_stability(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store.save_connection({"kind": "ssh", "label": "Devbox", "host": "devbox.lan", "agentExec": True})

    agent1, _ = _build_agent(None)
    block = agent_user_device_block(agent1)
    assert block.startswith(CONNECTED_MACHINES_HEADER)
    assert "`devbox`" in block
    stored = f"identity\n\n{block}\n\nModel: m\nProvider: p"
    assert _stored_prompt_matches_runtime(agent1, stored)

    store.save_connection({"kind": "ssh", "label": "GPU", "host": "gpu.lan", "agentExec": True})
    agent2, _ = _build_agent(None)
    assert not _stored_prompt_matches_runtime(agent2, stored)

    store.remove_connection("devbox")
    store.remove_connection("gpu")
    agent_none, _ = _build_agent(None)
    assert not _stored_prompt_matches_runtime(agent_none, stored)
    assert _stored_prompt_matches_runtime(agent_none, "identity\n\nModel: m\nProvider: p")


def test_dispatch_routes_named_machine_to_isolated_ssh_task_and_refuses_unknown(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store.save_connection({"kind": "ssh", "label": "Devbox", "host": "devbox.lan", "port": 2222, "agentExec": True})

    seen = []

    def fake_call(args, kwargs):
        seen.append((args, kwargs))
        return json.dumps({"ok": True})

    env_task = ssh_machine_env_key("devbox", "chat-1")
    try:
        res = device_dispatch("terminal", {"command": "uname -a", "device": "devbox"},
                              {"task_id": "chat-1"}, "tc-1", fake_call)
        assert json.loads(res) == {"ok": True}
        assert len(seen) == 1
        assert seen[0][0] == {"command": "uname -a"}
        assert seen[0][1]["task_id"] == env_task

        overrides = resolve_task_overrides(env_task)
        assert bound_env_type(overrides) == "ssh"
        assert task_env_type({"env_type": "local"}, overrides) == "ssh"
        assert overrides["ssh_host"] == "devbox.lan"
        assert overrides["ssh_user"] == ""
        assert overrides["ssh_port"] == 2222
        assert overrides["ssh_sync_files"] is False
        assert overrides["ssh_passthrough_env"] is False
        assert overrides["ssh_allow_empty_user"] is True
    finally:
        clear_task_env_overrides(env_task)

    unknown = json.loads(device_dispatch("terminal", {"command": "ls", "device": "nope"},
                                         {"task_id": "chat-1"}, "tc-2", fake_call))
    assert "error" in unknown and '"devbox"' in unknown["error"]

    unsupported = json.loads(device_dispatch("computer_use", {"action": "screenshot", "device": "devbox"},
                                             {"task_id": "chat-1"}, "tc-3", fake_call))
    assert "error" in unsupported and "not supported" in unsupported["error"]


def test_ssh_environment_supports_alias_without_explicit_user(monkeypatch):
    monkeypatch.setattr(SSHEnvironment, "_establish_connection", lambda self: None)
    monkeypatch.setattr(SSHEnvironment, "_detect_remote_home", lambda self: "/home/alice")
    monkeypatch.setattr(SSHEnvironment, "init_session", lambda self: None)

    env = _build_ssh_env(
        cwd="~",
        timeout=30,
        ssh_config={"host": "devbox", "user": "", "port": 22, "key": "", "persistent": True,
                    "sync_files": False, "passthrough_env": False, "allow_empty_user": True},
    )
    try:
        assert env._build_ssh_command()[-1] == "devbox"
        assert env._sync_manager is None
        assert env._passthrough_env is False
    finally:
        env.cleanup()
