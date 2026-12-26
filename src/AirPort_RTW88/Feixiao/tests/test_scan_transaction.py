"""Every accepted scan ends in exactly one SCAN_DONE, and a stale mark never
leaves the Apple side answering busy. Runs the production functions."""
import subprocess, tempfile
from pathlib import Path

R = Path(__file__).resolve().parents[1] / 'src/kext'
ieee = (R / 'RTW88IEEE80211.cpp').read_text()
air = (R / 'AirportRTW88.cpp').read_text()


def cut(s, start, end):
    a = s.index(start)
    return s[a:s.index(end, a)]


code = r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <strings.h>
#include <functional>
#define IOLog(...) ((void)0)
#define IOLockLock(x) ((void)0)
#define IOLockUnlock(x) ((void)0)
#define IOFree(p, n) ((void)0)
#define IOSleep(n) onSleep(n)
#define strlcpy(d, s, n) strncpy(d, s, n)
#define APPLE80211_M_SCAN_DONE 1
typedef uint32_t UInt32; typedef int IOReturn; typedef void *mbuf_t;
enum RTW88State { RTW88_STATE_IDLE, RTW88_STATE_SCANNING, RTW88_STATE_AUTHENTICATING,
  RTW88_STATE_ASSOCIATING, RTW88_STATE_HANDSHAKING, RTW88_STATE_CONNECTED };
enum { kIOReturnSuccess, kRTW88EventScanDone, IEEE80211_CHAN_NO_IR = 2, IEEE80211_CHAN_RADAR = 8,
  NL80211_BAND_2GHZ = 0, NL80211_BAND_5GHZ = 1, NL80211_CHAN_WIDTH_20_NOHT = 0 };
static std::function<void(int)> onSleep = [](int) {};
struct ieee80211_channel { int band, center_freq, flags; };
struct Hw; struct Vif {}; struct Ops { void (*cancel_hw_scan)(Hw *, Vif *); };
struct Hw { Ops *ops; struct { struct { ieee80211_channel *chan; int width, center_freq1; } chandef; } conf; };
struct Timer { int cancels = 0; void cancelTimeout() { ++cancels; } };
struct RTW88BSS { RTW88BSS *next; uint8_t bssid[6]; uint32_t last_seen_scan; };
struct Delegate { std::function<void(bool)> f; void rtw88Event(int, void *d) { f(*(UInt32 *)d); } };
static void rtw88_sw_scan_start(Hw *, Vif *) {} static void rtw88_sw_scan_complete(Hw *, Vif *) {}
static void rtw88_sw_scan_switch_channel(Hw *) {}
struct RTW88IEEE80211 {
  Ops ops{nullptr}; Hw hw{&ops, {}}; Vif vif; Timer timer; Delegate del;
  Hw *_hw = &hw; Vif *_vif = &vif; Timer *_timer = &timer; Delegate *_delegate = &del;
  RTW88State _state = RTW88_STATE_IDLE, _scanReturnState = RTW88_STATE_IDLE;
  bool _scanTransaction = false, _powered = true, _awdlReceiveMode = false, _connectCancelled = false;
  bool _manualScanAbort = false, _manualScanOnHomeChannel = false, _deferredConnectPending = false;
  bool _deferredPMKValid = false, _deferredBSSIDValid = false, _deferredExternalSupplicant = false;
  bool _associatedVisible = false, _txBaActive = false;
  uint32_t _manualScanChannelCount = 0, _scanVisited2GHz = 0, _scanVisited5GHz = 0, _scanGeneration = 1, _bssCount = 0, _lastScanCacheCount = 0;
  uint16_t _awdlChannel = 0; RTW88BSS *_bssList = nullptr; struct { uint8_t bssid[6]; } _targetBSS{};
  char _deferredSSID[33]{}, _deferredPassword[64]{}; uint8_t _deferredPMK[32]{}, _deferredBSSID[6]{};
  ieee80211_channel ch{0, 2412, 0}; ieee80211_channel *_manualScanChannels[256] = {&ch, &ch, &ch};
  int fwClears = 0;
  /* What cmdScan() sets for a software scan. */
  void begin(RTW88State ret) { assert(_state == ret); _scanReturnState = ret; _state = RTW88_STATE_SCANNING;
    _manualScanChannelCount = 3; _manualScanAbort = false; _scanTransaction = true; }
  bool scanTransactionActive() const { return _scanTransaction; }
  void restoreConnectedChannel() {} void txNullFunc(bool) {} void txProbeRequest() {}
  int setAWDLChannel(uint16_t) { return 0; } int setAWDLReceiveMode(bool) { return 0; }
  int cmdConnect(const char *, const char *, const uint8_t *, const uint8_t *, bool) { return 0; }
  void failJoin(const char *) {} void clearKeys() {} void rxBaTeardownAll() {}
  void clearFirmwareAssociation() { assert(_state != RTW88_STATE_IDLE); ++fwClears; }
  bool abortActiveScan(bool); void completeScanTransaction(bool); void scanDone(bool); void runManualScan(); void deauth();
};
struct AirportRTW88 { RTW88IEEE80211 *_ieee80211; bool _scanInProgress = false; bool scanInProgress(); };
'''
code += cut(ieee, 'bool RTW88IEEE80211::abortActiveScan(', 'IOReturn RTW88IEEE80211::cmdScan()')
code += cut(ieee, 'void RTW88IEEE80211::runManualScan()', '/* ------')
code += 'void RTW88IEEE80211::deauth() {\n' + cut(ieee, '            const bool scanning = _state', '            if (_parent)') + '}\n'
code += cut(air, 'bool AirportRTW88::scanInProgress()', 'IOReturn AirportRTW88::handleSCAN_REQ(')
code += r'''
struct Rig { RTW88IEEE80211 r; AirportRTW88 a{&r}; int done = 0, aborted = 0;
  Rig() { r.del.f = [this](bool ab) { ++done; aborted += ab; a._scanInProgress = false; }; onSleep = [](int) {}; }
  void begin(RTW88State s) { a._scanInProgress = true; r.begin(s); } };
int main() {
  { Rig t; t.begin(RTW88_STATE_IDLE); assert(t.a.scanInProgress()); t.r.runManualScan();
    assert(t.done == 1 && !t.aborted && t.r._state == RTW88_STATE_IDLE && !t.a.scanInProgress()); }
  /* The AP deauthenticates us in the middle of a connected scan. */
  { Rig t; t.r._state = RTW88_STATE_CONNECTED; t.begin(RTW88_STATE_CONNECTED); int n = 0;
    onSleep = [&](int) { if (n++ == 1) { t.r.deauth(); assert(t.r._state == RTW88_STATE_SCANNING && t.r.timer.cancels == 0); } };
    t.r.runManualScan();
    assert(t.done == 1 && t.aborted == 1 && t.r._state == RTW88_STATE_IDLE && t.r.fwClears == 1);
    assert(!t.a.scanInProgress()); onSleep = [](int) {};
    t.begin(RTW88_STATE_IDLE); t.r.runManualScan(); assert(t.done == 2 && t.aborted == 1); }
  /* Deauth with no scan. */
  { Rig t; t.r._state = RTW88_STATE_CONNECTED; t.r.deauth();
    assert(t.r._state == RTW88_STATE_IDLE && t.done == 0 && t.r.fwClears == 1 && t.r._connectCancelled); }
  /* Something else moved the state: the request is still answered, once. */
  { Rig t; t.begin(RTW88_STATE_IDLE); t.r._state = RTW88_STATE_IDLE; t.r.runManualScan();
    assert(t.done == 1 && t.aborted == 1); t.r.scanDone(false); assert(t.done == 1); }
  /* The next scan starts from inside SCAN_DONE and must not be cut short. */
  { Rig t; t.begin(RTW88_STATE_IDLE); auto f = t.r.del.f;
    t.r.del.f = [&](bool ab) { f(ab); if (t.done == 1) t.begin(RTW88_STATE_IDLE); };
    t.r.runManualScan(); assert(t.r._state == RTW88_STATE_SCANNING && t.r._manualScanChannelCount == 3);
    int before = t.r._scanVisited2GHz; t.r.runManualScan();
    assert(t.done == 2 && t.r._scanVisited2GHz == before + 3u && t.r._state == RTW88_STATE_IDLE); }
  /* Firmware scan that never reports back. */
  { Rig t; t.begin(RTW88_STATE_IDLE); t.r._manualScanChannelCount = 0;
    assert(t.r.abortActiveScan(true) && t.done == 1 && t.aborted == 1 && t.r._state == RTW88_STATE_IDLE); }
  /* A mark with no scan behind it is dropped. */
  { Rig t; t.a._scanInProgress = true; assert(!t.a.scanInProgress()); }
}
'''
with tempfile.TemporaryDirectory() as td:
    p = Path(td, 't.cpp'); p.write_text(code)
    subprocess.run(['c++', '-std=c++17', '-Wno-unused-value', str(p), '-o', td + '/t'], check=True)
    subprocess.run([td + '/t'], check=True)
print('PASS: scan completion, AP deauth, restart from callback, stale mark')
