"""Regression coverage for telemetry from several turns of one child."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class MetricsTests(unittest.TestCase):
    def test_guardian_is_distinct_without_changing_parent_roles(self):
        work = ROOT / '.work'
        work.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as directory:
            base = Path(directory)
            stamp = '2026-12-23T00:00:00Z'
            entries = []
            for name, source in [('main', 'vscode'), ('approval', {'subagent': {'other': 'guardian'}}),
                                 ('review', {'subagent': {'thread_spawn': {'parent_thread_id': 'main'}}}),
                                 ('other', {'subagent': {'other': 'future'}})]:
                meta = {'id': name, 'source': source}
                if name != 'main':
                    meta['parent_thread_id'] = 'main'
                events = [{'type': 'session_meta', 'payload': meta}]
                for event in ('task_started', 'task_complete'):
                    events.append({'timestamp': stamp, 'type': 'event_msg',
                                   'payload': {'type': event, 'turn_id': 't'}})
                events.extend([{'timestamp': stamp, 'type': 'token_usage_record', 'payload': {
                    'thread_id': name, 'turn_id': 't', 'response_id': 'r',
                    'usage': {'input_tokens': 5, 'cached_input_tokens': 2, 'output_tokens': 1}}}] * 2)
                (base / name).write_text('\n'.join(map(json.dumps, events)))
                entries.append({'role': 'root' if name == 'main' else 'child',
                                'rollout': name, 'turn_ids': ['t']})
            spec = base / 'spec.json'
            spec.write_text(json.dumps({'work_id': 'w', 'project': 'p', 'task_type': 'test',
                                        'started_at': stamp, 'outcome': 'UNKNOWN', 'threads': entries}))
            cmd = [sys.executable, ROOT / 'bundle/work-package-metrics.py', '--spec', spec]
            result = json.loads(subprocess.check_output(cmd))
            self.assertIn('by_thread_kind', result)
            self.assertEqual({r['kind']: r['responses'] for r in result['by_thread_kind']},
                             {'root': 1, 'guardian': 1, 'delegated': 1, 'unknown': 1})
            self.assertEqual(result['threads'][1]['role'], 'child')
            self.assertEqual(result['threads'][1]['kind'], 'guardian')
            self.assertEqual(result['known_usage']['input_tokens'], 20)
            (base / 'main').write_text((base / 'main').read_text().replace(
                '"vscode"', '{"subagent": {"other": "guardian"}}'))
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)

    def test_partial_turn_only_affects_its_selected_entry(self):
        work = ROOT / ".work"
        work.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as directory:
            base = Path(directory)
            stamp = "2026-01-01T00:00:00Z"
            for thread, parent in (("root", None), ("child", "root")):
                events = [{"type": "session_meta", "payload": {
                    "id": thread, "parent_thread_id": parent, "source": "cli"}}]
                for event in ("task_started", "task_complete"):
                    events.append({"timestamp": stamp, "type": "event_msg",
                                   "payload": {"type": event, "turn_id": "done"}})
                events.append({"timestamp": stamp, "type": "token_usage_record", "payload": {
                    "thread_id": thread, "turn_id": "done", "response_id": "r",
                    "usage": {"input_tokens": 5, "cached_input_tokens": 2, "output_tokens": 1}}})
                (base / thread).write_text("\n".join(map(json.dumps, events)), encoding="utf-8")
            entries = [{"role": "root", "rollout": "root", "turn_ids": ["done"]},
                       {"role": "child", "rollout": "child", "turn_ids": ["missing"]},
                       {"role": "child", "rollout": "child", "turn_ids": ["done"]}]
            path = base / "spec.json"
            path.write_text(json.dumps({"work_id": "w", "project": "p", "task_type": "test",
                                        "started_at": stamp, "outcome": "UNKNOWN",
                                        "threads": entries}), encoding="utf-8")
            output = subprocess.check_output(
                [sys.executable, ROOT / "bundle/work-package-metrics.py", "--spec", path])
            result = json.loads(output)
            self.assertIsNone(result["tokens"])
            self.assertIsNone(result["threads"][1]["tokens"])
            self.assertEqual(result["threads"][2]["tokens"], result["threads"][0]["tokens"])
            self.assertEqual(result["known_usage"]["input_tokens"], 10)
