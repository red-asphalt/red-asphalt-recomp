/* guest_mem.h - guest (PS1) memory access for Red Asphalt native ports.
 *
 * Native ports receive guest addresses in CPU registers and must read and
 * write guest RAM exactly as the original instructions would. Two layers:
 *
 *  1. ra_* (this header): fast, bounds-checked access to main RAM (2 MiB,
 *     mirrored through KUSEG/KSEG0/KSEG1) and the 1 KiB scratchpad. A port
 *     validates every span it will touch with ra_span_ok() BEFORE its first
 *     write, so it can decline (return 0, original runs) without leaving a
 *     partial effect behind.
 *
 *  2. psx_r8/16/32, psx_w8/16/32, psx_lwl/lwr/swl/swr (guest_mem.c): the
 *     modeled-memory accessor API of the matching decomp's port-only header
 *     decomp/include_port/psx_mem.h, implemented over the same RAM. A decomp
 *     NON_MATCHING port body written against that header can be compiled into
 *     this runtime unchanged (documentation/03-hybrid-decomp-bridge.md).
 *
 * PS1 and every supported host are little-endian, so aligned guest words can
 * be read through host pointers into RAM.
 */
#ifndef RA_GUEST_MEM_H
#define RA_GUEST_MEM_H

#include <setjmp.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

#define RA_RAM_SIZE      0x200000u
#define RA_SCRATCH_BASE  0x1F800000u
#define RA_SCRATCH_SIZE  0x400u

/* Host views supplied by the runtime (or a test stub). */
extern uint8_t *g_psx_ram;
extern uint8_t *g_psx_scratchpad;

/* Host pointer for [addr, addr + size) or NULL when the span is not wholly
 * inside main RAM (any segment mirror) or the scratchpad, or is misaligned
 * for `align` (1, 2 or 4). Never touches device registers. */
static inline uint8_t *ra_span(uint32_t addr, uint32_t size, uint32_t align)
{
    if (align > 1u && (addr & (align - 1u)) != 0u) return 0;
    const uint32_t seg = addr >> 29;         /* 0-3 KUSEG, 4 KSEG0, 5 KSEG1 */
    if (seg != 0u && seg != 4u && seg != 5u) return 0;
    const uint32_t phys = addr & 0x1FFFFFFFu;
    if (phys < 0x00800000u) {                /* 2 MiB RAM, mirrored to 8 MiB */
        const uint32_t off = phys & (RA_RAM_SIZE - 1u);
        if (size > RA_RAM_SIZE - off || !g_psx_ram) return 0;
        return g_psx_ram + off;
    }
    if (seg != 5u && phys >= RA_SCRATCH_BASE && phys < RA_SCRATCH_BASE + RA_SCRATCH_SIZE) {
        const uint32_t off = phys - RA_SCRATCH_BASE;
        if (size > RA_SCRATCH_SIZE - off || !g_psx_scratchpad) return 0;
        return g_psx_scratchpad + off;
    }
    return 0;
}

static inline int ra_span_ok(uint32_t addr, uint32_t size, uint32_t align)
{
    return ra_span(addr, size, align) != 0;
}

/* Unchecked accessors: call only for spans already validated by ra_span_ok.
 * (A failed lookup here is a port bug; it aborts loudly instead of guessing.) */
void ra_guest_fault(uint32_t addr, const char *what);

static inline uint32_t ra_lw(uint32_t addr)
{
    uint8_t *p = ra_span(addr, 4u, 4u); uint32_t v;
    if (!p) ra_guest_fault(addr, "lw");
    memcpy(&v, p, 4); return v;
}
static inline int32_t ra_lh(uint32_t addr)
{
    uint8_t *p = ra_span(addr, 2u, 2u); int16_t v;
    if (!p) ra_guest_fault(addr, "lh");
    memcpy(&v, p, 2); return v;
}
static inline uint32_t ra_lhu(uint32_t addr)
{
    uint8_t *p = ra_span(addr, 2u, 2u); uint16_t v;
    if (!p) ra_guest_fault(addr, "lhu");
    memcpy(&v, p, 2); return v;
}
static inline int32_t ra_lb(uint32_t addr)
{
    uint8_t *p = ra_span(addr, 1u, 1u);
    if (!p) ra_guest_fault(addr, "lb");
    return (int8_t)*p;
}
static inline uint32_t ra_lbu(uint32_t addr)
{
    uint8_t *p = ra_span(addr, 1u, 1u);
    if (!p) ra_guest_fault(addr, "lbu");
    return *p;
}
/* Stores go through the runtime so executable-page tracking (overlay and
 * dirty-RAM invalidation) sees them exactly like a guest store. */
void ra_sw(uint32_t addr, uint32_t value);
void ra_sh(uint32_t addr, uint32_t value);
void ra_sb(uint32_t addr, uint32_t value);

/* RA13: decomp NON_MATCHING bodies compiled in place (native/decomp_bodies.c).
 * Open a journal before running a body: its psx_w* stores record what they
 * replace; a stop rolls them back and long-jumps to the returned buffer. */
jmp_buf *ra_psx_journal_begin(void);
void ra_psx_journal_end(void);
void ra_psx_journal_rollback(void);
void ra_psx_journal_reset(void);       /* RA39: drop every level */
/* RA37: a body made a guest call (no rollback after it); the exact guest
 * address behind a host pointer from PSX_PTR (for guest-call thunks). */
void ra_psx_journal_called(void);
unsigned int ra_psx_guest_of(const void *host);
/* RA71: a thunk's call site (its jal and callee) while it sets up the
 * arguments, for a stop to name; cleared when the call is made. */
void ra_psx_call_site(unsigned int site, unsigned int target);
/* RA38: a stop from a body's thunk machinery (declines before the body's
 * first guest call, aborts after); a host pointer for a returned guest
 * address (null stays null). */
void ra_psx_body_stop(unsigned int site, unsigned int addr, const char *what);
void *ra_psx_host_of(unsigned int addr);
/* RA65: the native report's "body_stops": the stops that rolled a body
 * back (declines), by site and kind, with counts. */
void ra_psx_write_stop_report(FILE *f);

/* MIPS R3000 arithmetic helpers: two's complement wraparound, never host UB. */
static inline int32_t ra_add(int32_t a, int32_t b) { return (int32_t)((uint32_t)a + (uint32_t)b); }
static inline int32_t ra_sub(int32_t a, int32_t b) { return (int32_t)((uint32_t)a - (uint32_t)b); }
static inline int32_t ra_mul(int32_t a, int32_t b) { return (int32_t)((uint32_t)a * (uint32_t)b); }
static inline int32_t ra_neg(int32_t a) { return (int32_t)(0u - (uint32_t)a); }
static inline int32_t ra_shl(int32_t a, unsigned n) { return (int32_t)((uint32_t)a << (n & 31u)); }
/* Arithmetic right shift (sra): defined for negative values on every
 * supported compiler; spelled out so it never depends on that. */
static inline int32_t ra_sra(int32_t a, unsigned n)
{
    n &= 31u;
    return a < 0 ? (int32_t)~(~(uint32_t)a >> n) : (int32_t)((uint32_t)a >> n);
}
/* True when `div` would trap or be special on the host (x / 0, INT_MIN / -1).
 * Ports DECLINE in these cases so the original code keeps its own behavior. */
static inline int ra_div_special(int32_t num, int32_t den)
{
    return den == 0 || (num == INT32_MIN && den == -1);
}

#ifdef __cplusplus
}
#endif
#endif
