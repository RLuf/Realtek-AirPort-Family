#!/usr/bin/env python3
"""AWDL leaves a connected station enough time on the AP's channel.

An AP repeats a group key message once a second and gives up after the fourth
attempt. Whatever the phase between those attempts and the AWDL cycle, one of
them must find the radio at home. Runs the real schedule code.
"""
from pathlib import Path
import subprocess, tempfile

root = Path(__file__).resolve().parents[1]
code = r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <initializer_list>
#include "RTW88AWDLProtocol.hpp"
using namespace RTW88AWDL;
constexpr uint64_t CycleUS=1048576, Settle=10000;
static bool away(const Clock&c,const Sequence&s,uint64_t t,int mode){
 Window w=window(c,s,t);
 return w.channel && !(mode && reservedForStation(s,w,mode==2));
}
/* Phases, in ms steps over 12 cycles, in which all four attempts are lost. */
static unsigned lost(const Clock&c,const Sequence&s,int mode,uint64_t from){
 unsigned n=0;
 for(uint64_t t=from;t<from+12*CycleUS;t+=1000){
  bool heard=false;
  for(int k=0;k<4;++k){ const uint64_t a=t+k*1000000ull;
   heard|=!away(c,s,a,mode)&&!away(c,s,a-Settle,mode); }
  n+=!heard;
 }
 return n;
}
int main(){
 Clock c; c.epochUS=1000; c.periodTU=16; c.presence=4;
 Sequence idle; idle.count=16; idle.stride=4;
 idle.channel[0]=149; idle.channel[8]=6; idle.channel[9]=149; idle.channel[10]=149;
 Sequence full=idle; for(auto&ch:full.channel) ch=149;
 const uint64_t start=5*CycleUS, wrap=1024*CycleUS-6*CycleUS;
 assert(lost(c,idle,0,start)>0);            /* the defect: no reserved cycle */
 for(uint64_t from:{start,wrap}) for(const Sequence*s:{&idle,&full}) for(int mode:{1,2})
  assert(lost(c,*s,mode,from)==0);
 /* Discovery and peers still get their cycles. */
 unsigned idleAway=0,peerAway=0;
 for(uint64_t t=start;t<start+12*CycleUS;t+=1000){ idleAway+=away(c,idle,t,1); peerAway+=away(c,full,t,2); }
 assert(idleAway>0 && peerAway>12*CycleUS/1000/2);
 printf("lost phases before: %u of %u\n",lost(c,idle,0,start),unsigned(12*CycleUS/1000));
}
'''
with tempfile.TemporaryDirectory() as d:
    src, exe = Path(d) / 't.cpp', Path(d) / 't'
    src.write_text(code)
    subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-I', str(root / 'src/kext'),
                    str(src), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)

manager = (root / 'src/kext/RTW88AWDLManager.cpp').read_text()
tick = manager[manager.index('bool RTW88AWDLManager::tick()'):]
assert 'if (sta && RTW88AWDL::reservedForStation(' in tick
assert tick.count('RTW88AWDL::window(') == 1, 'every decision uses the reserved schedule'
print('PASS: a connected station keeps hearing the AP while AWDL runs')
