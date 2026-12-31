import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("protocol_installer", ROOT / "install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def _strip_code_fences(text: str) -> str:
    lines = []
    fence = None
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if fence is None:
                fence = marker
                continue
            if stripped.startswith(marker):
                fence = None
                continue
        if fence is None:
            lines.append(line)
    return "\n".join(lines)


def _github_slug(heading: str) -> str:
    text = heading.strip().lower()
    text = re.sub(r"[`*_]", "", text)
    text = re.sub(r"[^\w\s\u4e00-\u9fff-]", "", text)
    text = re.sub(r"\s+", "-", text.strip())
    return text


def _heading_slugs(path: Path) -> set[str]:
    slugs: set[str] = set()
    content = _strip_code_fences(path.read_text(encoding="utf-8"))
    for match in re.finditer(r"^#{1,6}\s+(.+?)\s*$", content, re.M):
        slugs.add(_github_slug(match.group(1)))
    return slugs


def _parse_role_table(path: Path) -> dict[str, tuple[str, str]]:
    """Extract (model, effort) for every astra_* role listed in markdown tables."""
    found: dict[str, tuple[str, str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 3:
            continue
        role_cell, model_cell, effort_cell = cells[0], cells[1], cells[2]
        model = model_cell.strip("`").strip()
        effort = effort_cell.strip("`").strip()
        names = re.findall(r"astra_[a-z_]+", role_cell)
        for name in names:
            found[name] = (model, effort)
    return found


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
        return subprocess.run(
            [sys.executable, str(self.target / "review-workflow.py"), *args],
            capture_output=True,
            text=True,
        )

    def test_protocol_manifest_matches_bundle_protocols_directory(self):
        manifest = json.loads((ROOT / "bundle/protocols/manifest.json").read_text(encoding="utf-8"))
        listed = set(manifest["files"])
        self.assertIn("astra-planner.md", listed)
        on_disk = {
            f"protocols/{path.name}"
            for path in (ROOT / "bundle/protocols").glob("*.md")
        }
        on_disk.add("astra-planner.md")
        self.assertEqual(listed, on_disk, "manifest.json must match bundle/protocols/*.md exactly")
        for rel in listed:
            self.assertTrue((ROOT / "bundle" / rel).is_file(), f"missing manifest file: {rel}")

    def test_all_relative_markdown_links_and_anchors_resolve(self):
        docs = [
            ROOT / "README.md",
            ROOT / "AGENTS.md",
            *sorted((ROOT / "docs").glob("*.md")),
            ROOT / "bundle/astra-planner.md",
            *sorted((ROOT / "bundle/protocols").glob("*.md")),
        ]
        link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        for doc in docs:
            cleaned = _strip_code_fences(doc.read_text(encoding="utf-8"))
            for match in link_re.finditer(cleaned):
                raw_target = match.group(1).strip()
                if raw_target.startswith(("http://", "https://", "mailto:", "@@CODEX_HOME")):
                    continue
                rel_path, _, anchor = raw_target.partition("#")
                target_file = (doc.parent / rel_path).resolve() if rel_path else doc.resolve()
                with self.subTest(doc=doc.relative_to(ROOT), link=raw_target):
                    self.assertTrue(target_file.exists(), f"broken link target: {target_file}")
                    if anchor and target_file.suffix == ".md":
                        self.assertIn(
                            anchor,
                            _heading_slugs(target_file),
                            f"missing anchor #{anchor} in {target_file}",
                        )

    def test_role_tables_match_agent_tomls(self):
        tomls = {}
        for role_path in sorted((ROOT / "bundle/agents").glob("astra_*.toml")):
            parsed = tomllib.loads(role_path.read_text(encoding="utf-8"))
            tomls[parsed["name"]] = (parsed["model"], parsed["model_reasoning_effort"])
        self.assertTrue(tomls)
        for doc in (ROOT / "README.md", ROOT / "bundle/protocols/delegation.md"):
            with self.subTest(doc=doc.relative_to(ROOT)):
                table = _parse_role_table(doc)
                self.assertEqual(table, tomls, f"role table in {doc.name} drifted from bundle/agents/*.toml")

    def test_no_verbatim_duplicate_paragraphs_across_protocols(self):
        files = [
            ROOT / "bundle/astra-planner.md",
            *sorted((ROOT / "bundle/protocols").glob("*.md")),
        ]
        seen: dict[str, Path] = {}
        for path in files:
            body = _strip_code_fences(path.read_text(encoding="utf-8"))
            for block in re.split(r"\n\s*\n", body):
                lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
                if not lines or all(ln.startswith(("|", "#")) for ln in lines):
                    continue
                normalized = " ".join(lines)
                if len(normalized) < 80:
                    continue
                with self.subTest(file=path.name, snippet=normalized[:40]):
                    self.assertNotIn(
                        normalized,
                        seen,
                        f"duplicate paragraph in {path.name} and {seen.get(normalized, path).name}",
                    )
                    seen[normalized] = path

    def test_astra_agent_tomls_share_required_boundaries(self):
        for role_path in sorted((ROOT / "bundle/agents").glob("astra_*.toml")):
            parsed = tomllib.loads(role_path.read_text(encoding="utf-8"))
            with self.subTest(role=role_path.name):
                self.assertFalse(parsed["agents"]["enabled"])
                self.assertIn(parsed["sandbox_mode"], ("read-only", "workspace-write"))
                instructions = parsed["developer_instructions"].lower()
                self.assertIn("subagent", instructions)
                self.assertTrue(
                    "never spawn" in instructions or "do not spawn" in instructions,
                    f"{role_path.name} must forbid spawning subagents",
                )
                if parsed["sandbox_mode"] == "read-only":
                    features = parsed.get("features", {})
                    for key in ("apps", "plugins", "memories", "request_permissions_tool"):
                        self.assertIs(features.get(key), False, f"{role_path.name} must disable {key}")
                    self.assertNotIn("shell_tool", features)
                else:
                    self.assertNotIn("features", parsed)

    def test_managed_instruction_templates_install_cleanly(self):
        self.install()
        entry = (self.target / "AGENTS.md").read_text(encoding="utf-8")
        self.assertNotIn("@@CODEX_HOME", entry)
        self.assertIn(installer.SCOPE_BEGIN, entry)
        self.assertIn(installer.SCOPE_END, entry)
        self.assertIn(installer.BEGIN, entry)
        self.assertIn(installer.END, entry)
        self.assertIn(str(self.target / "astra-planner.md"), entry)

    def test_evaluator_is_registered_and_kept_separate_from_reviewer(self):
        self.install()
        config = tomllib.loads((self.target / "config.toml").read_text())
        self.assertIn("astra_evaluator", config["agents"])
        path = self.target / config["agents"]["astra_evaluator"]["config_file"]
        role = tomllib.loads(path.read_text())
        self.assertEqual((role["model"], role["model_reasoning_effort"]), ("gpt-6.3-astra", "high"))
        self.assertEqual(role["sandbox_mode"], "read-only")
        self.assertFalse(role["agents"]["enabled"])
        self.assertIn("astra_evaluator", (self.target / "AGENTS.md").read_text())
        self.assertIn("astra_evaluator", (self.target / "protocols/delegation.md").read_text())
        self.assertIn("astra_evaluator", (self.target / "protocols/tasks.md").read_text())
        self.assertIn("astra_evaluator", (self.target / "protocols/execution.md").read_text())

    def test_install_protocol_bundle_and_local_drift(self):
        self.install()
        manifest = self.target / "protocols/manifest.json"
        self.assertTrue(manifest.is_file(), "installer must deploy the split protocol manifest")
        files = json.loads(manifest.read_text())["files"]
        for name in files:
            text = (self.target / name).read_text()
            self.assertNotIn("@@CODEX_HOME", text)
        self.assertIn(str(self.target), (self.target / "protocols/delegation.md").read_text())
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
        request = {
            "review_kind": "code",
            "scope_id": "protocol-regression",
            "user_check": {"internal_reason": "protocol hash regression fixture"},
            "isolation_requirement": "ordinary",
            "instructions_file": "instructions.md",
            "files": ["instructions.md"],
            "required_files": ["instructions.md"],
        }
        spec_path = source / "spec.json"
        spec_path.write_text(json.dumps(request))
        package = self.base / "package"
        result = self.run_workflow(
            "prepare", "--spec", str(spec_path), "--output", str(package),
            "--protocol-sha256", token,
        )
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
                    rejected = self.run_workflow(
                        "prepare", "--spec", str(spec_path),
                        "--output", str(self.base / "stale"),
                        "--protocol-sha256", token,
                    )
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
        self.assertTrue(
            (self.target / "protocols/review.md").is_file(),
            "upgrading the monolithic kit must install the review module",
        )
        self.assertIn("machine-specific", (self.target / "config.toml").read_text())
        self.assertEqual(self.run_workflow("status").returncode, 0)

    def test_manifest_rejects_escaping_paths_and_missing_modules_before_writes(self):
        bundle = self.base / "bundle"
        shutil.copytree(ROOT / "bundle", bundle)
        manifest = bundle / "protocols/manifest.json"
        self.assertTrue(manifest.is_file(), "bundle must declare the complete protocol file set")
        saved = manifest.read_text()
        for names in (
            ["astra-planner.md", "../outside.md"],
            ["astra-planner.md", "protocols/missing.md"],
            ["astra-planner.md", "astra-planner.md"],
        ):
            with self.subTest(files=names):
                manifest.write_text(json.dumps({"version": 1, "files": names}))
                with patch.object(installer, "BUNDLE", bundle):
                    with self.assertRaises((ValueError, OSError)):
                        installer.plan(self.target)
                self.assertFalse(self.target.exists())
        manifest.write_text(saved)


if __name__ == "__main__":
    unittest.main()
