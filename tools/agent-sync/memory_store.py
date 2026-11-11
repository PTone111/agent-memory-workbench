"""Private ledger lifecycle primitives: redaction, replay dedup, cursor recovery and lossless gzip segments."""
import contextlib
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time


def sha(data): return hashlib.sha256(data).hexdigest()


def redact(text):
    """Known credential formats only; not a promise to recognize arbitrary sensitive prose."""
    kinds = set()
    rules = [
        ('private-key', r'-----BEGIN (?:[A-Z ]* )?PRIVATE KEY-----.*?-----END (?:[A-Z ]* )?PRIVATE KEY-----', re.S),
        # A mnemonic is a phrase, not one whitespace-delimited value. Quoted
        # values end at the quote; otherwise conservatively mask the full line.
        ('mnemonic', r'''(?ix)(?:["']?\b(?:seed[_ -]?phrase|mnemonic)["']?\s*(?::|=|is\b)\s*|["']?助记词["']?\s*(?:是|为|[:=：])\s*)(?:"[^"]*"|'[^']*'|[a-z]+(?:[ \t\r\n]+[a-z]+){11,23}(?![a-z])|[^\r\n]+)''', 0),
        ('cookie', r'(?im)\b(?:Cookie|Set-Cookie)\s*:\s*[^\r\n]+', 0),
        ('token', r'\b(?:sk|ghp|github_pat)[_-][A-Za-z0-9_-]{16,}\b', 0),
        ('aws-access-id', r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b', 0),
        ('jwt-shaped', r'\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{8,}\b', 0),
        ('bearer', r'(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*', 0),
        ('credential', r'''(?ix)(?:["']?\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|private[_-]?key|password|passwd|secret|aws_secret_access_key|aws_session_token|client_secret)["']?\s*[:=]\s*|["']?(?:密码|口令|私钥|密钥)["']?\s*(?:是|为|[:=：])\s*)(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\r\n]+)''', 0),
        ('url-credential', r'(?i)https?://[^\s/@:]+:[^\s/@]+@', 0),
        ('hex-key-candidate', r'(?i)(?<![A-Za-z0-9_])(?:0x)?[0-9a-f]{64}(?![A-Za-z0-9_])', 0),
    ]
    for kind, pattern, flags in rules:
        def replace(_m, kind=kind): kinds.add(kind); return '[REDACTED:'+kind+']'
        text = re.sub(pattern, replace, text, flags=flags)
    alphabet='123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    def base58_candidate(match):
        value=match.group(0);number=0
        for char in value:number=number*58+alphabet.index(char)
        size=(number.bit_length()+7)//8+len(value)-len(value.lstrip('1'))
        if size!=64:return value
        kinds.add('base58-key-candidate');return '[REDACTED:base58-key-candidate]'
    text=re.sub(r'(?<![A-Za-z0-9_])[1-9A-HJ-NP-Za-km-z]{64,90}(?![A-Za-z0-9_])',base58_candidate,text)
    return text, sorted(kinds)


def atomic(path, obj):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
        json.dump(obj, f, ensure_ascii=False, indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno()); tmp=Path(f.name)
    os.replace(tmp,path)


def atomic_bytes(path, data):
    with tempfile.NamedTemporaryFile('wb', dir=path.parent, delete=False) as f:
        f.write(data); f.flush(); os.fsync(f.fileno()); tmp=Path(f.name)
    os.replace(tmp,path)


def archive_dir(ledger): return ledger.parent/'ledger-archive'/ledger.stem


def manifest(ledger):
    p=archive_dir(ledger)/'manifest.json'
    if not p.exists(): return {'format':'ledger-segments-v1','segments':[]}
    value=json.loads(p.read_text())
    if value.get('format')!='ledger-segments-v1' or not isinstance(value.get('segments'),list):raise ValueError('invalid ledger archive manifest')
    return value


def segment_bytes(ledger, item):
    name=item['file']
    if Path(name).name!=name or not name.endswith('.jsonl.gz'):raise ValueError('unsafe archive segment')
    p=archive_dir(ledger)/name
    if p.is_symlink():raise ValueError('symlink archive segment')
    packed=p.read_bytes()
    if sha(packed)!=item['gzip_sha256']:raise ValueError('archive gzip checksum mismatch')
    data=gzip.decompress(packed)
    if sha(data)!=item['sha256']:raise ValueError('archive plaintext checksum mismatch')
    return data


def hot_bytes(ledger, state):
    data=ledger.read_bytes() if ledger.exists() else b''
    pending=state.get('pending')
    if pending:
        digest=sha(data)
        if digest==pending['before_sha256']:return data[pending['cut']:]
        if digest!=pending['after_sha256']:raise ValueError('archive transition interrupted with unexpected hot file; preserve evidence')
    return data


@contextlib.contextmanager
def locked(ledger, exclusive=False, timeout=None):
    if exclusive:ledger.parent.mkdir(parents=True,exist_ok=True)
    path=ledger.with_suffix('.lock')
    # Existing shared locks need only read access: a read-only Codex/session
    # must still be able to read already-collected and archived memory.
    with path.open('a' if exclusive or not path.exists() else 'rb') as f:
        mode=fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        if timeout is None:fcntl.flock(f,mode)
        else:
            deadline=time.monotonic()+timeout
            while True:
                try:
                    fcntl.flock(f,mode|fcntl.LOCK_NB);break
                except BlockingIOError:
                    if time.monotonic()>=deadline:raise TimeoutError('memory lock timeout: '+ledger.name)
                    time.sleep(0.01)
        yield


def iter_records(ledger, already_locked=False):
    ledger=Path(ledger)
    if not ledger.exists() and not (archive_dir(ledger)/'manifest.json').exists():return
    cm=contextlib.nullcontext() if already_locked else locked(ledger)
    with cm:
        state=manifest(ledger)
        chunks=[segment_bytes(ledger,s) for s in state['segments']]
        chunks.append(hot_bytes(ledger,state))
        for data in chunks:
            for line in data.splitlines():
                if not line.strip():continue
                r=json.loads(line)
                if not isinstance(r,dict):raise ValueError('ledger record must be an object')
                yield r


def recover_archive(ledger):
    """Caller holds writer lock. Finish either side of a manifest/hot-file crash without deleting history."""
    state=manifest(ledger)
    if not state.get('pending'):return
    # Verify referenced bytes before replacing anything.
    for item in state['segments']:segment_bytes(ledger,item)
    remaining=hot_bytes(ledger,state)
    atomic_bytes(ledger,remaining)
    state.pop('pending');atomic(archive_dir(ledger)/'manifest.json',state)


def rotate(ledger, keep=500, threshold=1_000_000):
    ledger=Path(ledger)
    if keep<0 or threshold<0:raise ValueError('negative archive limits')
    with locked(ledger,True):
        recover_archive(ledger)
        if not ledger.exists():return {'archived':0}
        data=ledger.read_bytes();lines=data.splitlines(keepends=True)
        if len(data)<threshold or len(lines)<=keep:return {'archived':0}
        if data and not data.endswith(b'\n'):raise ValueError('incomplete hot ledger; archive refused')
        cut_count=len(lines)-keep
        old=b''.join(lines[:cut_count]);new=b''.join(lines[cut_count:])
        for line in old.splitlines():
            if not isinstance(json.loads(line),dict):raise ValueError('invalid ledger object')
        directory=archive_dir(ledger);directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        name=sha(old)+'.jsonl.gz';packed=gzip.compress(old,mtime=0)
        dest=directory/name
        if dest.is_symlink():raise ValueError('symlink segment refused')
        if dest.exists() and dest.read_bytes()!=packed:raise ValueError('archive segment collision')
        if not dest.exists():atomic_bytes(dest,packed)
        state=manifest(ledger)
        state['segments'].append({'file':name,'sha256':sha(old),'gzip_sha256':sha(packed),'records':cut_count,'bytes':len(old)})
        state['pending']={'cut':len(old),'before_sha256':sha(data),'after_sha256':sha(new)}
        atomic(directory/'manifest.json',state)
        recover_archive(ledger)
        return {'archived':cut_count,'hot_records':keep,'segment':name,'original_bytes':len(old),'gzip_bytes':len(packed)}


def identity(row):
    digest=row.get('text_sha256') or sha(row.get('text','').encode())
    key=[row.get('src'),row.get('f'),row.get('sid'),row.get('ts'),digest,row.get('role','user')]
    return row.get('record_id') or sha(json.dumps(key,ensure_ascii=False,separators=(',',':')).encode())


def source_mark(f, offset):
    st=f.stat()
    with f.open('rb') as stream:
        head=stream.read(min(offset,512));stream.seek(max(0,offset-256));anchor=stream.read(min(offset,256))
    return {'offset':offset,'inode':st.st_ino,'device':st.st_dev,'head_len':len(head),'head':sha(head),'anchor':sha(anchor)}


def source_offset(f, old):
    size=f.stat().st_size
    if isinstance(old,int):return min(old,size) if old<=size else 0  # one-time legacy cursor migration
    if not old:return 0
    off=old['offset']
    if off>size:return 0
    now=source_mark(f,off)
    for field in ('inode','device','head_len','head','anchor'):
        if old.get(field)!=now[field]:return 0
    return off


def capture(ledger,cursor,sources,home,skip=None,limit=None,role='user'):
    """Caller holds writer lock. New rows are redacted; existing raw history is never silently rewritten."""
    recover_archive(ledger)
    old=json.loads(cursor.read_text()) if cursor.exists() else {}
    existing=list(iter_records(ledger,True))
    seen={identity(r) for r in existing}
    old_reply_prefixes={}
    if limit:
        for r in existing:
            if not r.get('text_sha256'):
                old_reply_prefixes.setdefault((r.get('src'),r.get('f'),r.get('sid'),r.get('ts')),[]).append(r.get('text','')[:limit])
    # Older rows without a source locator need an explicit compatibility key.
    legacy={(r.get('src'),r.get('ts'),r.get('text_sha256') or sha(r.get('text','').encode())) for r in existing if not r.get('f')}
    added=0
    fd=os.open(ledger,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
    with os.fdopen(fd,'a',encoding='utf-8') as out:
        os.fchmod(out.fileno(),0o600)
        for filename,src,parse in sources:
            f=Path(filename);previous=old.get(str(f));off=source_offset(f,previous)
            if skip and off==0 and skip(f,src):old[str(f)]=source_mark(f,f.stat().st_size);continue
            with f.open('rb') as stream:
                stream.seek(off)
                for raw in stream:
                    if not raw.endswith(b'\n'):break
                    start=off;off+=len(raw)
                    try:got=parse(raw.decode('utf-8'))
                    except (ValueError,UnicodeError,TypeError,KeyError):continue
                    if not got or not got[0]:continue
                    text,kinds=redact(got[1]);digest=sha(got[1].encode())
                    row={'ts':got[0],'src':src,'role':role,'sid':f.name[-17:-6] if src!='room' else 'room',
                         'f':os.path.relpath(f,home),'off':start,'text':text,'text_sha256':digest,'redactions':kinds}
                    row['record_id']=identity(row)
                    prefixes=old_reply_prefixes.get((src,row['f'],row['sid'],got[0]),[])
                    if row['record_id'] in seen or (src,got[0],digest) in legacy or any(got[1].startswith(p) for p in prefixes if p):continue
                    if limit and len(text)>limit:row['text']=text[:limit]+'… [truncated; verified source available]';row['truncated']=True
                    out.write(json.dumps(row,ensure_ascii=False)+'\n');seen.add(row['record_id']);added+=1
            old[str(f)]=source_mark(f,off)
        out.flush();os.fsync(out.fileno())
    atomic(cursor,old)
    return added


def archive_stats(ledger):
    with locked(Path(ledger)):
        state=manifest(Path(ledger));count=sum(1 for _ in iter_records(ledger,True))
        return {'records':count,'segments':len(state['segments']),'hot_bytes':Path(ledger).stat().st_size if Path(ledger).exists() else 0,
                'pending_recovery':bool(state.get('pending')),'archive_verified':True}


def restore(ledger,destination):
    """Reassemble private history into a NEW file; never replace the active ledger or an existing destination."""
    ledger=Path(ledger);destination=Path(destination)
    with locked(ledger):
        state=manifest(ledger)
        chunks=[segment_bytes(ledger,s) for s in state['segments']]+[hot_bytes(ledger,state)]
        data=b''.join(chunks)
        for line in data.splitlines():
            if line.strip() and not isinstance(json.loads(line),dict):raise ValueError('invalid restored ledger')
        fd=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as out:out.write(data);out.flush();os.fsync(out.fileno())
        return {'restored':str(destination),'bytes':len(data),'sha256':sha(data),'private_history':True}
