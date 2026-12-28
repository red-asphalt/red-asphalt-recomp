/* guest_returns.c - finish what a guest thread switch leaves of a hand-written
 * port or wrapper (RA83; the API is in guest_returns.h).
 *
 * The framework's scheduler drops every host frame at a guest thread switch,
 * and an interrupt can ask for one inside any guest call (RA81). The thread
 * itself later returns to the call site through the dispatcher. A decomp
 * body resumes there from its record (RA43); here
 *   - a hand-written port leaves the original's own state at each call, so
 *     the original's code goes on (ra_call_exact), and the override at the
 *     site only counts it;
 *   - a wrapper's remaining work runs in the override at its caller
 *     (ra_wrap_original), which then lets the caller's code go on.
 *
 * What is open is host state: a save state or a rewind taken between a drop
 * and the return, less than a frame, does not carry it, so that one call's
 * work is lost (as every dropped call's was before).
 *
 *   RA_SWITCH_FORCE=N (test): every Nth such call asks the framework for a
 *   deferred switch of the running thread to itself, which it makes at the
 *   next interrupt poll, in the callee: the drop as it happens in play.
 */
#include "guest_returns.h"

#include "native_registry.h"
#include "ra.h"

#include <inttypes.h>
#include <stdlib.h>

#include "cpu_state.h"
#include "func_override.h"
#include "interrupts.h"
#include "psx_scheduler.h"

typedef struct {
    uint32_t ra, sp;
    int open;
    uint64_t calls, back, lost;
} ExactSite;

static ExactSite s_exact[] = {
#define RA_EXACT(unit, ra, g0, g1) { ra, 0u, 0, 0u, 0u, 0u },
#define RA_WRAP_RETURN(unit, fn, ra, g0, g1)
#include "native/guest_returns.def"
#undef RA_EXACT
#undef RA_WRAP_RETURN
};
#define EXACT_COUNT (sizeof s_exact / sizeof s_exact[0])

static const uint32_t s_wrap_returns[] = {
#define RA_EXACT(unit, ra, g0, g1)
#define RA_WRAP_RETURN(unit, fn, ra, g0, g1) ra,
#include "native/guest_returns.def"
#undef RA_EXACT
#undef RA_WRAP_RETURN
};

#define MAX_WRAPS 8
static RAWrap *s_wraps[MAX_WRAPS];
static unsigned s_nwraps;

static unsigned s_force_every;
static uint64_t s_force_n, s_requests;

int psx_deferred_switch_is_pending(void);      /* psxrecomp runtime interrupts.c */

static void request_switch(struct CPUState *cpu)
{
    if (!s_force_every || ++s_force_n % s_force_every) return;
    const uint32_t tcb = psx_sched_current_tcb(cpu);
    if (!tcb || psx_deferred_switch_is_pending()) return;
    PsxIrqResumeTiming t;
    interrupts_resume_timing_get(&t);
    t.defer_from = t.defer_target = tcb;
    t.defer_pending = 1u;
    interrupts_resume_timing_set(&t);
    s_requests++;
}

uint32_t ra_call_exact(struct CPUState *cpu, uint32_t frame, uint32_t target, uint32_t site_ra)
{
    ra_call_arg_span(cpu, cpu->gpr[29], frame);
    ra_call_saved_regs();
    if (ra_callrec_replaying()) return ra_call(cpu, target, site_ra);
    ExactSite *s = NULL;
    for (size_t i = 0; i < EXACT_COUNT && !s; i++)
        if (s_exact[i].ra == site_ra) s = &s_exact[i];
    if (s) {
        if (s->open) s->lost++;
        s->calls++;
        s->sp = cpu->gpr[29];
        s->open = 1;
    }
    request_switch(cpu);
    const uint32_t r = ra_call(cpu, target, site_ra);
    if (s) s->open = 0;
    return r;
}

int ra_wrap_original(struct CPUState *cpu, RAWrap *w)
{
    if (!w->known && s_nwraps < MAX_WRAPS) {
        w->known = 1;
        s_wraps[s_nwraps++] = w;
    }
    if (w->open) w->lost++;
    w->calls++;
    w->sp = cpu->gpr[29];
    w->ra = cpu->gpr[31];
    int listed = 0;
    for (size_t i = 0; i < sizeof s_wrap_returns / sizeof s_wrap_returns[0]; i++)
        listed |= s_wrap_returns[i] == w->ra;
    if (!listed) w->unlisted++;
    w->open = 1;
    request_switch(cpu);
    ra_option_original(cpu, w->fn);
    w->open = 0;
    w->after(cpu, w->v);
    return 1;
}

void ra_guest_returned(struct CPUState *cpu, uint32_t ra)
{
    const uint32_t sp = cpu->gpr[29];
    for (size_t i = 0; i < EXACT_COUNT; i++)
        if (s_exact[i].open && s_exact[i].ra == ra && s_exact[i].sp == sp) {
            s_exact[i].open = 0;
            s_exact[i].back++;
        }
    for (unsigned i = 0; i < s_nwraps; i++) {
        RAWrap *w = s_wraps[i];
        if (w->open && w->ra == ra && w->sp == sp) {
            w->open = 0;
            w->back++;
            w->after(cpu, w->v);
        }
    }
}

/* One override per listed address; the guest's own code always goes on. */
#define RA_EXACT(unit, ra, g0, g1) \
    static int unit##_##ra##_ret(struct CPUState *cpu) { ra_guest_returned(cpu, ra); return 0; }
#define RA_WRAP_RETURN(unit, fn, ra, g0, g1) RA_EXACT(unit, ra, g0, g1)
#include "native/guest_returns.def"
#undef RA_EXACT
#undef RA_WRAP_RETURN

static const struct { const char *id; uint32_t ra; FuncOverrideFn fn; uint32_t guard[2]; } s_returns[] = {
#define RA_EXACT(unit, ra, g0, g1) { "ra.return." #ra, ra, unit##_##ra##_ret, { g0, g1 } },
#define RA_WRAP_RETURN(unit, fn, ra, g0, g1) RA_EXACT(unit, ra, g0, g1)
#include "native/guest_returns.def"
#undef RA_EXACT
#undef RA_WRAP_RETURN
};

void ra_guest_returns_register(void)
{
    const char *f = getenv("RA_SWITCH_FORCE");
    s_force_every = f ? (unsigned)strtoul(f, NULL, 0) : 0u;
    if (s_force_every) ra_log("guest returns: a thread switch asked for in every %u. call", s_force_every);
    for (size_t i = 0; i < sizeof s_returns / sizeof s_returns[0]; i++) {
        const int rc = func_override_add_guarded(s_returns[i].id, s_returns[i].ra, s_returns[i].fn,
                                                 s_returns[i].guard, 2, 0);
        /* FO_ERR_DUPLICATE: a body's resume override is there and calls
         * ra_guest_returned itself. */
        if (rc != FO_OK && rc != FO_ERR_DUPLICATE)
            ra_log("guest returns: %s not registered (func_override error %d)", s_returns[i].id, rc);
    }
}

void ra_guest_returns_write_report(FILE *f)
{
    fprintf(f, " \"guest_returns\": {\"force\": %u, \"requests\": %" PRIu64 ", \"exact\": [\n",
            s_force_every, s_requests);
    for (size_t i = 0; i < EXACT_COUNT; i++)
        fprintf(f, "  {\"ra\": \"0x%08X\", \"calls\": %" PRIu64 ", \"back\": %" PRIu64
                ", \"lost\": %" PRIu64 ", \"open\": %d}%s\n", (unsigned)s_exact[i].ra, s_exact[i].calls,
                s_exact[i].back, s_exact[i].lost, s_exact[i].open, i + 1 < EXACT_COUNT ? "," : "");
    fprintf(f, " ], \"wraps\": [\n");
    for (unsigned i = 0; i < s_nwraps; i++) {
        const RAWrap *w = s_wraps[i];
        fprintf(f, "  {\"name\": \"%s\", \"calls\": %" PRIu64 ", \"back\": %" PRIu64 ", \"lost\": %" PRIu64
                ", \"unlisted\": %" PRIu64 ", \"open\": %d}%s\n", w->name, w->calls, w->back, w->lost,
                w->unlisted, w->open, i + 1 < s_nwraps ? "," : "");
    }
    fprintf(f, " ]},\n");
}
