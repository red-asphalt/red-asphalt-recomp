/* decomp_bodies.c - RA13: the matching decomp's own NON_MATCHING bodies,
 * compiled in place from RA_DECOMP_ROOT (no source copied into this tree).
 *
 * The bodies reach guest memory only through the decomp's port-only
 * accessor API (decomp/include_port/psx_mem.h: psx_r8/16/32, psx_w8/16/32,
 * ...), which guest_mem.c implements over guest RAM. Each wrapper below
 * passes the guest argument registers to the body as guest addresses /
 * words and puts the body's return value in $v0.
 *
 * A body cannot validate its spans before its first store, so the wrapper
 * opens the write journal (guest_mem.h): a store records the bytes it
 * replaces; an unmapped or misaligned access rolls them back and long-jumps
 * here, and the port declines (the original runs on untouched state).
 *
 * Only leaf bodies are wired up (no guest callees, no own-frame records):
 * for those every store is journalled, so a decline is exact. $v0 is the
 * body's return value on every path of these four (traced in each model's
 * instruction trace), which the differential checker compares strictly.
 *
 * Sources (decomp/src_nonmatching/models/, callee access models with
 * instruction traces; guest-address variants):
 *   main 0x800288F0  memset-class fill      main_800288F0.c
 *   main 0x80028A08  strcmp-class compare   main_80028A08.c
 *   main 0x80028AB0  strlen-class length    main_80028AB0.c
 *   main 0x80039FE0  scale a matrix's rotation by a vector (five words)  main_80039FE0.c
 */
#include "guest_mem.h"

#include <setjmp.h>
#include <stdint.h>

#include "cpu_state.h"

typedef unsigned int psx_u32;

psx_u32 func_800288F0_guest(psx_u32 dst, psx_u32 value, psx_u32 size);
int func_80028A08_guest(psx_u32 s1, psx_u32 s2);
int func_80028AB0_guest(psx_u32 s);
psx_u32 func_80039FE0_guest(psx_u32 m, psx_u32 v);

#define A0 (cpu->gpr[4])
#define A1 (cpu->gpr[5])
#define A2 (cpu->gpr[6])
#define V0 (cpu->gpr[2])

/* Run `body_call` (an expression giving $v0) under the journal. */
#define RA_DECOMP_BODY(body_call)                                   \
    do {                                                            \
        jmp_buf *jb_ = ra_psx_journal_begin();                      \
        if (setjmp(*jb_)) return 0;  /* rolled back: decline */     \
        const uint32_t v_ = (uint32_t)(body_call);                  \
        ra_psx_journal_end();                                       \
        V0 = v_;                                                    \
        return 1;                                                   \
    } while (0)

int ra_dbody_main_memset(struct CPUState *cpu)
{
    RA_DECOMP_BODY(func_800288F0_guest(A0, A1, A2));
}

int ra_dbody_main_strcmp(struct CPUState *cpu)
{
    RA_DECOMP_BODY(func_80028A08_guest(A0, A1));
}

int ra_dbody_main_strlen(struct CPUState *cpu)
{
    RA_DECOMP_BODY(func_80028AB0_guest(A0));
}

int ra_dbody_main_mat_scale(struct CPUState *cpu)
{
    RA_DECOMP_BODY(func_80039FE0_guest(A0, A1));
}
