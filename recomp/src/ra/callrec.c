/* callrec.c - differential checks for native ports that call guest functions
 * (RA14: callee record / replay with lockstep call boundaries).
 *
 * A pure port can simply run twice (diffcheck.c). A port that calls other
 * guest functions cannot: a callee may touch devices (GPU, SPU, CD, timers),
 * and running it twice would do that twice. So for a checked call of an
 * RA_PORT_CALLS port:
 *
 *   1. snapshot the CPU state, main RAM and scratchpad              (state S)
 *   2. RECORD: run the ORIGINAL (func_override_call_original). Every call it
 *      makes to a function in native/callees.def, or to another native port,
 *      is intercepted at depth 1: the target, $ra, $a0-$a3, $sp, the RAM and
 *      scratchpad at the call (RAM as the bytes the original's own code
 *      changed since the previous call; RA45), the callee's effect (every
 *      byte it changed),
 *      the caller-saved registers, HI / LO and the GTE registers it returned
 *      with, and its guest cycles. The callee itself runs normally, once:
 *      its device effects are the real ones.                       -> state O
 *   3. restore S and REPLAY: run the native port. Its guest calls go through
 *      ra_call(), which does not run the callee: it checks the call against
 *      the next record (target, $ra, $a0-$a3, $sp, RAM and scratchpad outside
 *      the original's dead stack frame, plus any frame bytes the port named
 *      with ra_call_arg_span) and then applies the recorded effect and
 *      registers. A call out of order, an extra call or a missing call is a
 *      divergence.                                                  -> state N
 *   4. compare N with O as diffcheck.c does (strict $v0, $s0-$s8, $gp, $sp,
 *      $fp, $ra, all RAM and scratchpad except the dead frame), plus the GTE
 *      registers.
 *   5. restore O: the original's run stands, so checking never changes the
 *      game and every callee ran exactly once.
 *
 * Costs: per checked call, two 2 MiB compares per callee (the original's
 * own changes before it, the callee's after) plus the three copies of a
 * pure check; ra_native_enter samples checks. A check whose original makes
 * more than RA_CALLREC_MAX_CALLS calls, or whose recorded changes overflow
 * the delta pool, is abandoned (counted, not compared); the original's
 * result still stands. RA45: a record held a full RAM copy at its call,
 * which limited a check to 8 calls; the RAM at a call is now rebuilt from
 * the changes (s_cur), so the limit is the pool. RA88: a call that repeats
 * the one before in everything a record holds, with no change of memory in it
 * or before it, is a count on that record (`repeat`): a loop that polls a
 * function thousands of times a frame takes one record for each stretch in
 * which nothing happens. The replay compares each repeat like any call.
 *
 * Interrupts (RA42): during the record the original's own code runs with
 * interrupts held off (SR IEc clear), as in a critical section; each callee
 * runs with the game's own IEc, which it may change (critical sections), and
 * the interrupts it takes are part of its recorded effect. The native port
 * takes no guest cycles, so an interrupt inside the original's own code
 * would otherwise show up as a divergence.
 * A DMA transfer that writes RAM during the original's own code is a
 * device write the native port cannot make (RA52; as in diffcheck.c): the
 * record keeps the bytes a channel moving into RAM changed within its
 * transfer range, per stretch of the original's own code (before each
 * call and after the last), and the replay applies them at the same
 * boundary wherever the port left the byte as it was, counted in
 * check_dma_bytes. A divergence still reports the channels that moved.
 *
 * Thread switches (RA51): a callee that switches guest threads (the
 * framework's scheduler saves the thread in its TCB and long-jumps to the
 * scheduler loop, dropping every host frame, this file's included) does not
 * end the check. The record stays open with the callee pending, and a
 * framework watch (func_override_watch) is set on its return address: when
 * the thread comes back there through the dispatcher with the caller's $sp,
 * the callee's record is closed as usual. Its effect is everything that
 * changed meanwhile, the other threads' work included, which the replay
 * applies as it applies any callee's. The original's remaining code then
 * runs from the dispatcher, recording its calls as before, and a watch on
 * the entry $ra closes the check when it returns there: the replay and the
 * compare run in that watch, and the dispatcher continues with the
 * original's state. While a callee is switched out, other threads' calls run
 * their originals unrecorded and no other check starts. A switch in the
 * original's own code, or a callee away for more than RA_CALLREC_MAX_ESCAPES
 * scheduler escapes, abandons the check (counted, not compared).
 * RA_NATIVE_CHECK_WAIT=N (RA84) sets that limit, 0 for none: a function that
 * plays a movie waits for thousands. Use it with only such ports in
 * RA_NATIVE, because one check is open at a time. The thread is known again
 * by the call site, $sp and the saved registers it held at the call.
 *
 * Limits (documented in documentation/05-native-ports-and-validation.md):
 * stack arguments beyond $a3 are compared only through ra_call_arg_span.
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
#include "psx_cycles.h"

#define RA_CALLREC_MAX_CALLS 1024
#define RA_CALLREC_MAX_SPANS 16
#define RA_CALLREC_POOL      (8u << 20)   /* bytes of recorded changes per check */
#define RA_CALLREC_MAX_ESCAPES 256u       /* RA51: scheduler escapes a switched-out callee may take
                                             (default; RA_NATIVE_CHECK_WAIT) */

typedef struct {
    uint32_t addr, len;
} Span;

typedef struct {
    uint32_t target, site_ra, a[4], sp;
    uint32_t own_off, own_len;           /* RAM changed by the original's own code since
                                            the previous call (or S): in s_pool */
    uint32_t delta_off, delta_len;       /* in s_pool: runs of {u32 off, u32 len, bytes} */
    uint32_t dma_off, dma_len;           /* RA52: DMA writes in the stretch before the call */
    uint32_t saved[10];                  /* RA83: $s0-$s7, $gp, $s8 at the call */
    uint32_t gpr[32], hi, lo;
    uint32_t gte_data[32], gte_ctrl[32];
    uint32_t cycles;
    uint8_t  scr[RA_SCRATCH_SIZE];       /* scratchpad at the call (record) */
    Span     spans[RA_CALLREC_MAX_SPANS];
    int      nspans;
    uint32_t repeat;                     /* RA88: more calls just like this one, right after it */
} CallRec;

enum { MODE_OFF, MODE_RECORD, MODE_REPLAY };

/* RA83: the callee-saved registers, for a call that keeps the original's
 * (guest_returns.h ra_call_exact). */
static const int k_callee_saved[10] = { 16, 17, 18, 19, 20, 21, 22, 23, 28, 30 };

static int      s_mode;
static int      s_depth;                  /* RECORD: nested callee depth */
static int      s_ncalls, s_next, s_overflow;
static uint32_t s_again;                  /* RA88: REPLAY: repeats of record s_next - 1 still to come */
static uint64_t s_repeats;                /* RA88: RECORD: calls held as a repeat */
static CallRec  s_rec[RA_CALLREC_MAX_CALLS];
static uint8_t *s_pool;
static uint32_t s_pool_used;
static uint32_t s_dead_lo, s_dead_hi;     /* REPLAY: the port's dead frame, guest addresses */
static Span     s_pending[RA_CALLREC_MAX_SPANS];
static int      s_npending;
static int      s_pending_regs;           /* RA83: ra_call_saved_regs before the next call */
static int      s_fault;
/* RA42: interrupts are held off (SR IEc clear) while the original's own
 * code runs during RECORD; s_ie is the game's own IEc meanwhile. A callee
 * runs with it, so its critical sections and the interrupts it takes are
 * real and land in its recorded effect. */
static int      s_hold;
static uint32_t s_ie;
static uint64_t s_callee_irqs;
/* RA42: DMA channels that moved during the original's own code (not a
   callee), reported with a divergence; RA52: their writes into RAM are
   recorded (put_dma) and applied to the port's side (apply_dma). */
static RADmaMark s_dma_seg;
static uint32_t s_dma_own;
static uint32_t s_tail_dma_off, s_tail_dma_len;  /* after the last call */
static uint64_t s_dma_applied;

/* REPLAY result: first lockstep failure. */
static int         s_fail_call = -1;
static const char *s_fail_what;
static uint32_t    s_fail_addr;

#define RA_CALLREC_MAX_CALLEES 1024u
static uint64_t s_recorded_by_callee[RA_CALLREC_MAX_CALLEES]; /* per callees.def entry */
static int callee_index(uint32_t target);

static uint8_t *s_ram_s, *s_ram_o;
/* RA45: RECORD: the RAM as of the last call boundary (S, then after each
 * callee); REPLAY: the RAM the original had at the next call, rebuilt from
 * the recorded changes. */
static uint8_t *s_cur;
static uint8_t  s_scr_s[RA_SCRATCH_SIZE], s_scr_o[RA_SCRATCH_SIZE];
static int      s_ready;
static uint64_t s_max_escapes = RA_CALLREC_MAX_ESCAPES;  /* 0: no limit */
static uint64_t s_longest_wait;           /* RA84: escapes of the longest wait that came back */

void ra_callrec_init(void)
{
    if (s_ready) return;
    s_ram_s = (uint8_t *)malloc(RA_RAM_SIZE);
    s_ram_o = (uint8_t *)malloc(RA_RAM_SIZE);
    s_cur = (uint8_t *)malloc(RA_RAM_SIZE);
    s_pool = (uint8_t *)malloc(RA_CALLREC_POOL);
    s_ready = s_ram_s && s_ram_o && s_cur && s_pool;
    const char *fi = getenv("RA_NATIVE_CHECK_FAULT");
    s_fault = fi ? atoi(fi) : 0;
    const char *wait = getenv("RA_NATIVE_CHECK_WAIT");
    if (wait) s_max_escapes = strtoull(wait, NULL, 0);
}

/* RA43: a guest thread switch while the original was recorded long-jumped
 * to the scheduler past ra_callrec_run, so its mode, depth and interrupt
 * hold were never reset; the original's code continues in its own frames.
 * RA51: a switch inside a recorded callee keeps the check (see the header);
 * one in the original's own code, or a callee away too long, is seen at the
 * next entry: drop the check and count it for that port. */
extern uint64_t g_sched_escape_seq;   /* psxrecomp runtime traps.c */
static uint64_t s_run_escape;
static RANativeStats *s_run_stats;
/* RA51: the open check, kept here rather than on the host stack. */
static const RANativePort *s_run_port;
static CPUState s_before;                 /* the CPU at entry (state S) */
static uint64_t s_run_c0, s_run_irq0;
static int      s_pend = -1;              /* the recorded callee in flight */
static uint64_t s_pend_c0, s_pend_irq0;
static int      s_detached;               /* a callee switched threads: ra_callrec_run's frame is gone */

static void abandon(void)
{
    s_mode = MODE_OFF;
    s_depth = 0;
    s_hold = 0;
    s_pend = -1;
    s_detached = 0;
    func_override_watch(0u, NULL);
    if (s_run_stats) s_run_stats->check_abandoned++;
    s_run_stats = NULL;
}

static void escape_check(void)
{
    if (s_mode == MODE_OFF || g_sched_escape_seq == s_run_escape) return;
    if (s_pend >= 0 && (!s_max_escapes || g_sched_escape_seq - s_run_escape <= s_max_escapes)) return;
    abandon();
}

int ra_callrec_recording(void) { escape_check(); return s_mode == MODE_RECORD; }

/* RA69: the original's own code is running with interrupts held (not a
 * callee in flight, which runs with the game's interrupts and is recorded
 * with whatever it changes). After a thread switch the window is open until
 * the recorder takes the original back (s_run_escape moves with it). */
int ra_callrec_holding(void)
{
    return s_mode == MODE_RECORD && s_hold && s_pend < 0 &&
           g_sched_escape_seq == s_run_escape;
}
int ra_callrec_replaying(void) { return s_mode == MODE_REPLAY; }

/* ---- record ------------------------------------------------------------ */

static void pool_put(const void *p, uint32_t n)
{
    if (s_pool_used + n > RA_CALLREC_POOL) { s_overflow = 1; return; }
    memcpy(s_pool + s_pool_used, p, n);
    s_pool_used += n;
}

/* Append the runs where `after` differs from `before` (tag marks the
 * scratchpad: offsets there carry bit 31). */
static void put_delta(const uint8_t *before, const uint8_t *after, uint32_t size, uint32_t tag)
{
    const uint32_t chunk = 4096u;
    uint32_t i = 0;
    while (i < size && !s_overflow) {
        if ((i % chunk) == 0u && size - i >= chunk && !memcmp(before + i, after + i, chunk)) {
            i += chunk;                    /* skip equal pages quickly */
            continue;
        }
        if (before[i] == after[i]) { i++; continue; }
        uint32_t j = i;
        while (j < size && before[j] != after[j]) j++;
        const uint32_t off = i | tag, len = j - i;
        pool_put(&off, 4);
        pool_put(&len, 4);
        pool_put(after + i, len);
        i = j;
    }
}

/* Write the RAM runs of s_pool[off, off + len) into ram (scratchpad runs
 * into scr, or skipped when scr is NULL). */
static void apply_runs(uint32_t off, uint32_t len, uint8_t *ram, uint8_t *scr)
{
    for (uint32_t p = off; p < off + len;) {
        uint32_t o, n;
        memcpy(&o, s_pool + p, 4);
        memcpy(&n, s_pool + p + 4, 4);
        if (!(o & 0x80000000u)) memcpy(ram + o, s_pool + p + 8, n);
        else if (scr) memcpy(scr + (o & 0x7FFFFFFFu), s_pool + p + 8, n);
        p += 8 + n;
    }
}

/* RA52: the bytes DMA channels moving into RAM changed since mark m: runs
 * of `now` that differ from `prev` within each such channel's transfer range
 * (the words between its address at m and now, as ra_dma_apply). A channel
 * reading from RAM (CHCR bit 0) writes nothing there. */
static void put_dma(const RADmaMark *m, const uint8_t *prev, const uint8_t *now)
{
    RADmaMark cur;
    ra_dma_mark(&cur);
    for (int ch = 0; ch < 7; ch++) {
        const uint32_t a = m->madr[ch] & (RA_RAM_SIZE - 4u);
        const uint32_t b = cur.madr[ch] & (RA_RAM_SIZE - 4u);
        if (a == b || ((m->chcr[ch] & 1u) && (cur.chcr[ch] & 1u))) continue;
        const uint32_t lo = a < b ? a : b + 4u, hi = a < b ? b : a + 4u;
        if (hi - lo > 0x10000u || hi > RA_RAM_SIZE) continue;  /* not one run's worth: compared */
        for (uint32_t i = lo; i < hi && !s_overflow;) {
            if (prev[i] == now[i]) { i++; continue; }
            uint32_t j = i;
            while (j < hi && prev[j] != now[j]) j++;
            const uint32_t len = j - i;
            pool_put(&i, 4);
            pool_put(&len, 4);
            pool_put(now + i, len);
            i = j;
        }
    }
}

/* RA52: REPLAY: the recorded DMA writes of a stretch into the port's RAM
 * wherever the port left the byte as the original had it at the stretch's
 * start (prev). */
static void apply_dma(uint32_t off, uint32_t len, const uint8_t *prev)
{
    for (uint32_t p = off; p < off + len;) {
        uint32_t o, n;
        memcpy(&o, s_pool + p, 4);
        memcpy(&n, s_pool + p + 4, 4);
        for (uint32_t i = 0; i < n; i++)
            if (g_psx_ram[o + i] == prev[o + i] && g_psx_ram[o + i] != s_pool[p + 8 + i]) {
                g_psx_ram[o + i] = s_pool[p + 8 + i];
                s_dma_applied++;
            }
        p += 8 + n;
    }
}

static int callee_back(struct CPUState *cpu);
static int original_back(struct CPUState *cpu);

/* RA88: the last record as a repeat of the one before, when nothing tells the
 * two calls apart and neither the call nor the code before it changed memory. */
static void fold_repeat(void)
{
    if (s_ncalls < 2 || s_overflow) return;
    CallRec *p = &s_rec[s_ncalls - 2];
    const CallRec *r = p + 1;
    if (r->own_len || r->delta_len || r->dma_len) return;
    if (p->target != r->target || p->site_ra != r->site_ra || p->sp != r->sp || p->hi != r->hi || p->lo != r->lo ||
        memcmp(p->a, r->a, sizeof r->a) || memcmp(p->saved, r->saved, sizeof r->saved) ||
        memcmp(p->gpr, r->gpr, sizeof r->gpr) || memcmp(p->gte_data, r->gte_data, sizeof r->gte_data) ||
        memcmp(p->gte_ctrl, r->gte_ctrl, sizeof r->gte_ctrl) || memcmp(p->scr, r->scr, sizeof r->scr)) return;
    p->repeat++;
    p->cycles += r->cycles;
    s_repeats++;
    s_ncalls--;
}

/* Close the record of the callee in flight: on its return, or (RA51) when
 * its thread comes back to the call site after a switch. */
static void callee_done(struct CPUState *cpu)
{
    CallRec *r = &s_rec[s_pend];
    s_pend = -1;
    s_depth--;
    s_callee_irqs += ra_irqs_taken() - s_pend_irq0;
    ra_dma_mark(&s_dma_seg);
    if (s_hold) {
        s_ie = cpu->cop0[RA_COP0_SR] & 1u;
        cpu->cop0[RA_COP0_SR] &= ~1u;
    }
    r->cycles = (uint32_t)(psx_cycle_count - s_pend_c0);
    r->delta_off = s_pool_used;
    put_delta(s_cur, g_psx_ram, RA_RAM_SIZE, 0u);
    put_delta(r->scr, g_psx_scratchpad, RA_SCRATCH_SIZE, 0x80000000u);
    r->delta_len = s_pool_used - r->delta_off;
    if (!s_overflow) apply_runs(r->delta_off, r->delta_len, s_cur, NULL);
    memcpy(r->gpr, cpu->gpr, sizeof r->gpr);
    r->hi = cpu->hi;
    r->lo = cpu->lo;
    memcpy(r->gte_data, cpu->gte_data, sizeof r->gte_data);
    memcpy(r->gte_ctrl, cpu->gte_ctrl, sizeof r->gte_ctrl);
    fold_repeat();
    /* After a switch the original's own return comes through the dispatcher. */
    if (s_detached) func_override_watch(s_before.gpr[31], original_back);
    else func_override_watch(0u, NULL);
}

/* Called for a callee reached while the original runs: from the callee
 * trampolines below, and from ra_native_enter for callees that are native
 * ports themselves. Returns 1 when it ran (and recorded) the callee's
 * original, 0 to let the dispatcher run it unrecorded (nested calls). */
int ra_callrec_callee(struct CPUState *cpu, uint32_t target)
{
    escape_check();
    if (s_mode != MODE_RECORD || s_depth > 0) return 0;
    if (s_ncalls >= RA_CALLREC_MAX_CALLS || s_overflow) {
        s_overflow = 1;
        /* Not compared: give the game its interrupts back for the rest of
         * the call, so an unrecorded callee's critical section stands. */
        if (s_hold) {
            cpu->cop0[RA_COP0_SR] = (cpu->cop0[RA_COP0_SR] & ~1u) | s_ie;
            s_hold = 0;
        }
        return 0;
    }
    CallRec *r = &s_rec[s_ncalls++];
    r->repeat = 0;
    const int ci = callee_index(target);
    if (ci >= 0) s_recorded_by_callee[ci]++;
    r->target = target;
    r->site_ra = cpu->gpr[31];
    for (int i = 0; i < 4; i++) r->a[i] = cpu->gpr[4 + i];
    r->sp = cpu->gpr[29];
    for (int i = 0; i < 10; i++) r->saved[i] = cpu->gpr[k_callee_saved[i]];
    r->dma_off = s_pool_used;
    put_dma(&s_dma_seg, s_cur, g_psx_ram);
    r->dma_len = s_pool_used - r->dma_off;
    r->own_off = s_pool_used;
    put_delta(s_cur, g_psx_ram, RA_RAM_SIZE, 0u);
    r->own_len = s_pool_used - r->own_off;
    if (!s_overflow) apply_runs(r->own_off, r->own_len, s_cur, NULL);
    memcpy(r->scr, g_psx_scratchpad, RA_SCRATCH_SIZE);
    s_pend = s_ncalls - 1;
    s_pend_c0 = psx_cycle_count;
    if (s_hold) cpu->cop0[RA_COP0_SR] = (cpu->cop0[RA_COP0_SR] & ~1u) | s_ie;
    s_pend_irq0 = ra_irqs_taken();
    s_dma_own |= ra_dma_moved(&s_dma_seg);
    s_depth++;
    /* RA51: fires only if a switch drops this frame (a normal return to the
       site ends in the dispatcher's call frame, not at a dispatch). */
    func_override_watch(r->site_ra, callee_back);
    func_override_call_original(cpu);
    callee_done(cpu);
    return 1;
}

/* RA51: the watch on a switched-out callee's return address. */
static int callee_back(struct CPUState *cpu)
{
    escape_check();
    if (s_mode != MODE_RECORD || s_pend < 0 || cpu->gpr[29] != s_rec[s_pend].sp) return 0;
    /* RA84: another thread's call, or a later one, can return here with the
       same $sp; the callee hands the caller's saved registers back. */
    for (int i = 0; i < 10; i++)
        if (cpu->gpr[k_callee_saved[i]] != s_rec[s_pend].saved[i]) return 0;
    const uint64_t waited = g_sched_escape_seq - s_run_escape;
    if (waited > s_longest_wait) s_longest_wait = waited;
    s_detached = 1;
    s_run_escape = g_sched_escape_seq;
    callee_done(cpu);
    return 0;       /* the original's code continues at the site */
}

/* ---- callees that are not ports: one guarded trampoline each ---------- */

#define RA_CALLEE(sym, addr, g0, g1) \
    static int sym##_rec(struct CPUState *cpu) { return ra_callrec_callee(cpu, addr); }
#include "native/callees.def"
#undef RA_CALLEE

static const struct { const char *name; uint32_t addr; FuncOverrideFn fn; uint32_t guard[2]; } s_callees[] = {
#define RA_CALLEE(sym, addr, g0, g1) { #sym, addr, sym##_rec, { g0, g1 } },
#include "native/callees.def"
#undef RA_CALLEE
};

static int callee_index(uint32_t target)
{
    for (size_t i = 0; i < sizeof s_callees / sizeof s_callees[0] && i < RA_CALLREC_MAX_CALLEES; i++)
        if (((s_callees[i].addr ^ target) & 0x1FFFFFFFu) == 0u) return (int)i;
    return -1;
}

/* "callees" for ra_native_report.json: per callees.def entry, how many calls
 * were recorded and, for recorder overrides, how often the dispatcher
 * consulted them and how often the residency guard declined. A recorder
 * whose guard never matches records nothing, and its calls then show up as
 * "extra call" divergences. */
void ra_callrec_write_report(FILE *f)
{
    /* RA84: `open` is a check still waiting for its callee at the end of the
       run: not in `checked`, nor in `check_abandoned`. */
    fprintf(f, " \"check_wait\": {\"limit\": %" PRIu64 ", \"longest\": %" PRIu64 ", \"open\": \"%s\"},\n",
            s_max_escapes, s_longest_wait, s_mode == MODE_RECORD && s_run_port ? s_run_port->name : "");
    fprintf(f, " \"callees\": [\n");
    const size_t n = sizeof s_callees / sizeof s_callees[0];
    for (size_t i = 0; i < n; i++) {
        uint64_t consults = 0, misses = 0;
        int recorder = 0;
        for (int k = 0; k < func_override_count(); k++) {
            char id[FO_MAX_ID];
            uint32_t addr;
            uint64_t calls, gm;
            int guarded;
            int32_t credit;
            if (!func_override_get_ex(k, id, sizeof id, &addr, &calls, &gm, &guarded, &credit)) continue;
            if (strcmp(id, s_callees[i].name) != 0) continue;
            recorder = 1;
            consults = calls;
            misses = gm;
        }
        fprintf(f, "  {\"name\": \"%s\", \"address\": \"0x%08X\", \"recorder\": %s, \"recorded\": %" PRIu64
                ", \"consults\": %" PRIu64 ", \"guard_misses\": %" PRIu64 "}%s\n",
                s_callees[i].name, (unsigned)s_callees[i].addr, recorder ? "true" : "false",
                i < RA_CALLREC_MAX_CALLEES ? s_recorded_by_callee[i] : 0u, consults, misses, i + 1 < n ? "," : "");
    }
    fprintf(f, " ],\n");
}

void ra_callrec_register_callees(int (*is_port)(uint32_t addr))
{
    int n = 0, want = 0;
    for (size_t i = 0; i < sizeof s_callees / sizeof s_callees[0]; i++) {
        if (is_port(s_callees[i].addr)) continue;   /* recorded by ra_native_enter */
        want++;
        /* Declines unless a check is recording: the original runs untouched.
         * FO_CREDIT_SELF: the recorded original charges its own cycles. */
        const int rc = func_override_add_guarded(s_callees[i].name, s_callees[i].addr,
                                                 s_callees[i].fn, s_callees[i].guard, 2,
                                                 FO_CREDIT_SELF);
        if (rc == FO_OK)
            n++;
        else    /* RA55: its calls would show up as "extra call" divergences */
            ra_log("callrec: callee recorder %s (0x%08X) not registered: func_override error %d",
                   s_callees[i].name, (unsigned)s_callees[i].addr, rc);
    }
    ra_log("callrec: %d of %d callee recorders registered", n, want);
}

/* ---- replay (the native port's guest calls) --------------------------- */

void ra_call_arg_span(struct CPUState *cpu, uint32_t addr, uint32_t len)
{
    (void)cpu;
    if (s_mode == MODE_REPLAY && s_npending < RA_CALLREC_MAX_SPANS)
        s_pending[s_npending++] = (Span){ addr, len };
}

void ra_call_saved_regs(void)
{
    if (s_mode == MODE_REPLAY) s_pending_regs = 1;
}

static void fail(int k, const char *what, uint32_t addr)
{
    if (s_fail_call >= 0) return;
    s_fail_call = k;
    s_fail_what = what;
    s_fail_addr = addr;
}

static int in_dead(uint32_t guest)
{
    return guest >= s_dead_lo && guest < s_dead_hi;
}

/* RAM / scratchpad at a call boundary: equal outside the dead frame, and
 * equal inside it wherever the port named an argument span. */
static void check_boundary(int k, const CallRec *r)
{
    for (int pass = 0; pass < 2; pass++) {
        const uint8_t *x = pass ? g_psx_scratchpad : g_psx_ram;
        const uint8_t *y = pass ? r->scr : s_cur;
        const uint32_t size = pass ? RA_SCRATCH_SIZE : RA_RAM_SIZE;
        const uint32_t base = pass ? RA_SCRATCH_BASE : 0x80000000u;
        if (!memcmp(x, y, size)) continue;
        for (uint32_t i = 0; i < size; i++) {
            if ((i & 4095u) == 0u && size - i >= 4096u && !memcmp(x + i, y + i, 4096u)) {
                i += 4095u;                /* RA88: an equal page (the dead frame always differs) */
                continue;
            }
            if (x[i] == y[i]) continue;
            const uint32_t g = base + i;
            int named = 0;
            for (int s = 0; s < s_npending; s++)
                named |= g >= s_pending[s].addr && g - s_pending[s].addr < s_pending[s].len;
            if (in_dead(g) && !named) continue;
            fail(k, pass ? "scratchpad at call" : "RAM at call", g);
            return;
        }
    }
}

uint32_t ra_call(struct CPUState *cpu, uint32_t target, uint32_t site_ra)
{
    return ra_call_masked(cpu, target, site_ra, 0xFu);
}

/* RA38: as ra_call, comparing only the argument registers in cmp_mask (bit n
 * = $a<n>). thunk_gen.py leaves out only a register its thunk cannot
 * reproduce and the callee never reads (its live-in set). */
uint32_t ra_call_masked(struct CPUState *cpu, uint32_t target, uint32_t site_ra, unsigned cmp_mask)
{
    if (s_mode != MODE_REPLAY) {
        func_override_guest_call(cpu, target, site_ra);
        return cpu->gpr[2];
    }
    const int again = s_again > 0;                  /* RA88: one more of the record just used */
    const int k = again ? s_next - 1 : s_next++;
    if (again) s_again--;
    if (k >= s_ncalls) {
        fail(k, "extra call", target);
        s_npending = 0;
        s_pending_regs = 0;
        return cpu->gpr[2];
    }
    const CallRec *r = &s_rec[k];
    if (!again) s_again = r->repeat;
    uint32_t a1 = cpu->gpr[5];
    if (s_fault == 2 && k == 0) a1 ^= 4u;          /* negative control: a wrong argument */
    if (r->target != (target ^ (s_fault == 8 && again ? 8u : 0u))) fail(k, "call target", target);
    else if (r->site_ra != site_ra) fail(k, "call $ra", site_ra);
    else if (((cmp_mask & 1u) && r->a[0] != cpu->gpr[4]) || ((cmp_mask & 2u) && r->a[1] != a1) ||
             ((cmp_mask & 4u) && r->a[2] != cpu->gpr[6]) || ((cmp_mask & 8u) && r->a[3] != cpu->gpr[7]))
        fail(k, "call arguments", target);
    else if (r->sp != cpu->gpr[29]) fail(k, "call $sp", cpu->gpr[29]);
    if (s_pending_regs) {
        /* Negative controls: a wrong $s0, a wrong byte in the frame's last
           word (a saved register). */
        if (s_fault == 4) cpu->gpr[16] ^= 4u;
        if (s_fault == 5 && s_npending)
            g_psx_ram[(s_pending[0].addr + s_pending[0].len - 4u) & (RA_RAM_SIZE - 1u)] ^= 4u;
        for (int i = 0; i < 10; i++)
            if (r->saved[i] != cpu->gpr[k_callee_saved[i]])
                fail(k, "saved register at call", (uint32_t)k_callee_saved[i]);
        s_pending_regs = 0;
    }
    /* RA86: a wrong byte in the first frame span the port names. */
    if (s_fault == 6 && s_npending) g_psx_ram[s_pending[0].addr & (RA_RAM_SIZE - 1u)] ^= 4u;
    /* RA52: device writes of the stretch before this call (s_cur is the
       original's RAM at its start). */
    if (!again) apply_dma(r->dma_off, r->dma_len, s_cur);
    /* s_cur becomes the original's RAM at this call (RA45). */
    if (!again) apply_runs(r->own_off, r->own_len, s_cur, NULL);
    /* Negative control for the rebuilt RAM: a wrong byte before the last
       call of a check that makes more than one. */
    if (s_fault == 3 && k > 0 && k == s_ncalls - 1 && !again) g_psx_ram[0x1000] ^= 1u;
    /* RA88: negative controls for the folded repeats, a wrong
       byte at the last of a record (7); another function called while repeats
       are to come, as by a port that leaves its loop early (8, above). */
    if (s_fault == 7 && again && !s_again) g_psx_ram[0x1000] ^= 1u;
    if (s_fail_call < 0) check_boundary(k, r);
    s_npending = 0;
    /* Apply the callee's recorded effect and registers. */
    if (!again) {
        apply_runs(r->delta_off, r->delta_len, g_psx_ram, g_psx_scratchpad);
        apply_runs(r->delta_off, r->delta_len, s_cur, NULL);
    }
    static const int k_caller_saved[] = { 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 24, 25 };
    for (size_t i = 0; i < sizeof k_caller_saved / sizeof k_caller_saved[0]; i++)
        cpu->gpr[k_caller_saved[i]] = r->gpr[k_caller_saved[i]];
    cpu->hi = r->hi;
    cpu->lo = r->lo;
    memcpy(cpu->gte_data, r->gte_data, sizeof r->gte_data);
    memcpy(cpu->gte_ctrl, r->gte_ctrl, sizeof r->gte_ctrl);
    return cpu->gpr[2];
}

/* ---- the check ---------------------------------------------------------- */

static const int k_strict_regs[] = { 2, 16, 17, 18, 19, 20, 21, 22, 23, 28, 29, 30, 31 };

static long first_diff_skip(const uint8_t *x, const uint8_t *y, uint32_t size, uint32_t base)
{
    if (!memcmp(x, y, size)) return -1;
    for (uint32_t i = 0; i < size; i++)
        if (x[i] != y[i] && !in_dead(base + i)) return (long)i;
    return -1;
}

/* RA41: the last differing byte (-1: none) and the count, for the report. */
static long last_diff_skip(const uint8_t *x, const uint8_t *y, uint32_t size, uint32_t base,
                           uint32_t *count)
{
    long last = -1;
    *count = 0;
    for (uint32_t i = 0; i < size; i++)
        if (x[i] != y[i] && !in_dead(base + i)) { last = (long)i; (*count)++; }
    return last;
}

/* RA41: differing bytes outside the dead frame and outside interrupt memory. */
static uint32_t other_diff_skip(const uint8_t *x, const uint8_t *y, uint32_t size, uint32_t base)
{
    uint32_t c = 0;
    if (!memcmp(x, y, size)) return 0;
    for (uint32_t i = 0; i < size; i++)
        if (x[i] != y[i] && !in_dead(base + i) && !ra_interrupt_memory(base + i)) c++;
    return c;
}

static void finish(struct CPUState *cpu);

int ra_callrec_run(const RANativePort *port, RANativeStats *st, struct CPUState *cpu)
{
    escape_check();
    if (!s_ready || !g_psx_ram || !g_psx_scratchpad || s_mode != MODE_OFF) {
        if (port->fn(cpu)) { st->handled++; return 1; }
        st->declined++;
        return 0;
    }
    s_before = *cpu;
    memcpy(s_ram_s, g_psx_ram, RA_RAM_SIZE);
    memcpy(s_scr_s, g_psx_scratchpad, RA_SCRATCH_SIZE);
    memcpy(s_cur, s_ram_s, RA_RAM_SIZE);

    /* 2. Record the original. */
    s_mode = MODE_RECORD;
    s_run_escape = g_sched_escape_seq;
    s_run_stats = st;
    s_run_port = port;
    s_depth = 0;
    s_pend = -1;
    s_detached = 0;
    s_ncalls = 0;
    s_repeats = 0;
    s_overflow = 0;
    s_pool_used = 0;
    s_run_c0 = psx_cycle_count;
    s_ie = cpu->cop0[RA_COP0_SR] & 1u;
    cpu->cop0[RA_COP0_SR] &= ~1u;
    s_hold = 1;
    s_callee_irqs = 0;
    s_dma_own = 0;
    ra_dma_mark(&s_dma_seg);
    s_run_irq0 = ra_irqs_taken();
    func_override_call_original(cpu);
    if (s_mode == MODE_RECORD && !s_detached) finish(cpu);
    return 1;
}

/* RA51: the watch on the entry $ra once a callee switched threads. */
static int original_back(struct CPUState *cpu)
{
    escape_check();
    if (s_mode != MODE_RECORD || !s_detached || s_pend >= 0 || cpu->gpr[29] != s_before.gpr[29]) return 0;
    func_override_watch(0u, NULL);
    finish(cpu);
    return 0;       /* the dispatcher continues with the original's state */
}

/* The original returned (state O): replay the port and compare. */
static void finish(struct CPUState *cpu)
{
    const RANativePort *port = s_run_port;
    RANativeStats *st = s_run_stats;
    const CPUState before = s_before;
    s_dma_own |= ra_dma_moved(&s_dma_seg);
    /* Interrupts taken in the original's own code (none while held). */
    const uint32_t irqs = (uint32_t)(ra_irqs_taken() - s_run_irq0 - s_callee_irqs);
    if (s_hold) cpu->cop0[RA_COP0_SR] = (cpu->cop0[RA_COP0_SR] & ~1u) | s_ie;
    s_hold = 0;
    const uint32_t spent = (uint32_t)(psx_cycle_count - s_run_c0);
    s_mode = MODE_OFF;
    s_run_stats = NULL;
    if (s_detached) st->check_switched++;
    s_detached = 0;
    uint32_t callee_cycles = 0;
    for (int i = 0; i < s_ncalls; i++) callee_cycles += s_rec[i].cycles;
    st->orig_cycles_total += spent;
    st->callee_cycles_total += callee_cycles;
    if (!st->orig_cycles_samples || spent < st->orig_cycles_min) st->orig_cycles_min = spent;
    if (spent > st->orig_cycles_max) st->orig_cycles_max = spent;
    st->orig_cycles_samples++;
    st->handled++;
    s_tail_dma_off = s_pool_used;
    if (!s_overflow) put_dma(&s_dma_seg, s_cur, g_psx_ram);
    s_tail_dma_len = s_pool_used - s_tail_dma_off;
    if (s_overflow) {                      /* too many calls or effects: not compared */
        st->check_skipped++;
        return;
    }
    st->calls_recorded += (uint64_t)s_ncalls + s_repeats;
    CPUState orig = *cpu;
    memcpy(s_ram_o, g_psx_ram, RA_RAM_SIZE);
    memcpy(s_scr_o, g_psx_scratchpad, RA_SCRATCH_SIZE);

    /* 3. Restore S and replay the native port against the record. */
    memcpy(g_psx_ram, s_ram_s, RA_RAM_SIZE);
    memcpy(g_psx_scratchpad, s_scr_s, RA_SCRATCH_SIZE);
    *cpu = before;
    s_dead_hi = before.gpr[29] + ((port->flags & RA_PORT_HOME) ? 16u : 0u);
    s_dead_lo = before.gpr[29] - port->dead_stack;
    memcpy(s_cur, s_ram_s, RA_RAM_SIZE);
    s_next = 0;
    s_again = 0;
    s_npending = 0;
    s_pending_regs = 0;
    s_fail_call = -1;
    s_fail_what = NULL;
    s_dma_applied = 0;
    s_mode = MODE_REPLAY;
    const int handled = port->fn(cpu);
    s_mode = MODE_OFF;
    if (handled) apply_dma(s_tail_dma_off, s_tail_dma_len, s_cur);
    st->check_dma_bytes += s_dma_applied;
    if (s_fault == 1 && handled) cpu->gpr[(port->flags & RA_PORT_V0_DEAD) ? 16 : 2] ^= 1u;
    if (handled && s_again) fail(s_next - 1, "missing call", s_rec[s_next - 1].target);
    else if (handled && s_next < s_ncalls) fail(s_next, "missing call", s_rec[s_next].target);

    int bad_reg = -1;
    long ram_d = -1, scr_d = -1;
    int gte_bad = 0;
    if (!handled) {
        /* A decline must leave S untouched, calls included. */
        st->check_declined++;
        if (s_next > 0) fail(0, "call before decline", s_rec[0].target);
        ram_d = memcmp(g_psx_ram, s_ram_s, RA_RAM_SIZE) ? 0 : -1;
        scr_d = memcmp(g_psx_scratchpad, s_scr_s, RA_SCRATCH_SIZE) ? 0 : -1;
        if (memcmp(&before, cpu, sizeof before) != 0) bad_reg = 0;
    } else {
        st->checked++;
        for (size_t i = 0; i < sizeof k_strict_regs / sizeof k_strict_regs[0]; i++) {
            const int r = k_strict_regs[i];
            if (r == 2 && (port->flags & RA_PORT_V0_DEAD)) continue;
            if (cpu->gpr[r] != orig.gpr[r]) { bad_reg = r; break; }
        }
        ram_d = first_diff_skip(g_psx_ram, s_ram_o, RA_RAM_SIZE, 0x80000000u);
        scr_d = first_diff_skip(g_psx_scratchpad, s_scr_o, RA_SCRATCH_SIZE, RA_SCRATCH_BASE);
        gte_bad = memcmp(cpu->gte_data, orig.gte_data, sizeof orig.gte_data) != 0 ||
                  memcmp(cpu->gte_ctrl, orig.gte_ctrl, sizeof orig.gte_ctrl) != 0;
    }
    const int ok = s_fail_call < 0 && bad_reg < 0 && ram_d < 0 && scr_d < 0 && !gte_bad;
    if (ok) {
        if (handled) st->check_match++;
    } else {
        st->check_diverged++;
        RADivergence *d = ra_divergence_new(port, st, &before);
        if (d) {
            d->irqs = irqs;
            d->dma = s_dma_own;
            d->decline_changed_state = !handled;
            if (bad_reg >= 0 && handled) {
                d->reg = bad_reg;
                d->reg_native = cpu->gpr[bad_reg];
                d->reg_original = orig.gpr[bad_reg];
            }
            uint32_t n = 0;
            d->ram_other = other_diff_skip(g_psx_ram, s_ram_o, RA_RAM_SIZE, 0x80000000u) +
                           other_diff_skip(g_psx_scratchpad, s_scr_o, RA_SCRATCH_SIZE, RA_SCRATCH_BASE);
            if (ram_d >= 0) {
                d->ram_addr = 0x80000000u + (uint32_t)ram_d;
                d->ram_last = 0x80000000u + (uint32_t)last_diff_skip(g_psx_ram, s_ram_o, RA_RAM_SIZE,
                                                                     0x80000000u, &n);
                d->ram_bytes = n;
            } else if (scr_d >= 0) {
                d->ram_addr = RA_SCRATCH_BASE + (uint32_t)scr_d;
                d->ram_last = RA_SCRATCH_BASE + (uint32_t)last_diff_skip(g_psx_scratchpad, s_scr_o,
                                                                         RA_SCRATCH_SIZE, RA_SCRATCH_BASE, &n);
                d->ram_bytes = n;
            }
            d->call_index = s_fail_call;
            d->call_what = s_fail_what ? s_fail_what : (gte_bad ? "GTE registers" : NULL);
            d->call_addr = s_fail_addr;
        }
        ra_log("callrec %s %s 0x%08X DIVERGED (call %" PRIu64 "): %s%s call %d 0x%08X reg $%d RAM 0x%08lX",
               port->unit, port->name, (unsigned)port->address, st->calls,
               handled ? "" : "declined, ", s_fail_what ? s_fail_what : (gte_bad ? "GTE" : "end state"),
               s_fail_call, (unsigned)s_fail_addr, bad_reg,
               ram_d >= 0 ? (unsigned long)(0x80000000u + (uint32_t)ram_d) :
               scr_d >= 0 ? (unsigned long)(RA_SCRATCH_BASE + (uint32_t)scr_d) : 0ul);
    }

    /* 5. The original's state stands. */
    memcpy(g_psx_ram, s_ram_o, RA_RAM_SIZE);
    memcpy(g_psx_scratchpad, s_scr_o, RA_SCRATCH_SIZE);
    *cpu = orig;
}
