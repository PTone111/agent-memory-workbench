import contextlib, importlib.util, io, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('ledger',Path(__file__).with_name('user_ledger.py'))
ledger=importlib.util.module_from_spec(spec);spec.loader.exec_module(ledger)

class LedgerTests(unittest.TestCase):
    def test_show_number_is_global_across_archive_and_hot_tail(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'ledger.jsonl'
            entries=[{'ts':f'2026-01-01T10:0{4-i}:00Z','src':'claude','text':f'global record {i}'} for i in range(5)]
            p.write_text(''.join(json.dumps(r)+'\n' for r in entries))
            ledger.store.rotate(p,keep=2,threshold=0)
            out=io.StringIO()
            with patch.object(ledger,'LED',p),patch.object(ledger,'INDEX',root/'missing-index.jsonl'),contextlib.redirect_stdout(out):
                ledger.show('1');ledger.show('5')
            self.assertIn('global record 0',out.getvalue());self.assertIn('global record 4',out.getvalue())
    def test_source_identity_and_offset_are_verified_before_printing_original(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); f=root/'.claude/projects/demo/session-00000000000.jsonl'; f.parent.mkdir(parents=True)
            source={'type':'user','timestamp':'2026-11-04T12:00:00Z','message':{'content':'STOP'}}
            f.write_text(json.dumps(source)+'\n')
            r={'ts':source['timestamp'],'src':'claude','text':'STOP','f':str(f.relative_to(root)),
               'off':0,'sid':ledger.sid_of(str(f))}
            with patch.object(ledger,'H',root):
                self.assertEqual(ledger.read_original(r)[0],'STOP')
                with self.assertRaisesRegex(ValueError,'identity mismatch'): ledger.read_original(dict(r,text='ALLOW'))
                with self.assertRaisesRegex(ValueError,'boundary'): ledger.read_original(dict(r,off=2))
                with self.assertRaisesRegex(ValueError,'session mismatch'): ledger.read_original(dict(r,sid='other'))
                with self.assertRaisesRegex(ValueError,'outside'): ledger.read_original(dict(r,f='../outside.jsonl'))

    def test_show_reports_mismatch_without_labeling_wrong_message_as_original(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); f=root/'.claude/projects/demo/session-00000000000.jsonl'; f.parent.mkdir(parents=True)
            f.write_text(json.dumps({'type':'user','timestamp':'2026-11-04T12:00:00Z','message':{'content':'STOP'}})+'\n')
            p=root/'ledger.jsonl';p.write_text(json.dumps({'ts':'2026-11-04T12:00:00Z','src':'claude','text':'ALLOW',
                'f':str(f.relative_to(root)),'off':0,'sid':ledger.sid_of(str(f))})+'\n')
            out=io.StringIO()
            with patch.object(ledger,'H',root), patch.object(ledger,'LED',p), contextlib.redirect_stdout(out): ledger.show('1')
            self.assertIn('verification FAILED',out.getvalue());self.assertNotIn('[original message',out.getvalue())
    def test_generated_notifications_are_not_owner(self):
        self.assertEqual(ledger.clean('<task-notification><summary>job done</summary></task-notification>'),'')
        self.assertEqual(ledger.clean('<teammate-message>agent handoff</teammate-message>'),'')
        self.assertEqual(ledger.clean('请审阅我的方案'),'请审阅我的方案')

    def test_old_noise_filtered_without_deleting_raw_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'ledger.jsonl'
            p.write_text(json.dumps({'text':'<task-notification>finished</task-notification>'})+'\n'+json.dumps({'text':'查看今天全部工作'})+'\n')
            original=p.read_bytes()
            with patch.object(ledger,'LED',p):out=list(ledger.rows())
            self.assertEqual([x['text'] for x in out],['查看今天全部工作'])
            self.assertEqual(p.read_bytes(),original)

    def test_full_long_input_and_incremental_update(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source.jsonl';p=root/'ledger.jsonl';cur=root/'cursor.json'
            long_text='真实用户内容'*1000
            source.write_text(json.dumps({'type':'user','timestamp':'2026-11-04T12:00:00Z','message':{'content':long_text}})+'\n')
            def files(pattern):return [str(source)] if '.claude/' in pattern else []
            with patch.object(ledger,'H',root),patch.object(ledger,'LED',p),patch.object(ledger,'CUR',cur),patch.object(ledger.glob,'glob',files),contextlib.redirect_stdout(io.StringIO()):
                ledger.update();ledger.update()
            entries=[json.loads(x) for x in p.read_text().splitlines()]
            self.assertEqual(len(entries),1)
            self.assertEqual(entries[0]['text'],long_text)

if __name__=='__main__':unittest.main()
