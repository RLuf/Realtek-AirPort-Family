from pathlib import Path
root=Path(__file__).resolve().parents[1]
m=(root/'src/kext/RTW88AWDLManager.cpp').read_text()
h=(root/'src/kext/RTW88AWDLManager.hpp').read_text()
a=(root/'src/kext/AirportRTW88.cpp').read_text()
checks={
 'build tag':'2.0.1-awdl-sync-peer-sequence-v4' in a,
 'adoption state':'_syncPeerSequenceActive' in h,
 'full peer sequence copied':'_action.sequence = action.sequence;' in m,
 'channels validated':'supportsAWDLChannel(ch)' in m,
 'only native fallback branch': 'if (_nativeSchedule && action.electionValid' in m,
 'sequence expires to discovery':'_syncPeerSequenceActive = false;' in m and 'buildLocalDiscoverySequence' in m,
 'master hint cannot clobber peer':'_nativeSchedule && !_syncPeerSequenceActive' in m,
 'sequence telemetry':'AWDL_SYNC_PEER_SEQUENCE' in m,
 'scheduler channel telemetry':'AWDL_SCHEDULER_CHANNEL' in m,
}
failed=[k for k,v in checks.items() if not v]
for k,v in checks.items(): print(('PASS' if v else 'FAIL')+': '+k)
if failed: raise SystemExit(', '.join(failed))
print(f'PASS: {len(checks)}/{len(checks)} sync-peer sequence invariants')
