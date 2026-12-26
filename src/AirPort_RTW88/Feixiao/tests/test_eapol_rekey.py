"""Drive the driver's own EAPOL-Key code against an independent AP model.

The supplicant functions are cut from RTW88IEEE80211.cpp and compiled for the
host; the AP side uses hashlib and the `cryptography` AES key wrap.
"""
import ctypes, hashlib, hmac, os, struct, subprocess, tempfile
from pathlib import Path
from cryptography.hazmat.primitives.keywrap import aes_key_wrap

SRC = (Path(__file__).resolve().parents[1] / 'src/kext/RTW88IEEE80211.cpp').read_text()


def cut(start, end):
    a = SRC.index(start)
    return SRC[a:SRC.index(end, a)]


crypto = cut('typedef struct {\n    uint32_t state[5];', '/* PCI device-ID')
install = cut('static const char *rtw88CipherName', '/* ------')
supplicant = cut('/* EAPOL-Key replay counters', '/* ------')

PRELUDE = r'''
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <strings.h>
#define IOLog(...) ((void)0)
#define IOMalloc(n) malloc(n)
#define IOMallocZero(n) calloc(1, n)
#define IOFree(p, n) free(p)
#define BIT(n) (1UL << (n))
typedef int8_t s8;
enum { RTW88_STATE_IDLE, RTW88_STATE_SCANNING, RTW88_STATE_AUTHENTICATING,
       RTW88_STATE_ASSOCIATING, RTW88_STATE_HANDSHAKING, RTW88_STATE_CONNECTED };
enum { DISABLE_KEY, SET_KEY };
enum { WLAN_CIPHER_SUITE_TKIP = 0x000FAC02, WLAN_CIPHER_SUITE_CCMP = 0x000FAC04,
       IEEE80211_KEY_FLAG_PAIRWISE = 8, kIONetworkLinkActive = 2, kIONetworkLinkValid = 1,
       kMillisecondScale = 1000000 };
struct ieee80211_key_conf { uint32_t cipher; uint8_t icv_len, iv_len, hw_key_idx; s8 keyidx;
                            uint16_t flags; uint8_t keylen; uint8_t key[32]; };
struct Hw; struct Vif {}; struct Sta {};
struct Ops { int (*set_key)(Hw *, int, Vif *, Sta *, ieee80211_key_conf *);
             void (*flush)(Hw *, Vif *, uint32_t, bool); };
struct Hw { Ops *ops; int queues; };
struct Timer { void wakeAtTime(uint64_t) {} void cancelTimeout() {} };
struct Parent { int up = 0; void setLinkStatus(int s) { up = s; } };
static void clock_interval_to_deadline(uint32_t, uint32_t, uint64_t *d) { *d = 0; }
static void read_random(void *p, unsigned n) { static uint8_t c = 0; ++c; memset(p, c, n); }
struct Packet { uint8_t d[600]; uint32_t n; };
typedef Packet *mbuf_t;
static mbuf_t rtw88_make_packet_mbuf(const void *p, uint32_t n)
{ auto *m = new Packet; memcpy(m->d, p, n); m->n = n; return m; }
static uint16_t rtw88BuildSelectedRsnIe(uint8_t *p, uint32_t) { memset(p, 0x30, 22); return 22; }
/* event log: 'P'/'G' key set, 'p'/'g' key removed, 'F' flush, 'T' transmit */
static char events[64]; static int nEvents;
static void ev(char c) { events[nEvents++] = c; events[nEvents] = 0; }
static uint8_t txData[600]; static uint32_t txLen; static int txEncrypted;
static int failGroup;
static int setKey(Hw *, int cmd, Vif *, Sta *, ieee80211_key_conf *k)
{ bool pw = k->flags & IEEE80211_KEY_FLAG_PAIRWISE;
  if (cmd == SET_KEY && !pw && failGroup) return -1;
  ev(cmd == SET_KEY ? (pw ? 'P' : 'G') : (pw ? 'p' : 'g')); return 0; }
static void flushOp(Hw *, Vif *, uint32_t, bool) { ev('F'); }
static Ops ops = { setKey, flushOp };
struct RTW88IEEE80211 {
  Hw hw{&ops, 4}; Vif vif; Sta sta; Timer timer; Parent parent;
  Hw *_hw = &hw; Vif *_vif = &vif; Sta *_sta = &sta; Timer *_timer = &timer; Parent *_parent = &parent;
  int _state = RTW88_STATE_HANDSHAKING, _scanReturnState = 0;
  bool _awdlOffChannel = false, _associatedVisible = false;
  struct { uint8_t bssid[6]; uint32_t group_cipher; } _targetBSS{};
  uint8_t _macAddr[6]{}, _pmk[32]{}, _ptk[64]{}, _tptk[64]{}, _anonce[32]{}, _snonce[32]{};
  uint8_t _rxReplayCtr[8]{}, _ccmpTxPn[6]{};
  bool _tptkValid = false, _rxReplayValid = false; volatile bool _pairwiseRekeying = false;
  ieee80211_key_conf *_ptkConf = nullptr, *_gtkConf = nullptr, *_retiredPtkConf = nullptr;
  bool linkEstablished() const { return _state == RTW88_STATE_CONNECTED ||
      (_state == RTW88_STATE_SCANNING && _scanReturnState == RTW88_STATE_CONNECTED); }
  int restores = 0, aborts = 0;
  void restoreSTAChannelAfterAWDL() { ++restores; _awdlOffChannel = false; }
  bool abortActiveScan(bool) { ++aborts; return true; }
  void startTxAggregation() {}
  bool txDataFrame(mbuf_t m, bool enc) { memcpy(txData, m->d, m->n); txLen = m->n; txEncrypted = enc;
      if (enc) { if (!_ptkConf) abort(); ++_ccmpTxPn[0]; }
      ev('T'); delete m; return true; }
  bool installKey(ieee80211_key_conf **, bool, uint8_t, uint32_t, const uint8_t *, uint8_t);
  bool installGroupKey(const uint8_t *, uint8_t, uint8_t);
  void handleGroupKeyMessage(const uint8_t *, uint32_t);
  void handleEAPOL(const uint8_t *, uint32_t, bool);
  struct { uint32_t received, answered, replayed, rejected, unsent; } _groupKeyStats = {};
  bool sendEAPOLKey(int, const uint8_t *, const uint8_t[16], bool);
};
'''
EPILOGUE = r'''
extern "C" {
RTW88IEEE80211 *sta_new(const uint8_t *pmk, const uint8_t *sa, const uint8_t *aa)
{ auto *s = new RTW88IEEE80211; memcpy(s->_pmk, pmk, 32); memcpy(s->_macAddr, sa, 6);
  memcpy(s->_targetBSS.bssid, aa, 6); s->_targetBSS.group_cipher = WLAN_CIPHER_SUITE_CCMP; return s; }
void sta_rx(RTW88IEEE80211 *s, const uint8_t *d, uint32_t n, int prot)
{ nEvents = 0; events[0] = 0; txLen = 0; s->handleEAPOL(d, n, prot); }
const char *sta_events() { return events; }
uint32_t sta_tx(uint8_t *out, int *enc) { memcpy(out, txData, txLen); *enc = txEncrypted; return txLen; }
void sta_state(RTW88IEEE80211 *s, int st, int ret, int awdl) { s->_state = st; s->_scanReturnState = ret; s->_awdlOffChannel = awdl; }
int sta_get(RTW88IEEE80211 *s, int what) { switch (what) { case 0: return s->_state; case 1: return s->_gtkConf ? s->_gtkConf->keyidx : -1;
  case 2: return s->_ccmpTxPn[0]; case 3: return s->aborts; case 4: return s->restores; case 5: return s->_pairwiseRekeying;
  case 6: return s->_groupKeyStats.received; case 7: return s->_groupKeyStats.answered; case 8: return s->_groupKeyStats.replayed; case 9: return s->_groupKeyStats.rejected; } return -1; }
void sta_key(RTW88IEEE80211 *s, int group, uint8_t *out) { memcpy(out, (group ? s->_gtkConf : s->_ptkConf)->key, 16); }
void sta_fail_group(int on) { failGroup = on; }
}
'''

tmp = tempfile.TemporaryDirectory()
cpp, lib = Path(tmp.name, 't.cpp'), Path(tmp.name, 't.so')
cpp.write_text(PRELUDE + crypto + install + supplicant + EPILOGUE)
subprocess.run(['c++', '-std=c++17', '-Wall', '-Wno-unused-function', '-Wno-sign-compare', '-shared', '-fPIC',
                str(cpp), '-o', str(lib)], check=True)
L = ctypes.CDLL(str(lib))
L.sta_new.restype = ctypes.c_void_p
L.sta_events.restype = ctypes.c_char_p
for f in ('sta_rx', 'sta_state', 'sta_get', 'sta_key'):
    getattr(L, f).argtypes = {
        'sta_rx': [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_int],
        'sta_state': [ctypes.c_void_p] + [ctypes.c_int] * 3,
        'sta_get': [ctypes.c_void_p, ctypes.c_int],
        'sta_key': [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p]}[f]
IDLE, SCANNING, _, _, HANDSHAKING, CONNECTED = range(6)
SA, AA = bytes.fromhex('020000000002'), bytes.fromhex('020000000001')


def prf(pmk, an, sn):
    data = min(AA, SA) + max(AA, SA) + min(an, sn) + max(an, sn)
    out = b''.join(hmac.new(pmk, b'Pairwise key expansion\0' + data + bytes([i]), hashlib.sha1).digest() for i in range(4))
    return out[:64]


class AP:
    """One authenticator with one station."""

    def __init__(self):
        self.pmk = os.urandom(32)
        self.sta = L.sta_new(self.pmk, SA, AA)
        self.ctr, self.an, self.ptk = 0, os.urandom(32), None
        self.gtk, self.gidx = os.urandom(16), 1

    def frame(self, info, nonce=bytes(32), kd=b'', kck=None, ctr=None):
        if ctr is None:
            self.ctr += 1
            ctr = self.ctr
        body = struct.pack('>BHHQ', 2, info, 16, ctr) + nonce + bytes(32) + bytes(16) + struct.pack('>H', len(kd)) + kd
        f = bytearray(struct.pack('>BBH', 2, 3, len(body)) + body)
        if kck:
            f[81:97] = hmac.new(kck, bytes(f), hashlib.sha1).digest()[:16]
        return bytes(f)

    def send(self, f, prot):
        L.sta_rx(self.sta, f, len(f), prot)
        out, enc = ctypes.create_string_buffer(600), ctypes.c_int()
        n = L.sta_tx(out, ctypes.byref(enc))
        self.events = L.sta_events().decode()
        self.enc = bool(enc.value)
        self.reply = out.raw[14:n] if n else None
        return self.reply

    def check(self, info, kck, ctr):
        r = self.reply
        assert r, 'station did not answer'
        assert struct.unpack('>H', r[5:7])[0] == info, r[5:7].hex()
        assert struct.unpack('>Q', r[9:17])[0] == ctr
        z = bytearray(r); z[81:97] = bytes(16)
        assert r[81:97] == hmac.new(kck, bytes(z), hashlib.sha1).digest()[:16], 'bad MIC in reply'

    def kde(self):
        k = b'\xdd\x16\x00\x0f\xac\x01' + bytes([self.gidx, 0]) + self.gtk
        k += b'\xdd'
        return k + bytes(-len(k) % 8)

    def m1(self, prot):
        self.send(self.frame(0x008a, self.an), prot)
        r = self.reply
        assert r, 'no M2'
        new = prf(self.pmk, self.an, r[17:49])
        self.check(0x030a if prot else 0x010a, new[:16], self.ctr)
        assert self.enc == bool(prot)
        return new

    def m3(self, ptk, prot):
        self.send(self.frame(0x13ca, self.an, aes_key_wrap(ptk[16:32], self.kde()), ptk[:16]), prot)

    def group(self, gtk=None, idx=None, ctr=None, kck=None, info=0x1382):
        if gtk: self.gtk, self.gidx = gtk, idx
        self.send(self.frame(info, kd=aes_key_wrap(self.ptk[16:32], self.kde()), kck=kck or self.ptk[:16], ctr=ctr), 1)

    def key(self, group):
        b = ctypes.create_string_buffer(16)
        L.sta_key(self.sta, group, b)
        return b.raw

    def get(self, w): return L.sta_get(self.sta, w)

    def connect(self):
        self.ptk = self.m1(0)
        self.m3(self.ptk, 0)
        self.check(0x030a, self.ptk[:16], self.ctr)
        assert not self.enc and self.events == 'PGT' and self.get(0) == CONNECTED
        assert self.key(0) == self.ptk[32:48] and self.key(1) == self.gtk
        return self


def group_rekey():
    ap = AP().connect()
    for i in range(6):
        ap.group(os.urandom(16), 2 if i % 2 == 0 else 1)
        ap.check(0x0302, ap.ptk[:16], ap.ctr)
        assert ap.enc and ap.events == 'gGT', ap.events
        assert ap.key(1) == ap.gtk and ap.get(1) == ap.gidx
        assert ap.reply[7:9] == b'\0\0' and ap.reply[17:49] == bytes(32)


def group_retransmission_does_not_reinstall():
    ap = AP().connect()
    ap.group(os.urandom(16), 2)
    ap.group()
    ap.check(0x0302, ap.ptk[:16], ap.ctr)
    assert ap.events == 'T'


def group_rejects_replay_and_forgery():
    ap = AP().connect()
    ap.group(os.urandom(16), 2)
    good = ap.key(1)
    ap.group(os.urandom(16), 1, ctr=ap.ctr); assert ap.reply is None
    ap.group(os.urandom(16), 1, ctr=1); assert ap.reply is None
    ap.group(os.urandom(16), 1, ctr=2**60, kck=bytes(16)); assert ap.reply is None
    ap.group(os.urandom(16), 1, info=0x0382); assert ap.reply is None
    assert ap.key(1) == good
    ap.group(os.urandom(16), 1); assert ap.reply and ap.key(1) == ap.gtk
    assert [ap.get(w) for w in (6, 7, 8, 9)] == [6, 2, 2, 2]


def group_during_connected_scan_and_awdl():
    ap = AP().connect()
    L.sta_state(ap.sta, SCANNING, CONNECTED, 1)
    ap.group(os.urandom(16), 2)
    ap.check(0x0302, ap.ptk[:16], ap.ctr)
    assert ap.get(3) == 1 and ap.get(4) == 1


def group_ignored_without_link():
    ap = AP().connect()
    for st, ret in ((IDLE, 0), (SCANNING, IDLE), (HANDSHAKING, 0)):
        L.sta_state(ap.sta, st, ret, 0)
        ap.group(os.urandom(16), 2)
        assert ap.reply is None


def group_install_failure_waits_for_retry():
    ap = AP().connect()
    L.sta_fail_group(1); ap.group(os.urandom(16), 2); assert ap.reply is None
    L.sta_fail_group(0); ap.group(); assert ap.reply and ap.key(1) == ap.gtk


def lost_m2_keeps_nonce():
    ap = AP()
    a = ap.m1(0); b = ap.m1(0)
    assert a == b
    ap.ptk = a; ap.m3(a, 0); assert ap.get(0) == CONNECTED


def lost_m4_is_repeated_without_reinstall():
    ap = AP().connect()
    pn = ap.get(2)
    ap.m3(ap.ptk, 0)
    ap.check(0x030a, ap.ptk[:16], ap.ctr)
    assert ap.events == 'T' and not ap.enc and ap.get(2) == pn
    ap.group(os.urandom(16), 2); assert ap.reply


def pairwise_rekey():
    ap = AP().connect()
    for _ in range(3):
        ap.an = os.urandom(32)
        new = ap.m1(1)
        assert ap.key(0) == ap.ptk[32:48]
        ap.gtk, ap.gidx = os.urandom(16), 3 - ap.gidx
        ap.m3(new, 1)
        ap.check(0x030a, new[:16], ap.ctr)
        assert ap.enc and ap.events == 'TFpPgG', ap.events
        ap.ptk = new
        assert ap.key(0) == new[32:48] and ap.get(2) == 0 and ap.get(5) == 0
        ap.group(os.urandom(16), 3 - ap.gidx); assert ap.reply


def spoofed_m1_is_ignored():
    ap = AP().connect()
    ap.send(ap.frame(0x008a, os.urandom(32)), 0)
    assert ap.reply is None
    ap.group(os.urandom(16), 2); assert ap.reply


def truncated_frames():
    ap = AP().connect()
    f = ap.frame(0x1382, kd=aes_key_wrap(ap.ptk[16:32], ap.kde()), kck=ap.ptk[:16])
    for n in range(len(f)):
        ap.send(f[:n], 1); assert ap.reply is None
    bad = bytearray(f); bad[97:99] = b'\xff\xff'
    ap.send(bytes(bad), 1); assert ap.reply is None


for t in (group_rekey, group_retransmission_does_not_reinstall, group_rejects_replay_and_forgery,
          group_during_connected_scan_and_awdl, group_ignored_without_link,
          group_install_failure_waits_for_retry, lost_m2_keeps_nonce,
          lost_m4_is_repeated_without_reinstall, pairwise_rekey, spoofed_m1_is_ignored, truncated_frames):
    t()
    print('PASS:', t.__name__)
