/* decomp_calls.h - runtime for decomp bodies wired by thunk_gen.py (RA38).
 *
 * A body compiled in place calls its callees by their C prototypes; CMake
 * renames each callee to a generated thunk (decomp_calls.gen.c). A thunk
 *   1. finds its call site: the site graph lists, for the previous site (or
 *      the entry), the sites that can come next; the one with this callee's
 *      address is unique, or (RA48) unique among the sites this C call can
 *      be: a callee with such a choice gets one thunk per C call
 *      (thunk_gen.py rejects a body where neither tells);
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
    uint32_t resume;      /* RA43: 1 + its g_ra_dresume index for a resume point
                             (RA81: every call); 0 otherwise */
} RaDSite;

typedef struct RaDBody {
    const RaDSite *sites;
    unsigned n;
    uint64_t first;       /* sites that can be the first call */
    uint32_t resumable;   /* RA43: has resume points (a record in its frame) */
    uint32_t rec_off;     /* RA43: the record's offset from the lowered $sp */
    uint32_t val_off;     /* RA81: its variables' offset: after its two header words,
                             or below them, in the callee's register argument area */
} RaDBody;

#define RA_DBODY_FRAMES 4

typedef struct RaDCtx {
    struct CPUState *cpu;
    const RaDBody *body;
    int site;             /* the last call made, -1 at the entry */
    uint32_t sp;          /* $sp at the entry */
    struct RaDCtx *prev;
    uint32_t ra;          /* RA43: $ra at the entry */
    uint32_t rec;         /* RA43: the record (0: the body has no resume points) */
    uint32_t val;         /* RA81: the record's variables */
    jmp_buf *force;       /* RA43: forced-resume exit (RA_RESUME_FORCE) */
    unsigned rpoint;      /* RA67: the resume point of the call being made */
    uint32_t target;      /* RA86: the callee of the call through a pointer being made (0: the site's) */
    int v0_set;           /* RA86: the body gave its $v0 (ra_dbody_v0) */
    uint32_t v0;
    int nframe;           /* RA86: frame records the checker compares at each call */
    struct { uint32_t addr, len; } frame[RA_DBODY_FRAMES];
} RaDCtx;

/* RA43: a call site where a thread switch can drop the port (RA81: every
 * call: an interrupt can switch inside any callee). A resume override at its
 * return address continues the body there after a switch (decomp_bodies.c;
 * table and trampolines generated in decomp_calls.gen.c). */
typedef struct RaDResume {
    const char *id;       /* override id: "<port>@<return address>" */
    uint32_t ra;          /* the jal's return address */
    uint32_t port;        /* the body's entry */
    uint32_t guard[2];    /* the instruction words at ra */
    uint32_t rec_off;     /* the record's offset from the lowered $sp */
    int site;             /* the site index in the body's table */
    unsigned points;      /* RA67: the body's resume points (1..points) */
    int (*resume)(struct CPUState *cpu, int site, uint32_t entry_ra);
    int (*override)(struct CPUState *cpu);
} RaDResume;

extern const RaDResume g_ra_dresume[];
extern const unsigned g_ra_dresume_count;

void ra_dbody_enter(RaDCtx *c, struct CPUState *cpu, const RaDBody *body, uint32_t frame);
void ra_dbody_leave(RaDCtx *c);
struct CPUState *ra_dbody_cpu(void);
int ra_dbody_site(uint32_t target);
/* RA48 */
int ra_dbody_site_in(uint32_t target, uint64_t occ);
uint32_t ra_dbody_call(int site);
/* RA86: a call through a pointer: the address the next call goes to */
void ra_dbody_target(uint32_t target);
/* RA86: what c_port.py bodies call: the value the original leaves in $v0, and
 * a local record in the original's frame, named for the checker */
void ra_dbody_v0(unsigned int v);
void ra_dbody_frame(unsigned int addr, unsigned int len);
unsigned int ra_dbody_local(unsigned int off);          /* RA87 */
unsigned int ra_dbody_home(unsigned int arg);
/* RA43 */
uint32_t ra_dbody_rcall(int site);
void ra_dbody_resumed(RaDCtx *c, int site, uint32_t entry_ra);
void ra_dbody_forced(RaDCtx *c);
int ra_dbody_resume(struct CPUState *cpu, unsigned index);
void ra_dbody_stack_arg(struct CPUState *cpu, uint32_t offset, uint32_t value);
void *ra_dbody_host_ptr(uint32_t guest);
uint32_t ra_dbody_f32_bits(float f);
/* RA67: word w (0: low, 1: high) of a double argument, as o32 passes it */
uint32_t ra_dbody_f64_word(double d, unsigned w);

#endif
