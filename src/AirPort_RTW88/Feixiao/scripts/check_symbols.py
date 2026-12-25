"""Check that every symbol the kext asks of the kernel is exported by the running kernel.
Symbols of the driver families it links to (OSBundleLibraries) are listed apart."""
import re
import subprocess
import sys
from pathlib import Path

FAMILY = re.compile(r'_gIONetworkFilterGroup$|__Z(N|NK|TV|TVN|NV)?K?\d*N?\d*(IO80211|IOSkywalk|IOPCI|IONetwork|IOEthernet|IOOutputQueue|IOBasicOutputQueue|IOGatedOutputQueue|IOPacketQueue|IOMbuf)')


def nm(path, *flags):
    r = subprocess.run(['nm', *flags, str(path)], capture_output=True, text=True)
    return {line.split()[-1] for line in r.stdout.splitlines() if line.strip() and not line.endswith(':')}


kext = Path(sys.argv[1] if len(sys.argv) > 1 else 'build/out/FzWiFi.kext')
undefined = nm(kext / 'Contents/MacOS' / kext.stem, '-u')
exported = nm('/System/Library/Kernels/kernel', '-gjU')
if not undefined or not exported:
    sys.exit(f'nothing to compare: {len(undefined)} undefined, {len(exported)} exported')
missing = undefined - exported
family = {s for s in missing if FAMILY.match(s)}
other = sorted(missing - family)
print(f'{len(undefined)} undefined: {len(undefined) - len(missing)} from the kernel, {len(family)} from driver families')
for s in other:
    print('NOT EXPORTED', s)
sys.exit(bool(other))
