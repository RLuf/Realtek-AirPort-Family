/* SPDX-License-Identifier: GPL-2.0 OR BSD-3-Clause */
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>

namespace RTW88Peer {
inline uint16_t le16(const uint8_t *p) { return p[0] | uint16_t(p[1]) << 8; }
inline uint32_t le32(const uint8_t *p) { return le16(p) | uint32_t(le16(p+2)) << 16; }
struct IEs {
    const uint8_t *ht = nullptr, *vht = nullptr;
    bool rates[128] = {}, wmm = false;
};
inline bool parse(const uint8_t *p, size_t n, IEs &out) {
    if (!p && n) return false;
    IEs value;
    for (size_t i=0; i<n;) {
        if (n-i<2) return false;
        const uint8_t id=p[i], len=p[i+1]; i+=2;
        if (len>n-i) return false;
        const uint8_t *v=p+i;
        if (id==1 || id==50) {
            for (unsigned j=0;j<len;++j) value.rates[v[j]&127]=true;
        } else if (id==45) {
            if (len!=26 || value.ht) return false;
            value.ht=v;
        } else if (id==191) {
            if (len!=12 || value.vht) return false;
            value.vht=v;
        } else if (id==221 && len>=7 && !memcmp(v,"\x00\x50\xf2\x02",4) &&
                   v[4]<=1 && v[5]==1) value.wmm=true;
        i+=len;
    }
    out=value; return true;
}
// Two-bit VHT fields are enumerations: 3 means unsupported, not MCS 0-10.
inline uint16_t intersectVHT(uint16_t rx, uint16_t tx) {
    uint16_t result=0;
    for (unsigned i=0;i<8;++i) {
        unsigned a=(rx>>(i*2))&3, b=(tx>>(i*2))&3;
        unsigned c=(a==3 || b==3) ? 3 : (a<b ? a : b);
        result |= uint16_t(c<<(i*2));
    }
    return result;
}
// Applies peer receive limits to firmware TX adaptation. All supported rtw88
// PCI chips use symmetric HT MCS masks; VHT uses the explicit local TX map.
// Template keeps this production helper executable without IOKit in tests.
template<class Band, class Link>
void apply(const Band &band, Link &link, const IEs &peer, bool allowHT,
           unsigned widthMHz, bool is5GHz) {
    link.ht_cap = {}; link.vht_cap = {};
    link.supp_rates[band.band]=0;
    for (unsigned i=0; i<unsigned(band.n_bitrates) && i<32; ++i) {
        unsigned rate=band.bitrates[i].bitrate;
        if (rate%5==0 && rate/5<128 && peer.rates[rate/5])
            link.supp_rates[band.band] |= uint32_t(1)<<i;
    }
    if (!allowHT || !peer.ht || !band.ht_cap.ht_supported) return;
    auto &ht=link.ht_cap;
    ht.ht_supported=true;
    ht.cap=le16(peer.ht);
    // Short GI requires support at both ends; respect the selected bandwidth.
    ht.cap &= uint16_t(~0x0060U | (band.ht_cap.cap & 0x0060U));
    if (widthMHz<40) ht.cap &= uint16_t(~0x1042U);
    ht.ampdu_factor=peer.ht[2]&3;
    ht.ampdu_density=(peer.ht[2]>>2)&7;
    bool any=false;
    for (unsigned i=0;i<10;++i) {
        ht.mcs.rx_mask[i]=peer.ht[3+i]&band.ht_cap.mcs.rx_mask[i];
        any |= ht.mcs.rx_mask[i]!=0;
    }
    ht.mcs.rx_highest=le16(peer.ht+13); ht.mcs.tx_params=peer.ht[15];
    ht.ht_supported=any;
    if (!any || !is5GHz || !peer.vht || !band.vht_cap.vht_supported) return;
    auto &vht=link.vht_cap;
    const uint16_t map=intersectVHT(le16(peer.vht+4),uint16_t(band.vht_cap.vht_mcs.tx_mcs_map));
    if (map==0xffff) return;
    vht.vht_supported=true; vht.cap=le32(peer.vht);
    vht.cap &= ~uint32_t(0x60) | (band.vht_cap.cap & 0x60);
    vht.vht_mcs.rx_mcs_map=map;
    vht.vht_mcs.tx_mcs_map=intersectVHT(le16(peer.vht+8),uint16_t(band.vht_cap.vht_mcs.rx_mcs_map));
    vht.vht_mcs.rx_highest=le16(peer.vht+6);
    vht.vht_mcs.tx_highest=le16(peer.vht+10);
}
} // namespace RTW88Peer
