"""Execute the real KPI filter and capture function; count ownership on every path."""
from pathlib import Path
import subprocess,tempfile,os
root=Path(__file__).resolve().parents[1]
s=(root/'src/kext/AirportRTW88AWDL.cpp').read_text()
filter=s[s.index('static errno_t rtw88AWDLOutputFilter'):s.index('static void rtw88AWDLFilterDetached')]
handler=s[s.index('bool AirportRTW88::handleAWDLOutput'):s.index('static const char *rtw88VifRoleName')]
pre=r'''
#include <cassert>
#include <cstdint>
#include <cstddef>
#include <cstring>
using errno_t=int;using protocol_family_t=int;using ifnet_t=void*;
constexpr int EJUSTRETURN=-2,PF_INET=2,PF_INET6=30,MBUF_DONTWAIT=0;
struct Packet{size_t n=80;bool finalized=false;};using mbuf_t=Packet*;
int live=0,freed=0,finalized=0,tapped=0;bool failDup=false;size_t header=14;
mbuf_t packet(size_t n=80){++live;auto*p=new Packet;p->n=n;return p;}
void mbuf_freem(mbuf_t p){assert(p);--live;++freed;delete p;}
size_t mbuf_pkthdr_len(mbuf_t p){return p->n;}
size_t ifnet_hdrlen(ifnet_t){return header;}
int mbuf_dup(mbuf_t p,int,mbuf_t*out){if(failDup)return 1;*out=packet(p->n);return 0;}
void mbuf_pkthdr_setlen(mbuf_t p,size_t n){p->n=n;}
void mbuf_outbound_finalize(mbuf_t p,uint32_t,size_t n){assert(n==14);p->finalized=true;++finalized;}
constexpr int DLT_EN10MB=1;
void bpf_tap_out(ifnet_t iface,int dlt,mbuf_t p,void*h,size_t n){assert(iface&&dlt==DLT_EN10MB&&p->finalized&&!h&&!n);++tapped;}
struct Manager{bool ready=true,full=false;int queued=0;bool scheduleReady(){return ready;}
 bool enqueueData(mbuf_t p){assert(p->finalized);bool ok=!full;if(ok)++queued;mbuf_freem(p);return ok;}};
struct AirportRTW88{int _shutdown=0;Manager *_awdlManager=nullptr;unsigned _awdlOutputFilterSeen=0,_awdlOutputFilterDropped=0,_awdlOutputFilterCaptured=0;
 void setProperty(const char*,uint64_t,unsigned){}
 bool handleAWDLOutput(ifnet_t,protocol_family_t,mbuf_t);
};
'''
main=r'''
int main(){
 Manager mgr;AirportRTW88 c;c._awdlManager=&mgr;int token;void*iface=&token;
 for(int pf:{PF_INET,PF_INET6}){
  for(int i=0;i<1024;i++){auto*p=packet();assert(rtw88AWDLOutputFilter(&c,iface,pf,&p)==EJUSTRETURN);assert(!p&&live==0);}
 }
 assert(mgr.queued==2048&&finalized==2048&&tapped==2048);
 mgr.full=true;auto*p=packet();assert(rtw88AWDLOutputFilter(&c,iface,PF_INET6,&p)==EJUSTRETURN&&!p&&live==0);mgr.full=false;
 // A failed capture preserves original ownership for the IO80211 fallback.
 failDup=true;p=packet();assert(rtw88AWDLOutputFilter(&c,iface,PF_INET6,&p)==0&&p&&live==1);mbuf_freem(p);failDup=false;
 mgr.ready=false;p=packet();assert(rtw88AWDLOutputFilter(&c,iface,PF_INET6,&p)==0&&live==1);mbuf_freem(p);mgr.ready=true;
 c._shutdown=1;p=packet();assert(rtw88AWDLOutputFilter(&c,iface,PF_INET6,&p)==0&&live==1);mbuf_freem(p);c._shutdown=0;
 p=packet(10);assert(rtw88AWDLOutputFilter(&c,iface,PF_INET6,&p)==0&&live==1);mbuf_freem(p);
 assert(!live&&c._awdlOutputFilterCaptured==2048&&c._awdlOutputFilterDropped==3);
}
'''
with tempfile.TemporaryDirectory() as td:
 p=Path(td);(p/'test.cpp').write_text('#include <initializer_list>\n'+pre+filter+handler+main)
 sdk=subprocess.check_output(['xcrun','--show-sdk-path'],text=True).strip()
 subprocess.run(['xcrun','clang++','-std=c++17','-fsanitize='+os.environ.get('RTW88_TEST_SANITIZERS','address,undefined'),'-isysroot',sdk,'-isystem',sdk+'/usr/include/c++/v1',str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
print('PASS: 2048 single-owner captures, IPv4/IPv6 checksum finalization, queue full, allocation failure, disabled schedule, shutdown, short frame')
