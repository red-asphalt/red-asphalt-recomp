/* diffcheck.c - differential testing of native ports against the original.
 *
 * For a checked call of a PURE port (no guest calls, no device I/O):
 *
 *   1. snapshot the CPU state, main RAM and scratchpad   (state S)
 *   2. run the native port                               -> state N
 *      (a decline must leave S untouched; that is verified too)
 *   3. restore S, run the ORIGINAL (func_override_call_original) with
 *      interrupts held off (RA41; see the comment there)      -> state O
 *   4. give N the words a DMA channel wrote during step 3 (RA42,
 *      ra_dma_apply: device writes, counted in check_dma_bytes)
 *   5. compare N with O:
 *        strict   $v0, $s0-$s8, $gp, $sp, $ra; all of RAM and scratchpad
 *                 except the original's dead stack frame below entry $sp
 *                 (in RAM, or in the scratchpad when the game runs on a
 *                 scratchpad stack, as RACE does)
 *        report   caller-saved registers and HI/LO (informational only)
 *   6. the ORIGINAL's state O stands, so checking never changes the game.
 *
 * The cost is three 2 MiB copies and one compare per checked call, so
 * ra_native_enter samples (RA_NATIVE_CHECK / RA_NATIVE_CHECK_WARMUP).
 * Divergences are printed (first RA_NATIVE_CHECK_LOG, default 32) and counted
 * in ra_native_report.json. RA_NATIVE_CHECK_FAULT=1 corrupts the native
 * result on purpose: a negative control proving the checker can fail.
 */
#include "native_registry.h"
#include "guest_mem.h"
#include "ra.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cpu_state.h"
#include "func_override.h"
#include "dma.h"
#include "interrupts.h"
#include "psx_cycles.h"

static uint8_t *s_ram_before, *s_ram_native;
static uint8_t s_scr_before[RA_SCRATCH_SIZE], s_scr_native[RA_SCRATCH_SIZE];
static int s_log_budget = 32;
static int s_fault_injection;

RADivergence g_ra_divergences[RA_DIVERGENCE_LOG];
int g_ra_divergence_count;

RADivergence *ra_divergence_new(const RANativePort *port, const RANativeStats *st,
                                const CPUState *before)
{
    if (g_ra_divergence_count >= RA_DIVERGENCE_LOG) { g_ra_divergence_count++; return NULL; }
    RADivergence *d = &g_ra_divergences[g_ra_divergence_count++];
    memset(d, 0, sizeof *d);
    d->port = port->name;
    d->call = st->calls;
    for (int i = 0; i < 4; i++) d->args[i] = before->gpr[4 + i];
    d->sp = before->gpr[29];
    d->ra = before->gpr[31];
    d->reg = -1;
    d->call_index = -1;
    return d;
}

void ra_dma_mark(RADmaMark *m)
{
    DMADebugState s;
    dma_debug_get_state(&s);
    for (int i = 0; i < 7; i++) {
        m->madr[i] = s.channels[i].madr;
        m->remaining[i] = s.channels[i].remaining_words;
        m->chcr[i] = s.channels[i].chcr;
    }
}

uint32_t ra_dma_moved(const RADmaMark *m)
{
    RADmaMark now;
    ra_dma_mark(&now);
    uint32_t bits = 0;
    for (int i = 0; i < 7; i++)
        if (now.madr[i] != m->madr[i] || now.remaining[i] != m->remaining[i]) bits |= 1u << i;
    return bits;
}

uint32_t ra_dma_apply(const RADmaMark *m, uint8_t *native, const uint8_t *before,
                      const uint8_t *now)
{
    RADmaMark cur;
    ra_dma_mark(&cur);
    uint32_t n = 0;
    for (int ch = 0; ch < 7; ch++) {
        const uint32_t a = m->madr[ch] & (RA_RAM_SIZE - 4u);
        const uint32_t b = cur.madr[ch] & (RA_RAM_SIZE - 4u);
        if (a == b) continue;
        /* Forward: words [a, b). Backward (step -4): words (b, a]. */
        const uint32_t lo = a < b ? a : b + 4u, hi = a < b ? b : a + 4u;
        if (hi - lo > 0x10000u || hi > RA_RAM_SIZE) continue; /* not one run's worth: compared */
        for (uint32_t i = lo; i < hi; i++)
            if (native[i] == before[i] && native[i] != now[i]) { native[i] = now[i]; n++; }
    }
    return n;
}

uint64_t ra_irqs_taken(void)
{
    uint64_t n = 0;
    psx_interrupt_check_path_diag(NULL, NULL, NULL, NULL, NULL, &n);
    return n;
}

int ra_interrupt_memory(uint32_t addr)
{
    return (addr >= 0x80000000u && addr <= 0x8000FFFFu) ||   /* kernel RAM */
           (addr >= 0x8004E944u && addr < 0x8004E948u);      /* CD library callback state */
}

static const int k_strict_regs[] = { 2, 16, 17, 18, 19, 20, 21, 22, 23, 28, 29, 30, 31 };

/* RA69: nonzero while the original runs inside a check (see
 * ra_check_holding in native_registry.c). A pure port's original makes no
 * calls, so it cannot switch threads out of the window. */
static int s_window;

int ra_diffcheck_holding(void) { return s_window; }

void ra_diffcheck_init(void)
{
    if (!s_ram_before) s_ram_before = (uint8_t *)malloc(RA_RAM_SIZE);
    if (!s_ram_native) s_ram_native = (uint8_t *)malloc(RA_RAM_SIZE);
    const char *lg = getenv("RA_NATIVE_CHECK_LOG");
    if (lg) s_log_budget = atoi(lg);
    const char *fi = getenv("RA_NATIVE_CHECK_FAULT");
    s_fault_injection = fi && atoi(fi) != 0;
    if (s_fault_injection) ra_log("diffcheck: FAULT INJECTION enabled (negative control)");
}

/* First differing byte of [lo, hi) between two RAM images, or -1. */
static long first_diff(const uint8_t *x, const uint8_t *y, uint32_t lo, uint32_t hi)
{
    if (lo >= hi || !memcmp(x + lo, y + lo, hi - lo)) return -1;
    for (uint32_t i = lo; i < hi; i++)
        if (x[i] != y[i]) return (long)i;
    return -1;
}

static uint32_t count_diff(const uint8_t *x, const uint8_t *y, uint32_t lo, uint32_t hi)
{
    uint32_t c = 0;
    for (uint32_t i = lo; i < hi; i++) c += x[i] != y[i];
    return c;
}

/* A memory image compared with the dead frame [skip_lo, skip_hi) left out. */
typedef struct { const uint8_t *x, *y; uint32_t size, skip_lo, skip_hi; } Region;

static long region_diff(const Region *r)
{
    long d = first_diff(r->x, r->y, 0u, r->skip_lo);
    return d >= 0 ? d : first_diff(r->x, r->y, r->skip_hi, r->size);
}
/* The last differing byte outside the skipped range (-1: none). */
static long region_last(const Region *r)
{
    for (uint32_t i = r->size; i-- > r->skip_hi;)
        if (r->x[i] != r->y[i]) return (long)i;
    for (uint32_t i = r->skip_lo; i-- > 0u;)
        if (r->x[i] != r->y[i]) return (long)i;
    return -1;
}
static uint32_t region_count(const Region *r)
{
    return count_diff(r->x, r->y, 0u, r->skip_lo) + count_diff(r->x, r->y, r->skip_hi, r->size);
}
/* RA41: differing bytes outside the skipped range and outside interrupt memory. */
static uint32_t region_other(const Region *r, uint32_t base)
{
    uint32_t c = 0;
    for (uint32_t i = 0; i < r->size; i++)
        if ((i < r->skip_lo || i >= r->skip_hi) && r->x[i] != r->y[i] && !ra_interrupt_memory(base + i)) c++;
    return c;
}

/* The original's dead frame [sp - dead, sp): in the scratchpad when $sp
 * points there (RACE runs on a scratchpad stack), else in main RAM. */
static void dead_frame(uint32_t sp, uint32_t dead, Region *ram, Region *scr)
{
    const uint32_t phys = sp & 0x1FFFFFFFu;
    Region *in = ram;
    uint32_t off = phys & (RA_RAM_SIZE - 1u);
    if (phys >= RA_SCRATCH_BASE && phys <= RA_SCRATCH_BASE + RA_SCRATCH_SIZE) {
        in = scr;
        off = phys - RA_SCRATCH_BASE;
    }
    in->skip_hi = off;
    in->skip_lo = dead > off ? 0u : off - dead;
}

int ra_diffcheck_run(const RANativePort *port, RANativeStats *st, struct CPUState *cpu)
{
    if (!s_ram_before || !s_ram_native || !g_psx_ram || !g_psx_scratchpad) {
        /* No buffers: run unchecked. */
        if (port->fn(cpu)) { st->handled++; return 1; }
        st->declined++;
        return 0;
    }
    CPUState before = *cpu;
    memcpy(s_ram_before, g_psx_ram, RA_RAM_SIZE);
    memcpy(s_scr_before, g_psx_scratchpad, RA_SCRATCH_SIZE);

    const int handled = port->fn(cpu);
    if (!handled) {
        st->declined++;
        st->check_declined++;
        long d = first_diff(s_ram_before, g_psx_ram, 0u, RA_RAM_SIZE);
        const long ds = first_diff(s_scr_before, g_psx_scratchpad, 0u, RA_SCRATCH_SIZE);
        if (d >= 0 || ds >= 0 || memcmp(&before, cpu, sizeof before) != 0) {
            st->check_diverged++;
            RADivergence *rec = ra_divergence_new(port, st, &before);
            if (rec) {
                rec->decline_changed_state = 1;
                rec->ram_addr = d >= 0 ? 0x80000000u + (uint32_t)d :
                                ds >= 0 ? RA_SCRATCH_BASE + (uint32_t)ds : 0u;
            }
            ra_log("diffcheck %s 0x%08X: DECLINE CHANGED STATE (first RAM byte 0x%08lX) - port bug",
                   port->name, (unsigned)port->address, d < 0 ? 0ul : (unsigned long)(0x80000000u + (uint32_t)d));
            memcpy(g_psx_ram, s_ram_before, RA_RAM_SIZE);
            memcpy(g_psx_scratchpad, s_scr_before, RA_SCRATCH_SIZE);
            *cpu = before;
        }
        return 0;
    }
    if (s_fault_injection) cpu->gpr[(port->flags & RA_PORT_V0_DEAD) ? 16 : 2] ^= 1u;
    CPUState native = *cpu;
    memcpy(s_ram_native, g_psx_ram, RA_RAM_SIZE);
    memcpy(s_scr_native, g_psx_scratchpad, RA_SCRATCH_SIZE);

    /* Restore S and run the original from it. */
    memcpy(g_psx_ram, s_ram_before, RA_RAM_SIZE);
    memcpy(g_psx_scratchpad, s_scr_before, RA_SCRATCH_SIZE);
    *cpu = before;
    const uint64_t c0 = psx_cycle_count;
    /* RA41: hold interrupts off while the original runs (SR IEc clear), as a
     * critical section would, so an interrupt cannot land inside the call:
     * its handler would write memory the native run never sees (the native
     * port takes no guest cycles). A pure port makes no calls or syscalls,
     * so nothing inside changes SR; a pending interrupt is taken right
     * after the call. */
    const uint32_t sr = cpu->cop0[RA_COP0_SR];
    cpu->cop0[RA_COP0_SR] = sr & ~1u;
    const uint64_t irq0 = ra_irqs_taken();
    RADmaMark dma0;
    ra_dma_mark(&dma0);
    s_window = 1;
    func_override_call_original(cpu);
    s_window = 0;
    const uint32_t irqs = (uint32_t)(ra_irqs_taken() - irq0);
    const uint32_t dma = ra_dma_moved(&dma0);
    /* RA42: a DMA transfer in progress (CD-ROM sectors arrive one word per
     * guest cycle) writes RAM during the original's cycles; the native run
     * takes none. Give those device words to the native side (see
     * ra_dma_apply), counted in check_dma_bytes. */
    if (dma) st->check_dma_bytes += ra_dma_apply(&dma0, s_ram_native, s_ram_before, g_psx_ram);
    cpu->cop0[RA_COP0_SR] = (cpu->cop0[RA_COP0_SR] & ~1u) | (sr & 1u);
    const uint32_t spent = (uint32_t)(psx_cycle_count - c0);
    st->orig_cycles_total += spent;
    if (!st->orig_cycles_samples || spent < st->orig_cycles_min) st->orig_cycles_min = spent;
    if (spent > st->orig_cycles_max) st->orig_cycles_max = spent;
    st->orig_cycles_samples++;
    st->checked++;

    /* Compare. Exclude the original's dead frame [sp - dead_stack, sp). */
    int bad_reg = -1;
    for (size_t i = 0; i < sizeof k_strict_regs / sizeof k_strict_regs[0]; i++) {
        const int r = k_strict_regs[i];
        if (r == 2 && (port->flags & RA_PORT_V0_DEAD)) continue;
        if (native.gpr[r] != cpu->gpr[r]) { bad_reg = r; break; }
    }
    Region ram = { s_ram_native, g_psx_ram, RA_RAM_SIZE, 0u, 0u };
    Region scr = { s_scr_native, g_psx_scratchpad, RA_SCRATCH_SIZE, 0u, 0u };
    dead_frame(before.gpr[29], port->dead_stack, &ram, &scr);
    const long ram_d = region_diff(&ram);
    const long scr_d = region_diff(&scr);

    if (bad_reg < 0 && ram_d < 0 && scr_d < 0) {
        st->check_match++;
    } else {
        st->check_diverged++;
        RADivergence *rec = ra_divergence_new(port, st, &before);
        if (rec) {
            rec->irqs = irqs;
            rec->dma = dma;
            rec->ram_other = region_other(&ram, 0x80000000u) + region_other(&scr, RA_SCRATCH_BASE);
            if (bad_reg >= 0) {
                rec->reg = bad_reg;
                rec->reg_native = native.gpr[bad_reg];
                rec->reg_original = cpu->gpr[bad_reg];
            }
            if (ram_d >= 0) {
                rec->ram_addr = 0x80000000u + (uint32_t)ram_d;
                rec->ram_bytes = region_count(&ram);
                rec->ram_last = 0x80000000u + (uint32_t)region_last(&ram);
            } else if (scr_d >= 0) {
                rec->ram_addr = RA_SCRATCH_BASE + (uint32_t)scr_d;
                rec->ram_bytes = region_count(&scr);
                rec->ram_last = RA_SCRATCH_BASE + (uint32_t)region_last(&scr);
            }
        }
        if (s_log_budget > 0) {
            s_log_budget--;
            ra_log("diffcheck %s %s 0x%08X DIVERGED (call %" PRIu64 "): a0=%08X a1=%08X a2=%08X a3=%08X sp=%08X ra=%08X",
                   port->unit, port->name, (unsigned)port->address, st->calls,
                   (unsigned)before.gpr[4], (unsigned)before.gpr[5], (unsigned)before.gpr[6],
                   (unsigned)before.gpr[7], (unsigned)before.gpr[29], (unsigned)before.gpr[31]);
            if (bad_reg >= 0)
                ra_log("  reg $%d native=%08X original=%08X", bad_reg,
                       (unsigned)native.gpr[bad_reg], (unsigned)cpu->gpr[bad_reg]);
            if (ram_d >= 0)
                ra_log("  RAM 0x%08lX native=%02X original=%02X (%u bytes differ, last 0x%08lX)",
                       (unsigned long)(0x80000000u + (uint32_t)ram_d), s_ram_native[ram_d],
                       g_psx_ram[ram_d], (unsigned)region_count(&ram),
                       (unsigned long)(0x80000000u + (uint32_t)region_last(&ram)));
            if (scr_d >= 0)
                ra_log("  scratchpad 0x%08lX native=%02X original=%02X (%u bytes differ)",
                       (unsigned long)(RA_SCRATCH_BASE + (uint32_t)scr_d), s_scr_native[scr_d],
                       g_psx_scratchpad[scr_d], (unsigned)region_count(&scr));
        }
    }
    st->handled++;
    return 1;   /* the original ran; its result stands (FO_CREDIT_SELF) */
}
