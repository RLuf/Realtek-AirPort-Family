#!/usr/bin/env python3
"""The interrupt source is enabled before the chip starts, at load and on wake.

Runs the real restoreAfterSystemWake() and handleInterrupt() against a chip
that interrupts while it is being powered on, and checks the start path.
"""
from pathlib import Path
import subprocess, tempfile

root = Path(__file__).resolve().parents[1]
a = (root / 'src/kext/AirportRTW88.cpp').read_text()
i = (root / 'src/kext/RTW88IEEE80211.cpp').read_text()


def method(text, signature):
    start = text.index(signature)
    end = text.index('{', start) + 1
    depth = 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]


code = r'''
#include <cassert>
#include <cstdint>
using IOReturn=int; using UInt16=uint16_t; using resource_size_t=uint64_t;
constexpr int kIOReturnSuccess=0,kIOReturnBusy=1,kIOReturnNotReady=2,kIOPCIConfigCommand=4;
constexpr int kIONetworkLinkValid=1,kIONetworkLinkNoNetworkChange=2,APPLE80211_M_POWER_CHANGED=1;
static const bool kOSBooleanTrue=true;
void IOLog(const char*,...){}
bool preemption_enabled(){return true;}
struct IOBasicOutputQueue{static constexpr int kServiceAsync=1;};
struct IOOutputQueue{void service(int){}};
struct IOInterruptEventSource{bool on=false;void enable(){on=true;}void disable(){on=false;}};
struct PCI{bool bm=false;void setMemoryEnable(bool){}void setBusMasterEnable(bool v){bm=v;}UInt16 configRead16(int){return 6;}};
struct Map{uint64_t getLength(){return 1;}};
struct Compat{resource_size_t resource[6];resource_size_t resource_len[6];};
struct Netif{void postMessage(int){}};
struct AWDL{void resumeAfterPowerTransition(){}void scheduleDiscovery(){}};
static int served;
void rtw88_trigger_interrupt(){++served;}
struct AirportRTW88;
struct Backend{AirportRTW88*d;int result=0;int cmdPowerOn();};
struct AirportRTW88{
 bool _pmTransition=false,_dmaStopped=true,_pmRadioWasPowered=true,_pmAWDLSyncWasEnabled=false;
 bool _scanCacheBootstrapAttempted=false,_txStalled=true;unsigned _pmWakeCount=0;int _pmLastWakeResult=0;
 PCI*_pciDev;Backend*_ieee80211;Map*_mmioMap;void*_mmioBase;Compat*_compatPciDev=nullptr;
 IOInterruptEventSource*_intrSrc;AWDL*_awdlManager=nullptr;Netif*_netif=nullptr;
 template<class...T>void setProperty(T...){}
 void drainPendingFree(){} void setLinkStatus(int){} IOOutputQueue*getOutputQueue(){return nullptr;}
 IOReturn restoreAfterSystemWake(); void handleInterrupt(IOInterruptEventSource*,int);
};
int Backend::cmdPowerOn(){ if(d->_intrSrc->on) d->handleInterrupt(d->_intrSrc,1); return result; }
''' + method(a, 'IOReturn AirportRTW88::restoreAfterSystemWake()') \
    + method(a, 'void AirportRTW88::handleInterrupt(') + r'''
int main(){
 PCI pci;Map map;IOInterruptEventSource irq;Backend b;AirportRTW88 d;int base=0;
 b.d=&d;d._pciDev=&pci;d._mmioMap=&map;d._mmioBase=&base;d._intrSrc=&irq;d._ieee80211=&b;
 assert(d.restoreAfterSystemWake()==0);
 assert(served==1);
 assert(irq.on&&!d._dmaStopped&&!d._pmTransition&&pci.bm);
 b.result=3;d._dmaStopped=true;irq.disable();
 assert(d.restoreAfterSystemWake()==3);
 assert(!irq.on&&d._dmaStopped&&!pci.bm);
 int before=served;d.handleInterrupt(&irq,1);assert(served==before);
}
'''
with tempfile.TemporaryDirectory() as t:
    p = Path(t)
    (p / 'test.cpp').write_text(code)
    subprocess.run(['c++', '-std=c++17', str(p / 'test.cpp'), '-o', str(p / 'test')], check=True)
    subprocess.run([str(p / 'test')], check=True)

start = method(i, 'IOReturn RTW88IEEE80211::start()')
assert start.index('rtw_pci_probe(') < start.index('interruptHandlerReady()') < start.index('_hw->ops->start(_hw)')
assert 'enable()' in method(a, 'void AirportRTW88::interruptHandlerReady()')
print('PASS: interrupt source enabled before the chip starts, at load and on wake')
