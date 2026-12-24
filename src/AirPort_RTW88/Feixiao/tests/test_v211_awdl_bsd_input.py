"""Run the production Ethernet-to-DLIL handoff against a strict mbuf model.
The mock IPv6 input requires L3 at mbuf_data, L2 in pkthdr.header, and models
consumption on both successful and failed KPI calls. No kernel ABI simulation.
"""
from pathlib import Path
import os,subprocess,tempfile
root=Path(__file__).resolve().parents[1]
s=(root/'src/kext/AirportRTW88.cpp').read_text()
a=s.index('static errno_t rtw88InputAWDLEthernet(');b=s.index('\nvoid AirportRTW88::injectRxAWDLFrame',a)
function=s[a:b]
pre=r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <vector>
#include <cerrno>
using errno_t=int;using ifnet_t=void*;
struct Packet {std::vector<uint8_t> storage;size_t offset=0,first=0,total=0;void *header=nullptr; ifnet_t iface=nullptr;};
using mbuf_t=Packet*;
struct ifnet_stat_increment_param {uint32_t packets_in=0,bytes_in=0,errors_in=0;};
constexpr int DLT_EN10MB=1;
int tapped=0;
void bpf_tap_in(ifnet_t iface,int dlt,mbuf_t m,void*header,size_t n){
 assert(iface&&dlt==DLT_EN10MB&&m&&m->offset==0&&m->total==m->storage.size()&&!header&&!n);++tapped;
}
int live=0,freed=0,delivered=0,pullups=0,inputCalls=0;
bool failPullup=false,failSetdata=false,failInput=false;
std::vector<uint8_t> expected;
size_t mbuf_pkthdr_len(mbuf_t m){return m->total;}
size_t mbuf_len(mbuf_t m){return m->first;}
void *mbuf_data(mbuf_t m){return m->storage.data()+m->offset;}
void mbuf_freem(mbuf_t m){assert(m&&live>0);--live;++freed;delete m;}
void mbuf_pkthdr_setheader(mbuf_t m,void *p){m->header=p;}
void mbuf_pkthdr_setlen(mbuf_t m,size_t n){m->total=n;}
void mbuf_pkthdr_setrcvif(mbuf_t m,ifnet_t i){m->iface=i;}
int mbuf_pullup(mbuf_t *m,size_t n){
 ++pullups;
 if(failPullup){mbuf_freem(*m);*m=nullptr;return ENOMEM;}
 assert(n<=(*m)->total);
 // Replace the head to catch use of the original header pointer after pullup.
 auto *replacement=new Packet(**m);++live;replacement->first=n;
 mbuf_freem(*m);*m=replacement;return 0;
}
int mbuf_setdata(mbuf_t m,void *p,size_t n){
 if(failSetdata)return EINVAL;
 const auto offset=static_cast<uint8_t*>(p)-m->storage.data();
 assert(offset>=0&&size_t(offset)+n<=m->storage.size());
 m->offset=offset;m->first=n;return 0;
}
int ifnet_input(ifnet_t iface,mbuf_t m,const ifnet_stat_increment_param *stats){
 ++inputCalls;
 assert(iface==m->iface&&m->header==m->storage.data());
 const auto *eh=static_cast<const uint8_t*>(m->header);
 assert(eh[12]==0x86&&eh[13]==0xdd);
 assert(m->total==expected.size()-14&&m->offset==14);
 assert(m->first>=40&&m->first<=m->total);
 const auto *ip=static_cast<const uint8_t*>(mbuf_data(m));
 assert((ip[0]>>4)==6); // v16 wrongly presented Ethernet's 0x33/0x02 here.
 assert(!memcmp(ip,expected.data()+14,m->total));
 assert(stats&&stats->packets_in==1&&stats->bytes_in==expected.size());
 if(!failInput)++delivered;
 mbuf_freem(m);return failInput?ENXIO:0;
}
mbuf_t packet(size_t first,size_t total=102){
 auto *m=new Packet;++live;m->storage.resize(total);m->first=first;m->total=total;
 if(total>=54){
  m->storage[0]=0x33;m->storage[1]=0x33;m->storage[5]=0xfb;
  m->storage[6]=2;m->storage[12]=0x86;m->storage[13]=0xdd;
  m->storage[14]=0x60;m->storage[20]=17;m->storage[21]=255;
  for(size_t i=54;i<total;i++)m->storage[i]=uint8_t(i);
 }
 expected=m->storage;return m;
}
'''
test=r'''
int main(){
 int interfaceToken=1;void *iface=&interfaceToken;
 // Contiguous and every split of the Ethernet + IPv6 header, including a
 // zero-length first mbuf. Exercise both multicast and unicast destinations.
 for(unsigned unicast=0;unicast<2;unicast++)for(size_t split=0;split<=102;split++){
  auto *m=packet(split);
  if(unicast){m->storage[0]=2;expected=m->storage;}
  int oldPullups=pullups;
  assert(rtw88InputAWDLEthernet(iface,m)==0&&live==0);
  assert(pullups-oldPullups==(split<54?1:0));
 }
 assert(delivered==206&&tapped==206);
 int oldCalls=inputCalls;
 for(size_t size=0;size<=14;size++)assert(rtw88InputAWDLEthernet(iface,packet(size,size))==EMSGSIZE&&live==0);
 assert(rtw88InputAWDLEthernet(iface,packet(4097,4097))==EMSGSIZE&&live==0);
 assert(rtw88InputAWDLEthernet(nullptr,packet(102))==EINVAL&&live==0);
 assert(rtw88InputAWDLEthernet(iface,nullptr)==EINVAL);
 failPullup=true;assert(rtw88InputAWDLEthernet(iface,packet(1))==ENOMEM&&live==0);failPullup=false;
 failSetdata=true;assert(rtw88InputAWDLEthernet(iface,packet(102))==EINVAL&&live==0);failSetdata=false;
 assert(inputCalls==oldCalls);
 failInput=true;assert(rtw88InputAWDLEthernet(iface,packet(102))==ENXIO&&live==0);
 assert(delivered==206&&inputCalls==oldCalls+1);
}
'''
with tempfile.TemporaryDirectory() as td:
 p=Path(td);(p/'test.cpp').write_text(pre+function+test)
 sdk=subprocess.check_output(['xcrun','--show-sdk-path'],text=True).strip()
 subprocess.run(['xcrun','clang++','-std=c++17','-fsanitize='+os.environ.get('RTW88_TEST_SANITIZERS','address,undefined'),'-isysroot',sdk,'-isystem',sdk+'/usr/include/c++/v1',str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
print('PASS: 206 L2/L3 handoffs, split headers, multicast/unicast, input statistics, malformed lengths, allocation and KPI failures, packet ownership')
