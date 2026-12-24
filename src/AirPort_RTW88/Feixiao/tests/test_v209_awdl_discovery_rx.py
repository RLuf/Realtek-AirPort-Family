"""Execute the production scheduler with radio/IOKit mocks under ASan/UBSan.
No hardware ACK or private IO80211 ABI is simulated by this test.
"""
from pathlib import Path
import os, re, subprocess, tempfile
root=Path(__file__).resolve().parents[1]
main=r'''
#include "RTW88AWDLManager.hpp"
using namespace RTW88AWDL;
mbuf_t packet(const uint8_t *mac){auto *p=new Packet;p->bytes.resize(80);memcpy(p->bytes.data(),mac,6);++mbufs;return p;}
int main(){
 for(bool native : {false,true}) {
  testNow=10000000;
  RTW88IEEE80211 hw;IOWorkLoop loop;IOService owner;IO80211VirtualInterface vif;
  RTW88AWDLManager m;
  assert(m.init(&hw,&loop,&owner,[](OSObject*,IOTimerEventSource*){}));
  m.resumeAfterPowerTransition();
  uint8_t local[]={2,1,2,3,4,5},peer[]={2,1,2,3,4,9},mc[]={0x33,0x33,0,0,0,0xfb};
  m.setLocalAddress(local);m.setVirtualInterface(4,&vif);
  Action a;a.awPeriod=16;a.afPeriod=110;a.commonLength=16;a.presence=4;
  a.sequence.count=16;a.sequence.stride=4;a.sequence.channel[0]=149;a.sequence.channel[8]=6;a.sequence.channel[9]=149;a.sequence.channel[10]=149;
  memcpy(a.master,local,6);memcpy(a.syncAddress,local,6);
  uint8_t frame[NativeFrameSize];size_t n=buildNativeAction(frame,sizeof(frame),local,a,0);
  assert(n&&m.setSyncFrameTemplate(frame,n,!native)==0);
  const uint64_t epoch=testNow;
  // Listen immediately, even during the TX guard and with no peer/output.
  assert(!m.tick());assert(hw.channel==149&&hw.off&&hw.actions==0);
  testNow=epoch+4*1024;assert(m.tick());assert(hw.actions>0);
  // The old code returned to STA after 16 TU: first-contact MIFs were lost.
  testNow=epoch+32*1024;assert(m.tick());assert(hw.channel==149&&hw.off);
  // Ring pressure must stop TX without cancelling the RX promise.
  hw.busy=true;unsigned sent=hw.actions;
  testNow=epoch+40*1024;assert(!m.tick());assert(hw.off&&hw.channel==149&&hw.actions==sent);
  hw.busy=false;
  testNow=epoch+63*1024;assert(!m.tick());assert(hw.off&&hw.channel==149);
  testNow=epoch+64*1024;assert(!m.tick());assert(hw.channel==hw.home&&!hw.off);
  // Next multicast rendezvous: queue drains in slot 10, not null slots.
  assert(m.enqueueData(packet(mc)));
  testNow=epoch+9*64*1024+4*1024;m.tick();assert(hw.data==0);
  testNow=epoch+10*64*1024+4*1024;m.tick();assert(hw.data==1);
  // Peer promotion and unicast work without depending on our outbound queue.
  memcpy(a.master,peer,6);memcpy(a.syncAddress,peer,6);a.masterMetric=100;
  n=buildNativeAction(frame,sizeof(frame),peer,a,3);
  Action parsed;assert(parseAction(frame,n,parsed));
  Clock c;assert(c.set(parsed,epoch));auto w=window(c,parsed.sequence,testNow);
  stamp(frame,parsed,w,testNow,1);
  RTW88AWDLManager::PeerEvent ev;
  assert(m.observeAction(frame,n,-40,149,0,false,&ev)&&ev.publish);
  m.confirmPeerPresence(peer,true);
  assert(m.enqueueData(packet(peer)));m.tick();assert(hw.data==2);
  // An unsupported next channel cannot strand STA on the previous AWDL channel.
  a.sequence.channel[0]=100;
  n=buildNativeAction(frame,sizeof(frame),local,a,0);
  assert(m.setSyncFrameTemplate(frame,n,true)==0);
  assert(!m.tick());assert(!hw.off&&hw.channel==hw.home);
  // Scanning cannot submit data; disabled teardown frees retained mbufs.
  hw.scan=true;assert(m.enqueueData(packet(peer)));sent=hw.data;
  testNow+=4000;m.tick();assert(hw.data==sent);
  m.setSyncEnabled(false);assert(mbufs==0);
  m.reset();assert(loop.attached==0&&allocations==0);
 }
}
'''
with tempfile.TemporaryDirectory() as td:
 p=Path(td)
 (p/'stubs.hpp').write_text((root/'tests/fixtures/awdl_runtime_v16.hpp').read_text())
 for name in ['RTW88AWDLManager.cpp','RTW88AWDLManager.hpp']:
  s=(root/'src/kext'/name).read_text()
  s=re.sub(r'^#include <[^\n]+>\n','',s,flags=re.M)
  s=s.replace('#include "RTW88IEEE80211.hpp"','')
  (p/name).write_text('#include "stubs.hpp"\n'+s)
 (p/'test.cpp').write_text(main)
 sdk=subprocess.check_output(['xcrun','--show-sdk-path'],text=True).strip()
 subprocess.run(['xcrun','clang++','-std=c++17','-fsanitize='+os.environ.get('RTW88_TEST_SANITIZERS','address,undefined'),'-isysroot',sdk,'-isystem',sdk+'/usr/include/c++/v1','-I'+td,'-I'+str(root/'src/kext'),str(p/'RTW88AWDLManager.cpp'),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
print('PASS: discovery RX, Apple/native schedules, TX guards, ring pressure, null slots, multicast, peer promotion, unicast, scan and teardown')
