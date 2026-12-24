from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
air=(ROOT/'src/kext/AirportRTW88.cpp').read_text()
awdl=(ROOT/'src/kext/AirportRTW88AWDL.cpp').read_text()
mgr=(ROOT/'src/kext/RTW88AWDLManager.cpp').read_text()
obs=mgr[mgr.index('bool RTW88AWDLManager::observeAction'):mgr.index('void RTW88AWDLManager::confirmPeerPresence')]
inj=air[air.index('void AirportRTW88::injectRxActionFrame'):air.index('void AirportRTW88::injectRxAWDLFrame')]
timer=awdl[awdl.index('void AirportRTW88::awdlTimerFired'):]
checks={
 'validated/throttled publication':'event->publish = !peer->announced' in obs and '1000000ULL' in obs,
 'presence posts restored':'postPeerPresence(&peer' in inj,
 'ipv6 posts restored':'postPeerPresenceIPv6(&peer' in inj,
 'private return ignored':'(void)p2p->postPeerPresence' in inj and 'presenceRet' not in inj,
 'output thread wake':'p2p->signalOutputThread()' in inj,
 'absence posts restored':'postPeerAbsence(&peer)' in timer,
 'publication does not power radio':all(x not in inj for x in ('powerOn(', 'powerOff(', 'cmdPowerOn(', 'cmdPowerOff(')),
 'publication does not touch PCI':all(x not in inj for x in ('setBusMasterEnable', 'setMemoryEnable', 'pci_')),
 'RX telemetry kept':'AWDL_DATA_RX_LAST_ETHERTYPE' in air,
}
failed=[k for k,v in checks.items() if not v]
for k,v in checks.items(): print(('PASS: ' if v else 'FAIL: ')+k)
if failed: raise SystemExit('peer publication safety failed: '+', '.join(failed))
print(f'PASS: {len(checks)}/{len(checks)} peer publication invariants')
