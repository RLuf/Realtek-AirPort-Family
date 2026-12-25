# FzWiFi

Native AirPort Wi-Fi for Realtek RTL8822BE, RTL8822CE and RTL8821CE PCIe cards on macOS.

FzWiFi is a fork of **AirPort_RTW88**, based on its 2.0.1 source. AirPort_RTW88 is part of
[Realtek AirPort Family](https://github.com/xnoah222/Realtek-AirPort-Family) by **xnoah222**, who wrote the
macOS driver this work stands on. FzWiFi is a separate project with its own version numbers. It is not an
official release of AirPort_RTW88. The original README is kept in [README-upstream.md](README-upstream.md).

## What this fork changes

| Area | Change |
|---|---|
| WPA2 group key renewal | The driver answers the access point's group key message while connected, encrypted and with replay protection. Without an answer the access point disconnects the station with reason 16. |
| WPA2 pairwise key renewal | A new 4-way handshake on an established link is completed and the old key is replaced. |
| Lost handshake messages | A repeated message 1 keeps the same nonce, and a repeated message 3 is answered without reinstalling the keys. |
| Disconnection by the access point | The firmware leaves the linked state, so the next connection starts clean. |
| Wi-Fi scan | Every scan that starts reports its end exactly once, also after a disconnection, sleep or power off. Scans no longer stay in "busy" (error 16). |
| Data frames | A WPA2 link never sends data without an installed key. |

The code is in [`src/AirPort_RTW88/Feixiao/src/kext`](src/AirPort_RTW88/Feixiao/src/kext).

## Build

macOS with the Xcode Command Line Tools:

```sh
cd src/AirPort_RTW88/Feixiao
make airport
```

The result is `build/out/FzWiFi.kext`. It replaces `AirPort_RTW88.kext`: only one of the two can be enabled in
OpenCore. The other requirements (IOSkywalkFamily, IO80211FamilyLegacy, AMFIPass) are the same as in the
original project.

## Install

With `AirPort_RTW88.kext` already working in OpenCore, mount the EFI and run:

```sh
python3 scripts/install_efi.py /Volumes/EFI/EFI/OC            # shows what would change
python3 scripts/install_efi.py /Volumes/EFI/EFI/OC --apply    # backs up, copies the kext, switches
python3 scripts/install_efi.py /Volumes/EFI/EFI/OC --undo     # returns to AirPort_RTW88.kext
```

`AirPort_RTW88.kext` stays in the EFI. If macOS does not start, mount the EFI from any other system and copy
`config-before-fzwifi.plist` over `config.plist`.

## Tests

```sh
pip3 install cryptography
python3 tests/test_eapol_rekey.py
python3 tests/test_scan_transaction.py
```

The first compiles the driver's own key handling code and runs it against an independent access point model.
The second runs the scan code through completion, disconnection and restart.

## License and credits

- Original project work: [Realtek AirPort Family Project License 1.0](LICENSE), by xnoah222.
- rtw88: the Linux wireless developers and Realtek, GPL-2.0 OR BSD-3-Clause.
- Feixiao, MacKernelSDK, OpenAWDL, AirportItlwm and firmware: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- The need to answer repeated message 3 and group key messages was also reported by Mttw04 in
  [issue 6](https://github.com/xnoah222/Realtek-AirPort-Family/issues/6) of the original project.

---

RECOMMENDATION: To make research, lookups and fast switching between models, programs and agents easier — try building incredible automations with proactive, reactive agents — I use and recommend, as an extension developer and contributor, RAYCAST for Windows/Mac: https://raycast.com/?via=rlufree
