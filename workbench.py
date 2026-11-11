#!/usr/bin/env python3
"""Agent Memory Workbench: local, source-linked handoffs. Python standard library only."""
import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

PACKAGE = Path(__file__).resolve().parent
MARKER = 'agent-memory-workbench-managed'


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as fh:
        json.dump(value, fh, ensure_ascii=False, indent=2); fh.write('\n'); tmp = Path(fh.name)
    os.replace(tmp, path)


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod


def config(root):
    return json.loads((root/'memory/WORKBENCH.json').read_text())


def environment(root):
    c = config(root)
    return dict(os.environ, AGENT_GUARD_ROOT=str(root), AGENT_MEMORY_HOME=str(root),
                AGENT_SOURCE_HOME=c['source_home'], AGENT_GUARD_NO_DAILY='1',
                AGENT_MEMORY_COLLECT='1' if c.get('collect_transcripts') else '0',
                AGENT_GUARD_ROLES=str(root/'memory/ROLES.json'))


def guard_for(root):
    os.environ.update(environment(root))
    guard = module('workbench_guard', PACKAGE/'tools/agent-guard/guard.py')
    guard.ROOT = root; return guard


def init(root, source_home=None, collect=False):
    if root == PACKAGE or root.is_relative_to(PACKAGE):
        raise ValueError('Use a runtime workspace outside the source checkout.')
    memory = root/'memory'
    if memory.exists() and any(memory.iterdir()):
        raise ValueError('Runtime memory is not empty; refusing to overwrite or adopt it.')
    if collect and source_home is None: raise ValueError('--collect-transcripts requires --source-home')
    memory.mkdir(parents=True, exist_ok=True, mode=0o700)
    memory.chmod(0o700)
    atomic(memory/'WORKBENCH.json', {'format':'agent-memory-workbench-v1',
        'source_home':str((source_home or root).resolve()), 'collect_transcripts':collect})
    roles = json.loads((PACKAGE/'config/roles.example.json').read_text())
    atomic(memory/'ROLES.json', roles)
    atomic(memory/'PROJECTS.json', {'projects':{}})
    atomic(memory/'AGENT-CURRENT.json', {'updated_at':dt.datetime.now(dt.timezone.utc).isoformat(),
        'current_goal':'Not recorded yet. Read original user instructions before deciding.', 'current_project':''})
    (memory/'COLLABORATION.md').write_text('Record actual authorship and independent review. Roles are defaults.\n')
    if not (root/'AGENTS.md').exists(): (root/'AGENTS.md').write_text((PACKAGE/'docs/AGENTS.example.md').read_text())
    if not (root/'WORK-CONTEXT.md').exists(): (root/'WORK-CONTEXT.md').write_text('# Workspace index\nSee memory/PROJECTS.json.\n')
    for name in ('USER-LEDGER.jsonl','AGENT-REPLIES.jsonl','USER-LEDGER-INDEX.jsonl','ITEMS.jsonl'):
        (memory/name).touch()
    for name in ('USER-LEDGER.lock','AGENT-REPLIES.lock'):(memory/name).touch(mode=0o600)
    # Runtime logs must never accidentally be staged with a workspace's code.
    ignore = root/'.gitignore'
    before = ignore.read_text() if ignore.exists() else ''
    if '/memory/' not in before.splitlines(): ignore.write_text(before+'\n/memory/\n')
    return {'initialized':str(root),'collect_transcripts':collect,'model_calls':0}


def managed_command(root, agent, event):
    return ' '.join(shlex.quote(v) for v in [sys.executable, '-B', str(PACKAGE/'workbench.py'),
        '--root',str(root),'hook',event,'--agent',agent]) + ' # ' + MARKER


def hooks(root, agent):
    events = [('SessionStart','session-start'),('PreToolUse','pre-tool-use')]
    if agent == 'claude': events.append(('Stop','stop'))
    return {event:[{'hooks':[{'type':'command','command':managed_command(root,agent,kind),'timeout':45}]}]
            for event,kind in events}


def edit_hooks(root, agent, path, install):
    """Only managed entries change; unrelated permissions, hooks and configuration survive."""
    original = path.read_bytes() if path.exists() else None
    original_mode = stat.S_IMODE(path.stat().st_mode) if original is not None else None
    data = json.loads(original) if original is not None else {}
    if not isinstance(data,dict) or not isinstance(data.get('hooks',{}),dict): raise ValueError('invalid hooks config')
    groups = data.setdefault('hooks', {})
    for event, entries in list(groups.items()):
        kept = []
        for entry in entries:
            remaining = [h for h in entry.get('hooks',[]) if MARKER not in h.get('command','')]
            if remaining: kept.append(dict(entry, hooks=remaining))
            elif not entry.get('hooks'): kept.append(entry)
        if kept: groups[event] = kept
        else: groups.pop(event, None)
    if install:
        for event, entries in hooks(root, agent).items(): groups.setdefault(event,[]).extend(entries)
    if original is not None:
        backup = path.with_name(path.name+'.amw-backup-'+hashlib.sha256(original).hexdigest()[:12])
        if backup.is_symlink(): raise ValueError('refusing symlink config backup')
        if backup.exists():
            if backup.read_bytes() != original: raise ValueError('existing backup content mismatch')
            backup.chmod(original_mode)
        else:
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, original_mode)
            with os.fdopen(fd, 'wb') as fh:
                os.fchmod(fh.fileno(), original_mode)
                fh.write(original); fh.flush(); os.fsync(fh.fileno())
    atomic(path,data)
    return {'installed':install,'config':str(path),'trust':'Use the host CLI hooks UI; trust is never auto-approved.'}


def doctor(root):
    c = config(root); guard = guard_for(root)
    issues = []
    try: guard.action_holds()
    except (OSError,ValueError,KeyError,TypeError) as exc: issues.append('action state: '+str(exc))
    for name in ('USER-LEDGER.jsonl','AGENT-REPLIES.jsonl'):
        try:guard.ledger_module().store.archive_stats(root/'memory'/name)
        except (OSError,ValueError,KeyError,TypeError) as exc:issues.append(name+': '+str(exc))
    index = json.loads((root/'memory/PROJECTS.json').read_text())['projects']
    for name,p in index.items():
        for key in ('context','instructions'):
            if p.get(key) and not (root/p[key]).is_file(): issues.append(f'{name}: missing {key}')
    if not guard.write_effective(): issues.append('effective view write failed')
    return {'ok':not issues,'issues':issues,'python':sys.version.split()[0],
        'collect_transcripts':c.get('collect_transcripts',False),'model_calls':0,
        'hook_trust':'not inspected; protocol tests do not prove host trust',
        'os_tested':'Linux; other platforms not verified'}


def demo(root):
    init(root)
    stamp = '2026-01-01T10:00:00Z'
    f = root/'.claude/projects/synthetic/session-00000000000.jsonl'; f.parent.mkdir(parents=True)
    messages = [
        {'type':'assistant','timestamp':'2026-01-01T09:59:00Z','message':{'content':[{'type':'text','text':'Keep the export task active; pause only the post.'}]}},
        {'type':'user','timestamp':stamp,'message':{'content':'Pause the announcement post. Continue the export task.'}},
        {'type':'user','timestamp':'2026-01-01T10:01:00Z','message':{'content':'What time is it?'}}]
    f.write_text(''.join(json.dumps(r)+'\n' for r in messages))
    env = environment(root)
    for script in ('user_ledger.py','reply_ledger.py'):
        p = subprocess.run([sys.executable,'-B',str(PACKAGE/'tools/agent-sync'/script),'update'],env=env,capture_output=True,text=True)
        if p.returncode: raise RuntimeError(p.stderr)
    guard = guard_for(root)
    guard.record_action('announcement','browser-paste','held',stamp,'demo-agent','Only the announcement was paused; this is a synthetic fixture.')
    # Current state is explicitly supplied by the synthetic fixture, not extracted by a model.
    (root/'projects/export').mkdir(parents=True)
    (root/'projects/export/ACTIVE-CONTEXT.md').write_text('Export continues. Waiting for a fixture file; not user-paused.\n')
    atomic(root/'memory/PROJECTS.json', {'projects':{'export':{'root':'projects/export','context':'projects/export/ACTIVE-CONTEXT.md'}}})
    atomic(root/'memory/AGENT-CURRENT.json', {'updated_at':dt.datetime.now(dt.timezone.utc).isoformat(),
        'current_goal':'Keep the announcement held; continue the export project.',
        'current_project':'projects/export/ACTIVE-CONTEXT.md','executor':'demo-agent (synthetic)'})
    snapshot = {'format':'collaboration-continuity-v1', 'user_decisions':[
        {'id':'announcement-stop','kind':'USER_DECISION','statement':'Pause announcement only; export continues.',
         'source':str(f.relative_to(root)),'quote_ts':stamp}],
        'projects':{'export':{'status':'BLOCKED','next_step':'Supply the fixture file.',
            'as_of':stamp,'result':'Synthetic task waiting for input.', 'boundary':'No external actions.',
            'next_action':'SUPPLY_FIXTURE','evidence':['projects/export/ACTIVE-CONTEXT.md']}},
        'watch_files':['AGENTS.md','WORK-CONTEXT.md','memory/COLLABORATION.md','memory/PROJECTS.json']}
    continuity = module('demo_continuity', PACKAGE/'memory/continuity.py')
    continuity.commit(root,snapshot,0)
    guard.write_effective()
    held = guard.action_holds()
    text, previous, _ = guard.ledger_module().read_original(guard.ledger_records()[0])
    # Invoke the covered tool protocol without running a browser.
    draft = root/'draft.txt'; draft.write_text('Synthetic announcement. '*5)
    roles = guard.load_roles()
    payload = {'task_id':'announcement','tool_name':'Bash','cwd':str(root),
               'tool_input':{'command':f'python3 post_tool.py paste-file {shlex.quote(str(draft))}'}}
    denied = guard.pre_tool_use('codex',payload,roles)
    payload['task_id']='different-task'
    unrelated_allowed = guard.pre_tool_use('codex',payload,roles) is None
    result = {'synthetic':True,'model_calls':0,'browser_calls':0,'held_after_unrelated_message':bool(held),
        'held_task_denied':bool(denied),'other_task_not_held':unrelated_allowed,
        'blocked_projects':[p['name'] for p in guard.effective_data()['blocked']],
        'user_paused_projects':[p['name'] for p in guard.effective_data()['paused']],
        'verified_original':text,'same_file_previous_reply':previous}
    atomic(root/'demo-result.json',result); return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root',type=Path,required=True,help='Private runtime workspace outside this checkout')
    sub = ap.add_subparsers(dest='command',required=True)
    p=sub.add_parser('init');p.add_argument('--source-home',type=Path);p.add_argument('--collect-transcripts',action='store_true')
    sub.add_parser('demo');sub.add_parser('doctor');sub.add_parser('effective')
    p=sub.add_parser('brief');p.add_argument('--agent',choices=['claude','codex'],required=True)
    p=sub.add_parser('sync');p.add_argument('--source-home',type=Path,required=True)
    p=sub.add_parser('show');p.add_argument('key')
    p=sub.add_parser('source');p.add_argument('--id',required=True)
    p=sub.add_parser('recall');p.add_argument('--project');p.add_argument('--query');p.add_argument('--task');p.add_argument('--limit',type=int,default=6);p.add_argument('--budget',type=int,default=10000)
    p=sub.add_parser('remember-task');p.add_argument('--task',required=True);p.add_argument('--project',required=True);p.add_argument('--query',required=True);p.add_argument('--evidence',action='append',default=[]);p.add_argument('--activate',action='store_true')
    p=sub.add_parser('lifecycle');p.add_argument('action',choices=['stats','verify','rotate','restore']);p.add_argument('--ledger',choices=['users','replies'],default='users');p.add_argument('--keep',type=int,default=500);p.add_argument('--threshold',type=int,default=1000000);p.add_argument('--output',type=Path)
    p=sub.add_parser('action-state');p.add_argument('state',choices=['held','released'])
    for name in ('task','quote','actor','reason'):p.add_argument('--'+name,required=True)
    p.add_argument('--scope',choices=['browser-paste'],default='browser-paste')
    for name in ('install','uninstall'):
        p=sub.add_parser(name);p.add_argument('--agent',choices=['claude','codex'],required=True);p.add_argument('--config',type=Path,required=True)
    p=sub.add_parser('hook');p.add_argument('event',choices=['session-start','pre-tool-use','stop']);p.add_argument('--agent',required=True)
    p=sub.add_parser('checkpoint');p.add_argument('--input',type=Path,required=True);p.add_argument('--base-revision',type=int,required=True)
    a=ap.parse_args(argv);root=a.root.resolve()
    try:
        if a.command=='init': result=init(root,a.source_home,a.collect_transcripts)
        elif a.command=='demo':result=demo(root)
        else:
            config(root)
            if a.command in ('install','uninstall'): result=edit_hooks(root,a.agent,a.config.resolve(),a.command=='install')
            elif a.command=='doctor':result=doctor(root)
            elif a.command=='sync':
                env=environment(root);env['AGENT_SOURCE_HOME']=str(a.source_home.resolve())
                c=config(root)
                if c['source_home'] != env['AGENT_SOURCE_HOME']:
                    raise ValueError('source-home must match init configuration so stored locators remain resolvable')
                for script in ('user_ledger.py','reply_ledger.py'):
                    proc=subprocess.run([sys.executable,'-B',str(PACKAGE/'tools/agent-sync'/script),'update'],env=env)
                    if proc.returncode:return proc.returncode
                result={'synced':True}
            elif a.command=='hook':
                proc=subprocess.run([sys.executable,'-B',str(PACKAGE/'tools/agent-guard/guard.py'),'hook',a.event,'--agent',a.agent],env=environment(root))
                return proc.returncode
            else:
                guard=guard_for(root)
                task_memory=guard.task_memory_module()
                if a.command=='recall':result=task_memory.recall(root,a.project,a.query,a.task,a.limit,a.budget)
                if a.command=='source':result=task_memory.read_source(root,a.id)
                if a.command=='remember-task':result=task_memory.remember(root,a.task,a.project,a.query,a.evidence,a.activate)
                if a.command=='lifecycle':
                    ledger=root/'memory'/('USER-LEDGER.jsonl' if a.ledger=='users' else 'AGENT-REPLIES.jsonl')
                    if a.action=='restore':
                        if not a.output:raise ValueError('restore requires --output')
                        result=task_memory.store.restore(ledger,a.output)
                    else:result=task_memory.store.rotate(ledger,a.keep,a.threshold) if a.action=='rotate' else task_memory.store.archive_stats(ledger)
                if a.command=='brief': print(guard.brief(a.agent));return 0
                if a.command=='effective':
                    if not guard.write_effective():return 1
                    print((root/'memory/EFFECTIVE.md').read_text());return 0
                if a.command=='show':guard.ledger_module().show(a.key);return 0
                if a.command=='action-state':result=guard.record_action(a.task,a.scope,a.state,a.quote,a.actor,a.reason);guard.write_effective()
                if a.command=='checkpoint':
                    continuity=module('workbench_continuity',PACKAGE/'memory/continuity.py')
                    result=continuity.commit(root,json.loads(a.input.read_text()),a.base_revision)
                    result['effective_refreshed']=guard.write_effective()
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 1 if result.get('ok') is False else 0
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:
        print(json.dumps({'ok':False,'error':str(exc)}),file=sys.stderr);return 2


if __name__=='__main__':sys.exit(main())
