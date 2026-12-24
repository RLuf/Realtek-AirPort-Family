"""Exercise production AP capability negotiation for the three PCI chip families."""
from pathlib import Path
import subprocess, tempfile, os, plistlib
root=Path(__file__).resolve().parents[1]
main=r'''
#include <cassert>
#include <vector>
#include "RTW88PeerCapabilities.hpp"
struct HT{uint16_t cap=0;bool ht_supported=false;uint8_t ampdu_factor=0,ampdu_density=0;
 struct{uint8_t rx_mask[10]={};uint16_t rx_highest=0;uint32_t tx_params=0;}mcs;};
struct VHT{bool vht_supported=false;uint32_t cap=0;
 struct{uint32_t rx_mcs_map=0xffff;uint16_t rx_highest=0;uint32_t tx_mcs_map=0xffff;uint16_t tx_highest=0;}vht_mcs;};
struct Rate{unsigned bitrate;};
struct Band{unsigned band=1,n_bitrates=8;Rate bitrates[8]={{60},{90},{120},{180},{240},{360},{480},{540}};HT ht_cap;VHT vht_cap;};
struct Link{uint32_t supp_rates[2]={};HT ht_cap;VHT vht_cap;};
using namespace RTW88Peer;
void put(std::vector<uint8_t>&v,unsigned o,uint16_t x){v[o]=x;v[o+1]=x>>8;}
int main(){
 for(unsigned a=0;a<4;++a)for(unsigned b=0;b<4;++b)for(unsigned stream=0;stream<8;++stream){
  uint16_t x=uint16_t((0xffff&~(3<<(stream*2)))|(a<<(stream*2)));
  uint16_t y=uint16_t((0xffff&~(3<<(stream*2)))|(b<<(stream*2)));
  assert(((intersectVHT(x,y)>>(stream*2))&3)==((a==3||b==3)?3:(a<b?a:b)));
 }
 // 8822BE and 8822CE: 2SS; 8821CE: 1SS. These are simulated capabilities.
 for(unsigned nss:{2U,2U,1U})for(unsigned peerNSS:{1U,2U,3U})for(unsigned width:{20U,40U,80U}){
  Band band;band.ht_cap.ht_supported=true;band.ht_cap.cap=0xffff;
  for(unsigned i=0;i<nss;++i)band.ht_cap.mcs.rx_mask[i]=0xff;
  band.vht_cap.vht_supported=true;band.vht_cap.cap=0xffffffff;
  uint16_t localMap=0xffff;for(unsigned i=0;i<nss;++i)localMap=uint16_t((localMap&~(3<<(i*2)))|(2<<(i*2)));
  band.vht_cap.vht_mcs.tx_mcs_map=band.vht_cap.vht_mcs.rx_mcs_map=localMap;
  std::vector<uint8_t> ies={1,2,0x8c,0x98,45,26};ies.resize(32);
  put(ies,6,0xffff);ies[8]=0x1b;for(unsigned i=0;i<peerNSS;++i)ies[9+i]=0xff;
  ies.push_back(191);ies.push_back(12);ies.resize(46);
  put(ies,34,0xffff);put(ies,36,0xffff);
  uint16_t peerMap=0xffff;for(unsigned i=0;i<peerNSS;++i)peerMap=uint16_t((peerMap&~(3<<(i*2)))|(1<<(i*2)));
  put(ies,38,peerMap);put(ies,42,peerMap);
  const uint8_t wmm[]={221,7,0,0x50,0xf2,2,0,1,0};ies.insert(ies.end(),wmm,wmm+sizeof(wmm));
  IEs peer;assert(parse(ies.data(),ies.size(),peer)&&peer.wmm);
  Link link;apply(band,link,peer,true,width,true);
  assert(link.supp_rates[1]==5); // 6 and 12 Mbps; do not invent other AP rates
  assert(link.ht_cap.ht_supported&&link.vht_cap.vht_supported);
  for(unsigned i=0;i<10;++i)assert(link.ht_cap.mcs.rx_mask[i]==(i<nss&&i<peerNSS?255:0));
  assert(link.vht_cap.vht_mcs.rx_mcs_map==intersectVHT(peerMap,localMap));
  if(width==20)assert(!(link.ht_cap.cap&0x1042));
  apply(band,link,peer,false,width,true);assert(!link.ht_cap.ht_supported&&!link.vht_cap.vht_supported);
  apply(band,link,peer,true,width,false);assert(link.ht_cap.ht_supported&&!link.vht_cap.vht_supported);
  IEs legacy;assert(parse(ies.data(),4,legacy));apply(band,link,legacy,true,width,true);
  assert(!link.ht_cap.ht_supported&&!link.vht_cap.vht_supported);
  // Missing/short/duplicate IEs cannot retain pointers to previous data.
  auto malformed=ies;malformed[5]=25;assert(!parse(malformed.data(),malformed.size(),peer));
  malformed=ies;malformed.insert(malformed.end(),ies.begin()+4,ies.begin()+32);assert(!parse(malformed.data(),malformed.size(),peer));
  for(unsigned len:{1U,3U,5U,31U,33U,45U,54U})assert(!parse(ies.data(),len,peer));
 }
 IEs p;assert(parse(nullptr,0,p)&&!p.ht&&!p.vht);assert(!parse(nullptr,1,p));
}
'''
with tempfile.TemporaryDirectory() as td:
 p=Path(td);(p/'test.cpp').write_text(main)
 sdk=subprocess.check_output(['xcrun','--show-sdk-path'],text=True).strip()
 subprocess.run(['xcrun','clang++','-std=c++17','-fsanitize='+os.environ.get('RTW88_TEST_SANITIZERS','address,undefined'),'-isysroot',sdk,'-isystem',sdk+'/usr/include/c++/v1','-I'+str(root/'src/kext'),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
source=(root/'src/kext/RTW88IEEE80211.cpp').read_text()
assert 'RTW88Peer::apply(*sband, _sta->deflink' in source
assert '_sta->deflink.ht_cap = sband->ht_cap' not in source
info=plistlib.loads((root/'AirPort_RTW88.kext/Contents/Info.plist').read_bytes())
for name in ['AirPort_RTW88_8822BE','AirPort_RTW88_8822CE','AirPort_RTW88_8821CE']:
 assert name in info['IOKitPersonalities']
print('PASS: three chip profiles, 1/2/3SS APs, 20/40/80 MHz, HT/VHT/legacy, cipher gate, MCS enums, WMM and malformed IEs; all three PCI personalities retained')
