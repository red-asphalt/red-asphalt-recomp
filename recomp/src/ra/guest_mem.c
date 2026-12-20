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
 * untouched guest state. Without an open journal a stop aborts, as before.
 *
 * RA38: journals nest. A body's guest call can reach another body (a port
 * dispatched from the callee), which opens a level of its own: its stores,
 * its pointer conversions and its long-jump buffer. A stop rolls back only
 * the innermost level, and only while that body has made no guest call
 * (RA37: a callee's effects are not journalled); otherwise it aborts. */
typedef struct { uint32_t addr, old, size; } RAJournalEntry;
static RAJournalEntry *s_journal;
static size_t s_journal_len, s_journal_cap;
static unsigned s_journal_stops;

#define RA_JOURNAL_DEPTH 16
typedef struct { size_t base, ptr_base; int called; } RAJournalLevel;
static RAJournalLevel s_levels[RA_JOURNAL_DEPTH];
static jmp_buf s_level_jb[RA_JOURNAL_DEPTH];
static int s_depth;
static size_t s_ptr_len;
static uint32_t s_call_site, s_call_target;   /* RA71: ra_psx_call_site */

jmp_buf *ra_psx_journal_begin(void)
{
    if (s_depth == RA_JOURNAL_DEPTH) {
        fprintf(stderr, "red-asphalt: decomp bodies nested deeper than %d\n", RA_JOURNAL_DEPTH);
        abort();
    }
    RAJournalLevel *lv = &s_levels[s_depth];
    lv->base = s_journal_len;
    lv->ptr_base = s_ptr_len;
    lv->called = 0;
    s_call_site = s_call_target = 0u;
    return &s_level_jb[s_depth++];
}

void ra_psx_journal_end(void)
{
    if (s_depth == 0) return;
    const RAJournalLevel *lv = &s_levels[--s_depth];
    s_journal_len = lv->base;          /* the body completed: its stores stand */
    s_ptr_len = lv->ptr_base;
}

/* RA39: forget every level (their bodies' host frames were dropped by a guest
 * thread switch; decomp_bodies.c dropped_check). */
void ra_psx_journal_reset(void)
{
    s_depth = 0;
    s_journal_len = 0;
    s_ptr_len = 0;
    s_call_site = s_call_target = 0u;
}

void ra_psx_journal_rollback(void)
{
    if (s_depth == 0) return;
    const RAJournalLevel *lv = &s_levels[s_depth - 1];
    while (s_journal_len > lv->base) {
        const RAJournalEntry *e = &s_journal[--s_journal_len];
        if (e->size == 4u) RA_WRITE_WORD(e->addr, e->old);
        else if (e->size == 2u) RA_WRITE_HALF(e->addr, e->old);
        else RA_WRITE_BYTE(e->addr, e->old);
    }
    s_ptr_len = lv->ptr_base;
    s_depth--;
}

static void journal_note(uint32_t addr, uint32_t size)
{
    if (s_depth == 0 || s_levels[s_depth - 1].called) return;   /* nothing to roll back to */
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

/* A body made a guest call (RA37): the callee's effects are not journalled,
 * so from here a stop in this body cannot be rolled back and aborts. */
void ra_psx_journal_called(void)
{
    if (s_depth > 0) s_levels[s_depth - 1].called = 1;
    s_call_site = s_call_target = 0u;
}

/* RA71: a guest-call thunk chose its call site (the jal at site, calling
 * target) and is setting up the arguments until the call is made
 * (ra_psx_journal_called): a stop meanwhile is that call's. */
void ra_psx_call_site(unsigned int site, unsigned int target)
{
    s_call_site = site;
    s_call_target = target;
}

/* RA65: the stops that rolled a body back, by site and kind, for the native
 * report (stderr is not captured on every launch path). */
#define RA_STOP_KINDS 16
typedef struct { uint32_t site, addr; const char *what; uint64_t count; } RAStopKind;
static RAStopKind s_stop_kinds[RA_STOP_KINDS];
static unsigned s_stop_kind_count;
static uint64_t s_stops_other;

static void stop_note(psx_u32 site, psx_u32 addr, const char *what)
{
    for (unsigned i = 0; i < s_stop_kind_count; i++) {
        RAStopKind *k = &s_stop_kinds[i];
        if (k->site == site && strcmp(k->what, what) == 0) {
            k->count++;
            k->addr = addr;            /* the latest address */
            return;
        }
    }
    if (s_stop_kind_count == RA_STOP_KINDS) {
        s_stops_other++;
        return;
    }
    s_stop_kinds[s_stop_kind_count++] = (RAStopKind){ site, addr, what, 1u };
}

void ra_psx_write_stop_report(FILE *f)
{
    fprintf(f, " \"body_stops\": [");
    for (unsigned i = 0; i < s_stop_kind_count; i++) {
        const RAStopKind *k = &s_stop_kinds[i];
        fprintf(f, "%s\n  {\"site\": \"0x%08X\", \"what\": \"%s\", \"last_addr\": \"0x%08X\", \"count\": %llu}",
                i ? "," : "", (unsigned)k->site, k->what, (unsigned)k->addr, (unsigned long long)k->count);
    }
    fprintf(f, "%s],\n \"body_stops_other\": %llu,\n", s_stop_kind_count ? "\n " : "",
            (unsigned long long)s_stops_other);
}

static void ra_psx_mem_stop(psx_u32 site, psx_u32 addr, const char *what)
{
    s_call_site = s_call_target = 0u;
    if (s_depth > 0 && !s_levels[s_depth - 1].called) {
        stop_note(site, addr, what);
        if (s_journal_stops++ < 8u)
            fprintf(stderr, "red-asphalt: decomp body %s at site 0x%08X: address 0x%08X unmapped or "
                    "misaligned; rolled back, the original runs\n", what, (unsigned)site, (unsigned)addr);
        const int d = s_depth - 1;
        ra_psx_journal_rollback();
        longjmp(s_level_jb[d], 1);
    }
    fprintf(stderr, "red-asphalt: decomp port %s at site 0x%08X: address 0x%08X unmapped or misaligned\n",
            what, (unsigned)site, (unsigned)addr);
    fflush(stderr);
    abort();
}

/* RA38: a stop raised by a body's thunk machinery (no call site matches). */
void ra_psx_body_stop(unsigned int site, unsigned int addr, const char *what)
{
    ra_psx_mem_stop(site, addr, what);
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

/* ---- RA37: psx_mem.h pointer conversions and modeled divisions -------------
 * PSX_PTR gives a host pointer into guest RAM (or the scratchpad) for a span
 * the body hands to a C-prototyped callee; a guest-call thunk turns it back
 * into the exact guest address the body started from (the recent
 * conversions are remembered, so the address keeps its segment). */
#define RA_PTR_MAX 32u
static struct { const void *host; psx_u32 guest; } s_ptrs[RA_PTR_MAX];

void *psx_mem_host_ptr(psx_u32 addr, psx_u32 size, psx_u32 align, int nullable)
{
    if (addr == 0u && nullable) return NULL;
    uint8_t *p = ra_span(addr, size ? size : 1u, align ? align : 1u);
    if (!p) ra_psx_mem_stop(addr, addr, "PSX_PTR");
    if (s_ptr_len < RA_PTR_MAX) {
        s_ptrs[s_ptr_len].host = p;
        s_ptrs[s_ptr_len].guest = addr;
        s_ptr_len++;
    }
    return p;
}

void *psx_mem_host_ptr_extent(psx_u32 addr, psx_u32 extent, psx_u32 max, psx_u32 align)
{
    return psx_mem_host_ptr(addr, extent < max ? extent : max, align, 0);
}

psx_u32 ra_psx_guest_of(const void *host)
{
    if (!host) return 0u;
    for (size_t i = s_ptr_len; i-- > 0;)
        if (s_ptrs[i].host == host) return s_ptrs[i].guest;
    const uint8_t *h = (const uint8_t *)host;
    if (h >= g_psx_ram && h < g_psx_ram + RA_RAM_SIZE) return 0x80000000u + (psx_u32)(h - g_psx_ram);
    if (h >= g_psx_scratchpad && h < g_psx_scratchpad + RA_SCRATCH_SIZE)
        return RA_SCRATCH_BASE + (psx_u32)(h - g_psx_scratchpad);
    /* RA71: in a thunk the stop names the call (site: its jal, addr: the
     * callee): an argument that is a host pointer outside guest memory,
     * such as the address of the body's own C local. */
    if (s_call_site) ra_psx_mem_stop(s_call_site, s_call_target, "PSX_ADDR argument");
    ra_psx_mem_stop(0u, 0u, "PSX_ADDR");
    return 0u;
}

psx_u32 psx_mem_guest_addr(psx_u32 window_base, const void *ptr, int nullable)
{
    (void)window_base;
    if (!ptr && nullable) return 0u;
    return ra_psx_guest_of(ptr);
}

psx_u32 psx_mem_result_addr(psx_u32 window_base, const void *ptr, psx_u32 size, psx_u32 align, int nullable)
{
    (void)size; (void)align;
    return psx_mem_guest_addr(window_base, ptr, nullable);
}

psx_u32 psx_mem_result_addr_rounded(psx_u32 window_base, const void *ptr, psx_u32 n, psx_u32 unit, psx_u32 align,
                                    int nullable)
{
    (void)n; (void)unit; (void)align;
    return psx_mem_guest_addr(window_base, ptr, nullable);
}

/* R3000 div / divu: a zero divisor (break 7) or 0x80000000 / -1 (break 6)
 * stops, so the port declines and the original traps as it would. */
psx_u32 psx_div_s32(psx_u32 site, psx_u32 n, psx_u32 d)
{
    if (d == 0u || (n == 0x80000000u && d == 0xFFFFFFFFu)) ra_psx_mem_stop(site, n, "div");
    return (psx_u32)((int32_t)n / (int32_t)d);
}
psx_u32 psx_rem_s32(psx_u32 site, psx_u32 n, psx_u32 d)
{
    if (d == 0u || (n == 0x80000000u && d == 0xFFFFFFFFu)) ra_psx_mem_stop(site, n, "rem");
    return (psx_u32)((int32_t)n % (int32_t)d);
}
psx_u32 psx_divu_u32(psx_u32 site, psx_u32 n, psx_u32 d)
{
    if (d == 0u) ra_psx_mem_stop(site, n, "divu");
    return n / d;
}
psx_u32 psx_remu_u32(psx_u32 site, psx_u32 n, psx_u32 d)
{
    if (d == 0u) ra_psx_mem_stop(site, n, "remu");
    return n % d;
}

/* RA38: a host pointer for a guest address a callee returned (a thunk for a
 * pointer-returning prototype). The body turns it back with
 * PSX_RESULT_ADDR / PSX_ADDR, which finds the exact address in the ring; a
 * null stays null. */
void *ra_psx_host_of(psx_u32 addr)
{
    if (addr == 0u) return NULL;
    return psx_mem_host_ptr(addr, 1u, 1u, 0);
}
