import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('continuity',Path(__file__).with_name('continuity.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        (self.root/'memory').mkdir()
        for name in ['AGENTS.md','WORK-CONTEXT.md','memory/COLLABORATION.md','evidence.md']:
            (self.root/name).write_text('fixture')
        (self.root/'memory/PROJECTS.json').write_text(json.dumps({'projects':{}}))
        self.s={'format':'collaboration-continuity-v1','user_decisions':[
            {'id':'user-stop','kind':'USER_DECISION','statement':'Stop this project','source':'explicit user instruction'}],
            'projects':{'design':{'status':'PAUSED','next_action':'WAIT_USER','next_step':'Wait for user',
                'as_of':'2026-10-23','result':'Only preview exists','boundary':'No publishing', 'evidence':['evidence.md']}},
            'watch_files':['AGENTS.md','WORK-CONTEXT.md','memory/COLLABORATION.md','memory/PROJECTS.json']}

    def commit(self):return m.commit(self.root,self.s,0)

    def test_new_process_restores_pause_and_next_step(self):
        self.commit()
        r=subprocess.run([sys.executable,str(Path(m.__file__)),'--root',str(self.root),'startup'],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stdout)
        d=json.loads(r.stdout);self.assertEqual(d['projects']['design']['next_action'],'WAIT_USER')

    def test_changed_summary_fails_gate(self):
        self.commit();(self.root/'WORK-CONTEXT.md').write_text('stale checkpoint')
        self.assertFalse(m.check(self.root,'finish')['ok'])

    def test_missing_evidence_fails_gate(self):
        self.commit();(self.root/'evidence.md').unlink()
        self.assertIn('missing_reference:evidence.md',m.check(self.root,'finish')['errors'])

    def test_changed_evidence_fails_gate(self):
        self.commit();(self.root/'evidence.md').write_text('not the same result')
        self.assertIn('changed_since_checkpoint:evidence.md',m.check(self.root,'startup')['errors'])

    def test_missing_project_index_target_fails(self):
        (self.root/'memory/PROJECTS.json').write_text(json.dumps({'projects':{'p':{'latest_report':'missing.md'}}}))
        with self.assertRaisesRegex(ValueError,'missing_reference'):self.commit()

    def test_proposal_cannot_be_stored_as_user_decision(self):
        self.s['user_decisions'][0]['kind']='ASSISTANT_PROPOSAL'
        with self.assertRaisesRegex(ValueError,'kind_missing'):self.commit()

    def test_duplicate_decision_rejected(self):
        self.s['user_decisions']*=2
        with self.assertRaisesRegex(ValueError,'duplicate_decision'):self.commit()

    def test_paused_project_cannot_have_automatic_execution_next(self):
        self.s['projects']['design']['next_action']='RUN'
        with self.assertRaisesRegex(ValueError,'wait_user'):self.commit()

    def test_snapshot_without_journal_not_reset(self):
        (self.root/'memory/STATE.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'no_auto_reset'):self.commit()

    def test_snapshot_modification_detected(self):
        self.commit();p=self.root/'memory/STATE.json';d=json.loads(p.read_text());d['snapshot']['projects']['design']['status']='COMPLETE';p.write_text(json.dumps(d))
        with self.assertRaisesRegex(ValueError,'snapshot_journal_mismatch'):m.check(self.root,'startup')

    def test_old_revision_cannot_overwrite_new(self):
        self.commit();p=self.root/'memory/continuity-events.jsonl';before=p.read_bytes()
        with self.assertRaisesRegex(ValueError,'revision_conflict'):self.commit()
        self.assertEqual(before,p.read_bytes())

    def test_broken_journal_rejected(self):
        self.commit();p=self.root/'memory/continuity-events.jsonl';p.write_text(p.read_text()+'{broken')
        with self.assertRaises(ValueError):m.check(self.root,'finish')

    def test_symlink_outside_workspace_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            external=Path(d)/'outside';external.write_text('do not read')
            p=self.root/'evidence.md';p.unlink();p.symlink_to(external)
            with self.assertRaisesRegex(ValueError,'unsafe_reference'):self.commit()

    def test_overlong_summary_rejected(self):
        (self.root/'WORK-CONTEXT.md').write_text('x'*4097)
        with self.assertRaisesRegex(ValueError,'summary_exceeds_budget'):self.commit()

    def test_partial_checkpoint_write_does_not_pass(self):
        with patch.object(m,'atomic',side_effect=OSError('synthetic disk failure')):
            with self.assertRaises(OSError):self.commit()
        with self.assertRaises(OSError):m.check(self.root,'finish')
        self.assertEqual(len(m.journal(self.root)),1)


if __name__=='__main__':unittest.main(verbosity=2)
