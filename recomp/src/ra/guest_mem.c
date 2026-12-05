/* guest_mem.c - stores and the decomp psx_mem.h accessor API over guest RAM.
 * See guest_mem.h. */
#include "guest_mem.h"

#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>

#ifndef RA_HOST_TEST
#include "mod_plugins.h"
#define RA_WRITE_WORD(a, v) psx_mod_write_word((a), (v))
#define RA_WRITE_HALF(a, v) psx_mod_write_half((a), (uint16_t)(v))
#define RA_WRITE_BYTE(a, v) psx_mod_write_byte((a), (uint8_t)(v))
#else
/* Host unit tests: write straight into the stub RAM. */
static void ra_test_write(uint32_t a, uint32_t v, uint32_t n)
{
    uint8_t *p = ra_span(a, n, n);
    if (!p) ra_guest_fault(a, "store");
    memcpy(p, &v, n);
}
#define RA_WRITE_WORD(a, v) ra_test_write((a), (v), 4u)
#define RA_WRITE_HALF(a, v) ra_test_write((a), (v), 2u)
#define RA_WRITE_BYTE(a, v) ra_test_write((a), (v), 1u)
#endif

void ra_guest_fault(uint32_t addr, const char *what)
{
    fprintf(stderr, "red-asphalt: native port %s outside validated guest RAM at 0x%08X\n",
            what, (unsigned)addr);
    fflush(stderr);
    abort();
}

void ra_sw(uint32_t addr, uint32_t value)
{
    if (!ra_span_ok(addr, 4u, 4u)) ra_guest_fault(addr, "sw");
    RA_WRITE_WORD(addr, value);
}
void ra_sh(uint32_t addr, uint32_t value)
{
    if (!ra_span_ok(addr, 2u, 2u)) ra_guest_fault(addr, "sh");
    RA_WRITE_HALF(addr, value);
}
void ra_sb(uint32_t addr, uint32_t value)
{
    if (!ra_span_ok(addr, 1u, 1u)) ra_guest_fault(addr, "sb");
    RA_WRITE_BYTE(addr, value);
}

/* ---- decomp/include_port/psx_mem.h accessor API ----------------------------
 * `site` is the ORIGINAL instruction address whose access a call performs.
 * The decomp's tools check that correspondence statically; at run time it
 * names the access in a fault report. Unmapped or misaligned accesses stop:
 * nothing is substituted, clamped, omitted or invented. */
typedef unsigned int psx_u32;

/* RA13 write journal for decomp bodies compiled in place. A body cannot
 * validate its spans before its first store, so while a journal is open every
 * store first records the bytes it replaces. A stop then rolls them back and
 * long-jumps to the port's wrapper, which declines: the original runs on
 * untouched guest state. Without an open journal a stop aborts, as before. */
typedef struct { uint32_t addr, old, size; } RAJournalEntry;
static RAJournalEntry *s_journal;
static size_t s_journal_len, s_journal_cap;
static int s_journal_open;
static jmp_buf s_journal_jb;
static unsigned s_journal_stops;

jmp_buf *ra_psx_journal_begin(void)
{
    s_journal_len = 0;
    s_journal_open = 1;
    return &s_journal_jb;
}

void ra_psx_journal_end(void)
{
    s_journal_open = 0;
    s_journal_len = 0;
}

void ra_psx_journal_rollback(void)
{
    while (s_journal_len) {
        const RAJournalEntry *e = &s_journal[--s_journal_len];
        if (e->size == 4u) RA_WRITE_WORD(e->addr, e->old);
        else if (e->size == 2u) RA_WRITE_HALF(e->addr, e->old);
        else RA_WRITE_BYTE(e->addr, e->old);
    }
    s_journal_open = 0;
}

static void journal_note(uint32_t addr, uint32_t size)
{
    if (!s_journal_open) return;
    if (s_journal_len == s_journal_cap) {
        const size_t cap = s_journal_cap ? s_journal_cap * 2u : 256u;
        RAJournalEntry *n = (RAJournalEntry *)realloc(s_journal, cap * sizeof *n);
        if (!n) {
            fprintf(stderr, "red-asphalt: decomp body journal out of memory\n");
            abort();
        }
        s_journal = n;
        s_journal_cap = cap;
    }
    const uint32_t old = size == 4u ? ra_lw(addr) : size == 2u ? ra_lhu(addr) : ra_lbu(addr);
    s_journal[s_journal_len++] = (RAJournalEntry){ addr, old, size };
}

static void ra_psx_mem_stop(psx_u32 site, psx_u32 addr, const char *what)
{
    if (s_journal_open) {
        if (s_journal_stops++ < 8u)
            fprintf(stderr, "red-asphalt: decomp body %s at site 0x%08X: address 0x%08X unmapped or "
                    "misaligned; rolled back, the original runs\n", what, (unsigned)site, (unsigned)addr);
        ra_psx_journal_rollback();
        longjmp(s_journal_jb, 1);
    }
    fprintf(stderr, "red-asphalt: decomp port %s at site 0x%08X: address 0x%08X unmapped or misaligned\n",
            what, (unsigned)site, (unsigned)addr);
    fflush(stderr);
    abort();
}

psx_u32 psx_r8(psx_u32 site, psx_u32 addr)
{
    if (!ra_span_ok(addr, 1u, 1u)) ra_psx_mem_stop(site, addr, "r8");
    return ra_lbu(addr);
}
psx_u32 psx_r16(psx_u32 site, psx_u32 addr)
{
    if (!ra_span_ok(addr, 2u, 2u)) ra_psx_mem_stop(site, addr, "r16");
    return ra_lhu(addr);
}
psx_u32 psx_r32(psx_u32 site, psx_u32 addr)
{
    if (!ra_span_ok(addr, 4u, 4u)) ra_psx_mem_stop(site, addr, "r32");
    return ra_lw(addr);
}
void psx_w8(psx_u32 site, psx_u32 addr, psx_u32 value)
{
    if (!ra_span_ok(addr, 1u, 1u)) ra_psx_mem_stop(site, addr, "w8");
    journal_note(addr, 1u);
    ra_sb(addr, value);
}
void psx_w16(psx_u32 site, psx_u32 addr, psx_u32 value)
{
    if (!ra_span_ok(addr, 2u, 2u)) ra_psx_mem_stop(site, addr, "w16");
    journal_note(addr, 2u);
    ra_sh(addr, value);
}
void psx_w32(psx_u32 site, psx_u32 addr, psx_u32 value)
{
    if (!ra_span_ok(addr, 4u, 4u)) ra_psx_mem_stop(site, addr, "w32");
    journal_note(addr, 4u);
    ra_sw(addr, value);
}

/* R3000 little-endian unaligned partial word loads and stores. */
psx_u32 psx_lwl(psx_u32 site, psx_u32 addr, psx_u32 old)
{
    const psx_u32 aligned = addr & ~3u;
    if (!ra_span_ok(aligned, 4u, 4u)) ra_psx_mem_stop(site, addr, "lwl");
    const psx_u32 w = ra_lw(aligned), sh = (addr & 3u) * 8u;
    const psx_u32 keep = sh == 24u ? 0u : (0x00FFFFFFu >> sh);
    return (old & keep) | (w << (24u - sh));
}
psx_u32 psx_lwr(psx_u32 site, psx_u32 addr, psx_u32 old)
{
    const psx_u32 aligned = addr & ~3u;
    if (!ra_span_ok(aligned, 4u, 4u)) ra_psx_mem_stop(site, addr, "lwr");
    const psx_u32 w = ra_lw(aligned), sh = (addr & 3u) * 8u;
    const psx_u32 keep = sh == 0u ? 0u : (0xFFFFFF00u << (24u - sh));
    return (old & keep) | (w >> sh);
}
void psx_swl(psx_u32 site, psx_u32 addr, psx_u32 value)
{
    const psx_u32 aligned = addr & ~3u;
    if (!ra_span_ok(aligned, 4u, 4u)) ra_psx_mem_stop(site, addr, "swl");
    const psx_u32 w = ra_lw(aligned), sh = (addr & 3u) * 8u;
    const psx_u32 keep = sh == 24u ? 0u : (0xFFFFFF00u << sh);
    journal_note(aligned, 4u);
    ra_sw(aligned, (w & keep) | (value >> (24u - sh)));
}
void psx_swr(psx_u32 site, psx_u32 addr, psx_u32 value)
{
    const psx_u32 aligned = addr & ~3u;
    if (!ra_span_ok(aligned, 4u, 4u)) ra_psx_mem_stop(site, addr, "swr");
    const psx_u32 w = ra_lw(aligned), sh = (addr & 3u) * 8u;
    const psx_u32 keep = sh == 0u ? 0u : (0x00FFFFFFu >> (24u - sh));
    journal_note(aligned, 4u);
    ra_sw(aligned, (w & keep) | (value << sh));
}
