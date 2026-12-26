from pathlib import Path
import os,subprocess,tempfile
root=Path(__file__).resolve().parents[1]
main=r'''
#include <cassert>
#include "RTW88AWDLProtocol.hpp"
using namespace RTW88AWDL;
int main(){
 const uint8_t a[]={2,1,2,3,4,5},b[]={2,1,2,3,4,6};
 RetryCache c;
 assert(!c.duplicate(a,0x120,16,false,100));
 for(unsigned i=0;i<17;++i)assert(c.duplicate(a,0x120,16,true,101+i));
 assert(!c.duplicate(b,0x120,16,true,150)); // another transmitter
 assert(!c.duplicate(a,0x120,0,true,160)); // another QoS TID
 assert(!c.duplicate(a,0x130,16,false,170));
 assert(c.duplicate(a,0x120,16,true,180)); // out-of-order retry after another MPDU
 assert(!c.duplicate(a,0x120,16,false,190)); // no Retry bit: sequence reuse is legal
 assert(!c.duplicate(a,0x120,16,true,1000300)); // expired history
 assert(!c.duplicate(a,0x120,16,true,50)); // clock reset
 for(unsigned i=0;i<4096;++i)assert(!c.duplicate(a,uint16_t(i<<4),16,false,2000000+i));
 assert(c.duplicate(a,0xfff0,16,true,2005000));
 assert(!c.duplicate(a,0xfff0,16,true,4005000));
 // An aggregate retransmission is suppressed once per MPDU, not once per
 // subframe; both MSDUs in the first delivery must reach the consumer.
 RetryCache aggregate;unsigned delivered=0;
 for(unsigned attempt=0;attempt<8;++attempt){
  bool duplicate=aggregate.duplicate(a,0x240,3,attempt!=0,5000000+attempt);
  for(unsigned sub=0;sub<2;++sub)if(!duplicate)++delivered;
 }
 assert(delivered==2);
}
'''
with tempfile.TemporaryDirectory() as td:
 p=Path(td);(p/'test.cpp').write_text(main)
 sdk=subprocess.check_output(['xcrun','--show-sdk-path'],text=True).strip()
 subprocess.run(['xcrun','clang++','-std=c++17','-fsanitize='+os.environ.get('RTW88_TEST_SANITIZERS','address,undefined'),'-isysroot',sdk,'-isystem',sdk+'/usr/include/c++/v1','-I'+str(root/'src/kext'),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
s=(root/'src/kext/RTW88IEEE80211.cpp').read_text()
assert 'if (!checked) { duplicate = awdlDuplicate(skb); checked = true; }' in s
assert '!awdlDuplicate(skb))' in s
print('PASS: 17 retries suppressed, source/TID isolation, reordering, legal sequence reuse, timeout, clock reset, wrap and aggregate MPDU semantics')
