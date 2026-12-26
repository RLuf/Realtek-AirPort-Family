from pathlib import Path
root=Path(__file__).resolve().parents[1]
rtw=(root/'src/kext/RTW88IEEE80211.cpp').read_text()
hdr=(root/'src/kext/RTW88IEEE80211.hpp').read_text()
mgr=(root/'src/kext/RTW88AWDLManager.cpp').read_text()
air=(root/'src/kext/AirportRTW88.cpp').read_text()
checks={
 'v20 build tag': '2.0.2-wifi-pcie' in air,
 'unicast requests firmware status': 'IEEE80211_TX_CTL_REQ_TX_STATUS' in rtw and '_awdlTxStatusRequested' in rtw,
 'multicast remains no-ack': 'IEEE80211_TX_CTL_NO_ACK' in rtw and '_awdlTxMulticastSubmitted' in rtw,
 'status callback checks requested frames': 'info->flags & IEEE80211_TX_CTL_REQ_TX_STATUS' in rtw,
 'status callback reads real ACK': 'IEEE80211_TX_STAT_ACK' in rtw and '_awdlTxStatusAcked' in rtw,
 'AWDL identity filter retained': 'awdlBssid' in rtw and 'memcmp(hdr->addr2, _awdlAddress' in rtw,
 'pending is AWDL-scoped requested-completed delta': 'requested >= completed ? requested - completed : 0' in rtw,
 'manager exports ACK telemetry': 'AWDL_TX_STATUS_ACKED' in mgr and 'AWDL_TX_STATUS_NOACK' in mgr,
 'manager exports outstanding reports': 'AWDL_TX_STATUS_OUTSTANDING' in mgr,
}
for name,ok in checks.items():
    print(('PASS' if ok else 'FAIL')+': '+name)
assert all(checks.values())
