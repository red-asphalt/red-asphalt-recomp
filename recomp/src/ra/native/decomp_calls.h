/* decomp_calls.h - runtime for decomp bodies wired by thunk_gen.py (RA38).
 *
 * A body compiled in place calls its callees by their C prototypes; CMake
 * renames each callee to a generated thunk (decomp_calls.gen.c). A thunk
 *   1. finds its call site: the site graph lists, for the previous site (or
 *      the entry), the sites that can come next; the one with this callee's
 *      address is unique (thunk_gen.py rejects a body where it is not);
 *   2. sets the argument registers: the C arguments, then what the original
 *      has at that site in registers the C call does not name (a constant or
 *      a load from a fixed address); registers carried unchanged from the
 *      entry or the previous call are left as they are;
 *   3. makes the original's call through ra_call_masked() with $sp lowered
 *      to the original's frame and $ra the site's return address.
 * The wrapper (ra_dbody_<unit>_<address>) enters a context, opens a journal
 * level, runs the body and leaves; a stop before the first guest call rolls
 * back and declines.
 */
#ifndef RA_DECOMP_CALLS_H
#define RA_DECOMP_CALLS_H

#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

#include "../guest_mem.h"
#include "../native_registry.h"
#include "cpu_state.h"

typedef struct RaDSite {
    uint32_t ra;          /* the jal's return address (jal + 8) */
    uint32_t target;      /* the callee */
    uint32_t cmp;         /* argument registers the checker compares (bit n = $a<n>) */
    uint64_t next;        /* sites that can follow this one (bit per site index) */
} RaDSite;

typedef struct RaDBody {
    const RaDSite *sites;
    unsigned n;
    uint64_t first;       /* sites that can be the first call */
} RaDBody;

typedef struct RaDCtx {
    struct CPUState *cpu;
    const RaDBody *body;
    int site;             /* the last call made, -1 at the entry */
    uint32_t sp;          /* $sp at the entry */
    struct RaDCtx *prev;
} RaDCtx;

void ra_dbody_enter(RaDCtx *c, struct CPUState *cpu, const RaDBody *body, uint32_t frame);
void ra_dbody_leave(RaDCtx *c);
struct CPUState *ra_dbody_cpu(void);
int ra_dbody_site(uint32_t target);
uint32_t ra_dbody_call(int site);
void ra_dbody_stack_arg(struct CPUState *cpu, uint32_t offset, uint32_t value);
void *ra_dbody_host_ptr(uint32_t guest);
uint32_t ra_dbody_f32_bits(float f);

#endif
