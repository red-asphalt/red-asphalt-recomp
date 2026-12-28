/* native_registry.c - registration, selection and statistics for native ports.
 * See native_registry.h. */
#include "native_registry.h"
#include "ra.h"
#include "guest_mem.h"
#include "guest_returns.h"

#include <ctype.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cpu_state.h"
#include "debug_server.h"
#include "func_override.h"
#include "mod_plugins.h"
#include "psx_cycles.h"

/* Port descriptors, one per line of native/ports.def. */
#define RA_PORT(sym, addr, unit, name, src, credit, flags, dead, g0, g1) \
    int sym(struct CPUState *cpu);
#include "native/ports.def"
#undef RA_PORT

static const RANativePort s_ports[] = {
#define RA_PORT(sym, addr, unit, name, src, credit, flags, dead, g0, g1) \
    { addr, unit, name, src, sym, credit, flags, dead, { g0, g1 } },
#include "native/ports.def"
#undef RA_PORT
};
#define RA_PORT_COUNT ((int)(sizeof s_ports / sizeof s_ports[0]))

static RANativeStats s_stats[sizeof s_ports / sizeof s_ports[0]];
static int s_enabled[sizeof s_ports / sizeof s_ports[0]];
static uint32_t s_check_every;   /* 0 = no differential checks */
static uint64_t s_check_warmup = 4096;

/* One trampoline per port: func_override hands us only the CPU state. */
#define RA_PORT(sym, addr, unit, name, src, credit, flags, dead, g0, g1) \
    static int sym##_tramp(struct CPUState *cpu);
#include "native/ports.def"
#undef RA_PORT

static const FuncOverrideFn s_tramps[] = {
#define RA_PORT(sym, addr, unit, name, src, credit, flags, dead, g0, g1) sym##_tramp,
#include "native/ports.def"
#undef RA_PORT
};

enum {
#define RA_PORT(sym, addr, unit, name, src, credit, flags, dead, g0, g1) sym##_index,
#include "native/ports.def"
#undef RA_PORT
};

#define RA_PORT(sym, addr, unit, name, src, credit, flags, dead, g0, g1) \
    static int sym##_tramp(struct CPUState *cpu) { return ra_native_enter(&s_ports[sym##_index], cpu); }
#include "native/ports.def"
#undef RA_PORT

/* RA83: the options' wrappers (ra_option_wrap). A refused one stays listed,
 * with its code, for the report: nothing shows the log in a normal build. */
#define RA_MAX_OPTIONS 12
static struct {
    const char *id;
    uint32_t addr, guard[2];
    RANativeFn fn;
    int rc, port;                /* port: index of the port it runs, or -1 */
    uint64_t calls;
} s_options[RA_MAX_OPTIONS];
static int s_noptions;

static int option_enter(int k, struct CPUState *cpu)
{
    if (ra_callrec_recording() && ra_callrec_callee(cpu, s_options[k].addr)) return 1;
    s_options[k].calls++;
    return s_options[k].fn(cpu);
}

#define RA_OPTION_SLOTS(X) X(0) X(1) X(2) X(3) X(4) X(5) X(6) X(7) X(8) X(9) X(10) X(11)
#define X(k) static int option_tramp_##k(struct CPUState *cpu) { return option_enter(k, cpu); }
RA_OPTION_SLOTS(X)
#undef X
static const FuncOverrideFn s_option_tramps[RA_MAX_OPTIONS] = {
#define X(k) option_tramp_##k,
RA_OPTION_SLOTS(X)
#undef X
};

static int option_at(uint32_t addr, const uint32_t *guard)
{
    for (int k = 0; k < s_noptions; k++)
        if (s_options[k].rc == FO_OK && ((s_options[k].addr ^ addr) & 0x1FFFFFFFu) == 0u &&
            (!guard || (s_options[k].guard[0] == guard[0] && s_options[k].guard[1] == guard[1])))
            return k;
    return -1;
}

int ra_option_wrap(const char *id, uint32_t addr, RANativeFn fn, const uint32_t guard[2])
{
    if (s_noptions >= RA_MAX_OPTIONS) return FO_ERR_FULL;
    const int k = s_noptions++;
    s_options[k].id = id;
    s_options[k].addr = addr;
    s_options[k].guard[0] = guard[0];
    s_options[k].guard[1] = guard[1];
    s_options[k].fn = fn;
    s_options[k].port = -1;
    s_options[k].rc = func_override_add_guarded(id, addr, s_option_tramps[k], guard, 2, FO_CREDIT_SELF);
    return s_options[k].rc;
}

void ra_option_original(struct CPUState *cpu, uint32_t addr)
{
    const int k = option_at(addr, NULL);
    if (k >= 0 && s_options[k].port >= 0 && ra_native_enter(&s_ports[s_options[k].port], cpu)) return;
    func_override_call_original(cpu);
}

/* A port is registered at this address (callee recorders skip those:
 * ra_native_enter records them itself). */
static int port_registered(uint32_t addr)
{
    for (int i = 0; i < RA_PORT_COUNT; i++)
        if (s_enabled[i] && ((s_ports[i].address ^ addr) & 0x1FFFFFFFu) == 0u) return 1;
    return 0;
}

/* Callee recorders also skip an option's address: option_enter records. */
static int port_or_option(uint32_t addr)
{
    return port_registered(addr) || option_at(addr, NULL) >= 0;
}

/* RA40: accepted decomp bodies whose source changed since they were checked
 * (the build compares each pin in decomp_calls.toml with the checkout and
 * names the changed ones in RA_DBODY_CHANGED, ",Name,Name,"). They stay
 * opt-in until checked and accepted again. */
static int source_changed(const RANativePort *p)
{
#ifdef RA_DBODY_CHANGED
    char key[96];
    snprintf(key, sizeof key, ",%s,", p->name);
    return strstr(RA_DBODY_CHANGED, key) != NULL;
#else
    (void)p;
    return 0;
#endif
}

static int selected(const RANativePort *p, const char *spec)
{
    if (spec && !strcmp(spec, "everything"))
        return 1;
    if (!spec || !*spec || !strcmp(spec, "all") || !strcmp(spec, "1") || !strcmp(spec, "on"))
        return (p->flags & RA_PORT_OPT_IN) == 0 && !source_changed(p);
    if (!strcmp(spec, "0") || !strcmp(spec, "off") || !strcmp(spec, "none"))
        return 0;
    char buf[8192];
    snprintf(buf, sizeof buf, "%s", spec);
    for (char *tok = strtok(buf, ", "); tok; tok = strtok(NULL, ", ")) {
        if (!strcmp(tok, p->name)) return 1;
        /* RA79: a name prefix ending in '*' ("Matched*": every matched body) */
        size_t tl = strlen(tok);
        if (tl > 1 && tok[tl - 1] == '*' && !strncmp(tok, p->name, tl - 1)) return 1;
        /* RA43: "all" in a list adds the default set (all,ResumeText) */
        if (!strcmp(tok, "all") && (p->flags & RA_PORT_OPT_IN) == 0 && !source_changed(p)) return 1;
        char *end = NULL;
        unsigned long a = strtoul(tok, &end, 16);
        if (end && *end == '\0' && (uint32_t)a == p->address) return 1;
    }
    return 0;
}

static int stats_command(const char *args, char *reply, int cap)
{
    (void)args;
    int n = snprintf(reply, (size_t)cap, "ra_native: %d ports, check_every=%u\n",
                     RA_PORT_COUNT, (unsigned)s_check_every);
    for (int i = 0; i < RA_PORT_COUNT && n < cap; i++) {
        const RANativeStats *s = &s_stats[i];
        n += snprintf(reply + n, (size_t)(cap - n),
            "%s %s 0x%08X %-24s on=%d calls=%" PRIu64 " handled=%" PRIu64 " declined=%" PRIu64
            " checked=%" PRIu64 " match=%" PRIu64 " diverged=%" PRIu64 "\n",
            s_ports[i].unit, s_enabled[i] ? "+" : "-", (unsigned)s_ports[i].address,
            s_ports[i].name, s_enabled[i], s->calls, s->handled, s->declined,
            s->checked, s->check_match, s->check_diverged);
    }
    return 1;
}

#ifndef RA_DECOMP_BODIES
unsigned long ra_dbody_dropped_calls(void) { return 0; }
void ra_dbody_dropped_first(uint32_t *target, uint32_t *ra) { *target = 0u; *ra = 0u; }
void ra_dbody_write_drop_escape(FILE *f) { (void)f; }
void ra_resume_register(int (*is_port)(uint32_t addr)) { (void)is_port; }
void ra_resume_write_report(FILE *f) { (void)f; }
#endif

static void dropped_vblank(void)
{
    (void)ra_dbody_dropped_calls();
}

/* RA70: a body generated or hand-wired from the decomp's nonmatching
 * sources (its decomp_source path), not a hand-written port. */
static int is_decomp_body(const RANativePort *p)
{
    static const char k[] = "decomp/src_nonmatching/";
    return strncmp(p->decomp_source, k, sizeof k - 1) == 0;
}

/* RA69: while a check runs the original with interrupts held, debug
 * commands wait: the runtime services them at its interrupt checks even
 * with interrupts off, and a test route's memory write landing there would
 * reach the original's side of the comparison only. */
static uint64_t s_debug_held;

static int ra_check_holding(void)
{
    if (!ra_diffcheck_holding() && !ra_callrec_holding()) return 0;
    s_debug_held++;
    return 1;
}

void ra_native_register_all(void)
{
    const char *spec = getenv("RA_NATIVE");
    const char *chk = getenv("RA_NATIVE_CHECK");
    const char *warm = getenv("RA_NATIVE_CHECK_WARMUP");
    s_check_every = chk ? (uint32_t)strtoul(chk, NULL, 0) : 0u;
    if (warm) s_check_warmup = strtoull(warm, NULL, 0);
    if (s_check_every) ra_diffcheck_init();

    int on = 0;
    /* RA70: decomp bodies first, then the hand-written ports. A decomp body
     * owns its function; a hand-written port of the same function (RA12's
     * SegPlaneIntersect, TrackSegNext, TrackSegFlags) runs only when the
     * body is off (opt-in, not named, or its source changed). */
    for (int pass = 0; pass < 2; pass++)
    for (int i = 0; i < RA_PORT_COUNT; i++) {
        const RANativePort *p = &s_ports[i];
        if (is_decomp_body(p) != (pass == 0)) continue;
        if (!selected(p, spec)) {
            if (source_changed(p))
                ra_log("native port %s left off: its decomp source changed since it was accepted",
                       p->name);
            continue;
        }
        /* FO_CREDIT_SELF: ra_native_enter charges the port's credit itself,
         * and a checked call runs the original, which charges its own. */
        int rc = func_override_add_guarded(p->name, p->address, s_tramps[i],
                                           p->guard, 2, FO_CREDIT_SELF);
        if (rc == FO_ERR_DUPLICATE) {
            /* RA40, RA83: an option registered first owns this address and
             * runs the port as its original (ra_option_original). */
            const int k = option_at(p->address, p->guard);
            if (k >= 0 && s_options[k].port < 0) {
                s_options[k].port = i;
                s_enabled[i] = 1;
                on++;
                continue;
            }
            /* RA65: a port of the same function registered earlier wins
             * (RA70: a decomp body, before a hand-written port). */
            ra_log("native port %s (0x%08X) left off: an earlier port owns that function",
                   p->name, (unsigned)p->address);
            continue;
        }
        if (rc != FO_OK) {
            ra_log("native port %s (0x%08X) not registered: func_override error %d",
                   p->name, (unsigned)p->address, rc);
            continue;
        }
        s_enabled[i] = 1;
        on++;
    }
    if (s_check_every) {
        /* Callee recorders exist only in check runs: in normal play an
         * RA_PORT_CALLS port's ra_call is a plain guest call. */
        ra_callrec_init();
        ra_callrec_register_callees(port_or_option);
        /* RA_NATIVE_CHECK_HOLD=0: commands may land inside a check (the
         * negative control for the hold). */
        const char *hold = getenv("RA_NATIVE_CHECK_HOLD");
        if (!hold || atoi(hold) != 0) debug_server_set_hold(ra_check_holding);
        else ra_log("diffcheck: debug commands not held during checks (RA_NATIVE_CHECK_HOLD=0)");
    }
    ra_resume_register(port_registered);
    psx_mod_register_command("ra_native", stats_command);
    /* RA39: notice a dropped guest call even when no body runs after it. */
    if (on) psx_mod_register_vblank_plugin("ra.native.dropped", dropped_vblank);
    ra_log("native ports: %d of %d enabled%s", on, RA_PORT_COUNT,
           s_check_every ? " (differential check on)" : "");
}

int ra_native_enter(const RANativePort *port, struct CPUState *cpu)
{
    const int idx = (int)(port - s_ports);
    RANativeStats *st = &s_stats[idx];
    /* Reached as a callee while another port's original is being recorded
     * (callrec.c): record it, or let the original run when nested. */
    if (ra_callrec_recording())
        return ra_callrec_callee(cpu, port->address);
    st->calls++;
    if (s_check_every && (port->flags & (RA_PORT_PURE | RA_PORT_CALLS)) &&
        (st->calls <= s_check_warmup || (st->calls % s_check_every) == 0)) {
        return (port->flags & RA_PORT_CALLS) ? ra_callrec_run(port, st, cpu)
                                             : ra_diffcheck_run(port, st, cpu);
    }
    if (port->fn(cpu)) {
        st->handled++;
        if (port->credit) psx_advance_cycles(port->credit);
        return 1;
    }
    st->declined++;
    return 0;
}

void ra_native_write_report(void)
{
    const char *path = getenv("RA_NATIVE_REPORT");
    if (!path || !*path) path = "ra_native_report.json";
    FILE *f = fopen(path, "w");
    if (!f) return;
    fprintf(f, "{\n \"schema\": \"red-asphalt native ports v1\",\n \"check_every\": %u,\n"
               " \"debug_held\": %" PRIu64 ",\n \"ports\": [\n",
            (unsigned)s_check_every, s_debug_held);
    for (int i = 0; i < RA_PORT_COUNT; i++) {
        const RANativePort *p = &s_ports[i];
        const RANativeStats *s = &s_stats[i];
        const double avg = s->orig_cycles_samples ?
            (double)s->orig_cycles_total / (double)s->orig_cycles_samples : 0.0;
        const double self = s->orig_cycles_samples ?
            (double)(s->orig_cycles_total - s->callee_cycles_total) / (double)s->orig_cycles_samples : 0.0;
        fprintf(f,
            "  {\"unit\": \"%s\", \"address\": \"0x%08X\", \"name\": \"%s\", \"decomp_source\": \"%s\","
            " \"enabled\": %s, \"credit\": %u, \"calls\": %" PRIu64 ", \"handled\": %" PRIu64
            ", \"declined\": %" PRIu64 ", \"checked\": %" PRIu64 ", \"check_match\": %" PRIu64
            ", \"check_diverged\": %" PRIu64 ", \"check_declined\": %" PRIu64
            ", \"check_skipped\": %" PRIu64 ", \"calls_recorded\": %" PRIu64
            ", \"check_abandoned\": %" PRIu64 ", \"check_switched\": %" PRIu64
            ", \"check_dma_bytes\": %" PRIu64
            ", \"original_cycles\": {\"samples\": %" PRIu64 ", \"min\": %u, \"avg\": %.1f, \"max\": %u"
            ", \"self_avg\": %.1f}}%s\n",
            p->unit, (unsigned)p->address, p->name, p->decomp_source,
            s_enabled[i] ? "true" : "false", (unsigned)p->credit, s->calls, s->handled,
            s->declined, s->checked, s->check_match, s->check_diverged, s->check_declined,
            s->check_skipped, s->calls_recorded, s->check_abandoned, s->check_switched,
            s->check_dma_bytes,
            s->orig_cycles_samples, (unsigned)(s->orig_cycles_samples ? s->orig_cycles_min : 0u),
            avg, (unsigned)s->orig_cycles_max, self, i + 1 < RA_PORT_COUNT ? "," : "");
    }
    fprintf(f, " ],\n \"options\": [\n");
    for (int k = 0; k < s_noptions; k++)
        fprintf(f, "  {\"name\": \"%s\", \"address\": \"0x%08X\", \"registered\": %s, \"port\": \"%s\","
                   " \"calls\": %" PRIu64 "}%s\n",
                s_options[k].id, (unsigned)s_options[k].addr, s_options[k].rc == FO_OK ? "true" : "false",
                s_options[k].port >= 0 ? s_ports[s_options[k].port].name : "", s_options[k].calls,
                k + 1 < s_noptions ? "," : "");
    fprintf(f, " ],\n");
    if (s_check_every) ra_callrec_write_report(f);
    ra_resume_write_report(f);
    ra_guest_returns_write_report(f);
    fprintf(f, " \"dropped_guest_calls\": %lu,\n", ra_dbody_dropped_calls());
    {
        uint32_t dt, dra;
        ra_dbody_dropped_first(&dt, &dra);
        fprintf(f, " \"dropped_first\": {\"target\": \"0x%08X\", \"ra\": \"0x%08X\"},\n",
                (unsigned)dt, (unsigned)dra);
    }
    ra_dbody_write_drop_escape(f);
    ra_psx_write_stop_report(f);
    fprintf(f, " \"divergences_total\": %d,\n \"divergences\": [\n", g_ra_divergence_count);
    const int n = g_ra_divergence_count < RA_DIVERGENCE_LOG ? g_ra_divergence_count : RA_DIVERGENCE_LOG;
    for (int i = 0; i < n; i++) {
        const RADivergence *d = &g_ra_divergences[i];
        fprintf(f,
            "  {\"port\": \"%s\", \"call\": %" PRIu64 ", \"a0\": \"0x%08X\", \"a1\": \"0x%08X\","
            " \"a2\": \"0x%08X\", \"a3\": \"0x%08X\", \"sp\": \"0x%08X\", \"ra\": \"0x%08X\","
            " \"reg\": %d, \"reg_native\": \"0x%08X\", \"reg_original\": \"0x%08X\","
            " \"ram_addr\": \"0x%08X\", \"ram_bytes\": %u, \"ram_last\": \"0x%08X\","
            " \"irqs\": %u, \"ram_other\": %u, \"dma\": \"0x%02X\", \"decline_changed_state\": %s,"
            " \"call_index\": %d, \"call_what\": \"%s\", \"call_addr\": \"0x%08X\"}%s\n",
            d->port, d->call, (unsigned)d->args[0], (unsigned)d->args[1], (unsigned)d->args[2],
            (unsigned)d->args[3], (unsigned)d->sp, (unsigned)d->ra, d->reg, (unsigned)d->reg_native,
            (unsigned)d->reg_original, (unsigned)d->ram_addr, (unsigned)d->ram_bytes,
            (unsigned)d->ram_last, (unsigned)d->irqs, (unsigned)d->ram_other, (unsigned)d->dma,
            d->decline_changed_state ? "true" : "false", d->call_index,
            d->call_what ? d->call_what : "", (unsigned)d->call_addr, i + 1 < n ? "," : "");
    }
    fprintf(f, " ]\n}\n");
    fclose(f);
}
