"""Explicit source allowlist. Run after reviewable changes; never enumerate arbitrary runtime files into a release."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
FILES='''
.gitignore
.github/workflows/tests.yml
LICENSE
.claude-plugin/plugin.json
.claude-plugin/marketplace.json
skills/agent-memory-workbench/SKILL.md
README.md
CHANGELOG.md
SOURCE-MANIFEST.json
workbench.py
config/roles.example.json
docs/AGENTS.example.md
docs/ARCHITECTURE.md
docs/EVALUATION.md
docs/PRIVACY.md
docs/PORTFOLIO.md
docs/REVIEW.md
docs/SELF-TEST-RESULT.json
tools/agent-guard/guard.py
tools/agent-guard/roles.json
tools/agent-guard/daily_check.py
tools/agent-guard/test_guard.py
tools/agent-guard/test_memory_regressions.py
tools/agent-sync/user_ledger.py
tools/agent-sync/reply_ledger.py
tools/agent-sync/test_user_ledger.py
tools/agent-sync/memory_store.py
tools/agent-sync/task_memory.py
tools/agent-sync/test_memory_features.py
memory/continuity.py
memory/items.py
memory/test_continuity.py
memory/test_items.py
tests/run_checks.py
tests/test_portable.py
tests/test_startup_capture.py
tests/release_check.py
tests/freeze_release.py
'''.split()


def freeze():
    hashes={}
    for name in FILES:
        p=ROOT/name
        if not p.is_file() or p.is_symlink():raise ValueError('missing or unsafe public file: '+name)
        hashes[name]=hashlib.sha256(p.read_bytes()).hexdigest()
    (ROOT/'PUBLIC-FILES.json').write_text(json.dumps({'format':'public-files-v1','files':hashes},indent=2)+'\n')
    return len(hashes)


if __name__=='__main__':print('Frozen public files:',freeze())
