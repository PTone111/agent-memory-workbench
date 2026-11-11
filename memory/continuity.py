"""本地协作接续检查器：校验已记录事实，不读取会话/凭据，不执行项目服务。"""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STATUSES = {'PAUSED', 'BLOCKED', 'OBSERVED_RUNNING', 'COMPLETE', 'NOT_RECHECKED'}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def path_at(root, name):
    p = Path(name)
    if p.is_absolute() or '..' in p.parts or not name or p.is_symlink():
        raise ValueError('unsafe_reference:'+name)
    target = root/p
    if target.is_symlink() or not target.resolve().is_relative_to(root.resolve()):
        raise ValueError('unsafe_reference:'+name)
    return target


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n');stream.flush();os.fsync(stream.fileno())
    try:
        os.replace(temp, path)
    finally:
        if temp.exists():temp.unlink()


def validate(snapshot):
    if snapshot.get('format') != 'collaboration-continuity-v1':
        raise ValueError('invalid_snapshot_format')
    if not snapshot.get('user_decisions') or not snapshot.get('projects') or not snapshot.get('watch_files'):
        raise ValueError('incomplete_snapshot')
    ids = [d['id'] for d in snapshot['user_decisions']]
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate_decision_id')
    for decision in snapshot['user_decisions']:
        if not decision.get('statement') or not decision.get('source') or decision.get('kind') != 'USER_DECISION':
            raise ValueError('decision_source_or_kind_missing')
    for project in snapshot['projects'].values():
        if project.get('status') not in STATUSES or not project.get('next_step') or not project.get('evidence'):
            raise ValueError('project_handoff_incomplete')
        if not project.get('as_of') or not project.get('result') or not project.get('boundary'):
            raise ValueError('project_result_or_boundary_missing')
        if project['status'] == 'PAUSED' and project.get('next_action') != 'WAIT_USER':
            raise ValueError('paused_project_must_wait_user')
    if len(canonical(snapshot)) > 12000:
        raise ValueError('snapshot_too_large_compact_current_information')


def journal(root):
    p = root/'memory/continuity-events.jsonl'
    if not p.exists():return []
    rows = [];previous = None
    for line in p.read_text().splitlines():
        entry = json.loads(line);body = {k:v for k,v in entry.items() if k != 'sha256'}
        if (entry.get('previous_sha256') != previous or entry.get('revision') != len(rows)+1
                or entry.get('sha256') != digest(canonical(body))):
            raise ValueError('event_journal_invalid')
        validate(entry['snapshot']);rows.append(entry);previous = entry['sha256']
    if not rows:raise ValueError('event_journal_empty')
    return rows


def references(root, snapshot):
    errors = [];hashes = {}
    names = set(snapshot['watch_files'])
    for project in snapshot['projects'].values():names.update(project['evidence'])
    registry = json.loads((root/'memory/PROJECTS.json').read_text())
    for entry in registry['projects'].values():
        for key,value in entry.items():
            if (key in ('context','instructions') or key.startswith('latest_')) and isinstance(value,str) and not value.startswith('http'):
                names.add(value)
    for name in sorted(names):
        p = path_at(root,name)
        if not p.is_file():errors.append('missing_reference:'+name)
        else:hashes[name] = digest(p.read_bytes())
    limits = {'WORK-CONTEXT.md':4096, 'memory/COLLABORATION.md':6144, 'AGENTS.md':5000}
    for name,limit in limits.items():
        p = root/name
        if p.is_file() and p.stat().st_size > limit:errors.append('summary_exceeds_budget:'+name)
    return errors,hashes


def commit(root, snapshot, base_revision):
    validate(snapshot)
    errors,hashes = references(root,snapshot)
    if errors:raise ValueError(';'.join(errors))
    directory = root/'memory';directory.mkdir(exist_ok=True)
    with (directory/'continuity.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        rows = journal(root)
        if base_revision != len(rows):raise ValueError('revision_conflict_do_not_overwrite')
        if rows:
            cache = json.loads((directory/'STATE.json').read_text())
            if cache != rows[-1]:raise ValueError('snapshot_journal_mismatch')
        elif (directory/'STATE.json').exists():
            raise ValueError('snapshot_without_journal_no_auto_reset')
        entry = {'revision':len(rows)+1, 'recorded_at':datetime.now(timezone.utc).isoformat(),
                 'previous_sha256':rows[-1]['sha256'] if rows else None,
                 'snapshot':snapshot, 'reference_sha256':hashes}
        entry['sha256'] = digest(canonical(entry))
        with (directory/'continuity-events.jsonl').open('a') as stream:
            stream.write(json.dumps(entry,ensure_ascii=False)+'\n');stream.flush();os.fsync(stream.fileno())
        atomic(directory/'STATE.json',entry)
        result = {'ok':True,'revision':entry['revision'],'event_sha256':entry['sha256']}
        renderer = root/'tools/agent-guard/guard.py'
        if renderer.is_file():
            try:
                proc = subprocess.run([sys.executable, '-B', str(renderer), 'effective'], cwd=root,
                                      env=dict(os.environ, AGENT_GUARD_ROOT=str(root)), capture_output=True, timeout=20)
                result['effective_refreshed'] = proc.returncode == 0
                if proc.returncode: result['effective_error'] = proc.stderr.decode(errors='replace')[-300:]
            except (OSError, subprocess.SubprocessError) as exc:
                result['effective_refreshed'] = False; result['effective_error'] = str(exc)
        return result


def aal_bridge(root, project_dirs):
    """Read-only bridge to Agent Authority Ledger projects named EXPLICITLY on the command line (--aal).
    Runs the project's installed .aal/aal.py `brief` and `verify-facts`; never writes or grants anything
    (AAL readers only touch the .lock sidecar). Unreadable ledger or STALE fact => error (fail loud)."""
    reports = [];errors = []
    for rel in project_dirs:
        try:
            base = path_at(root,rel)
        except ValueError as exc:
            errors.append(str(exc));continue
        aal = base/'.aal/aal.py';ledger = base/'.aal/ledger.jsonl'
        if not aal.is_file() or aal.is_symlink() or not ledger.is_file():
            errors.append('aal_not_installed:'+rel);continue
        item = {'project':rel,'aal_sha256':digest(aal.read_bytes())}
        run = lambda *a: subprocess.run([sys.executable,'-I',str(aal),'--project',str(base),*a],
                                        capture_output=True,text=True,timeout=30,cwd=base)
        b = run('brief');v = run('verify-facts')
        head = [l.split()[1] for l in b.stdout.splitlines() if l.startswith('aal-head:')]
        item['ledger_head'] = head[0] if head else None
        item['brief'] = b.stdout.strip()
        if b.returncode != 0 or not head or 'LEDGER UNREADABLE' in b.stdout:
            errors.append('aal_unreadable:'+rel);item['error'] = (b.stderr or b.stdout)[-300:]
        try:
            rows = json.loads(v.stdout)
        except ValueError:
            rows = None;errors.append('aal_verify_failed:'+rel)
        if rows is not None:
            item['stale_facts'] = [r['key'] for r in rows if r.get('status') == 'STALE']
            errors += ['aal_stale_fact:%s:%s' % (rel,k) for k in item['stale_facts']]
        reports.append(item)
    return reports,errors


def indexed_aal(root, project=None):
    """Opt-in auto bridge: only the CURRENT project (--project, else PROJECTS.json active_project) and only if
    its PROJECTS.json entry has "aal": true. Never scans other projects. Remove the flag to disable."""
    registry = json.loads((root/'memory/PROJECTS.json').read_text())
    name = project if project and project != 'auto' else registry.get('active_project')
    entry = registry.get('projects',{}).get(name) if name else None
    if not isinstance(entry,dict) or entry.get('aal') is not True:return name,[]
    if not isinstance(entry.get('root'),str):raise ValueError('aal_opt_in_without_root:'+str(name))
    return name,[entry['root']]


def check(root, phase, project=None, aal=(), no_aal=False):
    errors = [];rows = journal(root)
    if not rows:raise ValueError('no_continuity_snapshot')
    current = json.loads((root/'memory/STATE.json').read_text())
    if current != rows[-1]:raise ValueError('snapshot_journal_mismatch')
    snapshot = current['snapshot']
    errors,hashes = references(root,snapshot)
    for name,expected in current['reference_sha256'].items():
        if hashes.get(name) != expected:errors.append('changed_since_checkpoint:'+name)
    if set(hashes) != set(current['reference_sha256']):errors.append('reference_set_changed')
    projects = snapshot['projects']
    if project and project != 'auto':
        if project not in projects:raise ValueError('project_not_in_current_snapshot')
        projects = {project:projects[project]}
    aal_reports = [];aal_source = 'explicit' if aal else None;current_project = None
    if not aal and not no_aal:
        current_project,aal = indexed_aal(root,project)
        if aal:aal_source = 'project_index'
    if aal:
        aal_reports,aal_errors = aal_bridge(root,aal);errors += aal_errors
    result = {'ok':not errors, 'phase':phase,'checked_at':datetime.now(timezone.utc).isoformat(),
              'revision':current['revision'],'errors':errors,'reference_count':len(hashes),
              'user_decisions':snapshot['user_decisions'],'projects':projects,
              'limitations':['Only checks recorded information; cannot extract omissions from chat automatically.',
                             'No continuous daemon or enforced interception of model responses.',
                             'No proof of current service/account state or resistance to whole-directory rollback.']}
    if phase == 'startup':
        result['workspace_view'] = workspace_view(root,snapshot)
    if aal:
        result['aal'] = aal_reports;result['aal_source'] = aal_source
        if current_project:result['aal_current_project'] = current_project
        result['limitations'].append('AAL bridge is read-only and covers only --aal projects; it does not copy '
                                     'snapshot decisions into any ledger, and a ledger only knows what a human recorded.')
    return result


def workspace_view(root, snapshot):
    """Startup-only view that does NOT depend on the 12000-byte snapshot: every project in PROJECTS.json, deadlines due soon,
    and user quotes with date wording that no item explains. Computed live, never cached."""
    if not (root/'memory/PROJECTS.json').is_file():return None
    index = json.loads((root/'memory/PROJECTS.json').read_text())['projects']
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import items
    if not isinstance(index,dict):return {'error':'PROJECTS.json projects is not an object; workspace_view skipped'}
    rows = [{'id':k,'status':v.get('status') if isinstance(v,dict) else None,'context':v.get('context') if isinstance(v,dict) else None} for k,v in sorted(index.items())]
    ip = root/'memory/ITEMS.jsonl';lp = root/'memory/USER-LEDGER.jsonl'
    try:due = items.due_within(30,path=ip);bad = items.problems(ip)
    except Exception as exc:due = [];bad = ['items unreadable: '+str(exc)[:120]]
    try:unbound = items.unbound_date_quotes(7,ledger=lp,items_path=ip)
    except Exception as exc:unbound = [];bad.append('ledger unreadable: '+str(exc)[:120])
    return {'rule':'Broad questions (作品/项目/比赛/截止/进度) MUST be answered from project_index in full, not from the one project in focus; '
                   'say which sources and search terms you used; "not found with X in Y" is not "does not exist"; '
                   'a short date quote (e.g. "到22日") must be matched to an item or reported as unbound after reading the quotes before it.',
            'project_count':len(rows),'projects_missing_from_snapshot':sorted(k for k in index if k not in snapshot['projects']),
            'project_index':rows,'items_due_within_30_days':due,'unbound_date_quotes_7d':unbound,'ignored_item_lines':bad}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT)
    subs = parser.add_subparsers(dest='action',required=True)
    for action in ('startup','finish'):
        sub = subs.add_parser(action);sub.add_argument('--project',default='auto')
        sub.add_argument('--aal',action='append',default=[],help='workspace-relative project dir with an installed AAL (read-only, repeatable)')
        sub.add_argument('--no-aal',action='store_true',help='skip the PROJECTS.json "aal": true opt-in for the current project')
    sub = subs.add_parser('commit');sub.add_argument('--input',type=Path,required=True);sub.add_argument('--base-revision',type=int,required=True)
    args = parser.parse_args()
    try:
        root=args.root.resolve()
        if args.action == 'commit':result=commit(root,json.loads(args.input.read_text()),args.base_revision)
        else:
            result=check(root,args.action,args.project,args.aal,args.no_aal)
            atomic(root/'memory/LAST-CHECK.json',result)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        print(json.dumps({'ok':False,'error':str(exc)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['ok'] else 2


if __name__ == '__main__':raise SystemExit(main())
