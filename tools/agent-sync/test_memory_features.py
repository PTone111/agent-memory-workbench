"""Synthetic lifecycle/privacy/task-recall integration regressions; no accounts/models/network."""
import contextlib
import errno
import importlib.util
import io
import json
import multiprocessing
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
def load(name,file):
    spec=importlib.util.spec_from_file_location(name,HERE/file)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

ledger=load('feature_ledger','user_ledger.py');store=ledger.store
task=load('feature_task','task_memory.py')


class Setup(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='memory features ');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);(self.root/'memory').mkdir()
        self.led=self.root/'memory/USER-LEDGER.jsonl';self.cur=self.root/'memory/USER-LEDGER-CURSOR.json'
        self.source=self.root/'.claude/projects/demo/session-00000000000.jsonl';self.source.parent.mkdir(parents=True)
        self.home_patch=patch.dict(os.environ,{'AGENT_SOURCE_HOME':str(self.root)});self.home_patch.start();self.addCleanup(self.home_patch.stop)

    def raw(self,text,minute=0):
        return json.dumps({'type':'user','timestamp':f'2026-01-01T10:{minute:02}:00Z','message':{'content':text}},ensure_ascii=False)+'\n'

    def capture(self):
        with store.locked(self.led,True):
            return store.capture(self.led,self.cur,[(str(self.source),'claude',ledger.from_claude)],self.root)

    def write(self,path,obj):
        p=self.root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(obj,ensure_ascii=False)+'\n');return p


class RecallRaces(Setup):
    def test_history_append_after_build_returns_snapshot_then_refreshes(self):
        self.source.write_text(self.raw('export initial'));self.capture()
        original=task.rebuild
        def changed(root):
            result=original(root)
            with self.led.open('a') as stream:
                stream.write(json.dumps({'ts':'later','text':'export new'})+'\n')
            return result
        with patch.object(task,'rebuild',changed):
            result=task.recall(self.root,query='export')
            self.assertEqual(len(result['matches']),1)
            self.assertIn('history_as_of',result['index'])
        result=task.recall(self.root,query='export')
        self.assertEqual(len(result['matches']),2)

    def test_new_stop_during_build_is_retried_and_returned(self):
        self.source.write_text(self.raw('export initial'));self.capture()
        original=task.rebuild;calls=[]
        def changed(root):
            result=original(root);calls.append(1)
            if len(calls)==1:
                self.write('memory/ACTION-STATE.jsonl',{'task':'export','scope':'publish','quote_ts':'now','reason':'stop','state':'held'})
                self.write('memory/STATE.json',{'revision':2,'snapshot':{}})
            return result
        with patch.object(task,'rebuild',changed):result=task.recall(self.root,query='export')
        self.assertEqual(len(calls),2);self.assertEqual(result['snapshot_revision'],2)
        self.assertEqual(result['holds'][0]['reason'],'stop')

    def test_continuously_changing_controls_fail_after_three_attempts(self):
        original=task.rebuild;calls=[]
        def changed(root):
            result=original(root);calls.append(1)
            self.write('memory/STATE.json',{'revision':len(calls),'snapshot':{}})
            return result
        with patch.object(task,'rebuild',changed):
            with self.assertRaisesRegex(task.SnapshotChanged,'after 3 attempts'):task.recall(self.root,query='export')
        self.assertEqual(len(calls),3)

    def test_corrupt_stop_is_not_retried_or_hidden(self):
        (self.root/'memory/ACTION-STATE.jsonl').write_text('{broken')
        with patch.object(task,'rebuild',wraps=task.rebuild) as rebuild:
            with self.assertRaises(ValueError):task.recall(self.root,query='export')
        self.assertEqual(rebuild.call_count,1)

    def test_cache_replacement_cannot_mix_rows_and_signature(self):
        original=task.rebuild;calls=[]
        def changed(root):
            result=original(root);calls.append(1)
            with task.sqlite3.connect(root/'memory/task-memory.sqlite3') as db:
                db.execute('update meta set value=? where name=?',('different-generation','signature'))
            return result
        with patch.object(task,'rebuild',changed):
            with self.assertRaisesRegex(task.SnapshotChanged,'after 3 attempts'):task.recall(self.root,query='export')
        self.assertEqual(len(calls),3)

    def test_history_snapshot_releases_locks_before_tokenization(self):
        self.source.write_text(self.raw('export initial'));self.capture()
        original=task.index_rows
        def changed(root,records=None):
            # A second process can acquire the writer lock while indexing.
            ctx=multiprocessing.get_context('fork')
            def writer():
                with store.locked(self.led,True,timeout=0.5):
                    with self.led.open('a') as f:f.write(json.dumps({'ts':'later','text':'export new'})+'\n')
            p=ctx.Process(target=writer);p.start();p.join(2)
            if p.is_alive():p.terminate();p.join();self.fail('writer blocked by tokenization')
            self.assertEqual(p.exitcode,0)
            yield from original(root,records)
        with patch.object(task,'index_rows',changed):result=task.recall(self.root,query='export')
        self.assertEqual(len(result['matches']),1)
        self.assertEqual(len(task.recall(self.root,query='export')['matches']),2)

    def test_snapshot_lock_timeout_is_explicit(self):
        with store.locked(self.led,True):
            with self.assertRaisesRegex(TimeoutError,'lock timeout'):
                with task.store.locked(self.led,timeout=0.02):pass


class Lifecycle(Setup):
    def test_labeled_mnemonic_masks_entire_phrase_in_text_and_quoted_values(self):
        phrase=' '.join('syntheticword'+str(i) for i in range(12))
        for label in ('seed phrase: ','mnemonic=','助记词是 ','助记词：'):
            for value in (phrase,'"'+phrase+'"',"'"+phrase+"'"):
                with self.subTest(label=label,value=value):
                    safe,kinds=store.redact(label+value)
                    self.assertIn('mnemonic',kinds)
                    for word in phrase.split():self.assertNotIn(word,safe)
        payload=json.dumps({'seed phrase':phrase,'safe_note':'still available'})
        safe,_=store.redact(payload)
        self.assertNotIn('syntheticword11',safe);self.assertIn('still available',safe)
        for count in (12,15,18,21,24):
            words=' '.join(['walletword']*(count//2))+'\n'+' '.join(['walletword']*(count-count//2))
            for value in (words,'"'+words+'"'):
                safe,_=store.redact('seed phrase: '+value)
                self.assertNotIn('walletword',safe)

    def test_wallet_candidates_and_chinese_passwords(self):
        alphabet='123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
        def b58(data):
            value=int.from_bytes(data,'big');out=''
            while value:value,n=divmod(value,58);out=alphabet[n]+out
            return '1'*(len(data)-len(data.lstrip(b'\0')))+out
        candidate=b58(bytes(range(64)));public_address=b58(bytes(range(32)))
        samples=['0x'+'ab'*32,'cd'*32,candidate,'密码是 fixture pass phrase','密码：中文测试值','私钥是 '+candidate]
        for text in samples:
            with self.subTest(text=text):
                safe,kinds=store.redact(text)
                self.assertTrue(kinds);self.assertNotIn(text,safe)
                self.assertNotIn('fixture',safe);self.assertNotIn('中文测试值',safe)
        self.assertEqual(store.redact(public_address)[0],public_address)
        address='0x'+'ab'*20;self.assertEqual(store.redact(address)[0],address)

    def test_aws_jwt_cookie_formats_and_idempotence(self):
        import base64
        encode=lambda data:base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip('=')
        jwt=encode({'alg':'HS256'})+'.'+encode({'sub':'synthetic-user'})+'.'+'S'*32
        for value in ('AKIA'+'A'*16,'ASIA'+'B'*16,jwt,'Cookie: sessionid=fixture-cookie; other=fixture2',
                      'Set-Cookie: sessionid=fixture-cookie; HttpOnly'):
            safe,kinds=store.redact(value)
            self.assertTrue(kinds);self.assertNotIn(value,safe)
            self.assertEqual(store.redact(safe)[0],safe)

    def test_wallet_secrets_stay_redacted_through_capture_recall_and_source(self):
        phrase=' '.join('privateword'+str(i) for i in range(12))
        self.source.write_text(self.raw('wallet recovery seed phrase: '+phrase))
        self.capture();row=list(store.iter_records(self.led))[0]
        self.assertNotIn('privateword11',self.led.read_text())
        out=task.read_source(self.root,row['record_id']);self.assertNotIn('privateword11',json.dumps(out))
        r=task.recall(self.root,query='wallet recovery')
        self.assertNotIn('privateword11',json.dumps(r))
        self.assertEqual(r['matches'][0]['id'],row['record_id'])
        self.assertIn('record_id',task.read_source(self.root,r['matches'][0]['id']))

    def test_capture_redacts_and_hash_verifies_original_without_mutating_source(self):
        token='sk-'+('x'*28);secret='not-a-real-fixture-password'
        text='Remember task. api_key='+token+' password='+secret
        self.source.write_text(self.raw(text));original=self.source.read_bytes()
        self.assertEqual(self.capture(),1)
        row=list(store.iter_records(self.led))[0]
        self.assertNotIn(token,self.led.read_text());self.assertNotIn(secret,self.led.read_text())
        with patch.object(ledger,'H',self.root):out,_,_=ledger.read_original(row)
        self.assertNotIn(token,out);self.assertNotIn(secret,out);self.assertEqual(self.source.read_bytes(),original)
        self.assertEqual(row['text_sha256'],store.sha(text.encode()))

    def test_redacts_pem_bearer_and_url_credentials(self):
        text='-----BEGIN '+'PRIVATE KEY-----\nfixture\n-----END '+'PRIVATE KEY----- Bearer abcdef0123456789 https://user:pass@localhost/path'
        out,kinds=store.redact(text)
        self.assertNotIn('fixture',out);self.assertNotIn('abcdef0123456789',out);self.assertNotIn('user:pass',out)
        self.assertTrue({'private-key','bearer','url-credential'}<=set(kinds))

    def test_user_and_assistant_sources_remain_distinct_and_verifiable(self):
        reply=load('feature_reply','reply_ledger.py')
        self.source.write_text(json.dumps({'type':'assistant','timestamp':'2026-01-01T10:00:00Z',
            'message':{'content':[{'type':'text','text':'Archive recovery proposal. password=fixture-secret'}]}})+'\n')
        path=self.root/'memory/AGENT-REPLIES.jsonl';cursor=self.root/'memory/AGENT-REPLIES-CURSOR.json'
        with store.locked(path,True):
            store.capture(path,cursor,[(str(self.source),'claude',reply.from_claude)],self.root,role='assistant',limit=1500)
        row=list(store.iter_records(path))[0]
        out=task.read_source(self.root,row['record_id'])
        self.assertEqual(out['role'],'assistant');self.assertIn('Archive recovery proposal',out['text'])
        self.assertNotIn('fixture-secret',out['text'])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)

    def test_crash_after_append_before_cursor_commit_replays_without_duplicate(self):
        self.source.write_text(self.raw('One real message'))
        with patch.object(store,'atomic',side_effect=OSError('simulated cursor commit failure')):
            with self.assertRaises(OSError):self.capture()
        self.assertEqual(self.capture(),0)
        self.assertEqual(len(list(store.iter_records(self.led))),1)

    def test_source_truncation_replacement_and_same_size_rewrite(self):
        self.source.write_text(self.raw('AAAA'));self.capture()
        self.source.write_text(self.raw('BBBB'));self.assertEqual(self.capture(),1)
        self.source.write_text(self.raw('CC',1));self.assertEqual(self.capture(),1)
        self.assertEqual([r['text'] for r in store.iter_records(self.led)],['AAAA','BBBB','CC'])

    def test_incomplete_source_line_is_not_advanced_past(self):
        self.source.write_text(self.raw('event')[:-1]);self.assertEqual(self.capture(),0)
        with self.source.open('a') as f:f.write('\n')
        self.assertEqual(self.capture(),1)

    def test_shifted_source_relocates_by_unique_hash_and_rejects_ambiguous_copy(self):
        self.source.write_text(self.raw('Target'));self.capture();row=list(store.iter_records(self.led))[0]
        self.source.write_text(self.raw('Other',1)+self.raw('Target'))
        with patch.object(ledger,'H',self.root):
            text,_,loc=ledger.read_original(row)
            self.assertEqual(text,'Target');self.assertGreater(loc[1],0)
            self.source.write_text(self.raw('Other',1)+self.raw('Target')+self.raw('Target'))
            with self.assertRaisesRegex(ValueError,'not unique'):ledger.read_original(row)

    def test_archive_roundtrip_dedup_and_private_restore(self):
        self.source.write_text(''.join(self.raw('event '+str(i),i) for i in range(5)));self.capture()
        before=self.led.read_bytes();rows=list(store.iter_records(self.led))
        r=store.rotate(self.led,keep=2,threshold=0);self.assertEqual(r['archived'],3)
        self.assertEqual(list(store.iter_records(self.led)),rows)
        self.assertEqual(store.archive_stats(self.led)['records'],5)
        self.cur.unlink();self.assertEqual(self.capture(),0)
        destination=self.root/'restored.jsonl';store.restore(self.led,destination)
        self.assertEqual(destination.read_bytes(),before)
        self.assertEqual(stat.S_IMODE(destination.stat().st_mode),0o600)
        with self.assertRaises(FileExistsError):store.restore(self.led,destination)
        self.assertEqual(destination.read_bytes(),before)

    def test_pending_archive_transition_reads_once_and_next_writer_recovers(self):
        self.source.write_text(''.join(self.raw('event '+str(i),i) for i in range(4)));self.capture()
        before=list(store.iter_records(self.led));real=store.recover_archive;calls=[]
        def crash(path):
            calls.append(1)
            if len(calls)==2:raise OSError('crash after manifest, before hot rewrite')
            return real(path)
        with patch.object(store,'recover_archive',side_effect=crash):
            with self.assertRaises(OSError):store.rotate(self.led,keep=1,threshold=0)
        self.assertEqual(list(store.iter_records(self.led)),before)
        self.assertTrue(store.manifest(self.led).get('pending'))
        self.assertEqual(self.capture(),0)
        self.assertFalse(store.manifest(self.led).get('pending'))
        self.assertEqual(list(store.iter_records(self.led)),before)

    def test_corrupt_archive_is_detected_before_capture_or_restore(self):
        self.source.write_text(self.raw('first')+self.raw('second',1));self.capture();store.rotate(self.led,1,0)
        f=next(store.archive_dir(self.led).glob('*.gz'));f.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'checksum'):list(store.iter_records(self.led))
        with self.assertRaises(ValueError):self.capture()
        with self.assertRaises(ValueError):store.restore(self.led,self.root/'new.jsonl')
        self.assertFalse((self.root/'new.jsonl').exists())

    def test_archive_crash_after_hot_rewrite_keeps_complete_history(self):
        self.source.write_text(self.raw('first')+self.raw('second',1));self.capture()
        before=list(store.iter_records(self.led));real=store.atomic
        def fail_final(path,obj):
            if Path(path).name=='manifest.json' and 'pending' not in obj:raise OSError('crash before manifest finalization')
            return real(path,obj)
        with patch.object(store,'atomic',side_effect=fail_final):
            with self.assertRaises(OSError):store.rotate(self.led,1,0)
        self.assertEqual(list(store.iter_records(self.led)),before)
        self.assertEqual(self.capture(),0)
        self.assertEqual(list(store.iter_records(self.led)),before)

    def test_archive_transition_with_unknown_hot_data_refuses_guessing(self):
        self.source.write_text(self.raw('first')+self.raw('second',1));self.capture()
        self.write('memory/ledger-archive/USER-LEDGER/manifest.json',{'format':'ledger-segments-v1','segments':[],
            'pending':{'before_sha256':'wrong','after_sha256':'also wrong','cut':1}})
        original=self.led.read_bytes()
        with self.assertRaisesRegex(ValueError,'unexpected hot file'):self.capture()
        self.assertEqual(self.led.read_bytes(),original)


class Recall(Setup):
    def test_unrelated_decisions_are_not_promoted_to_current_project(self):
        self.setup_task();p=self.root/'memory/STATE.json';s=json.loads(p.read_text())
        s['snapshot']['user_decisions'] += [
            {'id':'social','statement':'长期记忆归档恢复：发社交帖','source':'projects/other/social.md'},
            {'id':'other-task','task':'different-task','statement':'长期记忆','source':'projects/memory/note.md'},
            {'id':'unscoped','statement':'长期记忆归档恢复：未知范围','source':'unscoped.md'},
            {'id':'global','scope':'global','statement':'Keep explicit user stops.','source':'policy.md'}]
        p.write_text(json.dumps(s,ensure_ascii=False))
        r=task.recall(self.root)
        self.assertEqual({d['id'] for d in r['current']['decisions']},{'new','global'})
        self.assertEqual([d['id'] for d in r['unscoped_decision_leads']],['unscoped'])

    def test_redaction_policy_change_invalidates_an_existing_index(self):
        self.setup_task();first=task.recall(self.root);actual=Path.read_bytes
        def changed(path):
            data=actual(path)
            return data+b'\n# synthetic policy change\n' if path.name=='memory_store.py' else data
        with patch.object(Path,'read_bytes',changed):
            second=task.recall(self.root)
        self.assertTrue(second['index']['rebuilt'])
        self.assertNotEqual(first['index']['signature'],second['index']['signature'])

    def setup_task(self):
        self.write('memory/PROJECTS.json',{'projects':{'memory':{'root':'projects/memory','context':'projects/memory/ACTIVE-CONTEXT.md'},
                                                       'other':{'root':'projects/other'}}})
        self.write('memory/AGENT-CURRENT.json',{'current_task_id':'fix-memory','current_project':'projects/memory/ACTIVE-CONTEXT.md','current_goal':'长期记忆与归档恢复'})
        self.write('memory/TASKS.json',{'tasks':{'fix-memory':{'project':'memory','query':'长期记忆 归档恢复'}}})
        p=self.root/'projects/memory/ACTIVE-CONTEXT.md';p.parent.mkdir(parents=True);p.write_text('Current export recovery task.')
        self.write('memory/STATE.json',{'revision':2,'snapshot':{'projects':{'memory':{'status':'BLOCKED','next_step':'Supply fixture'}},'user_decisions':[
            {'id':'old','statement':'旧的长期记忆决定','source':'projects/memory/old.md'},
            {'id':'new','statement':'新的长期记忆决定','source':'projects/memory/new.md','supersedes':['old']},
            {'id':'other','project':'other','statement':'长期记忆','source':'other.md'}]}})
        self.source.write_text(self.raw('昨天的竞赛宣传')+self.raw('长期记忆需要归档恢复',1));self.capture()

    def test_task_recall_ranks_chinese_and_keeps_current_state_separate(self):
        self.setup_task();r=task.recall(self.root)
        self.assertEqual(r['project'],'memory');self.assertEqual(r['task'],'fix-memory')
        self.assertIn('归档恢复',r['matches'][0]['snippet']);self.assertEqual(r['matches'][0]['role'],'user')
        self.assertEqual([d['id'] for d in r['current']['decisions']],['new'])
        self.assertEqual(r['current']['project_state']['status'],'BLOCKED')

    def test_index_refreshes_after_new_capture_and_can_recall_archived_history(self):
        self.setup_task();first=task.recall(self.root)
        self.assertFalse(task.recall(self.root)['index']['rebuilt'])
        store.rotate(self.led,0,0)
        with self.source.open('a') as f:f.write(self.raw('长期记忆归档恢复 newmarker',2))
        self.capture();r=task.recall(self.root,query='newmarker')
        self.assertTrue(r['index']['rebuilt']);self.assertIn('newmarker',r['matches'][0]['snippet'])
        self.assertNotEqual(first['index']['signature'],r['index']['signature'])
        self.assertTrue(task.recall(self.root,query='归档恢复')['matches'])

    def test_legacy_secrets_redacted_in_index_documents_and_context(self):
        self.setup_task();secret='fixture-sensitive-value'
        with self.led.open('a') as f:f.write(json.dumps({'ts':'2026-01-01T11:00:00Z','src':'claude','text':'归档恢复 password='+secret})+'\n')
        (self.root/'projects/memory/ACTIVE-CONTEXT.md').write_text('password='+secret)
        r=task.recall(self.root);self.assertNotIn(secret,json.dumps(r))
        import sqlite3
        with sqlite3.connect(self.root/'memory/task-memory.sqlite3') as db:
            self.assertNotIn(secret,str(db.execute('select data from entries').fetchall()))
        self.assertIn(secret,self.led.read_text())  # old evidence was not silently rewritten

    def test_context_budget_reports_omissions_and_protects_hold_scope(self):
        self.setup_task();self.write('memory/ACTION-STATE.jsonl',{'task':'other','scope':'browser-paste','state':'held','quote_ts':'2026-01-01T00:00:00Z','reason':'stopped'})
        r=task.recall(self.root,budget=2000)
        self.assertLessEqual(len(json.dumps(r,ensure_ascii=False)),2000)
        self.assertEqual(r['holds'][0]['applicability'],'other task; do not expand scope')

    def test_unknown_project_unsafe_evidence_and_corrupt_hold_are_not_guessed(self):
        self.setup_task()
        with self.assertRaises(ValueError):task.recall(self.root,project='missing')
        with self.assertRaises(ValueError):task.remember(self.root,'new','memory','query',['../escape'])
        (self.root/'memory/ACTION-STATE.jsonl').write_text('broken')
        with self.assertRaises(ValueError):task.recall(self.root)

    def test_remembered_task_can_be_activated_without_changing_permissions(self):
        self.setup_task();task.remember(self.root,'recovery','memory','归档恢复',activate=True)
        r=task.recall(self.root);self.assertEqual(r['task'],'recovery')
        self.assertEqual(r['query'],'归档恢复')

    def test_readonly_task_recall_uses_transient_index_without_writes(self):
        self.setup_task()
        with patch.object(task,'rebuild',side_effect=OSError(errno.EROFS,'read-only workspace')):
            r=task.recall(self.root)
        self.assertEqual(r['index']['mode'],'read-only in-memory scan')
        self.assertTrue(r['matches']);self.assertFalse((self.root/'memory/task-memory.sqlite3').exists())

    def test_archive_reader_opens_existing_lock_without_write_access(self):
        self.source.write_text(self.raw('first')+self.raw('second',1));self.capture();store.rotate(self.led,1,0)
        actual=Path.open
        def only_read(path,mode='r',*args,**kwargs):
            if str(path).endswith('.lock') and any(c in mode for c in 'awx+'):raise OSError(errno.EROFS,'read-only lock')
            return actual(path,mode,*args,**kwargs)
        with patch.object(Path,'open',only_read):
            self.assertEqual(len(list(store.iter_records(self.led))),2)


if __name__=='__main__':unittest.main()
