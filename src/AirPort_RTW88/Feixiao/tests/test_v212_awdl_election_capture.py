"""Replay an anonymized Apple MIF rejected by v17, then exercise peer TX.
RTW88_TEST_SOURCE_ROOT permits checking this regression against an older tree.
"""
from pathlib import Path
import os,re,subprocess,tempfile
root=Path(__file__).resolve().parents[1]
source=Path(os.environ.get('RTW88_TEST_SOURCE_ROOT',str(root)))
frame=bytes.fromhex((root/'tests/fixtures/awdl_mif_election_v2.hex').read_text())
main=r'''
#include "RTW88AWDLManager.hpp"
using namespace RTW88AWDL;
const uint8_t captured[]={CAPTURE};
mbuf_t packet(const uint8_t *mac){auto *p=new Packet;p->bytes.resize(80);memcpy(p->bytes.data(),mac,6);++mbufs;return p;}
int main(){
 std::vector<uint8_t> f(captured,captured+sizeof(captured));Action a;ParseFailure failure;
 assert(parseAction(f.data(),f.size(),a,&failure));
 const uint8_t sender[]={2,0,0,0,0,10},top[]={2,0,0,0,0,11};
 assert(a.electionValid&&!memcmp(a.master,top,6)&&!memcmp(a.syncAddress,top,6));
 assert(!memcmp(a.syncMaster,sender,6)&&a.subtype==3&&a.version&&a.deviceClass);
 size_t e=40;
 while(f[e]!=24)e+=3+le16(f.data()+e+1);
 const size_t en=3+le16(f.data()+e+1);
 auto invalid=f;invalid[e+3]|=1;assert(!parseAction(invalid.data(),invalid.size(),a));
 invalid=f;invalid[43+21]|=1;assert(!parseAction(invalid.data(),invalid.size(),a));
 invalid=f;invalid.insert(invalid.end(),f.begin()+e,f.begin()+e+en);assert(!parseAction(invalid.data(),invalid.size(),a));
 invalid=f;invalid.resize(e+en-1);assert(!parseAction(invalid.data(),invalid.size(),a));
 // TLV order cannot overwrite election-v2 with the sync address.
 auto reordered=f;reordered.erase(reordered.begin()+e,reordered.begin()+e+en);
 reordered.insert(reordered.begin()+40,f.begin()+e,f.begin()+e+en);
 assert(parseAction(reordered.data(),reordered.size(),a)&&!memcmp(a.master,top,6));
 auto legacy=f;legacy.erase(legacy.begin()+e,legacy.begin()+e+en);
 assert(parseAction(legacy.data(),legacy.size(),a)&&!a.electionValid&&!memcmp(a.master,sender,6));
 assert(parseAction(f.data(),f.size(),a));
 RTW88IEEE80211 hw;IOWorkLoop loop;IOService owner;IO80211VirtualInterface vif;RTW88AWDLManager m;
 assert(m.init(&hw,&loop,&owner,[](OSObject*,IOTimerEventSource*){}));m.resumeAfterPowerTransition();
 const uint8_t local[]={2,0,0,0,0,1};m.setLocalAddress(local);m.setVirtualInterface(4,&vif);
 Action own=a;memcpy(own.master,local,6);memcpy(own.syncAddress,local,6);own.height=0;own.masterCounter=0;own.masterMetric=60;
 uint8_t native[NativeFrameSize];size_t n=buildNativeAction(native,sizeof(native),local,own,0);
 assert(n&&m.setSyncFrameTemplate(native,n,false)==0);
 Action parsed;assert(parseAction(native,n,parsed));Clock clock;assert(clock.set(parsed,testNow));
 testNow+=4*1024;auto w=window(clock,parsed.sequence,testNow);stamp(f.data(),a,w,testNow,1);
 RTW88AWDLManager::PeerEvent ev;
 assert(m.observeAction(f.data(),f.size(),-40,149,0,false,&ev)&&ev.publish&&!memcmp(ev.mac,sender,6));
 assert(m.enqueueData(packet(sender)));assert(m.tick()&&hw.data==1);
 // Also retain a second peer with matching sync/election addresses.
 memcpy(f.data()+10,top,6);memcpy(f.data()+43+21,top,6);
 assert(m.observeAction(f.data(),f.size(),-40,149,0,false,&ev)&&ev.publish);
 assert(m.enqueueData(packet(sender)));assert(m.enqueueData(packet(top)));m.tick();m.tick();
 assert(hw.data==3);m.publishStats();assert(owner.props["AWDL_VALID_PEERS"]==2);
 assert(owner.props["AWDL_ELECTION_SYNC_MASTER_DIFFERENCES"]==1);
 assert(owner.props["AWDL_DATA_DEFER_NO_PEER"]==0);
 assert(owner.blobs["AWDL_VALID_PEER_MACS"].size()==12);
 m.reset();assert(allocations==0&&mbufs==0&&loop.attached==0);
}
'''.replace('CAPTURE',','.join(str(b) for b in frame))
with tempfile.TemporaryDirectory() as td:
 p=Path(td);(p/'stubs.hpp').write_text((root/'tests/fixtures/awdl_runtime_v16.hpp').read_text())
 for name in ['RTW88AWDLManager.cpp','RTW88AWDLManager.hpp']:
  s=(source/'src/kext'/name).read_text();s=re.sub(r'^#include <[^\n]+>\n','',s,flags=re.M).replace('#include "RTW88IEEE80211.hpp"','')
  (p/name).write_text('#include "stubs.hpp"\n'+s)
 (p/'test.cpp').write_text(main)
 sdk=subprocess.check_output(['xcrun','--show-sdk-path'],text=True).strip()
 subprocess.run(['xcrun','clang++','-std=c++17','-fsanitize='+os.environ.get('RTW88_TEST_SANITIZERS','address,undefined'),'-isysroot',sdk,'-isystem',sdk+'/usr/include/c++/v1','-I'+td,'-I'+str(source/'src/kext'),str(p/'RTW88AWDLManager.cpp'),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
print('PASS: captured MIF, election-v2 authority/order, no-election fallback, malformed fields/TLVs, two-peer publication and queued unicast')
