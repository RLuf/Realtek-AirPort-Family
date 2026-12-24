from pathlib import Path
root=Path(__file__).resolve().parents[1]
skb=(root/'src/compat/linux/skbuff.h').read_text()
pci=(root.parent/'rtw88-stable/drivers/net/wireless/realtek/rtw88/pci.c').read_text()
mainh=(root.parent/'rtw88-stable/drivers/net/wireless/realtek/rtw88/main.h').read_text()
rtw=(root/'src/kext/RTW88IEEE80211.cpp').read_text()
checks={
 'dedicated report key in skb': 'rtw_tx_report_sn' in skb and 'rtw_tx_report_sn_valid' in skb,
 'PCI captures stable report key': 'skb->rtw_tx_report_sn = pkt_info->sn' in pci,
 'PCI completion prefers stable key': 'report_sn = skb->rtw_tx_report_sn' in pci,
 'legacy mismatch counted': 'diag_pci_sn_mismatch' in pci and 'diag_pci_sn_mismatch' in mainh,
 'PCI sequence telemetry exported': 'RTW88_TXR_LAST_PCI_SN' in rtw and 'RTW88_TXR_LAST_PCI_LEGACY_SN' in rtw,
}
for name,ok in checks.items(): print(('PASS' if ok else 'FAIL')+': '+name)
assert all(checks.values())
