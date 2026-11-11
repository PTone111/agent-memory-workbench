import importlib.util
import json
import os
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('workbench',ROOT/'workbench.py')
w=importlib.util.module_from_spec(spec);spec.loader.exec_module(w)


class Portable(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='memory workbench ');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'private workspace'

    def cli(self,*args,stdin=None):
        return subprocess.run([sys.executable,'-B',str(ROOT/'workbench.py'),'--root',str(self.root),*args],
                              input=stdin,text=True,capture_output=True,timeout=30)

    def test_demo_from_clean_workspace_and_no_external_services(self):
        p=self.cli('demo');self.assertEqual(p.returncode,0,p.stderr)
        r=json.loads(p.stdout)
        for key in ('synthetic','held_after_unrelated_message','held_task_denied','other_task_not_held'):self.assertTrue(r[key])
        self.assertEqual(r['browser_calls'],0);self.assertEqual(r['model_calls'],0)
        self.assertEqual(r['blocked_projects'],['export']);self.assertEqual(r['user_paused_projects'],[])
        self.assertTrue((self.root/'memory/continuity-events.jsonl').is_file())
        self.assertEqual(self.cli('doctor').returncode,0)

    def test_install_is_idempotent_and_uninstall_preserves_other_config(self):
        self.assertEqual(self.cli('init').returncode,0)
        path=Path(self.tmp.name)/'fake settings.json'
        original={'permissions':{'allow':['Read']},'theme':'dark','hooks':{'PreToolUse':[{'matcher':'Read',
            'hooks':[{'type':'command','command':'echo unrelated'}]}]}}
        path.write_text(json.dumps(original))
        for _ in range(2):
            p=self.cli('install','--agent','claude','--config',str(path));self.assertEqual(p.returncode,0,p.stderr)
        d=json.loads(path.read_text());self.assertEqual(d['permissions'],original['permissions'])
        commands=[h['command'] for entries in d['hooks'].values() for e in entries for h in e['hooks']]
        self.assertEqual(sum(w.MARKER in s for s in commands),3)
        command=next(s for s in commands if 'session-start' in s)
        p=subprocess.run(command,shell=True,input='{}',text=True,capture_output=True,timeout=30)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)['hookSpecificOutput']['hookEventName'],'SessionStart')
        self.assertEqual(self.cli('uninstall','--agent','claude','--config',str(path)).returncode,0)
        d=json.loads(path.read_text());self.assertEqual(d['permissions'],original['permissions'])
        self.assertEqual(d['hooks']['PreToolUse'],original['hooks']['PreToolUse'])
        self.assertNotIn('SessionStart', d['hooks']);self.assertNotIn('Stop', d['hooks'])
        self.assertTrue(list(path.parent.glob(path.name+'.amw-backup-*')))

    def test_private_config_backup_keeps_mode_under_permissive_umask(self):
        w.init(self.root)
        path=Path(self.tmp.name)/'private settings.json'
        original={'env':{'SYNTHETIC_VALUE':'fixture only'},'hooks':{}}
        path.write_text(json.dumps(original));path.chmod(0o600)
        old=os.umask(0o002)
        try:w.edit_hooks(self.root,'claude',path,True)
        finally:os.umask(old)
        backups=list(path.parent.glob(path.name+'.amw-backup-*'));self.assertEqual(len(backups),1)
        self.assertEqual(stat.S_IMODE(backups[0].stat().st_mode),0o600)
        self.assertEqual(json.loads(backups[0].read_text()),original)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)

    def test_corrupt_action_state_is_denied_through_hook_json_protocol(self):
        self.assertEqual(self.cli('demo').returncode,0)
        with (self.root/'memory/ACTION-STATE.jsonl').open('a') as fh:fh.write('broken JSON\n')
        payload={'tool_name':'Bash','task_id':'announcement',
                 'tool_input':{'command':'python3 post_tool.py paste-file draft.txt'}}
        p=self.cli('hook','pre-tool-use','--agent','codex',stdin=json.dumps(payload))
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)['hookSpecificOutput']['permissionDecision'],'deny')
        self.assertNotIn('allowing',p.stderr)

    def test_invalid_config_does_not_get_overwritten(self):
        self.assertEqual(self.cli('init').returncode,0)
        p=Path(self.tmp.name)/'bad.json';p.write_text('{invalid')
        r=self.cli('install','--agent','codex','--config',str(p))
        self.assertNotEqual(r.returncode,0);self.assertEqual(p.read_text(),'{invalid')

    def test_collection_opt_in_and_preexisting_context_survives_init(self):
        self.root.mkdir();(self.root/'AGENTS.md').write_text('existing policy')
        self.assertEqual(self.cli('init').returncode,0)
        self.assertFalse(json.loads((self.root/'memory/WORKBENCH.json').read_text())['collect_transcripts'])
        self.assertEqual((self.root/'AGENTS.md').read_text(),'existing policy')
        self.assertNotEqual(self.cli('init').returncode,0)
        self.assertNotEqual(self.cli('sync','--source-home',str(self.root/'different')).returncode,0)

    def test_separate_source_home_capture_and_readback(self):
        source=Path(self.tmp.name)/'synthetic home';f=source/'.claude/projects/demo/session-00000000000.jsonl'
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({'type':'user','timestamp':'2026-02-01T10:00:00Z','message':{'content':'Synthetic source message'}})+'\n')
        self.assertEqual(self.cli('init','--source-home',str(source)).returncode,0)
        for _ in range(2):self.assertEqual(self.cli('sync','--source-home',str(source)).returncode,0)
        self.assertEqual(len((self.root/'memory/USER-LEDGER.jsonl').read_text().splitlines()),1)
        p=self.cli('show','2026-02-01T10:00');self.assertIn('identity verified',p.stdout)
        self.assertIn('Synthetic source message',p.stdout)

    def test_hook_does_not_scan_real_home_without_opt_in(self):
        self.assertEqual(self.cli('init').returncode,0)
        p=self.cli('hook','session-start','--agent','codex',stdin='{}');self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual((self.root/'memory/USER-LEDGER.jsonl').read_text(),'')

    def test_stale_source_cannot_release_a_hold(self):
        self.assertEqual(self.cli('demo').returncode,0)
        f=next((self.root/'.claude/projects/synthetic').glob('*.jsonl'));f.write_text('{}\n')
        p=self.cli('action-state','released','--task','announcement','--quote','2026-01-01T10:00:00Z',
                   '--actor','reviewer','--reason','incorrect locator')
        self.assertNotEqual(p.returncode,0)
        self.assertEqual(len((self.root/'memory/ACTION-STATE.jsonl').read_text().splitlines()),1)

    def test_task_recall_and_source_work_after_archiving_both_ledgers(self):
        self.assertEqual(self.cli('demo').returncode,0)
        p=self.cli('remember-task','--task','export-recovery','--project','export','--query','export announcement','--activate')
        self.assertEqual(p.returncode,0,p.stderr)
        for name in ('users','replies'):
            p=self.cli('lifecycle','rotate','--ledger',name,'--keep','0','--threshold','0')
            self.assertEqual(p.returncode,0,p.stderr)
        p=self.cli('recall');self.assertEqual(p.returncode,0,p.stderr)
        context=json.loads(p.stdout);self.assertTrue(context['matches'])
        for row in context['matches']:
            p=self.cli('source','--id',row['id']);self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn('identity verified',json.loads(p.stdout)['verification'])
        self.assertIn('Pause the announcement',self.cli('show','2026-01-01T10:00').stdout)
        p=self.cli('brief','--agent','codex');self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('export-recovery',p.stdout)
        self.assertEqual(self.cli('doctor').returncode,0)
        output=self.root/'private-restore.jsonl'
        p=self.cli('lifecycle','restore','--output',str(output));self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(len(output.read_text().splitlines()),2)


if __name__=='__main__':unittest.main()
