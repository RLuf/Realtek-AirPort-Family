"""install_efi.py on a made-up EFI: show, apply, apply again, undo."""
import plistlib, subprocess, sys, tempfile
from pathlib import Path
S = Path(__file__).resolve().parents[1] / 'scripts/install_efi.py'
with tempfile.TemporaryDirectory() as td:
    t = Path(td); oc = t / 'EFI/OC'; k = t / 'src/FzWiFi.kext'
    for d, n in ((oc / 'Kexts/AirPort_RTW88.kext', 'AirPort_RTW88'), (k, 'FzWiFi')):
        (d / 'Contents/MacOS').mkdir(parents=True); (d / 'Contents/MacOS' / n).write_text(n); (d / 'Contents/Info.plist').write_text(n)
    add = [{'BundlePath': b + '.kext', 'ExecutablePath': 'Contents/MacOS/' + b, 'Enabled': True, 'MinKernel': '22.6.0'} for b in ('Lilu', 'AirPort_RTW88')]
    (oc / 'config.plist').write_bytes(plistlib.dumps({'Kernel': {'Add': add, 'Block': []}, 'A': 1}, sort_keys=False))
    first = (oc / 'config.plist').read_bytes()
    def run(*a, ok=True):
        p = subprocess.run([sys.executable, str(S), str(oc), '--kext', str(k), '--backup', str(t / 'bk'), *a], capture_output=True, text=True)
        assert (p.returncode == 0) == ok, p.stdout + p.stderr
    def paths(): return [e['BundlePath'] for e in plistlib.loads((oc / 'config.plist').read_bytes())['Kernel']['Add']]
    run(); assert (oc / 'config.plist').read_bytes() == first and not (t / 'bk').exists()
    run('--undo', ok=False)
    run('--apply'); assert paths() == ['Lilu.kext', 'FzWiFi.kext'] and (oc / 'Kexts/FzWiFi.kext/Contents/MacOS/FzWiFi').is_file()
    assert (oc / 'config-before-fzwifi.plist').read_bytes() == first
    assert next((t / 'bk').glob('*/OC/config.plist')).read_bytes() == first
    (k / 'Contents/MacOS/FzWiFi').write_text('v2')
    subprocess.run(['sleep', '1.1']); run('--apply'); assert (oc / 'Kexts/FzWiFi.kext/Contents/MacOS/FzWiFi').read_text() == 'v2'
    assert (oc / 'config-before-fzwifi.plist').read_bytes() == first
    run('--undo'); assert plistlib.loads((oc / 'config.plist').read_bytes()) == plistlib.loads(first)
print('PASS: EFI switch and return')
