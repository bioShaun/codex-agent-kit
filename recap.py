"""Read-only Codex rollout statistics and local, explicitly finalized handoffs."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from typing import NamedTuple


ROOT = Path(__file__).resolve().parent
TZ = timezone(timedelta(hours=8))


def _load_metrics_module():
    path = ROOT / 'bundle/work-package-metrics.py'
    spec = importlib.util.spec_from_file_location('_work_package_metrics', path)
    if spec is None or spec.loader is None:
        raise ImportError(f'无法加载 {path}')
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


_METRICS_MOD = _load_metrics_module()
METRICS = {
    'thread_kind': _METRICS_MOD.thread_kind,
    'token_counts': _METRICS_MOD.token_counts,
    'MetricsError': _METRICS_MOD.MetricsError,
}
TEMPLATE = '## 本轮总结\n\n## 下一轮计划\n'
ORIGINS = {'初始遗漏', '修复不完整', '修复引入', '范围变化', '无法确定'}
PRIORITY = re.compile(r'^(?:[-*+]\s+|\d+[.)]\s+)?(?:\*\*)?\[?(P[0-3])(?=\]|\*\*|[ :：·｜|]|$)')


class Review(NamedTuple):
    stamp: datetime
    thread: str
    verdict: str
    uncached: int | None
    severity: str | None
    independence: bool


def review_labels(verdict, msg):
    """Only count explicit labels; never infer severity from subject matter."""
    labels = []
    independence = False
    fence = None
    for line in msg.splitlines()[1:]:
        line = line.strip()
        if line.startswith(('```', '~~~')):
            if fence is None:
                fence = line[:3]
            elif line.startswith(fence):
                fence = None
            continue
        if fence:
            continue
        match = PRIORITY.match(line)
        if match:
            labels.append(match[1])
        if verdict == 'BLOCKED' and re.match(
                r'^(?:[-*+]\s+)?(?:阻断类别|原因类别|阻塞类别)?[ ：:]*independence\b',
                line.replace('*', '').replace('`', ''), re.I):
            independence = True
    return (min(labels, default='unknown') if verdict == 'REQUEST_CHANGES' else None), independence


def record_origins(data, notes):
    """Keep unverified returns distinct from verified but indeterminate origins."""
    returns = [thread for group in data['reviews']
               for thread, verdict in zip(group['threads'], group['verdicts'], strict=True)
               if verdict == 'REQUEST_CHANGES']
    checked = {}
    for line in notes.splitlines():
        if not line.strip().startswith('归因['):
            continue
        match = re.fullmatch(r'归因\[([\w-]{5,})\][:：]\s*(.+)', line.strip())
        if not match:
            raise ValueError('格式应为 归因[线程末五位或更长]：修复不完整、修复引入')
        matches = [i for i in returns if i.endswith(match[1])]
        if len(matches) != 1 or matches[0] in checked:
            raise ValueError('归因必须唯一对应本期一次尚未标注的 REQUEST_CHANGES')
        tags = {s.strip() for s in match[2].split('、')}
        if not tags <= ORIGINS:
            raise ValueError('未知返工来源，请核对 docs/recap.md')
        checked[matches[0]] = sorted(tags)
    counts = Counter(tag for tags in checked.values() for tag in tags)
    counts['未核对'] = len(returns) - len(checked)
    data['verified_origins'] = checked
    data['summary']['origins'] = counts


def parse(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('时间必须包含时区，例如 2026-12-25T14:18:19+08:00')
    return stamp.astimezone(TZ)


def role_of(meta):
    kind = METRICS['thread_kind'](meta)
    if kind != 'delegated':
        return kind
    spawn = meta['source']['subagent']['thread_spawn']
    return meta.get('agent_role') or spawn.get('agent_role') or 'delegated'


def read_thread(path, begin, end, stats, starts, results, pending, warnings):
    with path.open(encoding='utf-8') as stream:
        first_line = next(stream, None)
        if first_line is None:
            warnings['skipped_rollouts'].append({'path': path.name, 'reason': 'empty'})
            return
        try:
            first = json.loads(first_line)
        except json.JSONDecodeError:
            warnings['skipped_rollouts'].append({'path': path.name, 'reason': 'invalid_header'})
            return
        if not isinstance(first, dict) or first.get('type') != 'session_meta' or not isinstance(first.get('payload'), dict):
            warnings['skipped_rollouts'].append({'path': path.name, 'reason': 'missing_session_meta'})
            return
        meta = first['payload']
        ident, role = meta['id'], role_of(meta)
        counts, seen, usage, calls = Counter(), {}, Counter(), {}
        partial_turns = set()
        completed = []
        for line_no, line in enumerate(stream, 2):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                warnings['partial_lines'].append({'path': path.name, 'line': line_no})
                continue
            if not isinstance(event, dict) or not isinstance(event.get('payload'), dict):
                warnings['partial_lines'].append({'path': path.name, 'line': line_no})
                continue
            stamp = parse(event['timestamp'])
            if stamp >= end:
                continue
            x = event['payload']
            kind = x.get('type')
            turn = x.get('turn_id')
            root = x.get('root_turn_id') or turn
            if role == 'root' and kind == 'task_started' and stamp >= begin and root:
                starts.add(root)
            if role.startswith('astra_'):
                if kind == 'task_started':
                    pending[ident, turn] = (role, stamp.isoformat())
                elif kind in ('task_complete', 'turn_aborted'):
                    pending.pop((ident, turn), None)
            if event['type'] == 'token_usage_record' and x.get('thread_id') == ident:
                key = x['response_id']
                u = METRICS['token_counts'](x['usage'])
                if key in seen:
                    if seen[key] != (turn, u):
                        raise ValueError('发现冲突的重复用量记录')
                    continue
                seen[key] = turn, u
                if stamp >= begin:
                    counts.update(requests=1, input=u['input_tokens'], output=u['output_tokens'],
                                  uncached=u['uncached_input_tokens'])
                    usage[turn] += u['uncached_input_tokens']
                elif turn is not None:
                    partial_turns.add(turn)
                continue
            if stamp < begin:
                continue
            if event['type'] == 'compacted':
                counts['compactions'] += 1
            if kind == 'task_started':
                counts['starts'] += 1
            if kind in ('error', 'turn_aborted'):
                counts[kind] += 1
            if kind == 'task_complete':
                counts['done'] += 1
                if role.startswith('astra_'):
                    msg = (x.get('last_agent_message') or '').strip()
                    label = re.match(r'^(PASS|REQUEST_CHANGES|FAIL|BLOCKED|COMPLETE|COMPLETED|PARTIAL|ESCALATE)\b', msg, re.I)
                    counts[label[1].upper() if label else 'OTHER'] += 1
                    if role == 'astra_reviewer':
                        match = re.fullmatch(r'(PASS|REQUEST_CHANGES|BLOCKED) \((code|final)\)',
                                             msg.partition('\n')[0].strip())
                        verdict, phase = match.groups() if match else ('UNKNOWN', 'unknown')
                        completed.append((root, phase, stamp, turn, verdict, review_labels(verdict, msg)))
            if role != 'root':
                continue
            if kind == 'function_call' and x.get('namespace') == 'collaboration':
                counts[x['name']] += 1
                calls[x['call_id']] = x['name']
            if kind == 'function_call_output' and calls.get(x['call_id']) == 'wait_agent':
                counts['wait_timeouts'] += int('Wait timed out' in str(x['output']))
            if kind == 'custom_tool_call' and x['name'] == 'exec':
                calls[x['call_id']] = 'exec'
            if kind == 'custom_tool_call_output' and calls.get(x['call_id']) == 'exec':
                counts['exec'] += 1
                counts['truncated'] += int('Warning: truncated output (original' in str(x['output']))
            if kind == 'agent_message' and 'FINAL_ANSWER' in str(x.get('content', [])[:1]):
                counts['returned'] += 1
        for root, phase, stamp, turn, verdict, labels in completed:
            uncached = None if turn in partial_turns else usage.get(turn)
            results[root, phase].append(Review(stamp, ident, verdict, uncached, *labels))
        if counts:
            counts['active'] = 1
            stats[role].update(counts)


def sequences(results, starts):
    # A pass ends one sequence. Multiple scopes can share a root turn and phase.
    for (root, phase), events in results.items():
        group = []
        for item in sorted(events, key=lambda event: event.stamp):
            group.append(item)
            if item.verdict == 'PASS':
                yield sequence(root, phase, group, starts)
                group = []
        if group:
            yield sequence(root, phase, group, starts)


def sequence(root, phase, group, starts):
    passed = group[-1].verdict == 'PASS'
    status = ('cross_window' if root not in starts else 'closed' if passed else 'open')
    return dict(root=root, phase=phase, status=status, rounds=len(group),
                first_return=group[0].stamp.isoformat(), last_return=group[-1].stamp.isoformat(),
                verdicts=[e.verdict for e in group], threads=[e.thread for e in group],
                severity=[e.severity for e in group],
                independence_blocks=[e.thread for e in group if e.independence],
                uncached=sum(e.uncached for e in group) if all(e.uncached is not None for e in group) else None,
                repeat_uncached=sum(e.uncached for e in group[1:]) if status == 'closed' and
                all(e.uncached is not None for e in group[1:]) else None)


def collect(home, begin, end):
    db = home.resolve() / 'state_5.sqlite'
    stats, starts, results, pending = defaultdict(Counter), set(), defaultdict(list), {}
    warnings = {'skipped_rollouts': [], 'partial_lines': []}
    with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True) as con:
        paths = {Path(row[0]).resolve() for row in con.execute(
            'SELECT rollout_path FROM threads WHERE updated_at >= ?', (int(begin.timestamp()),))}
    con.close()
    for path in sorted(paths):
        if not path.is_file() or path.stat().st_size == 0:
            warnings['skipped_rollouts'].append({'path': path.name, 'reason': 'missing_or_empty'})
            continue
        read_thread(path, begin, end, stats, starts, results, pending, warnings)
    groups = list(sequences(results, starts))
    closed = [g for g in groups if g['status'] == 'closed']
    opened = [g for g in groups if g['status'] == 'open']
    data = dict(since=begin.isoformat(), until=end.isoformat(), roles=stats, reviews=groups,
                pending=[dict(thread=i, role=r, started=t) for (i, _), (r, t) in pending.items()],
                warnings=warnings,
                summary=dict(closed=len(closed), first_pass=sum(g['rounds']==1 for g in closed),
                             within_two=sum(g['rounds']<=2 for g in closed),
                             cross_window=sum(g['status']=='cross_window' for g in groups),
                             open_groups=len(opened),
                             open_long=sum(g['rounds']>=5 for g in opened),
                             open_uncached=sum(g['uncached'] for g in opened)
                             if all(g['uncached'] is not None for g in opened) else None,
                             long=sum(g['rounds']>=5 for g in closed),
                             rounds=sum(g['rounds'] for g in closed),
                             repeat_uncached=sum(g['repeat_uncached'] for g in closed)
                             if all(g['repeat_uncached'] is not None for g in closed) else None))
    data['summary']['highest_severity'] = Counter(s for g in groups for s in g['severity'] if s)
    data['summary']['independence_blocks'] = sum(len(g['independence_blocks']) for g in groups)
    record_origins(data, '')
    return data


def latest(store):
    return max(store.glob('*/summary.md'), default=None,
               key=lambda p: parse(json.loads((p.parent/'metrics.json').read_text())['until']))


def finish(folder, store, cursor):
    if folder.parent != store or (folder/'summary.md').exists():
        raise ValueError('仅可归档当前目录内未完成的草稿')
    data = json.loads((folder/'metrics.json').read_text())
    if cursor and parse(data['since']) != cursor:
        raise ValueError('草稿与上次截止时间不连续，请重新 scan')
    draft = (folder/'notes.md').read_text()
    notes = '\n'.join(line for line in draft.splitlines() if not line.strip().startswith('归因[')).strip()
    for title in ('本轮总结', '下一轮计划'):
        match = re.search(rf'^## {title}[ \t]*\n(.*?)(?=^## |\Z)', notes, re.M | re.S)
        if not match or not match[1].strip():
            raise ValueError(f'请填写 {title}')
    record_origins(data, draft)
    metrics_tmp = folder / '.metrics.tmp'
    metrics_tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False)+'\n')
    metrics_tmp.replace(folder/'metrics.json')
    tmp = folder / '.summary.tmp'
    tmp.write_text(f"# Codex 复盘 {data['since']} 至 {data['until']}（不含终点）\n\n{notes}\n")
    tmp.replace(folder/'summary.md')
    print(folder/'summary.md')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status','scan','finish'))
    parser.add_argument('folder', nargs='?', type=Path)
    parser.add_argument('--home', type=Path, default=Path.home()/'.codex')
    parser.add_argument('--store', type=Path, default=ROOT/'.work/codex-recaps')
    parser.add_argument('--since', type=parse)
    parser.add_argument('--until', type=parse)
    args = parser.parse_args()
    os.umask(0o077)
    store = args.store.resolve()
    store.mkdir(parents=True, exist_ok=True)
    with (store/'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        last = latest(store)
        cursor = parse(json.loads((last.parent/'metrics.json').read_text())['until']) if last else None
        if args.action == 'status':
            print(f'{last}\n{last.read_text()}' if last else '暂无归档，首次 scan 需要 --since')
        elif args.action == 'finish':
            if not args.folder:
                parser.error('请提供草稿目录')
            finish(args.folder.resolve(), store, cursor)
        else:
            begin = args.since or cursor
            end = args.until or datetime.now(TZ).replace(microsecond=0)
            if not begin or begin >= end or end > datetime.now(TZ):
                parser.error('需要有效的起点和更晚的截止时间，截止时间不可在未来')
            data = collect(args.home, begin, end)
            draft = Path(tempfile.mkdtemp(dir=store, prefix=end.strftime('%Y%m%d-%H%M%S-')))
            (draft/'metrics.json').write_text(json.dumps(data, indent=2, ensure_ascii=False)+'\n')
            (draft/'notes.md').write_text(TEMPLATE)
            print(draft)
            print(json.dumps(data['summary'], ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, sqlite3.Error, METRICS['MetricsError']) as exc:
        raise SystemExit(str(exc))
