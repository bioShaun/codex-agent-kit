"""Run the actual installed hook commands across separate processes."""
import importlib.util
import json
import os
import shlex
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("mode_installer", ROOT / "install.py")
install = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install)


class AstraModeTests(unittest.TestCase):
    def setUp(self):
        work = install.ROOT / ".work"
        work.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=work)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "codex home"
        self.home.mkdir()
        self.foreign = {"hooks": [{"type": "command", "command": "echo retained"}]}

    def deploy(self, inline=False):
        path = self.home / ("config.toml" if inline else "hooks.json")
        initial = {"hooks": {"UserPromptSubmit": [self.foreign]}}
        path.write_text(install.dump_toml(initial) if inline else json.dumps(initial))
        install.apply(self.home, *install.plan(self.home))
        self.hooks = (tomllib.loads if inline else json.loads)(path.read_text())["hooks"]
        self.assertEqual(self.hooks["UserPromptSubmit"][0], self.foreign)
        self.assertEqual(len(self.hooks["UserPromptSubmit"]), 2, "missing mode hook")
        self.assertEqual(*install.plan(self.home))

    def invoke(self, name, sid="session-a", **fields):
        handler = self.hooks[name][-1]["hooks"][0]
        event = dict(hook_event_name=name, session_id=sid, **fields)
        result = subprocess.run(shlex.split(handler["command"]), input=json.dumps(event),
                                text=True, capture_output=True, cwd=self.home, check=True)
        self.assertEqual(result.stderr, "")
        if not result.stdout:
            return {}
        payload = json.loads(result.stdout)
        self.assertEqual(payload["hookSpecificOutput"]["hookEventName"], name)
        return payload

    def prompt(self, prompt, sid="session-a"):
        return self.invoke("UserPromptSubmit", sid, prompt=prompt)

    def test_switch_is_persistent_local_and_does_not_disable_agents(self):
        self.deploy()
        config = (self.home / "config.toml").read_bytes()
        spawn = dict(tool_name="collaborationspawn_agent", tool_input={"fork_turns": "all"})
        reviewer = dict(agent_type="astra_reviewer")
        self.assertIn("ON", self.prompt("astra status")["systemMessage"])
        self.assertIn("OFF", self.prompt(" astra off\n")["systemMessage"])
        self.assertIn("OFF", self.prompt("astra off")["systemMessage"])
        self.assertEqual(self.invoke("PreToolUse", **spawn), {})
        self.assertEqual(self.invoke("SubagentStart", **reviewer), {})
        for source in ("resume", "compact"):
            resumed = self.invoke("SessionStart", source=source)
            self.assertIn("OFF", resumed["hookSpecificOutput"]["additionalContext"])
        self.assertIn("OFF", self.prompt("astra status")["systemMessage"])
        self.assertIn("ON", self.prompt("astra status", "session-b")["systemMessage"])
        self.assertTrue(self.invoke("PreToolUse", "session-b", **spawn))
        self.assertIn("ON", self.prompt("astra on")["systemMessage"])
        self.assertIn("ON", self.prompt("继续")["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.invoke("PreToolUse", **spawn)["hookSpecificOutput"]
                         ["updatedInput"]["fork_turns"], "none")
        self.assertTrue(self.invoke("SubagentStart", **reviewer))
        self.assertEqual((self.home / "config.toml").read_bytes(), config)
        self.assertEqual(*install.plan(self.home))

    def test_only_standalone_root_commands_change_mode(self):
        self.deploy(inline=True)
        self.prompt("astra off")
        for text in ("解释 astra on", "astra on\n继续", "`astra on`", "astra on --all"):
            reply = self.prompt(text)
            self.assertNotIn("systemMessage", reply)
            self.assertIn("OFF", reply["hookSpecificOutput"]["additionalContext"])
        self.assertFalse(self.invoke("UserPromptSubmit", agent_type="worker", prompt="astra on"))
        self.assertIn("OFF", self.prompt("astra status")["systemMessage"])

    def test_invalid_identity_or_storage_failure_does_not_report_success(self):
        self.deploy()
        for sid in (None, "", "../../bad"):
            self.assertIn("失败", self.prompt("astra off", sid)["systemMessage"])
        outside = self.home.parent / "outside"
        outside.mkdir()
        (self.home / ".astra-mode").symlink_to(outside)
        self.assertIn("失败", self.prompt("astra off")["systemMessage"])
        self.assertEqual(list(outside.iterdir()), [])

    def test_concurrent_on_and_status_see_a_consistent_marker(self):
        self.deploy()
        spec = importlib.util.spec_from_file_location("mode", self.home / "hooks/astra_mode.py")
        mode = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mode)
        event = {"hook_event_name": "UserPromptSubmit", "session_id": "session-a"}
        marker = mode.marker("session-a")
        remove, lookup = Path.rmdir, Path.lstat

        def other_on_first(path):
            remove(path)  # Another invocation just won the race.
            remove(path)

        def remove_after_lookup(path):
            info = lookup(path)
            if path == marker:
                remove(path)
            return info

        self.prompt("astra off")
        with patch.object(Path, "rmdir", other_on_first):
            reply = mode.decision(dict(event, prompt="astra on"))
        self.assertIn("ON", reply["systemMessage"])
        self.prompt("astra off")
        with patch.object(Path, "lstat", remove_after_lookup):
            reply = mode.decision(dict(event, prompt="astra status"))
        self.assertIn("OFF", reply["systemMessage"])  # Snapshot at lookup.
        self.assertIn("ON", self.prompt("astra status")["systemMessage"])

        # An OFF request observes an existing marker, then ON removes it
        # before pathlib can perform its usual exist_ok directory check.
        self.prompt("astra off")
        mkdir = os.mkdir

        def remove_on_collision(path, *args, **kwargs):
            try:
                mkdir(path, *args, **kwargs)
            except FileExistsError:
                if path == marker:
                    remove(path)
                raise

        with patch.object(os, "mkdir", remove_on_collision):
            reply = mode.decision(dict(event, prompt="astra off"))
        self.assertIn("ON", reply["systemMessage"])

    def test_upgrade_and_registration_drift(self):
        self.deploy()
        path = self.home / "hooks.json"
        state_path = self.home / install.STATE
        state = json.loads(state_path.read_text())
        for name in ("UserPromptSubmit", "SessionStart"):
            self.hooks[name].pop()
        state["hook_groups"] = {k: v for k, v in state["hook_groups"].items()
                                if k in ("fork_turns_none", "reviewer_start_contract")}
        state_path.write_text(json.dumps(state))
        path.write_text(json.dumps({"hooks": self.hooks}))
        install.apply(self.home, *install.plan(self.home))
        self.assertEqual(*install.plan(self.home))
        hooks = json.loads(path.read_text())["hooks"]
        hooks["UserPromptSubmit"][-1]["hooks"][0]["timeout"] = 42
        path.write_text(json.dumps({"hooks": hooks}))
        with self.assertRaisesRegex(ValueError, "Local edit"):
            install.plan(self.home)

    def test_session_id_formats_safepath_and_stale_marker_cleanup(self):
        import time
        self.deploy()
        handler = self.hooks["UserPromptSubmit"][-1]["hooks"][0]
        env = dict(os.environ, PYTHONSAFEPATH="1")
        sid = "urn:codex:sess.1"
        result = subprocess.run(
            shlex.split(handler["command"]),
            input=json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": "astra off"}),
            text=True, capture_output=True, cwd=self.home, env=env, check=True,
        )
        self.assertIn("OFF", json.loads(result.stdout)["systemMessage"])
        self.assertIn("失败", self.prompt("astra off", "a..b")["systemMessage"])
        mode_dir = self.home / ".astra-mode"
        stale = mode_dir / "old-session.off"
        fresh = mode_dir / "fresh-session.off"
        stale.mkdir()
        fresh.mkdir()
        old_time = time.time() - 31 * 86400
        os.utime(stale, (old_time, old_time))
        self.prompt("astra on", sid)
        self.assertFalse(stale.exists())
        self.assertTrue(fresh.exists())
