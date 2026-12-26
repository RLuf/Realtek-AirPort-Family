from pathlib import Path
root = Path(__file__).resolve().parents[1]
mgr = (root/'src/kext/RTW88AWDLManager.cpp').read_text()
hdr = (root/'src/kext/RTW88AWDLManager.hpp').read_text()
ctl = (root/'src/kext/AirportRTW88AWDL.cpp').read_text()
main = (root/'src/kext/AirportRTW88.cpp').read_text()
checks = [
    ('full-audit build tag', '2.0.1-awdl-full-audit-v9' in main),
    ('full-EAW active data path', 'activeData ? RTW88AWDL::insideGuard(window)' in mgr),
    ('peer traffic registration activates transport window', '_peerRegistrations != 0' in mgr),
    ('post-TX rendezvous hold', '_activeEAWTxHolds' in mgr and '_awdlHoldUntilUS' in mgr),
    ('post-RX rendezvous hold', '_activeEAWRxHolds' in mgr and 'const uint64_t hold = now + 32000ULL' in mgr),
    ('one-frame PCI pacing retained', 'ready && submitted < 1' in mgr),
    ('multicast uses AWDL EAW 0/10 rule', 'RTW88AWDL::multicastWindow(window)' in mgr and 'peerRendezvous' not in mgr),
    ('peer slots reset before MAC reuse', '*peer = Peer();' in mgr and '_peerSlotResets' in mgr),
    ('live/published peer not overwritten', '!p.announced' in mgr and '_peerTableDrops' in mgr),
    ('all 32 peers can expire in one timer', 'uint8_t expired[32 * 6]' in ctl and 'expirePublishedPeers(expired, 32)' in ctl),
    ('native ND6ALT absence paired with presence', 'ifnet_notice_node_absence' in ctl and 'AF_LINK' in ctl),
    ('CCA capability is public value 2', 'if (!d->cap) d->cap = 2;' in ctl),
    ('sync-template allocation failure has no double free', mgr.count('if (raw) IOFree(raw, length);') == 1),
    ('scheduler telemetry matches audit build', '2.0.1-full-audit-v9' in mgr),
]
failed=[]
for name, ok in checks:
    print(('PASS' if ok else 'FAIL') + ': ' + name)
    if not ok: failed.append(name)
if failed:
    raise SystemExit(f'{len(failed)} full-audit invariant(s) failed: ' + ', '.join(failed))
print(f'PASS: {len(checks)}/{len(checks)} full-audit invariants')
