/* native_registry.h - native C ports of individual Red Asphalt guest functions.
 *
 * The hybrid model (documentation/01-architecture-and-roadmap.md):
 *
 *   generated C (PSXRecomp)  runs every function by default, never hand-edited
 *   native port (this layer) replaces ONE guest function with readable C,
 *                            ported from the matching decomp's reconstructed C
 *                            (matched or NON_MATCHING port body), and is
 *                            verified against the original by diffcheck.c
 *
 * A port is a function `int fn(CPUState *cpu)` with the func_override ABI:
 * arguments in cpu->gpr[4..7] (5th+ at $sp+16...), result in cpu->gpr[2],
 * return 1 when it completed every caller-visible effect, or 0 to DECLINE
 * (the original runs) - and a decline must leave guest state untouched, so
 * ports validate every guest span and every special case before their first
 * write.
 *
 * Ports are listed in RA_NATIVE_PORTS (native/ports.def) and selected at run
 * time:
 *   RA_PROFILE=vanilla        no ports, no enhancements (faithful original)
 *   RA_NATIVE=0|off           Modernized without native ports
 *   RA_NATIVE=all (default)   every accepted port (not RA_PORT_OPT_IN ones,
 *                             nor a decomp body whose source changed since
 *                             it was accepted: RA_DBODY_CHANGED, RA40)
 *   RA_NATIVE=everything      every port, including opt-in ones
 *   RA_NATIVE=0x8001448C,...  only the listed addresses or names
 *   RA_NATIVE=all,Name,...    the default set plus the listed ones (RA43)
 *   RA_NATIVE_CHECK=N         differential check: every call for the first
 *                             RA_NATIVE_CHECK_WARMUP (default 4096) calls of
 *                             each port, then every Nth call (N>=1; 0 = off)
 *   RA_NATIVE_CHECK_WAIT=N    scheduler escapes a check waits for a callee
 *                             that switched threads (default 256; 0 = no
 *                             limit, for ports that wait long; RA84)
 */
#ifndef RA_NATIVE_REGISTRY_H
#define RA_NATIVE_REGISTRY_H

#include <stdint.h>
#include <stdio.h>

#ifdef __cplusplus
extern "C" {
#endif

struct CPUState;
typedef int (*RANativeFn)(struct CPUState *cpu);

/* The port performs no guest calls, no device I/O and no syscalls: running
 * it and then the original from the same state is harmless, so it can be
 * differentially checked. Ports without this flag are never checked. */
#define RA_PORT_PURE 0x1u
/* Not yet accepted (no in-game differential check over exercised calls):
 * registered only when named in RA_NATIVE or with RA_NATIVE=everything. */
#define RA_PORT_OPT_IN 0x2u
/* The port calls guest functions, only through ra_call(), and does no device
 * I/O itself. It is checked by callee record / replay (callrec.c, RA14):
 * the original runs first and its calls are recorded, then the port runs
 * against the record with every call boundary compared. Its callees that
 * are not native ports are listed in native/callees.def. */
#define RA_PORT_CALLS 0x4u
/* RA38: the function is void and no caller can read its $v0 (every jal to
 * it writes $v0 before reading it, and nothing else names it; proven from the
 * listings by thunk_gen.py). The checks do not compare $v0. */
#define RA_PORT_V0_DEAD 0x8u
/* RA43: a resumable decomp body whose record also uses the argument home
 * area the caller allocated above the entry $sp (the original writes there
 * too); the checks treat those 16 bytes as part of the dead frame. */
#define RA_PORT_HOME 0x10u

typedef struct RANativePort {
    uint32_t    address;        /* guest entry (KSEG0) */
    const char *unit;           /* "main", "menus" or "race" (overlay identity) */
    const char *name;           /* readable name (func_XXXXXXXX alias in decomp) */
    const char *decomp_source;  /* decomp file the port was written from */
    RANativeFn  fn;
    uint32_t    credit;         /* guest cycles charged per handled call */
    uint32_t    flags;          /* RA_PORT_* */
    uint32_t    dead_stack;     /* bytes below entry $sp the ORIGINAL uses as
                                   its frame; excluded from the RAM compare */
    uint32_t    guard[2];       /* first two original instruction words:
                                   residency guard (overlays share addresses) */
} RANativePort;

/* Per-port counters (emulation thread only). */
typedef struct RANativeStats {
    uint64_t calls, handled, declined;
    uint64_t checked, check_match, check_diverged, check_declined;
    uint64_t check_skipped;      /* RA_PORT_CALLS: record too large, not compared */
    uint64_t calls_recorded;     /* RA_PORT_CALLS: guest calls compared */
    uint64_t check_abandoned;    /* RA43: a guest thread switch in the original's
                                    run dropped the check (the original continues) */
    uint64_t check_switched;     /* RA51: checks whose original's callee switched
                                    guest threads, finished after it came back */
    uint64_t check_dma_bytes;    /* RA42: bytes a DMA channel wrote during the
                                    original's run, given to the native side too */
    uint64_t orig_cycles_total, orig_cycles_samples;
    uint64_t callee_cycles_total; /* RA_PORT_CALLS: the part spent in callees */
    uint32_t orig_cycles_min, orig_cycles_max;
} RANativeStats;

void ra_native_register_all(void);

/* RA83: an option (quick restart, camera, ...) that wraps a guest function.
 * Registered before ra_native_register_all: one address holds one override,
 * and a port of the same function then runs as the wrapper's original
 * instead of taking the address. `fn` ends with ra_option_original (or
 * ra_wrap_original, guest_returns.h). A call from a function whose original
 * a check is recording is recorded without the option: the check compares
 * the original. Returns the func_override code (FO_OK = 0). */
int  ra_option_wrap(const char *id, uint32_t addr, RANativeFn fn, const uint32_t guard[2]);
/* The wrapped function itself: its port when one is on, else the original. */
void ra_option_original(struct CPUState *cpu, uint32_t addr);
int  ra_native_enter(const RANativePort *port, struct CPUState *cpu);
void ra_native_write_report(void);

/* First divergences, kept for ra_native_report.json ("divergences"); RA41:
 * 256, enough to account for every divergence of a check run. */
#define RA_DIVERGENCE_LOG 256
typedef struct RADivergence {
    const char *port;
    uint64_t call;
    uint32_t args[4], sp, ra;
    int reg;                     /* first differing strict register, or -1 */
    uint32_t reg_native, reg_original;
    uint32_t ram_addr;           /* first differing byte (RAM, else scratchpad), or 0 */
    uint32_t ram_bytes;          /* differing byte count there (outside the dead frame) */
    uint32_t ram_last;           /* last differing byte in the same memory, or 0 (RA41) */
    uint32_t irqs;               /* interrupts taken in the original's own code, not a callee (RA41) */
    uint32_t ram_other;          /* differing bytes outside ra_interrupt_memory() (RA41) */
    uint32_t dma;                /* RA42: bit n = DMA channel n moved words during the
                                    original's own run (device writes the port cannot make) */
    int decline_changed_state;
    int call_index;              /* RA_PORT_CALLS: call where lockstep failed, or -1 */
    const char *call_what;       /* what differed there (target, arguments, RAM, ...) */
    uint32_t call_addr;          /* the target or address involved */
} RADivergence;
extern RADivergence g_ra_divergences[RA_DIVERGENCE_LOG];
extern int g_ra_divergence_count;

/* diffcheck.c */
int  ra_diffcheck_run(const RANativePort *port, RANativeStats *st, struct CPUState *cpu);
void ra_diffcheck_init(void);
int  ra_diffcheck_holding(void);
RADivergence *ra_divergence_new(const RANativePort *port, const RANativeStats *st,
                                const struct CPUState *before);
/* RA41: hardware interrupts the runtime has delivered so far (monotonic). */
uint64_t ra_irqs_taken(void);
/* RA42: snapshot of the DMA channels' progress, and the channels that moved
   since a snapshot (bit n = channel n). */
typedef struct RADmaMark { uint32_t madr[7], remaining[7], chcr[7]; } RADmaMark;
void     ra_dma_mark(RADmaMark *m);
uint32_t ra_dma_moved(const RADmaMark *m);
/* RA42: the words DMA channels wrote into RAM since mark m (each channel's
   address before and after) are device writes the native port, which takes
   no guest cycles, cannot see. Copy them from now[] into native[] wherever
   native[] still equals before[] (the port did not write that byte), so the
   compare sees the port's own effects. Returns the bytes copied. */
uint32_t ra_dma_apply(const RADmaMark *m, uint8_t *native, const uint8_t *before,
                      const uint8_t *now);
/* The guest status register in CPUState.cop0; its bit 0 (IEc) enables
 * interrupts. The checkers clear it while the original's own code runs. */
#define RA_COP0_SR 12
/* RA41: the memory the RA40 acceptance rule allows a decomp body's
 * divergence in (kernel RAM, the CD library's callback word). ram_other in
 * the report counts differing bytes outside it. */
int ra_interrupt_memory(uint32_t addr);

/* callrec.c (RA14) */
void ra_callrec_init(void);
void ra_callrec_register_callees(int (*is_port)(uint32_t addr));
int  ra_callrec_run(const RANativePort *port, RANativeStats *st, struct CPUState *cpu);
int  ra_callrec_recording(void);
int  ra_callrec_replaying(void);
int  ra_callrec_holding(void);
int  ra_callrec_callee(struct CPUState *cpu, uint32_t target);
void ra_callrec_write_report(FILE *f);
/* For RA_PORT_CALLS ports: call guest function `target` with the arguments
 * already in $a0-$a3 (and $sp lowered to the original's frame), as the
 * original's `jal` at site_ra - 8 would. Returns $v0. During a check it
 * replays the recorded call instead. */
uint32_t ra_call(struct CPUState *cpu, uint32_t target, uint32_t site_ra);
uint32_t ra_call_masked(struct CPUState *cpu, uint32_t target, uint32_t site_ra, unsigned cmp_mask);
/* Before ra_call: [addr, addr + len) in the port's own frame is an input of
 * the next call (a stack local passed by pointer); compare it there. */
void ra_call_arg_span(struct CPUState *cpu, uint32_t addr, uint32_t len);
/* RA83: before ra_call: $s0-$s8 and $gp are the original's at the next call;
 * compare them there. */
void ra_call_saved_regs(void);

/* RA39: guest calls from decomp bodies dropped by a guest thread switch
 * (native/decomp_bodies.c; 0 without the decomp bodies). */
unsigned long ra_dbody_dropped_calls(void);
void ra_dbody_dropped_first(uint32_t *target, uint32_t *ra);
void ra_dbody_write_drop_escape(FILE *f);

/* RA43: resumable decomp bodies (native/decomp_bodies.c): resume overrides
 * at the call sites of the enabled ones, and their counts for the report. */
void ra_resume_register(int (*is_port)(uint32_t addr));
void ra_resume_write_report(FILE *f);

#ifdef __cplusplus
}
#endif

#endif
