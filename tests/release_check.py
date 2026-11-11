"""Check a frozen distribution file list and common accidental private-data patterns."""
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
IGNORE={'.git','__pycache__'}


def check(root=ROOT):
    manifest=json.loads((root/'PUBLIC-FILES.json').read_text())['files']
    actual={str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()
            and not any(v in IGNORE for v in p.relative_to(root).parts)}
    expected=set(manifest)|{'PUBLIC-FILES.json'}
    errors=['unexpected file: '+p for p in sorted(actual-expected)]
    errors+=['missing file: '+p for p in sorted(expected-actual)]
    patterns={
        'home path':re.compile('/ho'+'me/'+r'[^\s/]+'),
        'email':re.compile(r'[\w.+-]+@[\w-]+\.[A-Za-z]{2,}'),
        'private key':re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
        'token':re.compile(r'\b(?:sk|ghp|github_pat)[_-][A-Za-z0-9_-]{20,}\b'),
        'wallet address':re.compile(r'\b0x[0-9a-fA-F]{40}\b'),
    }
    for name,sha in manifest.items():
        p=root/name
        if p.is_symlink():errors.append('symlink: '+name);continue
        if not p.is_file():continue
        data=p.read_bytes()
        if hashlib.sha256(data).hexdigest()!=sha:errors.append('hash mismatch: '+name)
        for label,pattern in patterns.items():
            if pattern.search(data.decode('utf-8',errors='replace')):errors.append(label+': '+name)
    shared=json.loads((root/'SOURCE-MANIFEST.json').read_text())['shared_sources']
    for name,entry in shared.items():
        if name not in manifest or entry['sha256']!=manifest[name]:errors.append('source manifest mismatch: '+name)
    return {'ok':not errors,'files':len(manifest),'errors':errors,
            'scope':'Allowlist/hash/pattern checks only; manual privacy review still required.'}


if __name__=='__main__':
    result=check();print(json.dumps(result,indent=2));sys.exit(0 if result['ok'] else 1)
