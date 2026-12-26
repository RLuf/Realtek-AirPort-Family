#!/usr/bin/env python3
"""AP_IE_LIST answers in the host layout with every element the AP advertises.

Runs the real copyHostAPIEList() and checks that the ioctl entry routes to it.
"""
from pathlib import Path
import subprocess, tempfile

root = Path(__file__).resolve().parents[1]
a = (root / 'src/kext/AirportRTW88.cpp').read_text()


def block(text, signature):
    start = text.index(signature)
    end = text.index('{', start) + 1
    depth = 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]


code = r'''
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <cstring>
using SInt32=int; using IOReturn=int; using user_addr_t=uint64_t;
constexpr int kIOReturnSuccess=0,kIOReturnNotReady=2,APPLE80211_VERSION=1;
static int live=0;
void*IOMallocZero(size_t n){++live;return calloc(1,n);}
void IOFree(void*p,size_t){--live;free(p);}
static int fault=0;
int copyout(const void*k,user_addr_t u,size_t n){if(fault)return EFAULT;memcpy((void*)u,k,n);return 0;}
struct RTW88BSS{uint8_t ies[512];uint16_t ies_len;};
struct Backend{RTW88BSS b{};bool up=true;
 IOReturn copyCurrentBSS(RTW88BSS*o){if(!up)return kIOReturnNotReady;*o=b;return 0;}};
struct AirportRTW88{Backend*_ieee80211;template<class...T>void setProperty(T...){}
 SInt32 copyHostAPIEList(uint64_t);};
''' + block(a, 'struct RTW88HostAPIEList') + ';\n' \
    + block(a, 'SInt32 AirportRTW88::copyHostAPIEList(') + r'''
int main(){
 const uint8_t ies[]={0,4,'t','e','s','t',1,2,0x82,0x84,48,2,1,0};
 Backend be;memcpy(be.b.ies,ies,sizeof ies);be.b.ies_len=sizeof ies;
 AirportRTW88 d{&be};RTW88HostAPIEList out;memset(&out,0xff,sizeof out);
 assert(sizeof out==2056);
 assert(d.copyHostAPIEList((uint64_t)&out)==0);
 assert(out.version==1&&out.len==sizeof ies&&!memcmp(out.ie,ies,sizeof ies));
 for(size_t i=sizeof ies;i<sizeof out.ie;i++)assert(out.ie[i]==0);
 be.up=false;assert(d.copyHostAPIEList((uint64_t)&out)==ENXIO);
 be.up=true;fault=1;assert(d.copyHostAPIEList((uint64_t)&out)==EFAULT);
 assert(live==0);
}
'''
with tempfile.TemporaryDirectory() as t:
    p = Path(t)
    (p / 'test.cpp').write_text(code)
    subprocess.run(['c++', '-std=c++17', str(p / 'test.cpp'), '-o', str(p / 'test')], check=True)
    subprocess.run([str(p / 'test')], check=True)

entry = block(a, 'SInt32 AirportRTW88::apple80211_ioctl(')
assert 'reqType == APPLE80211_IOC_AP_IE_LIST && len >= sizeof(RTW88HostAPIEList)' in entry
assert entry.index('return EFAULT;') < entry.index('return copyHostAPIEList(reqData);')
print('PASS: AP_IE_LIST returns the advertised elements in the host layout')
