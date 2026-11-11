"""Items & deadlines register (memory/ITEMS.jsonl, append-only events; later events for the same id override earlier ones).
Each item: id, title, type, project, due (ISO with timezone, or null), status, source (where it came from), quote_ts (user quote timestamps it explains).
Usage: python3 memory/items.py add ID --title T --type TYPE --project P --due ISO --source S [--quote-ts TS ...]
       python3 memory/items.py bind ID --quote-ts TS ...      # attach a user quote to an existing item
       python3 memory/items.py close ID --status DONE|CANCELLED
       python3 memory/items.py due [DAYS=14]    python3 memory/items.py list"""
import argparse, json, re, sys
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / 'memory/ITEMS.jsonl'
LEDGER = ROOT / 'memory/USER-LEDGER.jsonl'
VN = datetime.now().astimezone().tzinfo
DATE_WORDS = re.compile(r'\d{1,2}\s*[日号]|截[止至]|deadline|due\b|before\s+\w+\s+\d', re.I)


def events(path=FILE):
    out = []
    if path.is_file():
        for line in path.read_text(encoding='utf-8').splitlines():
            try: row = json.loads(line)
            except ValueError: continue
            if isinstance(row, dict) and isinstance(row.get('id'), str) and row['id']: out.append(row)
    return out


def current(path=FILE):
    items = {}
    for e in events(path):
        cur = items.setdefault(e['id'], {'quote_ts': []})
        qs = e.get('quote_ts', [])
        qs = qs if isinstance(qs, list) else []          # a string would be split into characters
        quotes = cur['quote_ts'] + [q for q in qs if isinstance(q, str) and q not in cur['quote_ts']]
        cur.update({k: v for k, v in e.items() if k not in ('op', 'at', 'quote_ts')})
        cur['quote_ts'] = quotes
    return items


def append(event, path=FILE):
    event['at'] = datetime.now(timezone.utc).isoformat()
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + '\n')


def parse_due(s):
    d = datetime.fromisoformat(s)
    if d.tzinfo is None: raise ValueError('due needs a timezone, e.g. 2026-11-13T00:30:00+07:00')
    return d


def due_within(days=14, now=None, path=FILE):
    now = now or datetime.now(timezone.utc)
    rows = []
    for it in current(path).values():
        if it.get('status') in ('DONE', 'CANCELLED') or not it.get('due'): continue
        try: d = parse_due(it['due'])
        except (ValueError, TypeError): continue          # bad/naive due: skipped here, reported by problems()
        if d - now <= timedelta(days=days): rows.append((d, it))
    return [dict(it, due_vn=d.astimezone(VN).strftime('%Y-%m-%d %H:%M VN'), overdue=d < now) for d, it in sorted(rows, key=lambda r: r[0])]


def problems(path=FILE):
    """Lines in ITEMS.jsonl that are ignored (bad JSON, missing id, due without timezone). Surfaced at startup, never fatal."""
    bad = []
    if path.is_file():
        for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            try: row = json.loads(line)
            except ValueError: bad.append(f'line {n}: not JSON'); continue
            if not (isinstance(row, dict) and isinstance(row.get('id'), str) and row['id']): bad.append(f'line {n}: no string id'); continue
            if row.get('due'):
                try: parse_due(row['due'])
                except (ValueError, TypeError): bad.append(f"line {n}: bad/naive due for {row['id']}")
    return bad


def unbound_date_quotes(days=7, now=None, ledger=LEDGER, items_path=FILE):
    """user quotes with date/deadline wording that no item explains yet, each with the 2 quotes before it for disambiguation."""
    now = now or datetime.now(timezone.utc)
    bound = {q for it in current(items_path).values() for q in it['quote_ts']}
    rows = []
    helper=ROOT/'tools/agent-sync/memory_store.py'
    if helper.exists():
        spec=importlib.util.spec_from_file_location('items_store',helper)
        store=importlib.util.module_from_spec(spec);spec.loader.exec_module(store)
        for r in store.iter_records(ledger):
            rows.append(dict(r,text=store.redact(r.get('text',''))[0]))
    else:
        for line in ledger.read_text(encoding='utf-8').splitlines() if ledger.is_file() else []:
            try: rows.append(json.loads(line))
            except ValueError: pass
    out = []
    for i, r in enumerate(rows):
        try: t = datetime.fromisoformat(r['ts'].replace('Z', '+00:00'))
        except (KeyError, ValueError): continue
        if now - t > timedelta(days=days) or r['ts'] in bound or not DATE_WORDS.search(r.get('text', '')): continue
        out.append({'ts': r['ts'], 'text': r['text'][:200], 'context_before': [x.get('text', '')[:120] for x in rows[max(0, i - 2):i]]})
    return out[-8:]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__); sub = p.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('add'); a.add_argument('id'); a.add_argument('--title', required=True); a.add_argument('--type', required=True)
    a.add_argument('--project', required=True); a.add_argument('--due'); a.add_argument('--source', required=True)
    a.add_argument('--status', default='OPEN'); a.add_argument('--quote-ts', nargs='*', default=[])
    b = sub.add_parser('bind'); b.add_argument('id'); b.add_argument('--quote-ts', nargs='+', required=True)
    c = sub.add_parser('close'); c.add_argument('id'); c.add_argument('--status', choices=('DONE', 'CANCELLED'), required=True)
    d = sub.add_parser('due'); d.add_argument('days', nargs='?', type=int, default=14)
    sub.add_parser('list')
    args = p.parse_args(argv)
    if args.cmd == 'add':
        if args.due: parse_due(args.due)
        append({'op': 'add', 'id': args.id, 'title': args.title, 'type': args.type, 'project': args.project, 'due': args.due,
                'source': args.source, 'status': args.status, 'quote_ts': args.quote_ts})
    elif args.cmd == 'bind':
        if args.id not in current(): raise ValueError('unknown item ' + args.id)
        append({'op': 'bind', 'id': args.id, 'quote_ts': args.quote_ts})
    elif args.cmd == 'close':
        if args.id not in current(): raise ValueError('unknown item ' + args.id)
        append({'op': 'close', 'id': args.id, 'status': args.status})
    elif args.cmd == 'due':
        for it in due_within(args.days): print(it['due_vn'], it['id'], it['title'], '(OVERDUE)' if it['overdue'] else '')
    else:
        for it in current().values(): print(it['id'], it.get('status'), it.get('due'), it['title'])
    return 0


if __name__ == '__main__':
    try: sys.exit(main())
    except (ValueError, OSError) as exc: print('error:', exc, file=sys.stderr); sys.exit(1)
