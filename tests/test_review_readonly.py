import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "bundle/review-readonly.sh"


class ReviewReadonlyTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / ".work"
        work.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="readonly-", dir=work)
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.project = self.base / "project"
        self.project.mkdir()
        self.bin_dir = self.base / "bin"
        self.bin_dir.mkdir()
        self.request = self.project / "request.json"
        self.request.write_text(json.dumps({
            "review_kind": "code",
            "scope_id": "ro-test",
            "snapshot_id": "snap-1",
            "isolation_requirement": "strict",
            "instructions": "Neutral review request.",
        }))

    def _mock_codex(self, body: str) -> dict[str, str]:
        codex = self.bin_dir / "codex"
        codex.write_text("#!/usr/bin/env bash\n" + body + "\n")
        codex.chmod(codex.stat().st_mode | stat.S_IXUSR)
        env = dict(os.environ)
        env["PATH"] = f"{self.bin_dir}:{env.get('PATH', '')}"
        return env

    def _phases(self, artifacts: Path) -> list[dict]:
        return [json.loads(line) for line in (artifacts / "timing.jsonl").read_text().splitlines()]

    def test_invalid_parent_effort_fails_before_launching_codex(self):
        marker = self.base / "codex-called"
        env = self._mock_codex(f'touch "{marker}"')
        env["REVIEW_READONLY_PARENT_EFFORT"] = "bogus"
        artifacts = self.base / "artifacts-bad-effort"
        proc = subprocess.run(
            ["bash", str(LAUNCHER), str(self.request), "--artifacts", str(artifacts)],
            cwd=self.project, env=env, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(marker.exists())
        self.assertIn("REVIEW_READONLY_PARENT_EFFORT", proc.stderr)

    def test_scratch_stays_inside_artifacts_and_contract_error_records_check_finished(self):
        pwd_listing = self.base / "pwd-during-run.txt"
        tmpdir_seen = self.base / "tmpdir-during-run.txt"
        env = self._mock_codex(
            f'ls -A "$PWD" > "{pwd_listing}"\n'
            f'printf "%s" "$TMPDIR" > "{tmpdir_seen}"\n'
            'out=""\n'
            'while [[ $# -gt 0 ]]; do\n'
            '  if [[ "$1" == "--output-last-message" ]]; then out="$2"; shift 2; else shift; fi\n'
            'done\n'
            'printf "MALFORMED VERDICT\\n" > "$out"\n'
        )
        artifacts = self.base / "artifacts-contract-error"
        proc = subprocess.run(
            ["bash", str(LAUNCHER), str(self.request), "--artifacts", str(artifacts)],
            cwd=self.project, env=env, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(pwd_listing.read_text().splitlines(), ["request.json"])
        self.assertTrue(tmpdir_seen.read_text().startswith(str(artifacts) + "/"))
        phases = self._phases(artifacts)
        names = [p["phase"] for p in phases]
        self.assertIn("result_check_started", names)
        self.assertIn("result_check_finished", names)
        check_done = next(p for p in phases if p["phase"] == "result_check_finished")
        self.assertEqual(check_done["status"], "2")


if __name__ == "__main__":
    unittest.main()
