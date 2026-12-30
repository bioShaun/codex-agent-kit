import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("protocol_installer", ROOT / "install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class ProtocolBundleTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / ".work"
        work.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="protocol-", dir=work)
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.target = self.base / "codex home"

    def install(self):
        desired, old = installer.plan(self.target)
        installer.apply(self.target, desired, old)

    def run_workflow(self, *args):
        return subprocess.run([sys.executable, str(self.target / "review-workflow.py"), *args],
                              capture_output=True, text=True)

    def test_conditional_routes_available_before_protocol_reads(self):
        self.install()
        entry = (self.target / 'AGENTS.md').read_text()
        for name in ('AGENTS.md', 'astra-planner.md', 'protocols/execution.md'):
            text = (self.target / name).read_text()
            self.assertIn('纯展示', text)
            self.assertNotIn('实质行为变化', text)
        reviewer = tomllib.loads((self.target / 'agents/astra_reviewer.toml').read_text())['developer_instructions']
        self.assertIn('non-blocking', reviewer)
        self.assertIn('unaffected', reviewer)
        self.assertIn('OFF 时跳过本段', entry)
        self.assertIn('大范围探索前', entry)
        self.assertIn('必须委派', entry)
        self.assertIn('独立交付', entry)
        self.assertIn('简单任务', entry)
        for role in ('locator', 'explorer', 'worker_fast', 'worker', 'validator',
                     'validator_complex', 'reviewer'):
            self.assertIn(f'`astra_{role}`', entry)
        self.assertIn('截断', (self.target / 'astra-planner.md').read_text())
        self.assertIn('完成通知', (self.target / 'protocols/execution.md').read_text())
        self.assertNotIn('上游默认偏向显式触发', (self.target / 'protocols/delegation.md').read_text())

    def test_correction_starts_at_first_defect_and_keeps_evidence_limits(self):
        self.install()
        execution = (self.target / 'protocols/execution.md').read_text()
        review = (self.target / 'protocols/review.md').read_text()
        for term in ('首次收到 `REQUEST_CHANGES`', '修复 TaskSpec', '应放行', '应拒绝',
                     '重叠命中', '未命中'):
            self.assertIn(term, execution)
        for term in ('初始遗漏', '修复不完整', '修复引入', '范围变化', '无法确定',
                     '不改变验收', 'fresh Reviewer'):
            self.assertIn(term, review)

    def test_reviewer_receives_coverage_rule_directly(self):
        self.install()
        role = tomllib.loads((self.target / 'agents/astra_reviewer.toml').read_text())
        rules = role['developer_instructions']
        for term in ('first defect', 'related entry points', 'allowed and rejected',
                     'remaining coverage', 'Do not execute project tests unless'):
            self.assertIn(term, rules)
        self.assertEqual(role['sandbox_mode'], 'read-only')

    def test_root_sees_usage_check_and_repair_route_before_review(self):
        self.install()
        entry = (self.target / 'astra-planner.md').read_text()
        execution = (self.target / 'protocols/execution.md').read_text()
        self.assertIn('用户效果验收', entry)
        self.assertIn('重复失败与接管', entry)
        self.assertIn('不给答案', execution)
        self.assertIn('root_takeover', execution)
        self.assertIn('previous_stop', (self.target / 'protocols/review.md').read_text())

    def test_evaluator_is_registered_and_kept_separate_from_reviewer(self):
        self.install()
        config = tomllib.loads((self.target / 'config.toml').read_text())
        self.assertIn('astra_evaluator', config['agents'])
        path = self.target / config['agents']['astra_evaluator']['config_file']
        role = tomllib.loads(path.read_text())
        self.assertEqual((role['model'], role['model_reasoning_effort']), ('gpt-6.3-astra', 'high'))
        self.assertEqual(role['sandbox_mode'], 'read-only')
        self.assertFalse(role['agents']['enabled'])
        for term in ('user-visible', 'BLOCKED', 'PARTIAL', 'source code', 'Never spawn'):
            self.assertIn(term, role['developer_instructions'])
        for file in ('AGENTS.md', 'protocols/delegation.md', 'protocols/tasks.md', 'protocols/execution.md'):
            self.assertIn('astra_evaluator', (self.target / file).read_text())

    def test_installed_goal_and_delivery_rules(self):
        self.install()
        for file, terms in {'AGENTS.md': ['实际收到', '同一目标'],
                            'protocols/tasks.md': ['核对总数', '独占'],
                            'protocols/delegation.md': ['unknown agent_type', '不要重复派发'],
                            'protocols/execution.md': ['真实样板', 'route --history'],
                            'protocols/review.md': ['verify-delivery', 'goal_history']}.items():
            for term in terms:
                self.assertIn(term, (self.target / file).read_text())

    def test_explorer_reuse_depends_on_prior_material(self):
        self.install()
        routing = (self.target / 'protocols/delegation.md').read_text()
        for term in ('复用 Explorer 前', '依赖原始材料', '简短摘要', '不设固定',
                     '不得用旧 Reviewer'):
            self.assertIn(term, routing)

    def test_live_review_and_dispatch_boundaries(self):
        self.install()
        protocols = self.target / 'protocols'
        routing = (protocols / 'delegation.md').read_text()
        review = (protocols / 'review.md').read_text()
        tasks = (protocols / 'tasks.md').read_text()
        explorer = tomllib.loads((self.target / 'agents/astra_explorer.toml').read_text())
        for term in ('send_message', '审查期间', '不得建议', '严重程度', 'fresh Reviewer'):
            self.assertIn(term, review)
        self.assertIn('审查期间', routing)
        for term in ('spawn_agent', 'followup_task', '工作目录', '标准输入', '断言', '普通目录'):
            self.assertIn(term, tasks)
        self.assertIn('non-Git', explorer['developer_instructions'])
        self.assertIn('tracked files', explorer['developer_instructions'])
        self.assertEqual(explorer['sandbox_mode'], 'read-only')

    def test_install_protocol_bundle_and_local_drift(self):
        self.install()
        manifest = self.target / "protocols/manifest.json"
        self.assertTrue(manifest.is_file(), "installer must deploy the split protocol manifest")
        files = json.loads(manifest.read_text())["files"]
        for name in files:
            text = (self.target / name).read_text()
            self.assertNotIn("@@CODEX_HOME", text)
        self.assertIn(str(self.target), (self.target / "protocols/review.md").read_text())
        leaf = self.target / "protocols/delegation.md"
        leaf.write_text(leaf.read_text() + "\nLocal machine edit\n")
        with self.assertRaisesRegex(ValueError, "Local edit detected"):
            installer.plan(self.target)
        desired, old = installer.plan(self.target, overwrite_local=True)
        backup = installer.apply(self.target, desired, old)
        self.assertIn("Local machine edit", (backup / "protocols/delegation.md").read_text())
        desired, old = installer.plan(self.target)
        self.assertEqual(desired, old)

    def test_every_protocol_edit_invalidates_prepared_review(self):
        self.install()
        manifest = self.target / "protocols/manifest.json"
        self.assertTrue(manifest.is_file(), "review protocol must include the installed modules")
        status = self.run_workflow("status")
        self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
        token = json.loads(status.stdout)["protocol_sha256"]
        source = self.base / "source"
        source.mkdir()
        (source / "instructions.md").write_text("Review the bounded fixture.\n")
        request = {"review_kind": "code", "scope_id": "protocol-regression",
                   "user_check": {"internal_reason": "protocol hash regression fixture"},
                   "isolation_requirement": "ordinary", "instructions_file": "instructions.md",
                   "files": ["instructions.md"], "required_files": ["instructions.md"]}
        spec_path = source / "spec.json"
        spec_path.write_text(json.dumps(request))
        package = self.base / "package"
        result = self.run_workflow("prepare", "--spec", str(spec_path), "--output", str(package),
                                   "--protocol-sha256", token)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.run_workflow("check", str(package)).returncode, 0)
        files = json.loads(manifest.read_text())["files"] + ["protocols/manifest.json"]
        for name in files:
            with self.subTest(file=name):
                path = self.target / name
                saved = path.read_bytes()
                path.write_bytes(saved + b"\n")
                try:
                    changed = self.run_workflow("status")
                    self.assertEqual(changed.returncode, 0, changed.stdout)
                    self.assertNotEqual(json.loads(changed.stdout)["protocol_sha256"], token)
                    checked = self.run_workflow("check", str(package))
                    self.assertEqual(checked.returncode, 2, checked.stdout)
                    self.assertIn("protocol_sha256", json.loads(checked.stdout)["contract_error"])
                    rejected = self.run_workflow("prepare", "--spec", str(spec_path),
                                                "--output", str(self.base / "stale"),
                                                "--protocol-sha256", token)
                    self.assertEqual(rejected.returncode, 2, rejected.stdout)
                    self.assertIn("stale", json.loads(rejected.stdout)["contract_error"])
                    self.assertFalse((self.base / "stale").exists())
                finally:
                    path.write_bytes(saved)
        missing = self.target / "protocols/review.md"
        missing.rename(self.target / "review.saved")
        failed = self.run_workflow("status")
        self.assertEqual(failed.returncode, 2, failed.stdout)
        self.assertIn("protocols/review.md", json.loads(failed.stdout)["contract_error"])

    def test_upgrade_preserves_machine_settings_and_installs_modules(self):
        self.target.mkdir()
        old = b"Old monolithic protocol\n"
        (self.target / "astra-planner.md").write_bytes(old)
        (self.target / installer.STATE).write_text(json.dumps({"version": 1, "files": {
            "astra-planner.md": installer.digest(old)}}))
        (self.target / "config.toml").write_text('model = "machine-specific"\n')
        self.install()
        self.assertTrue((self.target / "protocols/review.md").is_file(),
                        "upgrading the monolithic kit must install the review module")
        self.assertIn("machine-specific", (self.target / "config.toml").read_text())
        self.assertEqual(self.run_workflow("status").returncode, 0)

    def test_manifest_rejects_escaping_paths_and_missing_modules_before_writes(self):
        bundle = self.base / "bundle"
        shutil.copytree(ROOT / "bundle", bundle)
        manifest = bundle / "protocols/manifest.json"
        self.assertTrue(manifest.is_file(), "bundle must declare the complete protocol file set")
        saved = manifest.read_text()
        from unittest.mock import patch
        for names in (["astra-planner.md", "../outside.md"],
                      ["astra-planner.md", "protocols/missing.md"],
                      ["astra-planner.md", "astra-planner.md"]):
            with self.subTest(files=names):
                manifest.write_text(json.dumps({"version": 1, "files": names}))
                with patch.object(installer, "BUNDLE", bundle):
                    with self.assertRaises((ValueError, OSError)):
                        installer.plan(self.target)
                self.assertFalse(self.target.exists())
        manifest.write_text(saved)


if __name__ == "__main__":
    unittest.main()
