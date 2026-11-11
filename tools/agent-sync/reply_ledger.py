"""Agent（Claude、Codex）对 user 说的话的账本，补 USER-LEDGER 只记 user 原话的缺口。
自动、增量（字节游标）、仅本机；每条回复截到 1500 字。不含工具输出、不含子进程会话。
  python3 reply_ledger.py update            # 追加新回复到 memory/AGENT-REPLIES.jsonl
  python3 reply_ledger.py before <ISO时间>   # 打印该时间之前最近的一条回复
首次运行只回补最近 7 天有改动的会话文件，更早的从当前位置开始记。"""
import json, sys, glob, os, time, datetime as dt
import importlib.util
from pathlib import Path
_spec=importlib.util.spec_from_file_location('reply_store',Path(__file__).with_name('memory_store.py'))
store=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(store)
H = Path(os.environ.get('AGENT_MEMORY_HOME', Path.home())); LED = H / 'memory/AGENT-REPLIES.jsonl'; CUR = H / 'memory/AGENT-REPLIES-CURSOR.json'
MAX = 1500


def from_claude(line):
    r = json.loads(line)
    if r.get('type') != 'assistant' or r.get('isSidechain'): return None
    c = (r.get('message') or {}).get('content')
    if not isinstance(c, list): return None
    t = '\n'.join(x.get('text', '') for x in c if isinstance(x, dict) and x.get('type') == 'text').strip()
    return (r.get('timestamp'), t) if t else None


def from_codex(line):
    r = json.loads(line); p = r.get('payload') or {}
    if r.get('type') != 'response_item' or p.get('type') != 'message' or p.get('role') != 'assistant': return None
    t = ''.join(x.get('text', '') for x in p.get('content', []) if x.get('type') in ('output_text', 'text')).strip()
    return (r.get('timestamp'), t) if t else None


def interactive_codex(f):
    try:
        with open(f, errors='replace') as fh: p = json.loads(fh.readline()).get('payload') or {}
    except Exception: return False
    return p.get('originator') == 'codex-tui' and p.get('source') in ('cli', 'vscode')


def update():
    import fcntl
    LED.parent.mkdir(parents=True, exist_ok=True)
    with LED.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _update()


def _update():
    first = not CUR.exists()
    source_home = Path(os.environ.get('AGENT_SOURCE_HOME', H))
    srcs = [(f, 'claude', from_claude) for f in glob.glob(str(source_home / '.claude/projects/*/*.jsonl'))] + \
           [(f, 'codex', from_codex) for f in glob.glob(str(source_home / '.codex/sessions/*/*/*/rollout-*.jsonl'))]
    return store.capture(LED,CUR,srcs,source_home,
        skip=lambda f,src:(src=='codex' and not interactive_codex(str(f))) or (first and time.time()-f.stat().st_mtime>7*86400),limit=MAX,role='assistant')


def rows():
    out = []
    for r in store.iter_records(LED):
            try:
                t = dt.datetime.fromisoformat(r['ts'].replace('Z', '+00:00'))
                out.append((t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc), r['src'], store.redact(r['text'])[0]))
            except Exception: continue
    out.sort(key=lambda x: x[0])
    return out


def before(ts, src=None, window_h=12):
    """ts 之前（window_h 小时内）最近的一条回复；src 给定时只看该 Agent。"""
    best = None
    for t, s, text in rows():
        if t < ts and (src is None or s == src) and (ts - t) < dt.timedelta(hours=window_h):
            best = (t, s, text)
    return best


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'update'
    if cmd == 'update':
        print('added', update(), 'reply lines')
    elif cmd == 'before':
        t = dt.datetime.fromisoformat(sys.argv[2].replace('Z', '+00:00'))
        print(before(t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)))
