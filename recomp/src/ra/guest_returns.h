/* guest_returns.h - host code around a guest call that a guest thread switch
 * can drop (RA83; documentation/03-hybrid-decomp-bridge.md "Host frames and
 * thread switches"). */
#ifndef RA_GUEST_RETURNS_H
#define RA_GUEST_RETURNS_H

#include <stdint.h>
#include <stdio.h>

#ifdef __cplusplus
extern "C" {
#endif

struct CPUState;

/* A wrapper with work after the original: `after` runs once the wrapped
 * function has returned to its caller, from ra_wrap_original as usual, or,
 * when a switch dropped the wrapper's frame, from an override at the return
 * address. So nothing the work needs may live on the host stack: it is in
 * v[], set before the call. Every caller of a wrapped function is listed in
 * native/guest_returns.def (RA_WRAP_RETURN). */
#define RA_WRAP_VALUES 6
typedef struct RAWrap {
    const char *name;
    uint32_t fn;                 /* the wrapped function (ra_option_wrap) */
    void (*after)(struct CPUState *cpu, const uint32_t *v);
    uint32_t v[RA_WRAP_VALUES];
    /* The rest is guest_returns.c's. */
    uint32_t sp, ra;
    int open, known;
    uint64_t calls, back, lost, unlisted;
} RAWrap;

/* Run the wrapped original, then w->after. Returns 1 (handled). */
int ra_wrap_original(struct CPUState *cpu, RAWrap *w);

/* A hand-written RA_PORT_CALLS port's guest call with the guest state the
 * original has there: $s0-$s8 as the original holds them at its jal, and its
 * whole frame, [$sp, $sp + frame), with the registers it saved. A switch
 * that drops the port then leaves nothing undone: the thread returns to
 * site_ra in the original's own code, which finishes the function. The
 * checker compares those registers and the frame at the call
 * (RA_PORT_CALLS). site_ra is listed in native/guest_returns.def (RA_EXACT). */
uint32_t ra_call_exact(struct CPUState *cpu, uint32_t frame, uint32_t target, uint32_t site_ra);

/* A resume override (decomp_bodies.c) at a return address also listed here
 * asks first: one address holds one override. */
void ra_guest_returned(struct CPUState *cpu, uint32_t ra);

/* Register the overrides at the listed return addresses, after the bodies'
 * resume overrides. */
void ra_guest_returns_register(void);
void ra_guest_returns_write_report(FILE *f);

#ifdef __cplusplus
}
#endif

#endif
