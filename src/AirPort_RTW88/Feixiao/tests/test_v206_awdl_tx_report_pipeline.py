from pathlib import Path
root=Path(__file__).resolve().parents[1]
tx=(root.parent/'rtw88-stable/drivers/net/wireless/realtek/rtw88/tx.c').read_text()
mainh=(root.parent/'rtw88-stable/drivers/net/wireless/realtek/rtw88/main.h').read_text()
mainc=(root.parent/'rtw88-stable/drivers/net/wireless/realtek/rtw88/main.c').read_text()
rtw=(root/'src/kext/RTW88IEEE80211.cpp').read_text()
mgr=(root/'src/kext/RTW88AWDLManager.cpp').read_text()
checks={
 'descriptor enable counted': 'diag_enabled' in tx and 'pkt_info->report = true' in tx,
 'pci report enqueue counted': 'diag_enqueued' in tx and 'rtw_tx_report_enqueue' in tx,
 'c2h receipt counted': 'diag_c2h_seen' in tx,
 'match and mismatch separated': 'diag_matched' in tx and 'diag_unmatched' in tx,
 'timeouts not mislabeled noack': 'diag_purged' in tx and 'missing CCX telemetry' in tx,
 'report registers exported': 'REG_FWHW_TXQ_CTRL' in tx and 'REG_TX_RPT_CTRL' in tx and 'REG_TX_RPT_TIME' in tx,
 'diagnostics initialized': 'atomic_set(&rtwdev->tx_report.diag_enabled' in mainc,
 'diagnostic fields live with tx report': 'atomic_t diag_c2h_seen' in mainh,
 'IORegistry pipeline telemetry': 'RTW88_TXR_C2H_SEEN' in rtw and 'RTW88_TXR_PURGED_TIMEOUT' in rtw,
 'manager publishes pipeline telemetry': 'publishTxReportDiagnostics' in mgr,
}
for name,ok in checks.items(): print(('PASS' if ok else 'FAIL')+': '+name)
assert all(checks.values())
