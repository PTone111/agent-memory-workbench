"""Run shared regressions and portable integration tests; no model/network dependency."""
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def main():
    results=[]
    for folder, tests in [('tools/agent-guard',['test_guard','test_memory_regressions']),
                          ('tools/agent-sync',['test_user_ledger','test_memory_features']),
                          ('memory',['test_continuity','test_items']),('tests',['test_portable','test_startup_capture'])]:
        p=subprocess.run([sys.executable,'-B','-m','unittest','-v',*tests],cwd=ROOT/folder,text=True,capture_output=True)
        results.append({'suite':folder,'exit_code':p.returncode})
        print(p.stdout,end='');print(p.stderr,end='')
    print(json.dumps({'suites':results,'model_calls':0,'network_calls':0},indent=2))
    if any(r['exit_code'] for r in results):return 1
    if (ROOT/'PUBLIC-FILES.json').is_file():
        return subprocess.run([sys.executable,'-B',str(ROOT/'tests/release_check.py')]).returncode
    return 0


if __name__=='__main__':sys.exit(main())
