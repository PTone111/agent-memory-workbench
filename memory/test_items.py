import json, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import items, continuity as m

NOW = datetime(2026, 11, 6, tzinfo=timezone.utc)


class ItemsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.p = Path(self.tmp.name) / 'ITEMS.jsonl'

    def tearDown(self): self.tmp.cleanup()

    def write(self, *lines): self.p.write_text('\n'.join(lines) + '\n')

    def test_bad_lines_are_isolated_not_fatal(self):
        good = json.dumps({'op': 'add', 'id': 'a', 'title': 't', 'due': '2026-11-13T00:30:00+07:00', 'status': 'OPEN'})
        self.write(good, 'not json', '[1,2]', json.dumps({'title': 'no id'}), json.dumps({'id': 'b', 'due': '2026-11-13T00:30:00'}),
                   json.dumps({'id': 'c', 'quote_ts': 'abc'}))
        due = items.due_within(30, now=NOW, path=self.p)
        self.assertEqual([d['id'] for d in due], ['a'])           # naive-due item skipped, not a crash
        self.assertEqual(items.current(self.p)['c']['quote_ts'], [])   # a string is not split into characters
        self.assertEqual(len(items.problems(self.p)), 4)

    def test_empty_and_missing_files(self):
        self.assertEqual(items.due_within(30, now=NOW, path=self.p), [])
        self.p.write_text('')
        self.assertEqual(items.problems(self.p), [])

    def test_close_hides_item_and_bind_attaches_quote(self):
        self.write(json.dumps({'id': 'a', 'due': '2026-11-13T00:30:00+07:00', 'status': 'OPEN'}),
                   json.dumps({'id': 'a', 'quote_ts': ['q1']}), json.dumps({'id': 'a', 'status': 'DONE'}))
        self.assertEqual(items.due_within(30, now=NOW, path=self.p), [])
        self.assertEqual(items.current(self.p)['a']['quote_ts'], ['q1'])

    def test_unbound_date_quotes_skip_bound_and_keep_context(self):
        led = Path(self.tmp.name) / 'L.jsonl'
        rows = [{'ts': '2026-11-05T01:00:00Z', 'text': 'link'}, {'ts': '2026-11-05T02:00:00Z', 'text': '到22日才截至'},
                {'ts': '2026-11-05T03:00:00Z', 'text': '另一句 deadline 15号'}]
        led.write_text('\n'.join(json.dumps(r) for r in rows) + '\n')
        self.write(json.dumps({'id': 'a', 'quote_ts': ['2026-11-05T02:00:00Z']}))
        out = items.unbound_date_quotes(7, now=NOW, ledger=led, items_path=self.p)
        self.assertEqual([o['ts'] for o in out], ['2026-11-05T03:00:00Z'])
        self.assertEqual(out[0]['context_before'], ['link', '到22日才截至'])


class WorkspaceViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name); (self.root / 'memory').mkdir()

    def tearDown(self): self.tmp.cleanup()

    def test_no_projects_json_is_safe(self):
        self.assertIsNone(m.workspace_view(self.root, {'projects': {}}))

    def test_lists_all_projects_and_survives_corrupt_items(self):
        (self.root / 'memory/PROJECTS.json').write_text(json.dumps({'projects': {'p1': {'status': 'X'}, 'p2': {'status': 'Y'}}}))
        (self.root / 'memory/ITEMS.jsonl').write_text('garbage\n[1]\n{"id":"z","due":"nope"}\n')
        v = m.workspace_view(self.root, {'projects': {'p1': {}}})
        self.assertEqual(v['project_count'], 2)
        self.assertEqual(v['projects_missing_from_snapshot'], ['p2'])
        self.assertGreaterEqual(len(v['ignored_item_lines']), 3)

    def test_projects_not_an_object_does_not_crash(self):
        (self.root / 'memory/PROJECTS.json').write_text(json.dumps({'projects': ['a', 'b']}))
        self.assertIn('error', m.workspace_view(self.root, {'projects': {}}))


if __name__ == '__main__':
    unittest.main()
