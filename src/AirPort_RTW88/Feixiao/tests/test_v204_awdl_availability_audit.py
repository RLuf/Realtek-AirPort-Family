"""Offline invariants for the v10 AWDL availability-contract audit."""
from pathlib import Path
root = Path(__file__).resolve().parents[1]
mgr = (root/'src/kext/RTW88AWDLManager.cpp').read_text()
hdr = (root/'src/kext/RTW88AWDLManager.hpp').read_text()
drv = (root/'src/kext/AirportRTW88.cpp').read_text()
checks = {
    'build tag': '2.0.1-awdl-availability-audit-v10' in drv,
    'scheduler tag': '2.0.1-availability-audit-v10' in mgr,
    'sparse discovery slot 0': 'sequence.channel[0]  = ch5' in mgr,
    'sparse discovery slot 8': 'sequence.channel[8]  = slot8' in mgr,
    'sparse discovery slot 9': 'sequence.channel[9]  = ch5' in mgr,
    'sparse discovery slot 10': 'sequence.channel[10] = ch5' in mgr,
    'old dense discovery removed': '(i < 8 && ch5)' not in mgr,
    'valid sync peer owns full EAW': 'freshValidPeer && _syncPeerSequenceActive' in mgr,
    'null slot restores STA': 'if (!window.channel)' in mgr and '_nullSlotStaRestores' in mgr,
    'post-retune null restore': 'if (!after.channel && _backend->staTxBlockedByAWDL())' in mgr,
    'old 1-in-4 throttle removed': '((eawIndex & 3U) == 0U)' not in mgr,
    'social sweep can resume': '_nativeSchedule && !_syncPeerSequenceActive && !recentAction' in mgr,
    'active EAW reason telemetry': 'AWDL_ACTIVE_EAW_REASON' in mgr,
    'peer full-EAW telemetry': 'AWDL_VALID_PEER_FULL_EAW' in mgr,
    'null restore telemetry': 'AWDL_NULL_SLOT_STA_RESTORES' in mgr,
    'counter storage': '_nullSlotStaRestores = 0' in hdr,
}
for name, ok in checks.items():
    print(('PASS' if ok else 'FAIL') + ': ' + name)
failed=[name for name,ok in checks.items() if not ok]
if failed: raise SystemExit(', '.join(failed))
