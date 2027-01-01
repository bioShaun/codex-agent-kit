import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / "bundle" / "review-workflow.py"
STATE_FIELDS = {
    "scope_id",
    "snapshot_id",
    "code_review",
    "validation",
    "final_acceptance",
    "review_kind",
    "review_verdict",
    "isolation_requirement",
    "evidence_refs",
    "contract_error",
}


class ReviewWorkflowContractErrorTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / ".work"
        work.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="review-", dir=work)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def workflow(self, *args):
        return subprocess.run(
            [sys.executable, str(WORKFLOW), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def protocol_sha256(self):
        result = self.workflow("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["protocol_sha256"]

    def prepare_package(self, kind):
        spec_dir = self.root / f"spec-{kind}"
        spec_dir.mkdir()
        (spec_dir / "instructions.md").write_text("Neutral review instructions.\n")
        spec = {
            "review_kind": kind,
            "scope_id": f"scope-{kind}",
            "isolation_requirement": "ordinary",
            "instructions_file": "instructions.md",
            "user_check": {"internal_reason": "contract fixture, no end user output"},
            "files": ["instructions.md"],
            "required_files": ["instructions.md"],
        }
        if kind == "final":
            (spec_dir / "validation.log").write_text("validator recorded a failing check\n")
            spec["files"] = ["instructions.md", "validation.log"]
            spec["required_files"] = ["instructions.md", "validation.log"]
            spec["validation_evidence"] = ["validation.log"]
        (spec_dir / "spec.json").write_text(json.dumps(spec))
        package = self.root / f"package-{kind}"
        prepared = self.workflow(
            "prepare",
            "--spec",
            str(spec_dir / "spec.json"),
            "--output",
            str(package),
            "--protocol-sha256",
            self.protocol_sha256(),
        )
        self.assertEqual(prepared.returncode, 0, prepared.stdout + prepared.stderr)
        return package

    def test_incremental_focus_requires_ordinary_code_correction_and_baseline(self):
        for kind in ('code', 'final'):
            first = self.prepare_package(kind)
            src = self.root / f'spec-{kind}' / 'spec.json'
            original = json.loads(src.read_text())
            (src.parent / 'prior.md').write_text('Earlier findings and closure evidence')
            for mode in ('baseline_only', 'no_baseline', 'both', 'strict'):
                spec = json.loads(json.dumps(original))
                if mode == 'strict':
                    spec.update(isolation_requirement='strict', budget={
                        'timeout_seconds': 300, 'review_seconds': 210, 'reason': 'isolation fixture'})
                if mode != 'baseline_only':
                    spec.update(prior_returns=1, prior_findings_file='prior.md')
                    for key in ('files', 'required_files'):
                        spec[key].append('prior.md')
                if mode != 'no_baseline':
                    spec['baseline_manifest'] = str(first / 'snapshot.json')
                draft = src.with_name(mode + '.json')
                draft.write_text(json.dumps(spec))
                out = self.root / f'{kind}-{mode}'
                run = self.workflow('prepare', '--spec', str(draft), '--output', str(out),
                                    '--protocol-sha256', self.protocol_sha256())
                self.assertEqual(run.returncode, 0, run.stdout)
                prompt = json.loads((out / 'request.json').read_text())['instructions']
                self.assertIn('non-blocking', prompt)
                self.assertIn('hash every manifest file', prompt)
                self.assertEqual('Incremental focus' in prompt, kind == 'code' and mode == 'both')
                self.assertEqual(self.workflow('check', str(out)).returncode, 0)

    def test_return_checkpoints_and_neutral_request(self):
        first = self.prepare_package('code')
        path = self.root / 'spec-code' / 'spec.json'
        spec = json.loads(path.read_text())
        token = self.protocol_sha256()

        def receive(package, verdict):
            result = self.root / 'result.txt'
            result.write_text(f'{verdict} (code)\nreason: example\n')
            run = self.workflow('receive', str(package), '--result', str(result), '--validation', 'PASS',
                                '--evidence', 'validation.log', '--state-output', str(self.root / 'state.json'))
            self.assertEqual(run.returncode, 0, run.stdout)
            self.assertEqual(set(json.loads((self.root / 'state.json').read_text())), STATE_FIELDS)
            return json.loads(run.stdout)

        self.assertEqual(receive(first, 'REQUEST_CHANGES').get('prior_returns'), 1)
        spec['prior_findings_file'] = 'prior.md'
        (path.parent / 'prior.md').write_text('Prior issue and evidence')
        for key in ('files', 'required_files'):
            spec[key].append('prior.md')

        def prepare(n, decision, error=None):
            src = path.parent / f'round-{n}.json'
            target = self.root / f'round-{n}'
            values = dict(spec)
            if n is not None:
                values['prior_returns'] = n
            if decision is not None:
                values['reassessment'] = decision
            src.write_text(json.dumps(values))
            run = self.workflow('prepare', '--spec', str(src), '--output', str(target), '--protocol-sha256', token)
            if error:
                self.assertEqual(run.returncode, 2, run.stdout)
                self.assertIn(error, json.loads(run.stdout)['contract_error'])
                self.assertFalse(target.exists())
            else:
                self.assertEqual(run.returncode, 0, run.stdout)
                self.assertNotIn('root-private', (target / 'request.json').read_text() + (target / 'brief.md').read_text())
            return target

        for invalid in (None, True, -1, '2'):
            prepare(invalid, None, 'prior_returns')
        for n in (0, 1, 2):
            result = receive(prepare(n, None), 'REQUEST_CHANGES')
            self.assertEqual(result['prior_returns'], n + 1)
            self.assertIn(('入口', '目标', '收敛')[n], result['next_action'])
        prepare(3, None, 'reassessment')
        decision = dict(goal='root-private', remaining='export', reason='required bug', stop_when=' ')
        prepare(3, decision, 'stop_when')
        decision['stop_when'] = 'regression passes or one more failure'
        self.assertNotIn('next_action', receive(prepare(3, decision), 'PASS'))
        prepare(4, decision, 'previous_stop')
        decision['previous_stop'] = 'New input format; previous regression still passes.'
        self.assertIn('方案', receive(prepare(4, decision), 'REQUEST_CHANGES')['next_action'])
        prepare(5, decision, 'strategy')
        decision['strategy'] = 'replace parser after comparing reject and split alternatives'
        prepare(5, decision, 'scope_check')
        decision['scope_check'] = 'limited to parser and tests; no scope expansion'
        result = receive(prepare(6, decision), 'BLOCKED')
        self.assertEqual(result['prior_returns'], 6)
        self.assertNotIn('next_action', result)

    def test_repair_routing_uses_failed_fixes_not_total_reviews(self):
        for owner, count, extra, expected in (
            ('worker', '1', [], 'retry'), ('worker', '2', [], 'root_takeover'),
            ('root', '2', [], 'replan'), ('worker', '0', ['--stop-triggered'], 'replan'),
            ('worker', '0', ['--stalled-reviews', '2'], 'check_outcome'),
            ('worker', '1', ['--unresolved-previews', '2'], 'replan'),
            ('worker', '2', ['--unresolved-previews', '2'], 'replan'),
            ('worker', '2', ['--stalled-reviews', '2'], 'root_takeover'),
            ('worker', '0', ['--stalled-reviews', '1', '--unresolved-previews', '1'], 'retry'),
        ):
            run = self.workflow('route', '--owner', owner, '--failed-fixes', count, *extra)
            self.assertEqual(run.returncode, 0, run.stdout)
            self.assertEqual(json.loads(run.stdout)['action'], expected)
            self.assertEqual(json.loads(run.stdout)['retry_allowed'], expected == 'retry')
        for key in ('--failed-fixes', '--unresolved-previews', '--stalled-reviews'):
            self.assertEqual(self.workflow('route', '--owner', 'worker', '--failed-fixes', '0', key, '-1').returncode, 2)

    def test_goal_history_counts_batches_across_fields_and_ignores_other_goals(self):
        path = self.root / 'history.json'
        rows = []
        def add(goal, batch, status, evidence, owner='worker'):
            rows.append(dict(goal=goal, batch=batch, status=status, owner=owner, evidence=evidence))
        def route():
            path.write_text(json.dumps({'goal_history': rows}))
            return self.workflow('route', '--history', str(path))
        add('language', 'base', 'initial', 'missing translation')
        add('language', 'one', 'failed', 'main sheet now ok, appendix still wrong')
        add('style', 'one', 'failed', 'highlight missing')
        self.assertEqual(json.loads(route().stdout)['action'], 'retry')
        add('language', 'two', 'failed', 'status still wrong')
        result = json.loads(route().stdout)
        self.assertEqual(result['action'], 'root_takeover')
        self.assertEqual(result['goals']['language']['failed_fixes'], 2)
        self.assertEqual(result['goals']['style']['failed_fixes'], 1)
        add('language', 'two', 'failed', 'same batch, different sheet')
        self.assertIn('duplicate', json.loads(route().stdout)['contract_error'])
        rows.pop()
        add('language', 'three', 'passed', 'wrong owner', 'worker')
        self.assertIn('root_takeover', json.loads(route().stdout)['contract_error'])
        rows.pop()
        add('language', 'three', 'failed', 'bool case', 'root')
        self.assertEqual(json.loads(route().stdout)['goals']['language']['failed_fixes'], 1)
        add('language', 'four', 'failed', 'legacy input', 'root')
        self.assertEqual(json.loads(route().stdout)['action'], 'replan')
        add('language', 'five', 'replanned', 'unify translation map', 'root')
        add('language', 'six', 'passed', 'all tabs and both directions pass', 'root')
        rows[-1]['no_review_reason'] = 'standalone presentation check'
        self.assertEqual(json.loads(route().stdout)['goals']['language']['failed_fixes'], 0)
        self.assertEqual(json.loads(route().stdout)['goals']['language']['total_failures'], 4)
        self.assertEqual(self.workflow('route', '--history', str(path), '--owner', 'worker', '--failed-fixes', '0').returncode, 2)

    def test_goal_takeover_persists_after_first_root_failure(self):
        path = self.root / 'history.json'

        def row(batch, owner, status='failed'):
            entry = dict(goal='language', batch=str(batch), owner=owner,
                         status=status, evidence='current result')
            if status == 'passed':
                entry['no_review_reason'] = 'verified closure'
            return entry

        rows = [row(1, 'worker'), row(2, 'worker'), row(3, 'root')]

        def route(history):
            path.write_text(json.dumps({'goal_history': history}))
            return self.workflow('route', '--history', str(path))

        run = route(rows)
        self.assertEqual(run.returncode, 0, run.stdout)
        state = json.loads(run.stdout)['goals']['language']
        self.assertEqual(state['action'], 'retry')
        self.assertEqual(state['required_owner'], 'root')
        self.assertEqual(state['failed_fixes'], 1)
        self.assertEqual(state['total_failures'], 3)
        for status in ('failed', 'pending_review', 'passed'):
            run = route(rows + [row(4, 'worker', status)])
            self.assertEqual(run.returncode, 2, run.stdout)
            self.assertIn('root_takeover', json.loads(run.stdout)['contract_error'])
        closed = json.loads(route(rows + [row(4, 'root', 'passed')]).stdout)
        self.assertEqual(closed['action'], 'retry')
        self.assertIsNone(closed['goals']['language']['required_owner'])
        self.assertEqual(closed['goals']['language']['total_failures'], 3)

        failed = rows + [row(4, 'root')]
        self.assertEqual(json.loads(route(failed).stdout)['action'], 'replan')
        run = route(failed + [row(5, 'root', 'passed')])
        self.assertEqual(run.returncode, 2, run.stdout)
        self.assertIn('replan required', json.loads(run.stdout)['contract_error'])
        replanned = failed + [row(5, 'root', 'replanned'), row(6, 'worker', 'passed')]
        state = json.loads(route(replanned).stdout)['goals']['language']
        self.assertEqual(state['status'], 'passed')
        self.assertIsNone(state['required_owner'])
        self.assertEqual(state['total_failures'], 4)

    def test_goal_failure_counts_do_not_mix_or_reset_on_owner_switch(self):
        path = self.root / 'history.json'

        def route(owners):
            rows = [dict(goal='language', batch=str(i), owner=owner, status='failed',
                         evidence='goal still fails') for i, owner in enumerate(owners)]
            path.write_text(json.dumps({'goal_history': rows}))
            run = self.workflow('route', '--history', str(path))
            self.assertEqual(run.returncode, 0, run.stdout)
            return json.loads(run.stdout)['goals']['language']

        state = route(['worker', 'root'])
        self.assertEqual(state['action'], 'retry')
        self.assertEqual(state['failed_fixes'], 1)
        self.assertEqual(state['failed_fixes_by_owner'], {'worker': 1, 'root': 1})
        self.assertEqual(state['total_failures'], 2)
        self.assertEqual(route(['worker', 'root', 'root'])['action'], 'replan')

        # Taking over must not lose earlier Worker failures or inherit a pre-takeover
        # Root failure as its first post-takeover repair.
        state = route(['worker', 'root', 'worker'])
        self.assertEqual(state['action'], 'root_takeover')
        self.assertEqual(state['failed_fixes_by_owner'], {'worker': 2, 'root': 0})
        self.assertEqual(state['required_owner'], 'root')
        state = route(['worker', 'root', 'worker', 'root'])
        self.assertEqual(state['action'], 'retry')
        self.assertEqual(state['failed_fixes'], 1)
        self.assertEqual(state['total_failures'], 4)

    def test_final_prepare_rejects_worker_closure_during_root_takeover(self):
        self.prepare_package('final')
        path = self.root / 'spec-final' / 'takeover.json'
        spec = json.loads(path.with_name('spec.json').read_text())
        spec.update(user_check=dict(scenario='read report', observed='labels correct',
                                    contrast='old versus new', evidence='validation.log'),
                    delivery=dict(kind='service', entry='viewer', expected_version='v1', pending=True),
                    prior_returns=2, prior_findings_file='validation.log')
        spec['goal_history'] = [
            dict(goal='labels', batch=str(i), owner=owner, status=status, evidence='fixture')
            for i, (owner, status) in enumerate(
                [('worker', 'failed'), ('worker', 'failed'), ('root', 'failed'), ('worker', 'passed')])
        ]
        target = self.root / 'takeover'

        def prepare():
            path.write_text(json.dumps(spec))
            return self.workflow('prepare', '--spec', str(path), '--output', str(target),
                                 '--protocol-sha256', self.protocol_sha256())

        for status in ('passed', 'pending_review'):
            spec['goal_history'][-1]['status'] = status
            run = prepare()
            self.assertEqual(run.returncode, 2, run.stdout)
            self.assertIn('root_takeover', json.loads(run.stdout)['contract_error'])
            self.assertFalse(target.exists())
        spec['goal_history'][-1]['owner'] = 'root'
        spec['goal_history'][-1]['status'] = 'pending_review'
        run = prepare()
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertEqual(json.loads(run.stdout)['delivery_status'], 'pending')
        self.assertTrue(json.loads(self.workflow('check', str(target)).stdout)['ready'])

    def test_pending_preserves_failures_until_matching_review(self):
        self.prepare_package('code')
        path = self.root / 'spec-code' / 'draft.json'
        spec = json.loads(path.with_name('spec.json').read_text())
        row = dict(goal='labels', owner='worker', batch='2', status='passed', evidence='local test')
        spec['goal_history'] = [dict(row, batch='1', status='failed'), row]
        def route():
            path.write_text(json.dumps(spec))
            return json.loads(self.workflow('route', '--history', str(path)).stdout)
        self.assertIn('receipt', route().get('contract_error', ''))
        row['status'] = 'pending_review'
        pending = route()
        self.assertEqual(pending['action'], 'await_review')
        self.assertFalse(pending['retry_allowed'])
        self.assertEqual(pending['goals']['labels']['failed_fixes'], 1)
        spec['goal_history'].append(dict(row, batch='3', status='failed'))
        self.assertIn('pending_review', route()['contract_error'])
        spec['goal_history'].pop()
        row['status'] = 'failed'
        self.assertEqual(route()['action'], 'root_takeover')
        row['status'] = 'pending_review'
        route()
        package = self.root / 'pending'
        prepared = self.workflow('prepare', '--spec', str(path), '--output', str(package),
                                 '--protocol-sha256', self.protocol_sha256())
        self.assertEqual(prepared.returncode, 0, prepared.stdout)
        path = path.with_name('after-review.json')
        row['status'] = 'passed'
        for verdict in ('REQUEST_CHANGES', 'BLOCKED', 'PASS'):
            row['receipt'] = self.review_receipt(package, verdict, 'code')
            result = route()
            if verdict != 'PASS':
                self.assertIn('PASS', result['contract_error'])
            else:
                self.assertEqual(result['goals']['labels']['failed_fixes'], 0)
        row['batch'] = 'different'
        self.assertIn('batch', route()['contract_error'])

    def review_receipt(self, package, verdict, kind, *extra):
        result = self.root / 'review.txt'
        result.write_text(f'{verdict} ({kind})\nreason: example\n')
        run = self.workflow('receive', str(package), '--result', str(result), '--validation', 'PASS',
                            '--evidence', 'validation.log', '--state-output', str(self.root / 'state.json'), *extra)
        self.assertEqual(run.returncode, 0, run.stdout)
        return json.loads(run.stdout)['receipt']

    def test_before_action_requires_current_pass_and_release_permission(self):
        code = self.prepare_package('code')
        final = self.prepare_package('final')
        def check(package, receipt, action='compute', *extra):
            return self.workflow('before-action', str(package), '--receipt', receipt, '--action', action, *extra)
        rejected = self.review_receipt(code, 'REQUEST_CHANGES', 'code')
        self.assertIn('PASS', json.loads(check(code, rejected).stdout)['contract_error'])
        ok = self.review_receipt(code, 'PASS', 'code')
        self.assertEqual(check(code, ok).returncode, 0)
        self.assertEqual(check(final, ok).returncode, 2)
        self.assertEqual(check(code, ok, 'publish', '--authorized').returncode, 2)
        self.review_receipt(code, 'BLOCKED', 'code')
        self.assertEqual(check(code, ok).returncode, 2)
        incomplete = self.review_receipt(final, 'PASS', 'final')
        self.assertEqual(check(final, incomplete, 'publish', '--authorized').returncode, 2)
        accepted = self.review_receipt(final, 'PASS', 'final', '--accept-final')
        self.assertEqual(check(final, accepted, 'publish').returncode, 2)
        self.assertEqual(check(final, accepted, 'publish', '--authorized').returncode, 0)
        (self.root / 'spec-final' / 'validation.log').write_text('changed')
        self.assertEqual(check(final, accepted, 'publish', '--authorized').returncode, 2)

    def test_user_check_requires_bound_evidence_and_stays_out_of_review_instructions(self):
        base = self.prepare_package('code')
        path = self.root / 'spec-code' / 'case.json'
        spec = json.loads(path.with_name('spec.json').read_text())
        del spec['user_check']
        path.with_name('case.log').write_text('sample output')
        target = self.root / 'case'
        def prepare():
            path.write_text(json.dumps(spec))
            return self.workflow('prepare', '--spec', str(path), '--output', str(target),
                                 '--protocol-sha256', self.protocol_sha256())
        spec['files'].append('case.log')
        self.assertIn('user_check', json.loads(prepare().stdout)['contract_error'])
        spec['user_check'] = dict(scenario='viewer opens summary', observed='root-private', evidence='case.log')
        self.assertIn('contrast', json.loads(prepare().stdout)['contract_error'])
        spec['user_check']['contrast'] = 'missing information and zero results have different labels'
        self.assertIn('user_check.evidence', json.loads(prepare().stdout)['contract_error'])
        spec['required_files'].append('case.log')
        spec['user_check']['observed'] = ' '
        self.assertIn('observed', json.loads(prepare().stdout)['contract_error'])
        spec['user_check']['observed'] = 'root-private'
        self.assertEqual(prepare().returncode, 0)
        self.assertNotIn('root-private', (target / 'request.json').read_text())
        self.assertTrue(json.loads(self.workflow('check', str(target)).stdout)['ready'])
        spec.update(prior_returns=2, prior_findings_file='case.log')
        target = self.root / 'corrected'
        self.assertIn('goal_history', json.loads(prepare().stdout)['contract_error'])
        spec['goal_history'] = [dict(goal='labels', batch=str(i), status='failed', owner='worker',
                                     evidence='value missing') for i in range(2)]
        self.assertIn('root_takeover', json.loads(prepare().stdout)['contract_error'])
        spec['goal_history'].append(dict(goal='labels', batch='fix', status='pending_review', owner='root',
                                         evidence='all labels checked'))
        self.assertEqual(prepare().returncode, 0)

    def test_blocked_preview_never_qualifies_for_final(self):
        self.prepare_package('final')
        path = self.root / 'spec-final' / 'spec.json'
        spec = json.loads(path.read_text())
        spec['user_check'] = {'blocked': 'browser unavailable'}
        for kind, code in [('final', 2), ('code', 0)]:
            spec['review_kind'] = kind
            path.write_text(json.dumps(spec))
            run = self.workflow('prepare', '--spec', str(path), '--output', str(self.root / kind),
                                '--protocol-sha256', self.protocol_sha256())
            self.assertEqual(run.returncode, code, run.stdout)
            if kind == 'final':
                self.assertIn('blocked', json.loads(run.stdout)['contract_error'])

    def test_user_evidence_drift_blocks_final_even_after_reviewer_pass(self):
        self.prepare_package('final')
        path = self.root / 'spec-final' / 'trial.json'
        spec = json.loads(path.with_name('spec.json').read_text())
        evidence = path.with_name('trial.txt')
        spec['user_check'] = dict(scenario='Compare blank lists A and B', observed='A: empty; B: filtered',
                                  contrast='No input vs all excluded', evidence=evidence.name)
        for key in ('files', 'required_files'):
            spec[key].append(evidence.name)
        path.write_text(json.dumps(spec))
        package = self.root / 'trial'
        prepare = ('prepare', '--spec', str(path), '--output', str(package), '--protocol-sha256', self.protocol_sha256())
        evidence.write_text('')
        self.assertIn('nonempty file', json.loads(self.workflow(*prepare).stdout)['contract_error'])
        evidence.write_text('A: 0 original, B: 3 of 3 excluded')
        self.assertIn('delivery', json.loads(self.workflow(*prepare).stdout)['contract_error'])
        spec['delivery'] = dict(kind='service', entry='viewer', expected_version='v3', observed_version='v2',
                                observed='opened viewer', evidence=evidence.name)
        path.write_text(json.dumps(spec))
        self.assertIn('version mismatch', json.loads(self.workflow(*prepare).stdout)['contract_error'])
        spec['delivery']['observed_version'] = 'v3'
        spec['goal_history'] = [dict(goal='meaning', owner='worker', batch='one', status='failed', evidence='ambiguous')]
        path.write_text(json.dumps(spec))
        self.assertIn('unresolved', json.loads(self.workflow(*prepare).stdout)['contract_error'])
        spec['goal_history'].append(dict(goal='meaning', owner='worker', batch='two', status='pending_review', evidence='trial.txt'))
        path.write_text(json.dumps(spec))
        self.assertEqual(self.workflow(*prepare).returncode, 0)
        evidence.write_text('A: unknown, B: 3 of 3 excluded')
        verdict = self.root / 'review.txt'
        verdict.write_text('PASS (final)\n')
        state = self.root / 'accept.json'
        result = self.workflow('receive', str(package), '--result', str(verdict), '--validation', 'PASS',
                               '--evidence', str(evidence), '--state-output', str(state), '--accept-final')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('drift', json.loads(result.stdout)['contract_error'])
        self.assertEqual(json.loads(state.read_text())['final_acceptance'], 'BLOCKED')

    def test_verify_actual_delivery_after_release(self):
        import hashlib
        self.prepare_package('final')
        src = self.root / 'spec-final'
        path = src / 'release.json'
        spec = json.loads((src / 'spec.json').read_text())
        spec['user_check'] = dict(scenario='open report', observed='new label', contrast='old label', evidence='validation.log')
        spec['delivery'] = dict(kind='file', entry='customer.zip', expected_version=hashlib.sha256(b'new').hexdigest(), pending=True)
        path.write_text(json.dumps(spec))
        package = self.root / 'release'
        run = self.workflow('prepare', '--spec', str(path), '--output', str(package), '--protocol-sha256', self.protocol_sha256())
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertEqual(json.loads(self.workflow('check', str(package)).stdout)['delivery_status'], 'pending')
        verdict = self.root / 'review.txt'
        verdict.write_text('PASS (final)\n')
        result = self.workflow('receive', str(package), '--result', str(verdict), '--validation', 'PASS',
                               '--evidence', str(src / 'validation.log'), '--state-output', str(self.root / 'state.json'),
                               '--accept-final')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)['delivery_status'], 'pending')
        record = self.root / 'opened.txt'
        record.write_text('opened archive and checked new label')
        args = ('verify-delivery', str(package), '--evidence', str(record))
        (src / 'customer.zip').write_bytes(b'old')
        self.assertIn('version mismatch', json.loads(self.workflow(*args).stdout)['contract_error'])
        (src / 'customer.zip').write_bytes(b'new')
        self.assertEqual(json.loads(self.workflow(*args).stdout)['delivery_status'], 'matched')
        self.assertEqual(self.workflow(*args, '--observed-version', 'new').returncode, 2)

    def test_delivered_file_is_rechecked_on_receive(self):
        import hashlib
        self.prepare_package('final')
        src = self.root / 'spec-final'
        path = src / 'live.json'
        spec = json.loads((src / 'spec.json').read_text())
        spec['user_check'] = dict(scenario='open report', observed='updated', contrast='old', evidence='validation.log')
        spec['delivery'] = dict(kind='file', entry='live.html', expected_version=hashlib.sha256(b'new').hexdigest(),
                                observed='updated', evidence='validation.log')
        (src / 'live.html').write_bytes(b'new')
        path.write_text(json.dumps(spec))
        package = self.root / 'live'
        prepare = ('prepare', '--spec', str(path), '--output', str(package), '--protocol-sha256', self.protocol_sha256())
        self.assertEqual(json.loads(self.workflow(*prepare).stdout)['delivery_status'], 'matched')
        (src / 'live.html').write_bytes(b'old')
        verdict = self.root / 'review.txt'
        verdict.write_text('PASS (final)\n')
        state = self.root / 'state.json'
        run = self.workflow('receive', str(package), '--result', str(verdict), '--validation', 'PASS',
                            '--evidence', str(src / 'validation.log'), '--state-output', str(state), '--accept-final')
        self.assertIn('version mismatch', json.loads(run.stdout)['contract_error'])
        self.assertEqual(json.loads(state.read_text())['final_acceptance'], 'BLOCKED')

    def test_blank_instructions_cannot_be_replaced_by_generated_package_notes(self):
        package = self.prepare_package("code")
        spec_dir = self.root / "spec-code"
        (spec_dir / "instructions.md").write_text("  \n")
        target = package.with_name("blank")
        prepared = self.workflow("prepare", "--spec", str(spec_dir / "spec.json"), "--output",
                                 str(target), "--protocol-sha256", self.protocol_sha256())
        self.assertEqual(prepared.returncode, 2)
        self.assertIn("instructions_file", json.loads(prepared.stdout)["contract_error"])
        self.assertFalse(target.exists())

    def receive_contract_error(self, package, *, validation, code_review, evidence):
        result_path = self.root / f"{package.name}-result.txt"
        # Bare BLOCKED is a contract error: the first line must be `STATUS (code|final)`.
        result_path.write_text("BLOCKED\nmissing review kind\n")
        state_path = self.root / f"{package.name}-state.json"
        completed = self.workflow(
            "receive",
            str(package),
            "--result",
            str(result_path),
            "--validation",
            validation,
            "--code-review",
            code_review,
            "--evidence",
            evidence,
            "--state-output",
            str(state_path),
        )
        self.assertEqual(completed.returncode, 2, completed.stdout + completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertFalse(payload["ready"])
        self.assertIn("invalid result first line", payload["contract_error"])
        self.assertTrue(state_path.is_file(), completed.stdout)
        state = json.loads(state_path.read_text())
        request = json.loads((package / "request.json").read_text())
        self.assertEqual(set(state), STATE_FIELDS)
        self.assertEqual(state["scope_id"], request["scope_id"])
        self.assertEqual(state["snapshot_id"], request["snapshot_id"])
        self.assertEqual(state["isolation_requirement"], request["isolation_requirement"])
        self.assertEqual(state["review_kind"], request["review_kind"])
        self.assertIsNone(state["review_verdict"])
        self.assertEqual(state["evidence_refs"], [evidence])
        self.assertIn("invalid result first line", state["contract_error"])
        return state

    def test_code_contract_error_blocks_only_code_review(self):
        package = self.prepare_package("code")
        state = self.receive_contract_error(
            package,
            validation="PASS",
            code_review="PASS",
            evidence="notes.log",
        )
        self.assertEqual(state["review_kind"], "code")
        self.assertEqual(state["code_review"], "BLOCKED")
        self.assertEqual(state["validation"], "PASS")
        self.assertEqual(state["final_acceptance"], "NOT_REQUESTED")

    def test_final_contract_error_blocks_only_final_acceptance(self):
        package = self.prepare_package("final")
        state = self.receive_contract_error(
            package,
            validation="FAIL",
            code_review="PASS",
            evidence="validation.log",
        )
        self.assertEqual(state["review_kind"], "final")
        self.assertEqual(state["final_acceptance"], "BLOCKED")
        self.assertEqual(state["code_review"], "PASS")
        self.assertEqual(state["validation"], "FAIL")

    def test_goal_route_prevents_alternating_worker_root_loophole_after_takeover(self):
        path = self.root / "alternating.json"
        rows = [
            dict(goal="G", batch="1", owner="worker", status="failed", evidence="e1"),
            dict(goal="G", batch="2", owner="worker", status="failed", evidence="e2"),
            dict(goal="G", batch="3", owner="root", status="failed", evidence="e3"),
        ]
        path.write_text(json.dumps({"goal_history": rows}))
        res = json.loads(self.workflow("route", "--history", str(path)).stdout)
        self.assertEqual(res["action"], "retry")
        self.assertEqual(res["goals"]["G"]["required_owner"], "root")

        # Delegating back to worker after root takeover must be rejected.
        rows.append(dict(goal="G", batch="4", owner="worker", status="failed", evidence="e4"))
        path.write_text(json.dumps({"goal_history": rows}))
        bad = self.workflow("route", "--history", str(path))
        self.assertEqual(bad.returncode, 2)
        self.assertIn("root_takeover", json.loads(bad.stdout)["contract_error"])

        # A second root failure triggers replan.
        rows[-1] = dict(goal="G", batch="4", owner="root", status="failed", evidence="e4")
        path.write_text(json.dumps({"goal_history": rows}))
        res = json.loads(self.workflow("route", "--history", str(path)).stdout)
        self.assertEqual(res["action"], "replan")

    def test_historical_passed_receipt_survives_protocol_upgrade_while_before_action_rejects_stale(self):
        import shutil
        copy_root = self.root / "kit-copy"
        shutil.copytree(ROOT / "bundle", copy_root)
        wf = copy_root / "review-workflow.py"

        def run_copy(*args):
            return subprocess.run([sys.executable, str(wf), *args], capture_output=True, text=True)

        token = json.loads(run_copy("status").stdout)["protocol_sha256"]
        src = self.root / "hist-src"
        src.mkdir()
        (src / "inst.md").write_text("Neutral review.\n")
        spec = {
            "review_kind": "code",
            "scope_id": "hist-scope",
            "isolation_requirement": "ordinary",
            "instructions_file": "inst.md",
            "user_check": {"internal_reason": "historical receipt test"},
            "files": ["inst.md"],
            "required_files": ["inst.md"],
            "goal_history": [
                {"goal": "G1", "batch": "1", "owner": "worker", "status": "pending_review", "evidence": "inst.md"}
            ],
        }
        (src / "spec.json").write_text(json.dumps(spec))
        pkg = self.root / "hist-pkg"
        self.assertEqual(run_copy("prepare", "--spec", str(src / "spec.json"), "--output", str(pkg),
                                  "--protocol-sha256", token).returncode, 0)
        res_file = self.root / "hist-result.txt"
        res_file.write_text("PASS (code)\n")
        rec = run_copy("receive", str(pkg), "--result", str(res_file), "--validation", "PASS",
                       "--evidence", "inst.md", "--state-output", str(self.root / "hist-state.json"))
        self.assertEqual(rec.returncode, 0, rec.stdout)
        receipt = json.loads(rec.stdout)["receipt"]

        # Simulate a kit protocol upgrade.
        proto = copy_root / "protocols/delegation.md"
        proto.write_text(proto.read_text() + "\n# upgraded\n")

        # Historical receipt replay in goal_route must still succeed.
        draft = self.root / "hist-draft.json"
        draft.write_text(json.dumps({
            "goal_history": [
                {"goal": "G1", "batch": "1", "owner": "worker", "status": "passed",
                 "evidence": "inst.md", "receipt": receipt}
            ]
        }))
        routed = run_copy("route", "--history", str(draft))
        self.assertEqual(routed.returncode, 0, routed.stdout)
        self.assertEqual(json.loads(routed.stdout)["goals"]["G1"]["status"], "passed")

        # Active before-action on the stale package must still fail.
        active = run_copy("before-action", str(pkg), "--receipt", receipt, "--action", "compute")
        self.assertEqual(active.returncode, 2)
        self.assertIn("protocol_sha256", json.loads(active.stdout)["contract_error"])

    def test_series_lifecycle_tracks_returns_baseline_and_goals(self):
        src = self.root / "series-src"
        src.mkdir()
        inst = src / "inst.md"
        inst.write_text("Neutral series review.\n")
        code = src / "app.py"
        code.write_text("print('v1')\n")
        log = src / "check.log"
        log.write_text("ok\n")
        series = self.root / "series-dir"
        token = self.protocol_sha256()

        init = self.workflow(
            "series", "init", str(series),
            "--scope-id", "series-demo",
            "--review-kind", "code",
            "--isolation", "ordinary",
            "--instructions-file", str(inst),
            "--files", str(inst), str(code), str(log),
            "--required-files", str(inst), str(code), str(log),
            "--user-check", json.dumps({"internal_reason": "series fixture"}),
        )
        self.assertEqual(init.returncode, 0, init.stdout)

        g1 = self.workflow(
            "series", "goal", str(series),
            "--goal", "export", "--batch", "1", "--owner", "worker",
            "--status", "pending_review", "--evidence", "check.log",
        )
        self.assertEqual(g1.returncode, 0, g1.stdout)
        self.assertEqual(json.loads(g1.stdout)["action"], "await_review")

        p1 = self.workflow("series", "prepare", str(series), "--protocol-sha256", token)
        self.assertEqual(p1.returncode, 0, p1.stdout)
        pkg1 = json.loads(p1.stdout)["package"]

        res1 = self.root / "r1.txt"
        res1.write_text("REQUEST_CHANGES (code)\nP1: missing edge case\n")
        r1 = self.workflow(
            "series", "receive", str(series),
            "--result", str(res1), "--validation", "PASS",
            "--evidence", str(log), "--resolve-goal", "export",
        )
        self.assertEqual(r1.returncode, 0, r1.stdout)
        self.assertEqual(json.loads(r1.stdout)["prior_returns"], 1)

        # Round 2: mark pending_review and supply prior findings; series auto-wires prior_returns and baseline.
        g2 = self.workflow(
            "series", "goal", str(series),
            "--goal", "export", "--batch", "2", "--owner", "worker",
            "--status", "pending_review", "--evidence", "check.log",
        )
        self.assertEqual(g2.returncode, 0, g2.stdout)
        prior = src / "prior.md"
        prior.write_text("Fixed P1 edge case.\n")
        code.write_text("print('v2')\n")
        p2 = self.workflow(
            "series", "prepare", str(series),
            "--protocol-sha256", token, "--prior-findings", str(prior),
        )
        self.assertEqual(p2.returncode, 0, p2.stdout)
        spec2 = json.loads((series / "round-2.spec.json").read_text())
        self.assertEqual(spec2["prior_returns"], 1)
        self.assertEqual(spec2["baseline_manifest"], str(Path(pkg1) / "snapshot.json"))

        res2 = self.root / "r2.txt"
        res2.write_text("PASS (code)\n")
        r2 = self.workflow(
            "series", "receive", str(series),
            "--result", str(res2), "--validation", "PASS",
            "--evidence", str(log), "--resolve-goal", "export",
        )
        self.assertEqual(r2.returncode, 0, r2.stdout)
        st = json.loads(self.workflow("series", "status", str(series)).stdout)
        self.assertEqual(len(st["rounds"]), 2)
        self.assertEqual(st["route"]["goals"]["export"]["status"], "passed")



    def test_shared_dependency_change_invalidates_prepared_review(self):
        import shutil
        copied = self.root / "copied-bundle"
        shutil.copytree(ROOT / "bundle", copied)
        script = copied / "review-workflow.py"

        def run(*args):
            return subprocess.run([sys.executable, "-B", str(script), *args],
                                  capture_output=True, text=True, check=False)

        self.prepare_package("code")
        status = run("status")
        self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
        package = self.root / "copied-package"
        prepared = run("prepare", "--spec", str(self.root / "spec-code" / "spec.json"),
                       "--output", str(package), "--protocol-sha256",
                       json.loads(status.stdout)["protocol_sha256"])
        self.assertEqual(prepared.returncode, 0, prepared.stdout + prepared.stderr)
        initial = run("check", str(package))
        self.assertEqual(initial.returncode, 0, initial.stdout + initial.stderr)

        common = copied / "_kit_common.py"
        with common.open("a", encoding="utf-8") as handle:
            handle.write("\n# Changed shared dependency.\n")
        checked = run("check", str(package))
        self.assertEqual(checked.returncode, 2, checked.stdout + checked.stderr)
        self.assertIn("dependency_sha256", json.loads(checked.stdout)["contract_error"])


if __name__ == "__main__":
    unittest.main()
