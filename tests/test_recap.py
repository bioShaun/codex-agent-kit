import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RecapTests(unittest.TestCase):
    def setUp(self):
        (ROOT / '.work').mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=ROOT / '.work')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.db = sqlite3.connect(self.base / 'state_5.sqlite')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE threads (rollout_path TEXT, updated_at INTEGER)')
        self.begin = '2025-12-25T00:00:00+08:00'
        self.end = '2025-12-26T00:00:00+08:00'

    def call(self, *args, ok=True):
        result = subprocess.run([sys.executable, ROOT / 'recap.py', *args,
                                 '--home', self.base, '--store', self.base / 'reports'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout

    def log(self, name, role, hour, verdict='PASS (code)', root='t'):
        meta = {'id': name, 'source': 'vscode'}
        if role:
            sub = {'other': 'guardian'} if role == 'guardian' else {'thread_spawn': {'agent_role': role}}
            meta.update(source={'subagent': sub}, parent_thread_id='main')
        stamp = f'2025-12-25T{hour:02d}:00:00Z'
        events = [{'type': 'session_meta', 'timestamp': stamp, 'payload': meta}]
        for kind in ('task_started', 'task_complete'):
            events.append({'type': 'event_msg', 'timestamp': stamp, 'payload': {
                'type': kind, 'turn_id': root, 'root_turn_id': root, 'last_agent_message': verdict+'\nSECRET'}})
        for thread in (name, name, 'foreign'):
            events.append({'type': 'token_usage_record', 'timestamp': stamp, 'payload': {
                'thread_id': thread, 'turn_id': root, 'root_turn_id': root, 'response_id': 'same',
                'usage': {'input_tokens': 10, 'cached_input_tokens': 6, 'output_tokens': 3}}})
        path = self.base / name
        path.write_text('\n'.join(map(json.dumps, events))+'\n')
        self.db.execute('INSERT INTO threads VALUES (?, 1900000000)', (str(path),))
        self.db.commit()

    def scan(self, *args):
        path = Path(self.call('scan', *args).splitlines()[0])
        text = (path / 'metrics.json').read_text()
        self.assertNotIn('SECRET', text)
        return path, json.loads(text)

    def test_windows_dedup_and_separate_review_sequences(self):
        self.log('main', None, 1)
        self.log('g', 'guardian', 2)
        self.log('a', 'astra_reviewer', 3, 'REQUEST_CHANGES (code)')
        self.log('b', 'astra_reviewer', 4)
        self.log('c', 'astra_reviewer', 5, 'PASS (final)')
        self.log('later', 'astra_worker', 16)
        _, data = self.scan('--since', self.begin, '--until', self.end)
        self.assertEqual(data['roles']['guardian']['uncached'], 4)
        self.assertEqual(data['roles']['astra_reviewer']['uncached'], 12)
        self.assertNotIn('astra_worker', data['roles'])
        self.assertEqual([r['rounds'] for r in data['reviews']], [2, 1])
        self.assertEqual(data['reviews'][0]['repeat_uncached'], 4)

    def test_only_explicit_finished_handoff_advances_cursor(self):
        self.log('main', None, 1)
        self.log('later', 'astra_reviewer', 16)
        path, _ = self.scan('--since', self.begin, '--until', self.end)
        self.call('scan', ok=False)
        self.call('finish', str(path), ok=False)
        (path / 'notes.md').write_text('## 本轮总结\n本轮正常\n## 下一轮计划\n核对未完项')
        self.call('finish', str(path))
        self.assertIn('核对未完项', self.call('status'))
        self.call('finish', str(path), ok=False)
        _, data = self.scan('--until', '2025-12-27T00:00:00+08:00')
        self.assertEqual(data['since'], self.end)
        self.assertEqual(data['reviews'][0]['status'], 'cross_window')
        self.assertEqual(data['roles']['astra_reviewer']['uncached'], 4)

    def test_same_phase_restarts_after_pass_and_unfinished_is_excluded(self):
        self.log('main', None, 1)
        self.log('a', 'astra_reviewer', 2)
        self.log('b', 'astra_reviewer', 3, 'BLOCKED (code)')
        self.log('c', 'astra_reviewer', 4)
        self.log('d', 'astra_reviewer', 5, 'REQUEST_CHANGES (code)')
        _, data = self.scan('--since', self.begin, '--until', self.end)
        self.assertEqual([r['rounds'] for r in data['reviews']], [1, 2, 1])
        self.assertEqual(data['summary']['closed'], 2)
        self.assertEqual(data['summary']['open_groups'], 1)
        self.assertEqual(data['summary']['first_pass'], 1)

    def test_stale_draft_cannot_overwrite_last_handoff(self):
        self.log('main', None, 1)
        old, _ = self.scan('--since', self.begin, '--until', self.end)
        new, _ = self.scan('--since', self.begin, '--until', self.end)
        for folder in (old, new):
            (folder / 'notes.md').write_text('## 本轮总结\n已核对\n## 下一轮计划\n核查回归')
        self.call('finish', str(new))
        self.call('finish', str(old), ok=False)
        self.assertIn(str(new), self.call('status'))

    def test_quality_only_uses_explicit_labels_and_verified_attribution(self):
        self.log('main', None, 1)
        self.log('ttaaaaa', 'astra_reviewer', 2,
                 'REQUEST_CHANGES (code)\n1. **P2 · one**\n2. **P1 · two**\n3. **P2 · three**')
        self.log('ttbbbbb', 'astra_reviewer', 3,
                 'REQUEST_CHANGES (code)\n历史 P0 已关闭；原因不明。\n```\nP1: sample\n```')
        self.log('ttccccc', 'astra_reviewer', 4, 'BLOCKED (code)\n**independence**：收到判定建议')
        self.log('ttddddd', 'astra_reviewer', 5, 'PASS (code)\nP0: closed')
        folder, data = self.scan('--since', self.begin, '--until', self.end)
        self.assertEqual(data['summary'].get('highest_severity'), {'P1': 1, 'unknown': 1})
        self.assertEqual(data['summary']['independence_blocks'], 1)
        self.assertEqual(data['reviews'][0]['severity'], ['P1', 'unknown', None, None])
        notes = '## 本轮总结\n已核对\n归因[{}]：修复不完整、修复引入\n## 下一轮计划\n核查回归'
        for invalid in ('zzzzz', 'ccccc', 'ddddd'):
            (folder / 'notes.md').write_text(notes.format(invalid))
            self.call('finish', str(folder), ok=False)
        (folder / 'notes.md').write_text(notes.format('bbbbb'))
        self.call('finish', str(folder))
        final = json.loads((folder / 'metrics.json').read_text())
        self.assertEqual(final['summary']['origins'], {'修复不完整': 1, '修复引入': 1, '未核对': 1})
        self.assertNotIn('SECRET', str(final))

    def test_reject_ambiguous_or_duplicate_attribution(self):
        self.log('main', None, 1)
        for name in ('a12345', 'b12345'):
            self.log(name, 'astra_reviewer', 2, 'REQUEST_CHANGES (final)\n- [P3] late')
        folder, data = self.scan('--since', self.begin, '--until', self.end)
        self.assertEqual(data['summary'].get('highest_severity'), {'P3': 2})
        for labels in ('归因[12345]: 初始遗漏', '归因[a12345]: 猜测',
                       '归因[a12345]: 初始遗漏\n归因[a12345]: 修复引入'):
            (folder / 'notes.md').write_text('## 本轮总结\n' + labels + '\n## 下一轮计划\n检查')
            self.call('finish', str(folder), ok=False)

    def test_scan_tolerates_missing_empty_and_truncated_rollouts(self):
        self.log('main', None, 1)
        missing = self.base / 'missing.jsonl'
        empty = self.base / 'empty.jsonl'
        empty.write_text('')
        truncated = self.base / 'truncated.jsonl'
        header = {'type': 'session_meta', 'timestamp': '2025-12-25T02:00:00Z',
                  'payload': {'id': 'trunc', 'source': 'vscode'}}
        truncated.write_text(json.dumps(header) + '\n{"type":"event_msg"\n')
        for p in (missing, empty, truncated):
            self.db.execute('INSERT INTO threads VALUES (?, 1900000000)', (str(p),))
        self.db.commit()
        _, data = self.scan('--since', self.begin, '--until', self.end)
        self.assertEqual(len(data['warnings']['skipped_rollouts']), 2)
        self.assertEqual(len(data['warnings']['partial_lines']), 1)

    def test_cross_window_review_marks_partial_uncached_as_none(self):
        self.log('main', None, 1)
        meta = {'id': 'cross', 'source': {'subagent': {'thread_spawn': {'agent_role': 'astra_reviewer'}}},
                'parent_thread_id': 'main'}
        events = [
            {'type': 'session_meta', 'timestamp': '2025-12-24T15:00:00Z', 'payload': meta},
            {'type': 'event_msg', 'timestamp': '2025-12-24T15:00:00Z',
             'payload': {'type': 'task_started', 'turn_id': 't1', 'root_turn_id': 'rt'}},
            {'type': 'token_usage_record', 'timestamp': '2025-12-24T15:30:00Z',
             'payload': {'thread_id': 'cross', 'turn_id': 't1', 'response_id': 'r1',
                         'usage': {'input_tokens': 10, 'cached_input_tokens': 2, 'output_tokens': 1}}},
            {'type': 'token_usage_record', 'timestamp': '2025-12-25T02:00:00Z',
             'payload': {'thread_id': 'cross', 'turn_id': 't1', 'response_id': 'r2',
                         'usage': {'input_tokens': 10, 'cached_input_tokens': 6, 'output_tokens': 2}}},
            {'type': 'event_msg', 'timestamp': '2025-12-25T02:05:00Z',
             'payload': {'type': 'task_complete', 'turn_id': 't1', 'root_turn_id': 'rt',
                         'last_agent_message': 'PASS (code)\n'}},
        ]
        path = self.base / 'cross.jsonl'
        path.write_text('\n'.join(map(json.dumps, events)) + '\n')
        self.db.execute('INSERT INTO threads VALUES (?, 1900000000)', (str(path),))
        self.db.commit()
        _, data = self.scan('--since', self.begin, '--until', self.end)
        self.assertEqual(len(data['reviews']), 1)
        self.assertIsNone(data['reviews'][0]['uncached'])

    def test_open_long_and_open_uncached_summary(self):
        self.log('main', None, 1)
        for i in range(5):
            self.log(f'open{i}', 'astra_reviewer', 2 + i, 'REQUEST_CHANGES (code)')
        _, data = self.scan('--since', self.begin, '--until', self.end)
        self.assertEqual(data['summary']['closed'], 0)
        self.assertEqual(data['summary']['long'], 0)
        self.assertEqual(data['summary']['open_groups'], 1)
        self.assertEqual(data['summary']['open_long'], 1)
        self.assertEqual(data['summary']['open_uncached'], 20)

        meta = {'id': 'partial_open', 'source': {'subagent': {'thread_spawn': {'agent_role': 'astra_reviewer'}}},
                'parent_thread_id': 'main'}
        events = [
            {'type': 'session_meta', 'timestamp': '2025-12-24T15:00:00Z', 'payload': meta},
            {'type': 'event_msg', 'timestamp': '2025-12-24T15:00:00Z',
             'payload': {'type': 'task_started', 'turn_id': 't1', 'root_turn_id': 't'}},
            {'type': 'token_usage_record', 'timestamp': '2025-12-24T15:30:00Z',
             'payload': {'thread_id': 'partial_open', 'turn_id': 't1', 'response_id': 'r1',
                         'usage': {'input_tokens': 10, 'cached_input_tokens': 2, 'output_tokens': 1}}},
            {'type': 'token_usage_record', 'timestamp': '2025-12-25T08:00:00Z',
             'payload': {'thread_id': 'partial_open', 'turn_id': 't1', 'response_id': 'r2',
                         'usage': {'input_tokens': 10, 'cached_input_tokens': 6, 'output_tokens': 2}}},
            {'type': 'event_msg', 'timestamp': '2025-12-25T08:05:00Z',
             'payload': {'type': 'task_complete', 'turn_id': 't1', 'root_turn_id': 't',
                         'last_agent_message': 'REQUEST_CHANGES (final)\n'}},
        ]
        path = self.base / 'partial_open.jsonl'
        path.write_text('\n'.join(map(json.dumps, events)) + '\n')
        self.db.execute('INSERT INTO threads VALUES (?, 1900000000)', (str(path),))
        self.db.commit()
        _, data = self.scan('--since', self.begin, '--until', self.end)
        self.assertEqual(data['summary']['open_groups'], 2)
        self.assertEqual(data['summary']['open_long'], 1)
        self.assertIsNone(data['summary']['open_uncached'])
