"""Execute actual port allocation/programming functions against mock MMIO.
This verifies ownership, register isolation and cleanup, not over-air ACKs.
"""
from pathlib import Path
import os,subprocess,tempfile
root=Path(__file__).resolve().parents[1]
driver=root.parent/'rtw88-stable/drivers/net/wireless/realtek/rtw88'
mac=(driver/'mac80211.c').read_text();main=(driver/'main.c').read_text()
table=mac[mac.index('static const struct rtw_vif_port rtw_vif_port[]'):mac.index('#ifdef RTW88_MACOS\n/* Receive identity')]
function=mac[mac.index('int rtw88_awdl_rx_port('):mac.index('\n#endif',mac.index('int rtw88_awdl_rx_port('))]
config=main[main.index('static void rtw_vif_write_addr('):main.index('\nstatic u8 hw_bw_cap_to_bitamp')]
pre=r'''
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <errno.h>
typedef uint8_t u8;typedef uint32_t u32;
#define ETH_ALEN 6
#define RTW_PORT_1 1
#define RTW_NET_NO_LINK 0
#define RTW_NET_AD_HOC 1
#define BIT_DIS_TSF_UDT 16
#define BIT_EN_BCN_FUNCTION 8
#define PORT_SET_MAC_ADDR 1
#define PORT_SET_BSSID 2
#define PORT_SET_NET_TYPE 4
#define PORT_SET_AID 8
#define PORT_SET_BCN_CTRL 16
struct rtw_hw_reg {u32 addr,mask;};
struct rtw_vif_port {struct rtw_hw_reg mac_addr,bssid,net_type,aid,bcn_ctrl;};
struct rtw_vif {int port,net_type;u8 mac_addr[6],bssid[6],bcn_ctrl;unsigned aid;const struct rtw_vif_port *conf;};
struct rtw_dev {unsigned long hw_port[1];int mutex;u8 regs[0x1700];};
struct ieee80211_hw {void *priv;};
static int corrupt=-1,writes=0,corruptXor=1;
void mutex_lock(int *p){assert(!*p);*p=1;}
void mutex_unlock(int *p){assert(*p);*p=0;}
void rtw_leave_lps_deep(struct rtw_dev *d){assert(d->mutex);}
bool test_bit(int b,unsigned long *p){return (*p>>b)&1;}
void set_bit(int b,unsigned long *p){*p|=1UL<<b;}
void clear_bit(int b,unsigned long *p){*p&=~(1UL<<b);}
bool is_valid_ether_addr(const u8 *m){u8 any=0;for(int i=0;i<6;i++)any|=m[i];return any&&!(m[0]&1);}
void ether_addr_copy(u8 *a,const u8 *b){memcpy(a,b,6);}
u8 rtw_read8(struct rtw_dev *d,u32 a){assert(a<sizeof(d->regs));return d->regs[a]^((a==corrupt)?corruptXor:0);}
void rtw_write8(struct rtw_dev *d,u32 a,u8 v){assert(d->mutex&&a<sizeof(d->regs));d->regs[a]=v;writes++;}
unsigned shift(u32 m){return __builtin_ctz(m);}
void rtw_write32_mask(struct rtw_dev *d,u32 a,u32 m,u32 v){u32 old;memcpy(&old,d->regs+a,4);old=(old&~m)|((v<<shift(m))&m);memcpy(d->regs+a,&old,4);writes++;}
void rtw_write8_mask(struct rtw_dev *d,u32 a,u32 m,u8 v){rtw_write8(d,a,(d->regs[a]&~m)|((v<<shift(m))&m));}
'''
test=r'''
int main(void){
 struct rtw_dev d={};struct ieee80211_hw hw={&d};int port=-1;
 const u8 mac[]={2,1,2,3,4,5},other[]={2,9,8,7,6,5},bad[]={1,0,0,0,0,0},zero[6]={};
 // An already occupied port cannot be stolen.
 set_bit(0,d.hw_port);set_bit(1,d.hw_port);
 assert(rtw88_awdl_rx_port(&hw,mac,&port)==-EBUSY&&port==-1&&writes==0);
 clear_bit(1,d.hw_port);
 memset(d.regs+0x610,0xa5,14);d.regs[0x102]=3;d.regs[0x550]=0x6a;
 assert(rtw88_awdl_rx_port(&hw,bad,&port)==-EINVAL&&writes==0);
 assert(rtw88_awdl_rx_port(&hw,mac,&port)==0&&port==1&&*d.hw_port==3);
 assert(!memcmp(d.regs+0x700,mac,6));
 const u8 bssid[]={0,0x25,0,0xff,0x94,0x73};assert(!memcmp(d.regs+0x708,bssid,6));
 assert(d.regs[0x102]==7&&d.regs[0x551]==24); // preserve STA mode, disable TSF updates
 for(int i=0;i<14;i++)assert(d.regs[0x610+i]==0xa5);
 assert(d.regs[0x550]==0x6a);
 assert(rtw88_awdl_rx_port(&hw,other,&port)==0&&*d.hw_port==3&&!memcmp(d.regs+0x700,other,6));
 // Disable/power-off release only our port; repeated disable does no MMIO.
 assert(rtw88_awdl_rx_port(&hw,0,&port)==0&&port==-1&&*d.hw_port==1);
 assert(!memcmp(d.regs+0x700,zero,6)&&!memcmp(d.regs+0x708,zero,6)&&d.regs[0x102]==3&&d.regs[0x551]==0);
 int previous=writes;assert(rtw88_awdl_rx_port(&hw,0,&port)==0&&writes==previous);
 // Failed readback must roll back ownership and programming.
 corrupt=0x702;assert(rtw88_awdl_rx_port(&hw,mac,&port)==-EIO&&port==-1&&*d.hw_port==1);
 assert(!memcmp(d.regs+0x700,zero,6));
 corrupt=0x551;corruptXor=8;
 assert(rtw88_awdl_rx_port(&hw,mac,&port)==-EIO&&port==-1&&*d.hw_port==1);
 corrupt=-1;assert(rtw88_awdl_rx_port(&hw,mac,&port)==0&&port==1); // wake/retry
 assert(rtw88_awdl_rx_port(&hw,0,&port)==0);
 assert(!d.mutex);
}
'''
with tempfile.TemporaryDirectory() as td:
 p=Path(td);(p/'test.c').write_text(pre+table+config+function+test)
 subprocess.run(['xcrun','clang','-std=c11','-fsanitize='+os.environ.get('RTW88_TEST_SANITIZERS','address,undefined'),str(p/'test.c'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
print('PASS: port collision, invalid MAC, MAC/BSSID, STA register isolation, MAC rotation, disable, readback rollback and wake')
