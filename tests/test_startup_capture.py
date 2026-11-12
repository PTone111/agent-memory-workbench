"""Regression: installed source tree and runtime workspace must remain separate."""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
HERE=Path(__file__).resolve().parent
DEFAULT_CORE=HERE.parent if (HERE.parent/'workbench.py').is_file() else HERE/'core-fix-candidate'
CORE=Path(os.environ.get('TEST_CORE_ROOT',DEFAULT_CORE))

class StartupCapture(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='autocapture-regression-')
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name); self.ws=self.base/'workspace'; self.source=self.base/'source'
        file=self.source/'.claude/projects/fixture/session-00000000001.jsonl'
        file.parent.mkdir(parents=True)
        file.write_text('\n'.join(json.dumps(x) for x in [
            {'type':'assistant','timestamp':'2026-11-12T01:00:00Z','message':{'content':[{'type':'text','text':'REPLY-CANARY-4816'}]}},
            {'type':'user','timestamp':'2026-11-12T01:01:00Z','message':{'content':'USER-CANARY-1957: pause announce only, export continues.'}}])+'\n')
    def cli(self,*args,payload=None):
        return subprocess.run([sys.executable,'-B',str(CORE/'workbench.py'),'--root',str(self.ws),*args],
            input=payload,capture_output=True,text=True,timeout=45)
    def init(self,collect):
        args=['init','--source-home',str(self.source)]
        if collect: args.append('--collect-transcripts')
        p=self.cli(*args); self.assertEqual(p.returncode,0,p.stderr)
        self.assertFalse((self.ws/'tools').exists())
    def test_session_start_captures_real_source_layout_without_workspace_tools(self):
        self.init(True)
        p=self.cli('hook','session-start','--agent','claude',payload=json.dumps({'cwd':str(self.ws),'session_id':'new-test'}))
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('USER-CANARY-1957',p.stdout)
        self.assertIn('USER-CANARY-1957',(self.ws/'memory/USER-LEDGER.jsonl').read_text())
    def test_replies_are_collected_as_well_as_user_messages(self):
        self.init(True)
        self.cli('hook','session-start','--agent','claude',payload='{}')
        self.assertIn('REPLY-CANARY-4816',(self.ws/'memory/AGENT-REPLIES.jsonl').read_text())
    def test_collection_stays_opt_in(self):
        self.init(False)
        p=self.cli('hook','session-start','--agent','claude',payload='{}')
        self.assertNotIn('USER-CANARY-1957',p.stdout)
        self.assertEqual((self.ws/'memory/USER-LEDGER.jsonl').read_text(),'')

if __name__=='__main__': unittest.main()
