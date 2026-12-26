"""Run the original test suite on the imported source and on this tree.
Any test that passes on the import and fails here is an error."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

IMPORT = '8b70aef851a0b2086cf7750ba54b8200ddefd9f3'
SUB = 'src/AirPort_RTW88/Feixiao'
root = Path(__file__).resolve().parents[1]


def run(tree):
    out = {}
    for t in sorted((tree / 'tests').glob('test_*.py')):
        try:
            p = subprocess.run([sys.executable, str(t)], cwd=tree, capture_output=True, text=True, timeout=180)
            out[t.name] = (p.returncode == 0, (p.stdout + p.stderr)[-600:])
        except subprocess.TimeoutExpired:
            out[t.name] = (False, 'timeout')
    return out


with tempfile.TemporaryDirectory() as td:
    git = ['git', '-C', str(root)]
    subprocess.run(git + ['worktree', 'add', '--detach', '-f', td + '/base', IMPORT], check=True, capture_output=True)
    try:
        before = run(Path(td, 'base', SUB))
    finally:
        subprocess.run(git + ['worktree', 'remove', '--force', td + '/base'], check=True)
now = run(root)
broken = [t for t, (ok, _) in before.items() if ok and not now.get(t, (False, 'missing'))[0]]
for name, res in (('imported source', before), ('this tree', now)):
    print(f"{name}: {sum(ok for ok, _ in res.values())} of {len(res)} pass")
print('fail on both:', ', '.join(t for t, (ok, _) in before.items() if not ok and not now.get(t, (False,))[0]) or 'none')
for t in broken:
    print('BROKEN', t, now.get(t, (False, 'missing'))[1])
sys.exit(bool(broken))
