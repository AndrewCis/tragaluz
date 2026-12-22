/* SPDX-License-Identifier: GPL-3.0-or-later
 * unpack.h - the program inside a helper, when it travels compressed (OG_PACKED): one USB upload is 65,520 bytes at most, and the program,
 * the installer and its checks no longer fitted in it. The format is raw deflate (RFC 1951), made on the PC by tools/build.py.
 *
 * Nothing here trusts what it reads: every read and every copy is checked against the ends of both buffers, and what comes out has to have
 * the length and the SHA-256 that the build wrote down, before anybody uses it. */
#ifndef OG_UNPACK_H
#define OG_UNPACK_H
#include <stdint.h>

struct unpack {
    const uint8_t *in;
    uint32_t in_len, in_at, bits, nbits;
    uint8_t *out;
    uint32_t out_len, out_at;
    int bad;
};
static uint32_t up_bits(struct unpack *u, uint32_t n) {
    while (u->nbits < n) {
        if (u->in_at >= u->in_len) { u->bad = 1; return 0; }
        u->bits |= (uint32_t)u->in[u->in_at++] << u->nbits;
        u->nbits += 8u;
    }
    const uint32_t v = u->bits & ((1u << n) - 1u);
    u->bits >>= n;
    u->nbits -= n;
    return v;
}
/* A canonical Huffman code: how many symbols have each length, and the symbols in order. */
struct huff { uint16_t count[16], symbol[288]; };
static int up_table(struct huff *h, const uint8_t *len, uint32_t n) {
    uint16_t at[16];
    int left = 1;
    for (uint32_t i = 0; i < 16u; i++) h->count[i] = 0;
    for (uint32_t i = 0; i < n; i++) h->count[len[i]]++;
    h->count[0] = 0;
    at[0] = at[1] = 0;
    for (uint32_t i = 1; i < 16u; i++) {
        left = left * 2 - h->count[i];
        if (left < 0) return 0;                        /* more codes than there can be */
        if (i < 15u) at[i + 1u] = (uint16_t)(at[i] + h->count[i]);
    }
    for (uint32_t i = 0; i < n; i++) if (len[i]) h->symbol[at[len[i]]++] = (uint16_t)i;
    return 1;
}
static uint32_t up_symbol(struct unpack *u, const struct huff *h) {
    int32_t code = 0, first = 0, index = 0;
    for (uint32_t i = 1; i < 16u; i++) {
        code |= (int32_t)up_bits(u, 1);
        const int32_t count = h->count[i];
        if (u->bad) return 0;
        if (code - count < first) return h->symbol[index + (code - first)];
        index += count;
        first = (first + count) << 1;
        code <<= 1;
    }
    u->bad = 1;
    return 0;
}
static void up_codes(struct unpack *u, const struct huff *l, const struct huff *d) {
    static const uint16_t base[29] = { 3,4,5,6,7,8,9,10,11,13,15,17,19,23,27,31,35,43,51,59,67,83,99,115,131,163,195,227,258 };
    static const uint8_t  more[29] = { 0,0,0,0,0,0,0,0,1,1,1,1,2,2,2,2,3,3,3,3,4,4,4,4,5,5,5,5,0 };
    static const uint16_t far[30]  = { 1,2,3,4,5,7,9,13,17,25,33,49,65,97,129,193,257,385,513,769,1025,1537,2049,3073,4097,6145,8193,12289,16385,24577 };
    while (!u->bad) {
        uint32_t s = up_symbol(u, l);
        if (u->bad || s == 256u) return;
        if (s < 256u) {
            if (u->out_at >= u->out_len) { u->bad = 1; return; }
            u->out[u->out_at++] = (uint8_t)s;
            continue;
        }
        if ((s -= 257u) >= 29u) { u->bad = 1; return; }
        uint32_t n = base[s] + up_bits(u, more[s]);
        s = up_symbol(u, d);
        if (u->bad || s >= 30u) { u->bad = 1; return; }
        const uint32_t back = far[s] + up_bits(u, s < 4u ? 0u : (s >> 1) - 1u);
        if (u->bad || back > u->out_at || n > u->out_len - u->out_at) { u->bad = 1; return; }
        for (; n; n--, u->out_at++) u->out[u->out_at] = u->out[u->out_at - back];
    }
}
/* 1: `out` holds exactly out_len bytes, all of `in` was used and it was well made. */
static int unpack(const uint8_t *in, uint32_t in_len, uint8_t *out, uint32_t out_len) {
    static struct huff l, d;
    static uint8_t len[320];
    static const uint8_t order[19] = { 16,17,18,0,8,7,9,6,10,5,11,4,12,3,13,2,14,1,15 };
    struct unpack u = { in, in_len, 0, 0, 0, out, out_len, 0, 0 };
    uint32_t last = 0;
    while (!last && !u.bad) {
        last = up_bits(&u, 1);
        const uint32_t kind = up_bits(&u, 2);
        if (u.bad || kind == 3u) return 0;
        if (kind == 0u) {                              /* bytes as they are, from the next whole byte on */
            u.bits = u.nbits = 0;
            const uint32_t n = up_bits(&u, 16);
            if ((up_bits(&u, 16) ^ 0xffffu) != n || u.bad || n > u.in_len - u.in_at || n > u.out_len - u.out_at) return 0;
            for (uint32_t i = 0; i < n; i++) u.out[u.out_at++] = u.in[u.in_at++];
            continue;
        }
        if (kind == 1u) {                              /* the codes that the format fixes */
            for (uint32_t i = 0; i < 288u; i++) len[i] = i < 144u ? 8u : i < 256u ? 9u : i < 280u ? 7u : 8u;
            for (uint32_t i = 288u; i < 318u; i++) len[i] = 5u;
            if (!up_table(&l, len, 288) || !up_table(&d, len + 288, 30)) return 0;
            up_codes(&u, &l, &d);
            continue;
        }
        const uint32_t nl = up_bits(&u, 5) + 257u, nd = up_bits(&u, 5) + 1u, nc = up_bits(&u, 4) + 4u;
        if (nl > 286u || nd > 30u) return 0;
        for (uint32_t i = 0; i < 19u; i++) len[order[i]] = i < nc ? (uint8_t)up_bits(&u, 3) : 0u;
        if (u.bad || !up_table(&l, len, 19)) return 0;
        for (uint32_t i = 0; i < nl + nd;) {
            const uint32_t s = up_symbol(&u, &l);
            uint32_t v = 0, n = 1;
            if (u.bad) return 0;
            if (s < 16u) v = s;
            else if (s == 16u) { if (!i) return 0; v = len[i - 1u]; n = 3u + up_bits(&u, 2); }
            else if (s == 17u) n = 3u + up_bits(&u, 3);
            else n = 11u + up_bits(&u, 7);
            if (u.bad || i + n > nl + nd) return 0;
            while (n--) len[i++] = (uint8_t)v;
        }
        if (!len[256] || !up_table(&l, len, nl) || !up_table(&d, len + nl, nd)) return 0;
        up_codes(&u, &l, &d);
    }
    return !u.bad && u.out_at == out_len && u.in_at == in_len;
}
#endif
