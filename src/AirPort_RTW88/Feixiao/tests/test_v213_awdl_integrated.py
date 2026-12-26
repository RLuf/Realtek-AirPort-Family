"""Execute the production scheduler with radio/IOKit mocks under ASan/UBSan.
No hardware ACK or private IO80211 ABI is simulated by this test.
"""
from pathlib import Path
import os, re, subprocess, tempfile
root=Path(__file__).resolve().parents[1]
main=r'''
#include "stubs.hpp"
#define private public
#include "RTW88AWDLManager.hpp"
#undef private
using namespace RTW88AWDL;
mbuf_t packet(const uint8_t *mac){auto*p=new Packet;p->bytes.resize(80);memcpy(p->bytes.data(),mac,6);++mbufs;return p;}
int main(){
 Clock guard;Action invalid;assert(!guard.set(invalid,testNow));
 invalid.awPeriod=16;invalid.presence=3;assert(!guard.set(invalid,testNow));
 invalid.presence=4;invalid.countdown=65;assert(!guard.set(invalid,testNow));
 RTW88IEEE80211 hw;IOWorkLoop loop;IOService owner;IO80211VirtualInterface vif;RTW88AWDLManager m;
 assert(m.init(&hw,&loop,&owner,[](OSObject*,IOTimerEventSource*){}));m.resumeAfterPowerTransition();
 uint8_t local[]={2,0,0,0,0,1},one[]={2,0,0,0,0,10},two[]={2,0,0,0,0,11},mc[]={0x33,0x33,0,0,0,0xfb};
 m.setLocalAddress(local);m.setVirtualInterface(4,&vif);
 Action a;a.awPeriod=16;a.afPeriod=110;a.presence=4;a.commonLength=16;
 a.sequence.count=16;a.sequence.stride=4;a.sequence.channel[0]=149;a.sequence.channel[10]=149;
 memcpy(a.master,local,6);memcpy(a.syncAddress,local,6);a.masterMetric=60;
 uint8_t f[NativeFrameSize];size_t n=buildNativeAction(f,sizeof(f),local,a,0);
 assert(m.setSyncFrameTemplate(f,n,false)==0);
 const auto clock=m._clock;
 auto receive=[&](const uint8_t*mac,Action x,uint8_t subtype){
  size_t size=buildNativeAction(f,sizeof(f),mac,x,subtype);assert(size);
  Action parsed;assert(parseAction(f,size,parsed));Clock c=clock;c.periodTU=x.awPeriod;c.presence=x.presence;
  stamp(f,parsed,window(c,x.sequence,testNow),testNow,1);
  return m.observeAction(f,size,-40,149);
 };
 Action b=a;memcpy(b.master,one,6);memcpy(b.syncAddress,one,6);b.masterMetric=100;
 testNow+=4*1024;
 // PSF creates a candidate but cannot elect it before valid MIF/version.
 assert(!receive(one,b,0));assert(!m._syncPeerSequenceActive);
 assert(receive(one,b,3));assert(!memcmp(m._syncPeerMac,one,6));
 Action c=b;memcpy(c.master,two,6);memcpy(c.syncAddress,two,6);c.masterMetric=200;
 c.awPeriod=32;c.presence=8;c.sequence.stride=8;c.sequence.channel[0]=100;
 assert(receive(two,c,3));assert(!memcmp(m._syncPeerMac,one,6));
 assert(m._clock.presence==4&&m._action.sequence.stride==4&&m._action.awPeriod==16);
 c.awPeriod=16;c.presence=4;c.sequence.stride=4;c.sequence.channel[0]=149;
 assert(receive(two,c,3));assert(!memcmp(m._syncPeerMac,two,6));
 // A lower metric from the current master must select the retained better peer.
 c.masterMetric=80;assert(receive(two,c,3));assert(!memcmp(m._syncPeerMac,one,6));
 c.masterMetric=300;memcpy(c.syncAddress,local,6);assert(receive(two,c,3));
 assert(!memcmp(m._syncPeerMac,one,6)); // cycle excluded
 assert(m.enqueueData(packet(one)));assert(m.enqueueData(packet(mc)));m.tick();m.tick();assert(hw.data==2);
 // Keep peer two alive; after one expires, use the live candidate immediately.
 testNow+=2500000;c.masterMetric=90;memcpy(c.syncAddress,two,6);assert(receive(two,c,3));
 testNow+=600000;m.tick();assert(!memcmp(m._syncPeerMac,two,6));
 testNow+=3100000;m.tick();assert(!m._syncPeerSequenceActive&&m._clock.presence==4);
 // A late Apple BPF action replaces the native fallback atomically.
 n=buildNativeAction(f,sizeof(f),local,a,3);
 auto *action=new Packet;action->bytes.assign(f,f+n);++mbufs;assert(m.enqueueActionFrame(action));
 assert(!m._nativeSchedule);
 auto oldClock=m._clock;auto oldAction=m._action;
 m.setPresenceMode(8);m.setSyncParams(32,32,0,110);
 apple80211_awdl_sync_channel_sequence seq={};seq.length=16;seq.step_count=7;seq.seqs[0].flags=6;
 assert(m.setSyncChannelSequence(&seq,sizeof(seq))==0);
 assert(m._clock.periodTU==oldClock.periodTU&&m._clock.presence==oldClock.presence);
 assert(m._action.presence==oldAction.presence&&!memcmp(m._action.sequence.channel,oldAction.sequence.channel,16));
 testNow+=4*1024;m.tick();Action emitted;assert(parseAction(hw.last.data(),hw.last.size(),emitted));
 assert(emitted.presence==m._clock.presence&&emitted.awPeriod==m._clock.periodTU);
 // A delayed management submission may cross the EAW boundary. No data
 // may follow it using the stale timestamp from the beginning of tick().
 n=buildNativeAction(f,sizeof(f),local,a,3);assert(m.setSyncFrameTemplate(f,n,true)==0);
 assert(m.enqueueData(packet(mc)));unsigned before=hw.data;
 hw.actionDelayUS=64*1024;testNow+=4*1024;m.tick();assert(hw.data==before);hw.actionDelayUS=0;
 hw.scan=true;assert(m.enqueueData(packet(mc)));unsigned tx=hw.data;m.tick();assert(hw.data==tx);hw.scan=false;
 m.suspendForPowerTransition();assert(mbufs==0);m.resumeAfterPowerTransition();
 m.reset();assert(mbufs==0&&allocations==0&&loop.attached==0);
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
print('PASS: integrated election, invalid peer, unsupported schedule, metric change, cycle, expiry, unicast/multicast, late Apple takeover, staged controls, scan, suspend and ownership')
