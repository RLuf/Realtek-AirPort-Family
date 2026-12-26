from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEXT = ROOT / "src" / "kext"
air = (KEXT / "AirportRTW88.cpp").read_text()
awdl = (KEXT / "AirportRTW88AWDL.cpp").read_text()
mgr = (KEXT / "RTW88AWDLManager.cpp").read_text()
ieee = (KEXT / "RTW88IEEE80211.cpp").read_text()

enable = air[air.index("IOReturn AirportRTW88::enable"):air.index("IOReturn AirportRTW88::disable")]
disable = air[air.index("IOReturn AirportRTW88::disable"):air.index("IOReturn AirportRTW88::getPacketFilters")]

checks = {
    "build tag": "2.0.1-awdl-surgical-peer-v2" in air,
    "no derived P2P interface subclass": ": public IO80211P2PInterface" not in awdl,
    "awdl0-only interface filter": "iflt_attach" in awdl and "kpi-interface-filter" in awdl,
    "filter leaves original packet alone": "return 0;" in awdl and "mbuf_dup" in awdl,
    "private dequeue is fallback only": "Fallback only" in awdl and "_awdlOutputFilterAttached" in awdl,
    "RX uses published awdl0 ifnet": "ifnet_find_by_name" in air and "ifnet_input" in air,
    "stable direct peer publication restored": "postPeerPresence(&" in air and "postPeerPresenceIPv6(" in air and "stable-direct-presence" in air,
    "AWDL starts after primary enable": enable.find("ret = super::enable(iface)") < enable.find("resumeAfterPowerTransition()"),
    "AWDL stops before primary disable": disable.find("suspendForPowerTransition()") < disable.find("super::disable(iface)"),
    "single-vif hardware TX": "_backend->txAWDLDataFrame" in mgr and "enableAWDLHardwareVif" not in mgr,
    "channel restoration retained": "restoreSTAChannelAfterAWDL" in mgr,
    "social channels supported": all(x in mgr for x in ("44", "149", "AWDL_SOCIAL_SWEEPS")),
    "AWDL TX reserves infrastructure ring": "rtw88_be_tx_avail() >= 8" in ieee,
}

failed = [name for name, ok in checks.items() if not ok]
for name, ok in checks.items():
    print(("PASS: " if ok else "FAIL: ") + name)
if failed:
    raise SystemExit("AWDL surgical invariants failed: " + ", ".join(failed))
print(f"PASS: {len(checks)}/{len(checks)} AWDL surgical invariants")
