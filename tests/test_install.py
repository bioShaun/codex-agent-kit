import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("installer", ROOT / "install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(ROOT.is_dir())
        work = ROOT / ".work"
        work.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="test-", dir=work)
        self.addCleanup(self.temp.cleanup)
        self.target = Path(self.temp.name) / "codex home"

    def install(self):
        desired, old = installer.plan(self.target)
        return installer.apply(self.target, desired, old)

    def test_cli_preview_does_not_create_target_then_install_check(self):
        command = [sys.executable, str(ROOT / "install.py"), "--target", str(self.target)]
        preview = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertFalse(self.target.exists())
        missing = subprocess.run(command + ["--check"], capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1)
        installed = subprocess.run(command + ["--apply"], capture_output=True, text=True)
        self.assertEqual(installed.returncode, 0, installed.stderr)
        checked = subprocess.run(command + ["--check"], capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertIn("CHECK PASS", checked.stdout)

    def test_install_preserves_machine_settings_and_other_roles(self):
        self.target.mkdir()
        original = '''# local comment retained in backup
model = "my-root-model"
model_provider = "local-provider"
sandbox_mode = "read-only"
approval_policy = "never"
[mcp_servers.local]
command = "example-tool"
env = { SECRET = "private-value" }
[agents.personal]
config_file = "./personal.toml"
[projects."/my/project"]
trust_level = "trusted"
'''
        (self.target / "config.toml").write_text(original)
        (self.target / "auth.json").write_text("credential-not-for-the-kit")
        (self.target / "AGENTS.md").write_text("My personal rules\n")
        before = tomllib.loads(original)
        backup = self.install()
        after = tomllib.loads((self.target / "config.toml").read_text())
        for key in ("model", "model_provider", "sandbox_mode", "approval_policy", "mcp_servers", "projects"):
            self.assertEqual(before[key], after[key])
        self.assertEqual(before["agents"]["personal"], after["agents"]["personal"])
        self.assertEqual((backup / "config.toml").read_text(), original)
        self.assertEqual((self.target / "auth.json").read_text(), "credential-not-for-the-kit")
        self.assertFalse((backup / "auth.json").exists())
        self.assertTrue((self.target / "AGENTS.md").read_text().startswith("My personal rules\n"))
        self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
        self.assertEqual((backup / "config.toml").stat().st_mode & 0o777, 0o600)

    def test_repeat_install_is_noop_and_preserves_unrelated_edits(self):
        self.install()
        p = self.target / "config.toml"
        p.write_text("# new machine comment\n" + p.read_text())
        first = p.read_bytes()
        before = p.stat().st_mtime_ns
        self.assertIsNone(self.install())
        self.assertEqual(p.stat().st_mtime_ns, before)
        self.assertEqual(p.read_bytes(), first)
        self.assertEqual((self.target / "AGENTS.md").read_text().count(installer.BEGIN), 1)

    def test_delivery_scope_is_global_and_upgrades_the_delegation_only_entry(self):
        self.target.mkdir()
        path = self.target / "AGENTS.md"
        original = ("Personal preferences\n\n" + installer.BEGIN + "\nold delegation\n"
                    + installer.END + "\n\nPersonal footer\n")
        path.write_text(original)
        backup = self.install()
        text = path.read_text()
        self.assertEqual((backup / path.name).read_text(), original)
        self.assertTrue(text.startswith("Personal preferences\n\n"))
        self.assertTrue(text.endswith("\n\nPersonal footer\n"))
        self.assertEqual(text.count("<!-- codex-delivery-scope:begin -->"), 1)
        self.assertLess(text.index("<!-- codex-delivery-scope:end -->"), text.index(installer.BEGIN))
        self.assertIn("独立于 Astra 开关", text)
        self.assertIn("按交付项累计", text)
        self.assertIn("两轮后", text)
        self.assertIn("必需审查", text)
        self.assertIsNone(self.install())

    def test_delivery_scope_adopts_standalone_patch_and_protects_local_edits(self):
        self.install()
        path = self.target / "AGENTS.md"
        initial = path.read_text()
        self.assertIn("<!-- codex-delivery-scope:begin -->", initial)
        # An older installer did not own the standalone block or record its hash.
        state = self.target / installer.STATE
        old_state = json.loads(state.read_text())
        old_state.pop("delivery_scope_hashes", None)
        state.write_text(json.dumps(old_state))
        personal = "My rules\n\n" + initial + "My notes\n"
        path.write_text(personal)
        self.install()
        self.assertEqual(path.read_text(), personal)
        self.assertIsNone(self.install())
        edited = personal.replace("两轮后", "三轮后")
        path.write_text(edited)
        with self.assertRaisesRegex(ValueError, "delivery scope"):
            installer.plan(self.target)
        self.assertEqual(path.read_text(), edited)
        desired, old = installer.plan(self.target, overwrite_local=True)
        backup = installer.apply(self.target, desired, old)
        self.assertEqual((backup / path.name).read_text(), edited)
        self.assertEqual(path.read_text(), personal)

    def test_delivery_scope_update_preserves_personal_text_and_skip_history(self):
        self.install()
        path = self.target / "AGENTS.md"
        first = path.read_bytes()
        personal = "个人偏好\r\n".encode() + first + b"\r\nOther rules\r\n"
        path.write_bytes(personal)
        current = installer.delivery_scope_text()
        update = current.replace("两轮后", "两轮复盘后")
        with patch.object(installer, "delivery_scope_text", return_value=update):
            desired, old = installer.plan(self.target, skip_instructions=True)
            self.assertNotIn(path.name, desired)
            self.assertIsNone(installer.apply(self.target, desired, old))
            backup = self.install()
            self.assertEqual((backup / path.name).read_bytes(), personal)
            self.assertEqual(path.read_bytes(), personal.replace(current.encode(), update.encode()))
            self.assertIsNone(self.install())

    def test_delivery_scope_tracks_upgrades_per_instruction_file(self):
        self.install()
        regular = self.target / "AGENTS.md"
        override = self.target / "AGENTS.override.md"
        original = regular.read_text()
        override.write_text("Personal override\n")
        current = installer.delivery_scope_text()
        update = current.replace("两轮后", "两轮复盘后")
        with patch.object(installer, "delivery_scope_text", return_value=update):
            self.install()
            self.assertEqual(regular.read_text(), original)
            updated_override = override.read_text()
            self.assertTrue(updated_override.startswith("Personal override\n"))
            self.assertIn(update, updated_override)
            override.write_text("  \n")
            self.install()
            self.assertEqual(regular.read_text(), original.replace(current, update))
            self.assertEqual(override.read_text(), "  \n")
            override.write_text(updated_override.replace("两轮复盘后", "个人修改后"))
            with self.assertRaisesRegex(ValueError, "delivery scope"):
                installer.plan(self.target)
        override.write_text(updated_override)
        self.install()
        self.assertEqual(override.read_text(), updated_override.replace(update, current))
        self.assertIsNone(self.install())

    def test_delivery_scope_without_both_tracked_markers_requires_reconciliation(self):
        self.install()
        path = self.target / "AGENTS.md"
        manual = path.read_text().replace(installer.SCOPE_BEGIN, "").replace(
            installer.SCOPE_END, "").replace("两轮后", "用户自定轮次后")
        path.write_text(manual)
        for overwrite in (False, True):
            with self.assertRaisesRegex(ValueError, "delivery scope"):
                installer.plan(self.target, overwrite_local=overwrite)
        desired, _ = installer.plan(self.target, skip_instructions=True)
        self.assertNotIn("AGENTS.md", desired)
        self.assertEqual(path.read_text(), manual)

    def test_delivery_scope_recreates_absent_or_empty_instructions(self):
        self.install()
        path = self.target / "AGENTS.md"
        initial = path.read_text()
        path.unlink()
        self.install()
        self.assertEqual(path.read_text(), initial)
        override = self.target / "AGENTS.override.md"
        override.write_text("Temporary override")
        self.install()
        path.write_text("  \n")
        override.unlink()
        self.install()
        self.assertEqual(path.read_text().strip(), initial.strip())
        self.assertIsNone(self.install())

    def test_delivery_scope_rejects_ambiguous_markers_and_respects_skip(self):
        self.target.mkdir()
        path = self.target / "AGENTS.md"
        begin = "<!-- codex-delivery-scope:begin -->"
        end = "<!-- codex-delivery-scope:end -->"
        for bad in (begin, end + begin, (begin + end) * 2,
                    begin + installer.BEGIN + end + installer.END):
            with self.subTest(bad=bad):
                path.write_text("Personal text\n" + bad)
                with self.assertRaisesRegex(ValueError, "instruction block"):
                    installer.plan(self.target)
                desired, _ = installer.plan(self.target, skip_instructions=True)
                self.assertNotIn("AGENTS.md", desired)
                self.assertEqual(path.read_text(), "Personal text\n" + bad)

    def test_uses_effective_nonempty_override_without_replacing_personal_text(self):
        self.target.mkdir()
        regular = self.target / "AGENTS.md"
        override = self.target / "AGENTS.override.md"
        regular.write_text("normal rules")
        override.write_text("override rules")
        self.install()
        self.assertEqual(regular.read_text(), "normal rules")
        self.assertTrue(override.read_text().startswith("override rules"))
        self.assertIn(installer.BEGIN, override.read_text())
        self.assertEqual(override.read_text().count("<!-- codex-delivery-scope:begin -->"), 1)

    def test_corrupt_state_never_turns_an_update_into_a_first_install(self):
        self.install()
        role = self.target / "agents/astra_worker.toml"
        role.write_text("local changes")
        state = self.target / installer.STATE
        for contents in ("", "[]", '{"version":1,"files":[]}', '{"version":2,"files":{}}'):
            with self.subTest(contents=contents):
                state.write_text(contents)
                result = subprocess.run([sys.executable, ROOT / "install.py", "--target", self.target,
                                         "--apply"], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(role.read_text(), "local changes")
                self.assertNotIn("Traceback", result.stderr)

    def test_local_drift_refused_and_explicit_override_backed_up(self):
        self.install()
        p = self.target / "agents/astra_worker.toml"
        p.write_text(p.read_text().replace("gpt-6.2-sol", "my-local-model"))
        edited = p.read_bytes()
        with self.assertRaisesRegex(ValueError, "Local edit detected"):
            installer.plan(self.target)
        desired, old = installer.plan(self.target, overwrite_local=True)
        backup = installer.apply(self.target, desired, old)
        self.assertEqual((backup / "agents/astra_worker.toml").read_bytes(), edited)
        self.assertEqual(p.read_bytes(), desired["agents/astra_worker.toml"])

    def test_shared_instruction_symlink_can_be_explicitly_excluded(self):
        self.target.mkdir()
        shared = Path(self.temp.name) / "shared-instructions.md"
        shared.write_text("Shared instructions maintained elsewhere")
        (self.target / "AGENTS.md").symlink_to(shared)
        desired, old = installer.plan(self.target, skip_instructions=True)
        installer.apply(self.target, desired, old)
        self.assertEqual(shared.read_text(), "Shared instructions maintained elsewhere")
        self.assertTrue((self.target / "AGENTS.md").is_symlink())
        desired, old = installer.plan(self.target, skip_instructions=True)
        self.assertEqual(desired, old)

    def test_cloud_bundle_update_propagates_to_existing_install(self):
        self.install()
        import shutil
        bundle = Path(self.temp.name) / "new-bundle"
        shutil.copytree(ROOT / "bundle", bundle)
        p = bundle / "agents/astra_worker.toml"
        p.write_text(p.read_text().replace('model_reasoning_effort = "medium"', 'model_reasoning_effort = "high"'))
        with patch.object(installer, "BUNDLE", bundle):
            self.install()
            self.assertIsNone(self.install())
        installed = tomllib.loads((self.target / "agents/astra_worker.toml").read_text())
        self.assertEqual(installed["model_reasoning_effort"], "high")

    def test_invalid_toml_does_not_write(self):
        self.target.mkdir()
        p = self.target / "config.toml"
        p.write_text("[[[ malformed")
        with self.assertRaises(tomllib.TOMLDecodeError):
            installer.plan(self.target)
        self.assertEqual(list(self.target.iterdir()), [p])

    def test_symlink_target_and_parent_are_rejected(self):
        self.target.mkdir()
        outside = Path(self.temp.name) / "outside.toml"
        outside.write_text('model = "untouched"')
        (self.target / "config.toml").symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            installer.plan(self.target)
        self.assertEqual(outside.read_text(), 'model = "untouched"')
        alias = Path(self.temp.name) / "alias"
        alias.symlink_to(self.target, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            installer.plan(alias / "child")

    def test_concurrent_edit_is_preserved(self):
        self.target.mkdir()
        desired, old = installer.plan(self.target)
        (self.target / "config.toml").write_text('model = "concurrent"')
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "Concurrent edit"):
                installer.apply(self.target, desired, old)
        self.assertEqual((self.target / "config.toml").read_text(), 'model = "concurrent"')
        self.assertFalse((self.target / "agents/astra_worker.toml").exists())

    def test_write_failure_restores_original_files(self):
        self.target.mkdir()
        role = self.target / "agents/astra_explorer.toml"
        role.parent.mkdir()
        role.write_text("old role bytes")
        role.chmod(0o640)
        desired, old = installer.plan(self.target)
        real_write = installer.atomic_write

        def failing_write(path, data, mode):
            if path == self.target / "agents/astra_worker.toml":
                raise OSError("simulated failure")
            return real_write(path, data, mode)

        with patch.object(installer, "atomic_write", side_effect=failing_write):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(OSError, "simulated"):
                    installer.apply(self.target, desired, old)
        self.assertEqual(role.read_text(), "old role bytes")
        self.assertEqual(role.stat().st_mode & 0o777, 0o640)
        self.assertFalse((self.target / "agents/astra_locator.toml").exists())

    def test_rollback_continues_after_one_restore_fails(self):
        self.target.mkdir()
        desired = {"a": b"new A", "b": b"new B", "c": b"new C"}
        old = {"a": b"A", "b": b"B", "c": None}
        for name in ("a", "b"):
            (self.target / name).write_bytes(old[name])
        write = installer.atomic_write

        def fail(path, data, mode):
            if path == self.target / "c" or (path == self.target / "b" and data == old["b"]):
                raise OSError(f"failed {path.name}")
            write(path, data, mode)

        errors = io.StringIO()
        with patch.object(installer, "atomic_write", side_effect=fail), contextlib.redirect_stderr(errors):
            with self.assertRaisesRegex(OSError, "failed c"):
                installer.apply(self.target, desired, old)
        self.assertEqual((self.target / "a").read_bytes(), old["a"])
        self.assertIn("Could not restore b", errors.getvalue())
        self.assertIn("recovery backup", errors.getvalue())

    def test_edit_during_planning_is_not_adopted_as_a_safe_baseline(self):
        self.install()
        for rel in ("config.toml", "agents/astra_worker.toml", "AGENTS.md"):
            with self.subTest(rel=rel):
                p = self.target / rel
                original = p.read_bytes()
                edited = original + b"\n# concurrent user edit\n"
                real_read = installer.read_file
                changed = False

                def race(path):
                    nonlocal changed
                    data = real_read(path)
                    if path == p and not changed:
                        p.write_bytes(edited)
                        changed = True
                    return data

                with patch.object(installer, "read_file", side_effect=race):
                    desired, old = installer.plan(self.target)
                self.assertEqual(old[rel], original)
                # Request a normal update so apply also verifies unchanged files at the end.
                update = "agents/astra_explorer.toml"
                desired[update] += b"\n# repository update\n"
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaisesRegex(ValueError, "verification failed|Concurrent edit"):
                        installer.apply(self.target, desired, old)
                self.assertEqual(p.read_bytes(), edited)
                self.assertEqual((self.target / update).read_bytes(), old[update])
                p.write_bytes(original)

    def test_nested_toml_types_roundtrip(self):
        data = tomllib.loads('''
day = 2026-09-30
when = 2026-09-30T10:00:00+08:00
clock = 10:20:30.123
nan_value = nan
positive_inf = inf
negative_inf = -inf
text = "line\\nquote \\" and tab\\t"
[hooks]
events = [{ matcher = "Bash", hooks = [{ type = "command", command = "echo hi" }] }]
["a.b"."quoted key"]
empty = {}
'''.replace('quote \\"', 'quote \\\"'))
        data["control"] = "tab\t DEL\x7f emoji😀"
        rendered = installer.dump_toml(data)
        self.assertEqual(installer.toml_value(tomllib.loads(rendered)), installer.toml_value(data))

    def test_codex_home_environment_and_explicit_target_precedence(self):
        other = Path(self.temp.name) / "other"
        env = dict(os.environ, CODEX_HOME=str(self.target))
        command = [sys.executable, str(ROOT / "install.py")]
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertIn(f"Target: {self.target}", result.stdout)
        result = subprocess.run(command + ["--target", str(other)], env=env, capture_output=True, text=True)
        self.assertIn(f"Target: {other}", result.stdout)
        self.assertFalse(self.target.exists())
        self.assertFalse(other.exists())

    def test_installed_workflow_status_and_shell_parse(self):
        self.install()
        result = subprocess.run([sys.executable, str(self.target / "review-workflow.py"), "status"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertIn("protocol_sha256", data)
        result = subprocess.run(["bash", "-n", str(self.target / "review-readonly.sh")], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        planner = (self.target / "astra-planner.md").read_text()
        self.assertNotIn("@@CODEX_HOME", planner)
        self.assertIn(f"python3 '{self.target}'/review-workflow.py", planner)

    def hook_group(self, document: dict) -> dict:
        groups = [group for group in document["hooks"]["PreToolUse"]
                  if group.get("matcher") == installer.SPAWN_MATCHER]
        self.assertEqual(len(groups), 1)
        return groups[0]

    def assert_managed_command(self, command: str, script_rel: str | None = None):
        parts = shlex.split(command)
        self.assertEqual(parts[0], "python3")
        rel = script_rel or installer.HOOK_SCRIPT
        self.assertEqual(Path(parts[1]), (self.target / rel).absolute())

    def reviewer_hook_group(self, document: dict) -> dict:
        groups = [group for group in document["hooks"]["SubagentStart"]
                  if group.get("matcher") == installer.REVIEWER_MATCHER]
        self.assertEqual(len(groups), 1)
        return groups[0]

    def test_fresh_install_writes_spawn_hook(self):
        desired, old = installer.plan(self.target)
        self.assertIn(installer.HOOK_SCRIPT, desired)
        self.assertIn(installer.REVIEWER_HOOK_SCRIPT, desired)
        self.assertIn(installer.HOOKS_JSON, desired)
        self.assertIsNone(old[installer.HOOKS_JSON])
        self.assertFalse(self.target.exists())
        self.install()
        script = self.target / installer.HOOK_SCRIPT
        self.assertEqual(script.read_bytes(), (ROOT / "bundle" / installer.HOOK_SCRIPT).read_bytes())
        reviewer_script = self.target / installer.REVIEWER_HOOK_SCRIPT
        self.assertEqual(
            reviewer_script.read_bytes(),
            (ROOT / "bundle" / installer.REVIEWER_HOOK_SCRIPT).read_bytes())
        document = json.loads((self.target / "hooks.json").read_text())
        group = self.hook_group(document)
        self.assertEqual(group["matcher"], "^collaborationspawn_agent$")
        hook = group["hooks"][0]
        self.assertEqual(hook["type"], "command")
        self.assertEqual(hook["timeout"], 10)
        self.assertNotIn("async", hook)
        self.assert_managed_command(hook["command"])
        reviewer = self.reviewer_hook_group(document)
        self.assertEqual(reviewer["matcher"], "^astra_reviewer$")
        rhook = reviewer["hooks"][0]
        self.assertEqual(rhook["type"], "command")
        self.assertEqual(rhook["timeout"], 10)
        self.assertEqual(rhook["additionalContextLimit"], 2500)
        self.assert_managed_command(rhook["command"], installer.REVIEWER_HOOK_SCRIPT)
        self.assertNotIn("collaborationspawn_agent", (self.target / "config.toml").read_text())
        state = json.loads((self.target / installer.STATE).read_text())
        self.assertIn(installer.HOOK_SCRIPT, state["files"])
        self.assertIn(installer.REVIEWER_HOOK_SCRIPT, state["files"])
        self.assertNotIn("hooks.json", state["files"])
        self.assertIn(installer.HOOK_GROUP_STATE, state["hook_groups"])
        self.assertIn(installer.REVIEWER_HOOK_GROUP_STATE, state["hook_groups"])
        proc = subprocess.run(
            [sys.executable, str(script)],
            input=json.dumps({
                "hook_event_name": "PreToolUse",
                "tool_name": "collaborationspawn_agent",
                "tool_input": {"agent_type": "astra_locator", "task_name": "installed", "message": "hi"},
            }).encode(),
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        updated = json.loads(proc.stdout)["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(updated["fork_turns"], "none")
        self.assertEqual(updated["message"], "hi")
        proc = subprocess.run(
            [sys.executable, str(reviewer_script)],
            input=json.dumps({
                "hook_event_name": "SubagentStart",
                "agent_type": "astra_reviewer",
            }).encode(),
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("PASS (code)", context)

    def test_hook_install_is_idempotent(self):
        self.install()
        hooks = self.target / "hooks.json"
        script = self.target / installer.HOOK_SCRIPT
        hooks_bytes = hooks.read_bytes()
        script_mtime = script.stat().st_mtime_ns
        hooks_mtime = hooks.stat().st_mtime_ns
        self.assertIsNone(self.install())
        self.assertEqual(hooks.read_bytes(), hooks_bytes)
        self.assertEqual(hooks.stat().st_mtime_ns, hooks_mtime)
        self.assertEqual(script.stat().st_mtime_ns, script_mtime)

    def test_existing_user_hooks_are_preserved(self):
        self.target.mkdir()
        original = {
            "description": "本地 hooks",
            "hooks": {
                "PreToolUse": [
                    {"matcher": "^Bash$", "hooks": [{"type": "command", "command": "echo user-bash"}]}
                ],
                "Stop": [
                    {"hooks": [{"type": "command", "command": "echo 停止"}]}
                ],
            },
        }
        path = self.target / "hooks.json"
        path.write_text(json.dumps(original, ensure_ascii=False, indent=2) + "\n")
        self.install()
        document = json.loads(path.read_text())
        self.assertEqual(document["description"], "本地 hooks")
        self.assertEqual(document["hooks"]["Stop"], original["hooks"]["Stop"])
        self.assertEqual(document["hooks"]["PreToolUse"][0], original["hooks"]["PreToolUse"][0])
        self.assertEqual(self.hook_group(document)["matcher"], "^collaborationspawn_agent$")
        self.assertIsNone(self.install())
        added = json.loads(path.read_text())
        added["hooks"]["PostToolUse"] = [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo after"}]}
        ]
        edited = json.dumps(added, ensure_ascii=False, indent=2) + "\n"
        path.write_text(edited)
        self.assertIsNone(self.install())
        self.assertEqual(path.read_text(), edited)
        self.assertEqual(json.loads(path.read_text())["hooks"]["PostToolUse"][0]["hooks"][0]["command"],
                         "echo after")

    def test_local_hook_script_and_config_edits_are_refused(self):
        self.install()
        script = self.target / installer.HOOK_SCRIPT
        script.write_text(script.read_text() + "\n# local\n")
        with self.assertRaisesRegex(ValueError, "Local edit detected"):
            installer.plan(self.target)
        script.write_bytes((ROOT / "bundle" / installer.HOOK_SCRIPT).read_bytes())
        path = self.target / "hooks.json"
        document = json.loads(path.read_text())
        document["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"] = 1
        document["hooks"]["Stop"] = [{"hooks": [{"type": "command", "command": "echo keep-me"}]}]
        path.write_text(json.dumps(document, indent=2) + "\n")
        edited = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "Local edit detected"):
            installer.plan(self.target)
        self.assertEqual(path.read_bytes(), edited)
        desired, old = installer.plan(self.target, overwrite_local=True)
        backup = installer.apply(self.target, desired, old)
        self.assertEqual((backup / "hooks.json").read_bytes(), edited)
        restored = json.loads(path.read_text())
        self.assertEqual(restored["hooks"]["Stop"][0]["hooks"][0]["command"], "echo keep-me")
        self.assertEqual(self.hook_group(restored)["hooks"][0]["timeout"], 10)
        self.assert_managed_command(self.hook_group(restored)["hooks"][0]["command"])

    def test_mixed_handler_group_is_not_replaced(self):
        self.install()
        path = self.target / "hooks.json"
        document = json.loads(path.read_text())
        document["hooks"]["PreToolUse"][0]["hooks"].append(
            {"type": "command", "command": "echo user-in-same-group"})
        path.write_text(json.dumps(document) + "\n")
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "reconcile manually"):
            installer.plan(self.target, overwrite_local=True)
        self.assertEqual(path.read_bytes(), original)

    def test_inline_hooks_receive_the_managed_group_without_hooks_json(self):
        self.target.mkdir()
        original = '''model = "my-root-model"

[[hooks.Stop]]

[[hooks.Stop.hooks]]
type = "command"
command = "echo inline-stop"

[[hooks.PreToolUse]]
matcher = "^Bash$"

[[hooks.PreToolUse.hooks]]
type = "command"
command = "echo inline-bash"
'''
        (self.target / "config.toml").write_text(original)
        backup = self.install()
        self.assertFalse((self.target / "hooks.json").exists())
        self.assertEqual((backup / "config.toml").read_text(), original)
        parsed = tomllib.loads((self.target / "config.toml").read_text())
        self.assertEqual(parsed["model"], "my-root-model")
        self.assertEqual(parsed["hooks"]["Stop"][0]["hooks"][0]["command"], "echo inline-stop")
        pre = parsed["hooks"]["PreToolUse"]
        self.assertEqual(pre[0]["matcher"], "^Bash$")
        self.assertEqual(pre[0]["hooks"][0]["command"], "echo inline-bash")
        self.assertEqual(pre[1]["matcher"], "^collaborationspawn_agent$")
        self.assert_managed_command(pre[1]["hooks"][0]["command"])
        config_mtime = (self.target / "config.toml").stat().st_mtime_ns
        self.assertIsNone(self.install())
        self.assertEqual((self.target / "config.toml").stat().st_mtime_ns, config_mtime)
        self.assertFalse((self.target / "hooks.json").exists())

    def test_hooks_json_and_inline_hooks_are_not_both_rewritten(self):
        self.target.mkdir()
        config = '''model = "keep-me"

[[hooks.PreToolUse]]
matcher = "^Bash$"

[[hooks.PreToolUse.hooks]]
type = "command"
command = "echo inline-user"
'''
        (self.target / "config.toml").write_text(config)
        (self.target / "hooks.json").write_text(json.dumps({
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo json-user"}]}]}
        }, indent=2) + "\n")
        self.install()
        parsed = tomllib.loads((self.target / "config.toml").read_text())
        self.assertEqual(parsed["model"], "keep-me")
        self.assertEqual(len(parsed["hooks"]["PreToolUse"]), 1)
        self.assertEqual(parsed["hooks"]["PreToolUse"][0]["hooks"][0]["command"], "echo inline-user")
        document = json.loads((self.target / "hooks.json").read_text())
        self.assertEqual(document["hooks"]["Stop"][0]["hooks"][0]["command"], "echo json-user")
        self.assertEqual(self.hook_group(document)["matcher"], "^collaborationspawn_agent$")

    def test_invalid_hooks_json_does_not_write(self):
        self.target.mkdir()
        path = self.target / "hooks.json"
        path.write_text("{not json")
        with self.assertRaisesRegex(ValueError, "Invalid hooks.json"):
            installer.plan(self.target)
        self.assertEqual([item.name for item in self.target.iterdir()], ["hooks.json"])
        self.assertEqual(path.read_text(), "{not json")
        path.write_text("[]")
        with self.assertRaisesRegex(ValueError, "hooks.json must be a JSON object"):
            installer.plan(self.target)
        self.assertEqual(path.read_text(), "[]")

    def test_hooks_json_and_hooks_directory_symlinks_are_refused(self):
        self.target.mkdir()
        outside = Path(self.temp.name) / "outside-hooks.json"
        outside.write_text("{}")
        (self.target / "hooks.json").symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            installer.plan(self.target)
        self.assertEqual(outside.read_text(), "{}")
        (self.target / "hooks.json").unlink()
        outside_dir = Path(self.temp.name) / "outside-hooks"
        outside_dir.mkdir()
        marker = outside_dir / "force_fork_turns_none.py"
        marker.write_text("untouched")
        (self.target / "hooks").symlink_to(outside_dir, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            installer.plan(self.target)
        self.assertEqual(marker.read_text(), "untouched")

    def test_readonly_astra_roles_disable_supported_features(self):
        self.install()
        for name in ("astra_explorer", "astra_locator", "astra_reviewer", "astra_evaluator"):
            parsed = tomllib.loads((self.target / f"agents/{name}.toml").read_text())
            self.assertEqual(parsed["features"]["apps"], False)
            self.assertEqual(parsed["features"]["plugins"], False)
            self.assertEqual(parsed["features"]["memories"], False)
            self.assertEqual(parsed["features"]["request_permissions_tool"], False)
            self.assertNotIn("shell_tool", parsed.get("features", {}))
        worker = tomllib.loads((self.target / "agents/astra_worker.toml").read_text())
        self.assertNotIn("features", worker)

    def test_inline_hooks_receive_reviewer_subagent_start(self):
        self.target.mkdir()
        original = """model = "my-root-model"

[[hooks.Stop]]

[[hooks.Stop.hooks]]
type = "command"
command = "echo inline-stop"
"""
        (self.target / "config.toml").write_text(original)
        self.install()
        self.assertFalse((self.target / "hooks.json").exists())
        parsed = tomllib.loads((self.target / "config.toml").read_text())
        reviewer = [g for g in parsed["hooks"]["SubagentStart"]
                    if g.get("matcher") == "^astra_reviewer$"]
        self.assertEqual(len(reviewer), 1)
        self.assert_managed_command(
            reviewer[0]["hooks"][0]["command"], installer.REVIEWER_HOOK_SCRIPT)

    def test_default_install_enables_hooks_feature_and_installs_common_helper(self):
        self.install()
        config = tomllib.loads((self.target / "config.toml").read_text())
        self.assertIs(config["features"]["hooks"], True)
        self.assertTrue((self.target / "_kit_common.py").is_file())



if __name__ == "__main__":
    unittest.main()
