#!/usr/bin/env python3
"""Switch an OpenCore EFI from AirPort_RTW88.kext to FzWiFi.kext, and back.

  install_efi.py /Volumes/EFI/EFI/OC              show what would change
  install_efi.py /Volumes/EFI/EFI/OC --apply      back up, copy the kext, switch
  install_efi.py /Volumes/EFI/EFI/OC --undo       return to AirPort_RTW88.kext

AirPort_RTW88.kext stays in the EFI. The previous config stays beside the new one
as config-before-fzwifi.plist, so any system that mounts the EFI can go back by
copying it over config.plist.
"""
import argparse
import filecmp
import os
import plistlib
import shutil
import sys
import time
from pathlib import Path

OLD, NEW = 'AirPort_RTW88', 'FzWiFi'


def entries(cfg, name):
    return [e for e in cfg['Kernel']['Add'] if e.get('BundlePath') == name + '.kext']


def write(path, data):
    tmp = path.with_name(path.name + '.new')
    with tmp.open('wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    plistlib.loads(tmp.read_bytes())
    os.replace(tmp, path)


def same_tree(a, b):
    fa = sorted(p.relative_to(a) for p in a.rglob('*') if p.is_file() and not p.name.startswith('._'))
    fb = sorted(p.relative_to(b) for p in b.rglob('*') if p.is_file() and not p.name.startswith('._'))
    return fa == fb and all(filecmp.cmp(a / f, b / f, shallow=False) for f in fa)


ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('oc', type=Path)
ap.add_argument('--kext', type=Path, default=Path(__file__).resolve().parents[1] / 'build/out/FzWiFi.kext')
ap.add_argument('--backup', type=Path, default=Path.home() / 'FzWiFi-backup')
g = ap.add_mutually_exclusive_group()
g.add_argument('--apply', action='store_true')
g.add_argument('--undo', action='store_true')
a = ap.parse_args()

config, before = a.oc / 'config.plist', a.oc / 'config-before-fzwifi.plist'
if not config.is_file():
    sys.exit(f'{config} not found: mount the EFI first')
raw = config.read_bytes()
cfg = plistlib.loads(raw)

if a.undo:
    new = entries(cfg, NEW)
    if not new:
        sys.exit('FzWiFi is not in this config')
    if not (a.oc / 'Kexts' / (OLD + '.kext') / 'Contents/MacOS' / OLD).is_file():
        sys.exit(f'{OLD}.kext is not in this EFI')
    for e in new:
        e['BundlePath'], e['ExecutablePath'] = OLD + '.kext', 'Contents/MacOS/' + OLD
    write(config, plistlib.dumps(cfg, sort_keys=False))
    print(f'back to {OLD}.kext. Restart to use it.')
    sys.exit()

old = entries(cfg, OLD)
if not old and not entries(cfg, NEW):
    sys.exit(f'{OLD}.kext is not in this config: install its requirements first')
if not (a.kext / 'Contents/MacOS' / NEW).is_file():
    sys.exit(f'{a.kext} not found: run "make airport" first')
target = a.oc / 'Kexts' / (NEW + '.kext')
size = sum(p.stat().st_size for p in a.kext.rglob('*') if p.is_file())
print(f'kext:   {target} ({"replaced" if target.exists() else "new"}, {size // 1024} KiB)')
print(f'config: {len(old)} entry changes from {OLD}.kext to {NEW}.kext' if old else 'config: already uses FzWiFi.kext')
if not a.apply:
    print('nothing written. Use --apply to write.')
    sys.exit()

if shutil.disk_usage(a.oc).free < size + 2 * len(raw) + (1 << 20):
    sys.exit('not enough free space in the EFI')
dest = a.backup / time.strftime('%Y%m%d-%H%M%S') / 'OC'
shutil.copytree(a.oc, dest)
if not same_tree(a.oc, dest):
    sys.exit(f'the copy in {dest} differs from the EFI: nothing written')
print(f'backup: {dest}')
fresh = target.with_name(NEW + '.new')
shutil.rmtree(fresh, ignore_errors=True)
shutil.copytree(a.kext, fresh)
if not same_tree(a.kext, fresh):
    shutil.rmtree(fresh)
    sys.exit('the kext copied to the EFI differs from the source: config not changed')
if target.exists():
    shutil.rmtree(target)
fresh.rename(target)
if old:
    write(before, raw)
    for e in old:
        e['BundlePath'], e['ExecutablePath'] = NEW + '.kext', 'Contents/MacOS/' + NEW
    write(config, plistlib.dumps(cfg, sort_keys=False))
os.sync()
print('done. Restart to use FzWiFi.')
