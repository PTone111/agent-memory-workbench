"""Regression cases from independent review; all evidence is synthetic."""
import datetime as dt
import importlib.util
import json
import os
import time
import unittest
from unittest.mock import patch

import guard
from test_guard import Base, ROLES


class MemoryRegressions(Base):
    def write(self, path, obj):
        p = self.root / path; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj, ensure_ascii=False) + '\n'); return p

    def test_blocked_is_separate_from_user_paused(self):
        self.write('memory/STATE.json', {'revision':1, 'snapshot':{'projects':{
            'wait':{'status':'BLOCKED'}, 'stop':{'status':'PAUSED'}}}})
        e = guard.effective_data()
        self.assertEqual([p['name'] for p in e['paused']], ['stop'])
        self.assertEqual([p['name'] for p in e['blocked']], ['wait'])
        self.assertIn('不自动等于用户暂停', guard.render_effective())

    def test_full_project_index_and_explicit_alias(self):
        self.write('memory/STATE.json', {'revision':1, 'snapshot':{'projects':{'old-id':{'status':'BLOCKED'}}}})
        self.write('memory/PROJECTS.json', {'projects':{
            'renamed':{'snapshot_id':'old-id', 'context':'projects/p/ACTIVE-CONTEXT.md'},
            'other':{'status':'UNKNOWN', 'context':'other.md'}}})
        e = guard.effective_data(); all_rows = e['paused'] + e['blocked'] + e['active']
        self.assertEqual({p['name'] for p in all_rows}, {'renamed','other'})
        self.assertEqual(len(all_rows), 2)

    def test_brief_refreshes_after_snapshot_and_index_change(self):
        self.write('memory/STATE.json', {'revision':1, 'snapshot':{}})
        self.assertTrue(guard.write_effective())
        self.write('memory/STATE.json', {'revision':2, 'snapshot':{}})
        self.write('memory/PROJECTS.json', {'projects':{'added':{'status':'UNKNOWN'}}})
        guard.brief('codex', dict(ROLES, lint_projects=[]))
        text = (self.root/'memory/EFFECTIVE.md').read_text()
        self.assertIn('r2', text); self.assertIn('added', text); self.assertIn('source-sha256', text)

    def test_new_source_index_and_action_state_protected(self):
        for name in ('USER-LEDGER-INDEX.jsonl','ACTION-STATE.jsonl','ledger-archive/USER-LEDGER/manifest.json','task-memory.sqlite3'):
            out = guard.pre_tool_use('codex', {'tool_name':'Edit','cwd':str(self.root),
                'tool_input':{'file_path':'memory/'+name}}, ROLES)
            self.assertEqual(out['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_corrupt_stop_state_denies_covered_paste_but_not_unrelated_tool(self):
        path = self.root/'memory/ACTION-STATE.jsonl'
        valid = json.dumps({'task':'post-A','scope':'browser-paste','state':'held',
                           'quote_ts':'2026-01-01T00:00:00Z','reason':'user stopped it'})+'\n'
        for broken in ('not JSON\n', '{}\n', 'null\n', '[]\n',
                       '{"task":[],"scope":"browser-paste","state":"held"}\n'):
            with self.subTest(broken=broken):
                path.write_text(valid+broken)
                out = guard.pre_tool_use('codex', {'tool_name':'Bash','task_id':'post-A',
                    'tool_input':{'command':'python3 daily_firefox_ui.py paste-file draft.txt'}}, ROLES)
                self.assertEqual(out['hookSpecificOutput']['permissionDecision'],'deny')
                self.assertIn('ACTION-STATE.jsonl', out['hookSpecificOutput']['permissionDecisionReason'])
                self.assertIsNone(guard.pre_tool_use('codex',{'tool_name':'Bash',
                    'tool_input':{'command':'python3 --version'}},ROLES))
        with patch.object(guard, 'action_holds', side_effect=PermissionError('unreadable')):
            out = guard.pre_tool_use('codex', {'tool_name':'Bash',
                'tool_input':{'command':'python3 daily_firefox_ui.py paste-file draft.txt'}}, ROLES)
            self.assertEqual(out['hookSpecificOutput']['permissionDecision'],'deny')

    def test_stop_hook_scans_real_project_with_nested_context_pointer(self):
        old = time.time()-5400
        for r in ('projects/p/ACTIVE-CONTEXT.md','projects/p/codex/ACTIVE-CONTEXT.md'):
            f = self.root/r; f.write_text('old'); os.utime(f,(old,old))
        self.write('memory/PROJECTS.json', {'projects':{'p':{'root':'projects/p'}}})
        self.write('memory/AGENT-CURRENT.json', {'current_project':'projects/p/codex/ACTIVE-CONTEXT.md'})
        t = dt.datetime.now(dt.timezone.utc)-dt.timedelta(seconds=20)
        tp = self.write('transcript.jsonl', {'type':'user','timestamp':t.isoformat(),'message':{'content':'build'}})
        (self.root/'projects/p/src').mkdir(); (self.root/'projects/p/src/app.py').write_text('changed')
        out = guard.stop_check('claude', {'transcript_path':str(tp)})
        self.assertEqual(out['decision'],'block'); self.assertIn('src/app.py',out['reason'])

    def test_daily_short_message_uses_same_session_and_preserves_tiny_replies(self):
        spec = importlib.util.spec_from_file_location('daily_test', guard.HERE/'daily_check.py')
        daily = importlib.util.module_from_spec(spec); spec.loader.exec_module(daily)
        t = dt.datetime.now(dt.timezone.utc)
        reps = [{'ts':(t-dt.timedelta(minutes=m)).isoformat(),'src':'claude','sid':sid,'text':text}
                for m,sid,text in [(5,'AAA','correct window context'),(2,'BBB','wrong window context')]]
        (self.root/'memory/AGENT-REPLIES.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in reps))
        self.write('memory/USER-LEDGER.jsonl', {'ts':t.isoformat(),'src':'claude','sid':'AAA','text':'好'})
        self.write('memory/AGENT-CURRENT.json', {})
        _, prompt = daily.build(24)
        self.assertIn('correct window context',prompt); self.assertNotIn('wrong window context',prompt)
        self.assertIn('：好',prompt)

    def test_same_sid_from_other_agent_or_file_does_not_pair(self):
        t = dt.datetime.now(dt.timezone.utc)
        self.write('memory/AGENT-REPLIES.jsonl', {'ts':(t-dt.timedelta(minutes=1)).isoformat(),
             'src':'codex','sid':'same','f':'wrong.jsonl','text':'unrelated'})
        self.assertIsNone(guard.reply_for_record({'ts':t.isoformat(),'src':'claude','sid':'same','f':'correct.jsonl'}))

    def test_program_transition_requires_verified_original_and_persists_task_scope(self):
        f = self.root/'.claude/projects/demo/session-00000000000.jsonl'; f.parent.mkdir(parents=True)
        t = '2026-11-10T00:00:00Z'
        raw = {'type':'user','timestamp':t,'message':{'content':'Stop this posting task.'}}
        f.write_text(json.dumps(raw)+'\n')
        module = guard.ledger_module()
        self.write('memory/USER-LEDGER.jsonl', {'ts':t,'src':'claude','text':raw['message']['content'],
            'sid':module.sid_of(str(f)), 'f':str(f.relative_to(self.root)), 'off':0})
        guard.record_action('post-A','browser-paste','held',t,'codex','user stopped post-A')
        self.say('What time is it?')
        self.assertEqual([r['task'] for r in guard.action_holds()], ['post-A'])
        with self.assertRaises(ValueError):
            guard.record_action('post-A','browser-paste','released','wrong timestamp','codex','resume')
        with self.assertRaisesRegex(ValueError, 'newer user message'):
            guard.record_action('post-A','browser-paste','released',t,'codex','reuse the stopped message')


if __name__ == '__main__': unittest.main()
