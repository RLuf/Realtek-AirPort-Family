
#pragma once
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <cassert>
#include <vector>
#include <map>
#include <string>
using UInt=unsigned;using IOReturn=int;
constexpr int kIOReturnSuccess=0,kIOReturnBadArgument=1,kIOReturnNoMemory=2,kIOReturnNotReady=3,kIOReturnNoSpace=4,kIOReturnBusy=5,kIOReturnUnsupported=6;
constexpr unsigned APPLE80211_VIF_AWDL=4,APPLE80211_VIF_P2P_DEVICE=1,APPLE80211_VIF_P2P_GO=3;
constexpr bool kOSBooleanTrue=true,kOSBooleanFalse=false;
inline int allocations=0,mbufs=0;
inline void*IOMalloc(size_t n){void*p=malloc(n);if(p)++allocations;return p;}
inline void IOFree(void*p,size_t){if(p){--allocations;free(p);}}
inline void IOLog(const char*,...){}
struct OSObject{};
struct IOService:OSObject{
 std::map<std::string,uint64_t> props;
 std::map<std::string,std::string> strings;
 std::map<std::string,std::vector<uint8_t>> blobs;
 void setProperty(const char*k,uint64_t v,unsigned=0){props[k]=v;}
 void setProperty(const char*k,const char*v){strings[k]=v;}
 void setProperty(const char*k,void*v,unsigned n){const auto*p=static_cast<const uint8_t*>(v);blobs[k]=std::vector<uint8_t>(p,p+n);}
};
struct IOTimerEventSource{
 using Action=void(*)(OSObject*,IOTimerEventSource*);
 unsigned delay=0;bool cancelled=false;
 static IOTimerEventSource*timerEventSource(OSObject*,Action){return new IOTimerEventSource;}
 void setTimeoutMS(unsigned d){delay=d;cancelled=false;}
 void cancelTimeout(){cancelled=true;}
 void release(){delete this;}
};
struct IOWorkLoop {
 using Action=IOReturn(*)(OSObject*,void*,void*,void*,void*);
 int attached=0;
 void retain(){}
 void release(){}
 IOReturn addEventSource(IOTimerEventSource*){++attached;return 0;}
 void removeEventSource(IOTimerEventSource*){--attached;}
 IOReturn runAction(Action a,OSObject*o,void*p){return a(o,p,nullptr,nullptr,nullptr);}
};
struct IO80211VirtualInterface{};
struct Packet {std::vector<uint8_t> bytes;};using mbuf_t=Packet*;
inline size_t mbuf_pkthdr_len(mbuf_t p){return p->bytes.size();}
inline int mbuf_copydata(mbuf_t p,size_t o,size_t n,void*out){if(o+n>p->bytes.size())return 1;memcpy(out,p->bytes.data()+o,n);return 0;}
inline void mbuf_freem(mbuf_t p){assert(p);--mbufs;delete p;}
inline uint64_t testNow=10000000;
inline uint64_t mach_absolute_time(){return testNow*1000;}
inline void absolutetime_to_nanoseconds(uint64_t t,uint64_t*out){*out=t;}

struct RTW88IEEE80211{
 void setAWDLAddress(const uint8_t*){}
 bool powered=true,busy=false,scan=false,off=false,associated=true;
 uint16_t channel=1,desired=0,home=1;
 unsigned actions=0,data=0,restores=0;
 uint64_t actionDelayUS=0;
 std::vector<uint8_t> last;
 IOReturn setAWDLChannel(uint16_t c){desired=c;if(!supportsAWDLChannel(c))return kIOReturnUnsupported;if(!powered)return kIOReturnNotReady;if(scan)return kIOReturnBusy;channel=c;off=associated&&c!=home;return 0;}
 bool canTransmitAWDL()const{return powered&&!busy&&!scan&&channel&&channel==desired;}
 bool staAssociatedForAWDL()const{return associated;}
 uint16_t infrastructureChannel()const{return home;}
 bool staTxBlockedByAWDL()const{return off;}
 void restoreSTAChannelAfterAWDL(){channel=home;off=false;++restores;}
 bool supportsAWDLChannel(uint16_t c)const{return c==6||c==44||c==149;}
 uint16_t preferredAWDLSocialChannel()const{return 149;}
 int awdlRXPort()const{return 1;}
 int awdlRXPortResult()const{return 0;}
 uint32_t awdlTxUnicastSubmitted()const{return 0;}
 uint32_t awdlTxMulticastSubmitted()const{return 0;}
 uint32_t awdlTxStatusRequested()const{return 0;}
 uint32_t awdlTxStatusCompleted()const{return 0;}
 uint32_t awdlTxStatusPending()const{return 0;}
 uint32_t awdlTxStatusAcked()const{return 0;}
 uint32_t awdlTxStatusNoAck()const{return 0;}
 bool awdlTxLastAcked()const{return false;}
 void copyAWDLTxLastDestination(uint8_t *p)const{memset(p,0,6);}
 void publishTxReportDiagnostics(IOService*){}
 bool txRawManagementFrame(const uint8_t*p,uint32_t n){assert(canTransmitAWDL());++actions;last.assign(p,p+n);testNow+=actionDelayUS;return true;}
 bool txAWDLDataFrame(mbuf_t p){assert(canTransmitAWDL());++data;mbuf_freem(p);return true;}
};

struct apple80211_channel_sequence { uint16_t flags; uint8_t pad; } __attribute__((packed));
struct apple80211_awdl_sync_channel_sequence {
 uint32_t version; uint8_t pad1,length,encoding,step_count,duplicate_count,fill_channel,pad2[6];
 apple80211_channel_sequence seqs[128];
} __attribute__((packed));
