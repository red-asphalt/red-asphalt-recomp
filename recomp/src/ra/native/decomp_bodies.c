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

/* ---------------------------------------------------------------------------
 * RA37: a body that calls guest functions, through guest-call thunks.
 *
 * race 0x80077C40  Race_AiPace  (decomp/src_nonmatching/race/race_80077C40.c)
 * int func_80077C40(psx_u32 e): picks the AI car's pace band from its gap
 * to the leading human and stores the band's speed cap; may roll a random
 * event; adjusts the pace record on a lap split. Frame 0x30; $v0 = s1 on
 * every return path (0x80077D50 / E04 / EAC / EF4 / F20).
 *
 * The body calls three functions by their C prototypes; CMake renames them
 * (-D) to the thunks below, which make the original's `jal` through ra_call
 * with $sp lowered to the frame. The checker compares $a0-$a3 at every
 * call, so each thunk sets the argument registers exactly as the original
 * has them at that call site (traced from its instructions), not only the
 * C arguments:
 *   0x80077CA8 func_80018640(body + 0x1C, other + 0x1C): $a0, $a1 from the
 *              body's PSX_PTR spans; $a2 / $a3 still the entry values
 *   0x80077DAC func_80013A74(range): $a0 = range; $a1 = D_800564C8 (loaded
 *              at 0x80077D24); $a2 / $a3 whatever the first callee left
 *   0x80077E78 func_800781D4(o, 0): $a0 = o, $a1 = 0; $a2 = D_800564C8
 *              (loaded at 0x80077E08); $a3 as left
 * Once a thunk has called, a stop can no longer be rolled back (the
 * callee's effects are not journalled) and aborts.
 */
#include "../native_registry.h"

int rad_race_ai_pace(psx_u32 e);

static struct CPUState *s_cpu;

static uint32_t guest_call(uint32_t target, uint32_t site_ra)
{
    ra_psx_journal_called();
    return ra_call(s_cpu, target, site_ra);
}

int rad_ai_pace_main_80018640(void *a, void *b)
{
    s_cpu->gpr[4] = ra_psx_guest_of(a);
    s_cpu->gpr[5] = ra_psx_guest_of(b);
    return (int)guest_call(0x80018640u, 0x80077CB0u);
}

int rad_ai_pace_main_80013A74(int range)
{
    s_cpu->gpr[4] = (uint32_t)range;
    s_cpu->gpr[5] = ra_lw(0x800564C8u);
    return (int)guest_call(0x80013A74u, 0x80077DB4u);
}

void rad_ai_pace_race_800781D4(void *o, int dbl)
{
    s_cpu->gpr[4] = ra_psx_guest_of(o);
    s_cpu->gpr[5] = (uint32_t)dbl;
    s_cpu->gpr[6] = ra_lw(0x800564C8u);
    (void)guest_call(0x800781D4u, 0x80077E80u);
}

int ra_dbody_race_ai_pace(struct CPUState *cpu)
{
    const uint32_t sp = cpu->gpr[29], e = A0;
    s_cpu = cpu;
    jmp_buf *jb = ra_psx_journal_begin();
    if (setjmp(*jb)) {
        cpu->gpr[29] = sp;
        return 0;                         /* rolled back before any call: decline */
    }
    cpu->gpr[29] = sp - 0x30u;
    const uint32_t v = (uint32_t)rad_race_ai_pace(e);
    ra_psx_journal_end();
    cpu->gpr[29] = sp;
    V0 = v;
    return 1;
}
