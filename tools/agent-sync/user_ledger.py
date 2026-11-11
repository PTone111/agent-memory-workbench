"""Single ledger of everything user typed to Claude and Codex (his words only; no tool output, no replies, no injected rules).
Incremental via byte-offset cursor, so re-runs are cheap. Local only; never publish (may contain personal facts).
  python3 user_ledger.py update            # append new messages to memory/USER-LEDGER.jsonl
  python3 user_ledger.py since 24          # print messages from the last 24h (compact)
  python3 user_ledger.py grep 关键词 [N]    # search the whole ledger, newest N matches (default 20)"""
import json, sys, re, glob, os, datetime as dt
import importlib.util
from pathlib import Path
_spec=importlib.util.spec_from_file_location('ledger_store',Path(__file__).with_name('memory_store.py'))
store=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(store)
H = Path(os.environ.get('AGENT_MEMORY_HOME', Path.home())); LED = H / 'memory/USER-LEDGER.jsonl'; CUR = H / 'memory/USER-LEDGER-CURSOR.json'
VN = dt.datetime.now().astimezone().tzinfo
SKIP = ('# AGENTS.md', '<environment_context', '<user_instructions', '<INSTRUCTIONS', '<turn_aborted', '<permissions', '<system', '<task-notification>', '<teammate-message', '<local-command', '<command-', 'Caveat:', '[Request interrupted', '[COLD-START-TEST]')
SR = re.compile(r'<system-reminder>.*?</system-reminder>', re.S)
def clean(t):
    t = SR.sub('', t or '').strip()
    return '' if (not t or t.startswith(SKIP)) else t
def from_claude(line):
    r = json.loads(line)
    if r.get('type') != 'user' or r.get('isMeta') or r.get('isCompactSummary') or r.get('isSidechain'): return None
    c = (r.get('message') or {}).get('content')
    if isinstance(c, list):
        if any(isinstance(x, dict) and x.get('type') == 'tool_result' for x in c): return None
        c = ' '.join(x.get('text', '') for x in c if isinstance(x, dict) and x.get('type') == 'text')
    t = clean(c if isinstance(c, str) else '')
    return (r.get('timestamp'), t) if t else None
def from_codex(line):
    r = json.loads(line); p = r.get('payload') or {}
    if r.get('type') != 'response_item' or p.get('type') != 'message' or p.get('role') != 'user': return None
    t = clean(''.join(x.get('text', '') for x in p.get('content', []) if x.get('type') == 'input_text'))
    return (r.get('timestamp'), t) if t else None
def from_room(line):
    r = json.loads(line)
    if r.get('mode') == 'review': return None
    t = clean(r.get('text'))
    return (r.get('ts'), t) if t else None

def interactive_codex(f):
    try:
        with open(f, errors='replace') as fh: p = json.loads(fh.readline()).get('payload') or {}
    except Exception: return False
    return p.get('originator') == 'codex-tui' and p.get('source') in ('cli', 'vscode')
def sid_of(f): return 'room' if f.endswith('user-input.jsonl') else os.path.basename(f)[-17:-6]   # same rule as reply_ledger.py, so a user line and the agent reply in the same session can be paired
def relf(f):
    try: return os.path.relpath(f, source_home())
    except ValueError: return f
def source_home():
    return Path(os.environ.get('AGENT_SOURCE_HOME', H))
def sources():
    home = source_home()
    srcs = [(f, 'claude', from_claude) for f in glob.glob(str(home / '.claude/projects/*/*.jsonl'))] + \
           [(f, 'codex', from_codex) for f in glob.glob(str(home / '.codex/sessions/*/*/*/rollout-*.jsonl'))]
    room = home / 'projects/local-agent-room/data/user-input.jsonl'
    if room.exists(): srcs.append((str(room), 'room', from_room))
    return srcs
def update():
    import fcntl
    LED.parent.mkdir(parents=True, exist_ok=True)
    with LED.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _update()

def _update():
    added=store.capture(LED,CUR,sources(),source_home(),skip=lambda f,src:src=='codex' and not interactive_codex(str(f)))
    count=sum(1 for _ in store.iter_records(LED,True))
    print('added', added, 'ledger lines', count)
def rows():
    for r in store.iter_records(LED):
        t=clean(r.get('text',''))
        if t:
            r['text']=t
            yield r
def fmt(r):
    try: t = dt.datetime.fromisoformat(r['ts'].replace('Z', '+00:00')).astimezone(VN).strftime('%m-%d %H:%M')
    except Exception: t = str(r.get('ts'))[:16]
    return '[%s %s] %s' % (t, r['src'], store.redact(r['text'])[0][:400].replace('\n', ' '))
INDEX = H / 'memory/USER-LEDGER-INDEX.jsonl'   # source locations for lines written before sid/f/off existed (the raw ledger itself is never rewritten)
def backfill():
    want = {}
    for r in store.iter_records(LED):
        if 'off' not in r: want[(r.get('ts'), r.get('src'), r.get('text'))] = None
    found = 0
    for f, src, fn in sources():
        if src == 'codex' and not interactive_codex(f): continue
        off = 0
        with open(f, 'rb') as fh:
            for raw in fh:
                if not raw.endswith(b'\n'): break
                start = off; off += len(raw)
                try: got = fn(raw.decode('utf-8', 'replace'))
                except Exception: got = None
                if got:
                    k = (got[0], src, got[1])
                    if k in want and want[k] is None: want[k] = (relf(f), start, sid_of(f)); found += 1
    done = set()
    if INDEX.exists():
        for l in INDEX.open():
            try: r = json.loads(l); done.add((r['ts'], r['src'], r['text_sha']))
            except Exception: pass
    import hashlib
    with INDEX.open('a') as out:
        for (ts, src, text), v in want.items():
            sh = hashlib.sha256(text.encode()).hexdigest()[:16]
            if v and (ts, src, sh) not in done: out.write(json.dumps({'ts': ts, 'src': src, 'text_sha': sh, 'f': v[0], 'off': v[1], 'sid': v[2]}, ensure_ascii=False) + '\n')
    print('old lines without location:', len(want), '| located now:', found)
def locate(r):
    if 'off' in r: return r.get('f'), r['off'], r.get('sid')
    import hashlib
    sh = hashlib.sha256(r['text'].encode()).hexdigest()[:16]
    if INDEX.exists():
        for l in INDEX.open():
            try: x = json.loads(l)
            except ValueError: continue
            if x['ts'] == r['ts'] and x['src'] == r['src'] and x['text_sha'] == sh: return x['f'], x['off'], x['sid']
    return None
def located_rows():
    """Preserve session/source identity; old records are enriched from the sidecar, never rewritten."""
    index = {}
    if INDEX.exists():
        import hashlib
        for line in INDEX.read_text().splitlines():
            try:
                x = json.loads(line); index[(x['ts'], x['src'], x['text_sha'])] = x
            except (ValueError, KeyError, TypeError): continue
    import hashlib
    for r in rows():
        if 'off' not in r:
            x = index.get((r.get('ts'), r.get('src'), hashlib.sha256(r['text'].encode()).hexdigest()[:16]))
            if x: r = dict(r, **{k:x[k] for k in ('f', 'off', 'sid')})
        yield r

def read_original(r, context=True):
    """Return verified text + preceding same-file reply. A stale locator is an error, never a fallback original."""
    loc = locate(r)
    if not loc: raise ValueError('source location unavailable')
    home = source_home().resolve()
    f = (home / loc[0]).resolve()
    allowed = {'claude':home/'.claude/projects', 'codex':home/'.codex/sessions',
               'room':home/'projects/local-agent-room/data'}
    base = allowed.get(r.get('src'))
    if base is None or not f.is_relative_to(base.resolve()):
        raise ValueError('source outside configured transcript roots')
    if not isinstance(loc[1], int) or loc[1] < 0: raise ValueError('invalid source offset')
    fn = {'claude': from_claude, 'codex': from_codex, 'room': from_room}[r['src']]
    if r.get('role')=='assistant':
        def fn(line):
            value=json.loads(line);text=agent_text(line)
            return (value.get('timestamp'),text) if text else None
    prev = None
    with f.open('rb') as fh:
        if loc[1] > 0:
            fh.seek(loc[1] - 1)
            if fh.read(1) != b'\n' and not r.get('text_sha256'): raise ValueError('offset is not a record boundary')
        fh.seek(loc[1]); raw = fh.readline()
        if not raw.endswith(b'\n') and not r.get('text_sha256'): raise ValueError('incomplete source record')
        try:got = fn(raw.decode('utf-8'))
        except (ValueError,UnicodeError,TypeError,KeyError):
            if not r.get('text_sha256'):raise
            got=None
        def matches(item):
            return item and item[0]==r.get('ts') and (store.sha(item[1].encode())==r['text_sha256'] if r.get('text_sha256') else item[1]==r.get('text'))
        if not matches(got):
            # Rotation/truncation may shift offsets. Search only this allowed
            # source, bounded to 64 MB, and reject ambiguous identities.
            if f.stat().st_size>64_000_000:raise ValueError('source identity mismatch; bounded relocation limit exceeded')
            fh.seek(0);found=[];pos=0
            for candidate in fh:
                start=pos;pos+=len(candidate)
                if not candidate.endswith(b'\n'):break
                try:item=fn(candidate.decode('utf-8'))
                except (ValueError,UnicodeError,TypeError,KeyError):continue
                if matches(item):found.append((start,item))
            if len(found)!=1:raise ValueError('source identity mismatch (timestamp/text); relocation not unique')
            loc=(loc[0],found[0][0],loc[2]);got=found[0][1]
        if r.get('sid') and sid_of(str(f)) != r['sid']:
            raise ValueError('source session mismatch')
        if context:
            fh.seek(0); pos = 0
            for raw in fh:
                if pos >= loc[1]: break
                pos += len(raw)
                try: a = agent_text(raw.decode('utf-8'))
                except (ValueError, UnicodeError): a = None
                if a: prev = a
    return store.redact(got[1])[0], store.redact(prev)[0] if prev else None, loc
def agent_text(line):
    r = json.loads(line)
    if r.get('type') == 'assistant':
        c = (r.get('message') or {}).get('content')
        if isinstance(c, list): return '\n'.join(x.get('text', '') for x in c if isinstance(x, dict) and x.get('type') == 'text').strip() or None
    p = r.get('payload') or {}
    if r.get('type') == 'response_item' and p.get('type') == 'message' and p.get('role') == 'assistant':
        return ''.join(x.get('text', '') for x in p.get('content', []) if x.get('type') in ('output_text', 'text')).strip() or None
    return None
def show(key, context=True):
    """Verified redacted source. Key = global 1-based record ordinal (archives + hot, collection order),
    or UTC timestamp prefix (recommended). Ordinals are not timestamp ranks or hot-file line numbers."""
    entries=list(store.iter_records(LED))
    if key.isdigit() and 1 <= int(key) <= len(entries): cand = [entries[int(key) - 1]]
    else:
        cand = []
        for r in entries:
            if str(r.get('ts', '')).startswith(key): cand.append(r)
    if not cand: print('not found'); return
    for r in cand[:3]:
        loc = locate(r)
        print('---', fmt(r)[:60], '| session', loc[2] if loc else '?', '| source', loc[0] if loc else 'unknown (run: user_ledger.py backfill)')
        if not loc: print('[ledger copy only; original unavailable]\n' + store.redact(r['text'])[0]); continue
        try: text, prev, _ = read_original(r, context)
        except (OSError, ValueError, UnicodeError, TypeError) as exc:
            print('[source verification FAILED] ' + str(exc)); continue
        if context and prev: print('[previous agent reply, full]\n' + prev + '\n')
        print('[source message, identity verified; sensitive spans redacted]\n' + text)
if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'since'
    if cmd == 'update': update()
    elif cmd == 'since':
        h = float(sys.argv[2]) if len(sys.argv) > 2 else 24; lim = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=h)
        out = [r for r in rows() if r.get('ts') and dt.datetime.fromisoformat(r['ts'].replace('Z', '+00:00')) >= lim]
        out.sort(key=lambda r: r['ts']); [print(fmt(r)) for r in out]
    elif cmd == 'backfill': backfill()
    elif cmd == 'show': show(sys.argv[2], context='--no-context' not in sys.argv)
    elif cmd == 'grep':
        k = sys.argv[2]; n = int(sys.argv[3]) if len(sys.argv) > 3 else 20
        m = sorted((r for r in rows() if k in r['text']), key=lambda r: r.get('ts') or '')[-n:]; [print(fmt(r)) for r in m]
