from pathlib import Path
root=Path(__file__).resolve().parents[1]
tx=(root.parent/'rtw88-stable/drivers/net/wireless/realtek/rtw88/tx.c').read_text()
mainh=(root.parent/'rtw88-stable/drivers/net/wireless/realtek/rtw88/main.h').read_text()
mainc=(root.parent/'rtw88-stable/drivers/net/wireless/realtek/rtw88/main.c').read_text()
rtw=(root/'src/kext/RTW88IEEE80211.cpp').read_text()
checks={
 'early report cache exists': 'early_valid[64]' in mainh and 'early_status[64]' in mainh,
 'C2H-first caches report': 'diag_early_cached' in tx and 'early_expires[idx]' in tx,
 'PCI-later consumes report': 'diag_early_consumed' in tx and 'consume_early' in tx,
 'resolved report uses normal tx status': 'rtw_tx_report_tx_status(rtwdev, skb, early_status == 0)' in tx,
 'cache initialized': 'memset(rtwdev->tx_report.early_valid' in mainc,
 'telemetry exported': 'RTW88_TXR_EARLY_C2H_CACHED' in rtw and 'RTW88_TXR_EARLY_C2H_CONSUMED' in rtw,
}
for name,ok in checks.items(): print(('PASS' if ok else 'FAIL')+': '+name)
assert all(checks.values())
