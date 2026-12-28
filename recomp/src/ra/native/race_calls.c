/* race_calls.c - native ports of RACE routines that call other guest
 * functions (RA14 prototypes).
 *
 * Each is ported from the matching decomp's MATCHED C (cited per function)
 * in that C's order. Guest calls go through ra_call_exact() with the original call
 * site's return address, after lowering $sp to the original's frame, so a
 * callee sees the same $sp, $ra and arguments as under the original and a
 * stack local passed by pointer sits at the original's address. The checker
 * (callrec.c) records the original's calls and replays them to the port,
 * comparing every call boundary; see native_registry.h (RA_PORT_CALLS).
 *
 * Thread switches (RA83): a guest thread switch inside a callee drops the
 * port's host frame, and the thread later returns to the call site in the
 * original's code. So each port saves the registers the original saves, in
 * the original's frame slots, and holds the original's $s registers at each
 * call (ra_call_exact): the original's code can take over at any of them.
 *
 * Decline rules: every guest span the port itself touches is validated
 * before its first store or call. $v0 is what the original leaves (noted).
 */
#include "../guest_mem.h"
#include "../guest_returns.h"
#include "../native_registry.h"
#include "cpu_state.h"

#define A0 (cpu->gpr[4])
#define A1 (cpu->gpr[5])
#define A2 (cpu->gpr[6])
#define V0 (cpu->gpr[2])
#define SP (cpu->gpr[29])
#define RA (cpu->gpr[31])
#define S0 (cpu->gpr[16])
#define S1 (cpu->gpr[17])
#define S2 (cpu->gpr[18])

/* ---------------------------------------------------------------------------
 * race 0x80066B10  CarMoveStep  (decomp/src/race/race_80066B10.c, 124 bytes)
 *
 * void func_80066B10(unsigned char *car, Vec3 *d, int *heading)
 * v = *d + car[+0x4A0..+0x4A8] (a stack local, frame 0x28, v at $sp+0x10),
 * then MoverPlace(car + 0x468, &v), the car update func_80067058(car) and
 * VelocityDamp(car + 0x45C). $v0: VelocityDamp's.
 */
int ra_race_car_move_step(CPUState *cpu)
{
    const uint32_t car = A0, d = A1, sp = SP;
    const uint32_t frame = sp - 0x28u, v = frame + 0x10u;
    if (!ra_span_ok(d, 12u, 4u) || !ra_span_ok(car + 0x4A0u, 12u, 4u) || !ra_span_ok(frame, 0x28u, 4u))
        return 0;
    ra_sw(v + 0u, (uint32_t)ra_add((int32_t)ra_lw(d + 0u), (int32_t)ra_lw(car + 0x4A0u)));
    ra_sw(v + 4u, (uint32_t)ra_add((int32_t)ra_lw(d + 4u), (int32_t)ra_lw(car + 0x4A4u)));
    ra_sw(v + 8u, (uint32_t)ra_add((int32_t)ra_lw(d + 8u), (int32_t)ra_lw(car + 0x4A8u)));
    ra_sw(frame + 0x20u, S0);
    ra_sw(frame + 0x24u, RA);
    SP = frame;
    S0 = car;
    A0 = car + 0x468u;
    A1 = v;
    ra_call_exact(cpu, 0x28u, 0x800679F4u, 0x80066B64u);
    A0 = car;
    ra_call_exact(cpu, 0x28u, 0x80067058u, 0x80066B6Cu);
    S0 = car + 0x45Cu;
    A0 = S0;
    ra_call_exact(cpu, 0x28u, 0x80069E88u, 0x80066B78u);
    RA = ra_lw(frame + 0x24u);
    S0 = ra_lw(frame + 0x20u);
    SP = sp;
    return 1;
}

/* ---------------------------------------------------------------------------
 * race 0x800688F0  SteerOscillate  (decomp/src/race/race_800688F0.c, 204 bytes)
 *
 * void func_800688F0(char *o, int v)
 * d = -(v >> 2) clamped to +-|o[+0x1B2]| (16-bit compares); when o's flag
 * 0x80 is set, the oscillator func_80067AC8(&out, o + 0x20C) adds its output
 * (a stack local at $sp+0x10, frame 0x30) and may clear the flag, and
 * o[+0x20E] drops by 2; d is stored at o[+0x202].
 * $v0: 0 without the oscillator, else (u16)o[+0x20E] - 2 as a 32-bit value.
 */
int ra_race_steer_oscillate(CPUState *cpu)
{
    const uint32_t o = A0, sp = SP;
    const uint32_t frame = sp - 0x30u, out = frame + 0x10u;
    if (!ra_span_ok(o, 0x210u, 2u) || !ra_span_ok(frame, 0x30u, 4u))
        return 0;
    const int32_t a = ra_sra((int32_t)A1, 2u);
    int32_t d = ra_neg(a);
    const int32_t m = ra_lh(o + 0x1B2u);
    int32_t mm = m;
    if (m < 0) {
        d = a;
        mm = ra_neg(m);
    }
    const int32_t d16 = (int16_t)d, m16 = (int16_t)mm;
    if (m16 < d16) d = mm;
    else if (d16 < ra_neg(m16)) d = ra_neg(mm);
    if (ra_lhu(o) & 0x80u) {
        ra_sw(frame + 0x20u, S0);
        ra_sw(frame + 0x24u, S1);
        ra_sw(frame + 0x28u, RA);
        SP = frame;
        S0 = o;
        S1 = (uint32_t)d;
        A0 = out;
        A1 = o + 0x20Cu;
        if (ra_call_exact(cpu, 0x30u, 0x80067AC8u, 0x80068970u) & 0xFFu)
            ra_sh(o, ra_lhu(o) & 0xFF7Fu);
        d = ra_add(d, (int32_t)ra_lhu(out));
        const uint32_t step = ra_lhu(o + 0x20Eu) - 2u;
        ra_sh(o + 0x20Eu, step);
        V0 = step;
        RA = ra_lw(frame + 0x28u);
        S1 = ra_lw(frame + 0x24u);
        S0 = ra_lw(frame + 0x20u);
        SP = sp;
    } else {
        V0 = 0u;
    }
    ra_sh(o + 0x202u, (uint32_t)d);
    return 1;
}

/* ---------------------------------------------------------------------------
 * race 0x80068AA4  BodyLerp  (decomp/src/race/race_80068AA4.c, 180 bytes)
 *
 * void func_80068AA4(char *c, char *to)
 * Steps up to two position lerps (main func_80013E90: c + 0x1D8 toward `to`
 * into c + 0x164 when c[+0x1E8] != 0; c + 0x1EC from c + 0x1C8 into
 * c + 0x10C when c[+0x1C3], flag 4 and c[+0x1FC] > 0, read after the first
 * call), then main func_80013B60(c + 0x164, c + 0x154, 1) and
 * (c + 0x164, c + 0x10C, 1). Frame 0x20. $v0: the last call's.
 */
int ra_race_body_lerp(CPUState *cpu)
{
    const uint32_t c = A0, to = A1, sp = SP, frame = sp - 0x20u;
    if ((c & 1u) || !ra_span_ok(c, 0x200u, 2u) || !ra_span_ok(frame, 0x20u, 4u))
        return 0;
    ra_sw(frame + 0x10u, S0);
    ra_sw(frame + 0x14u, S1);
    ra_sw(frame + 0x18u, S2);
    ra_sw(frame + 0x1Cu, RA);
    SP = frame;
    S0 = c;
    S1 = c + 0x154u;
    S2 = c + 0x10Cu;
    if (ra_lb(c + 0x1E8u) != 0) {
        A0 = c + 0x1D8u;
        A1 = to;
        A2 = c + 0x164u;
        ra_call_exact(cpu, 0x20u, 0x80013E90u, 0x80068AD8u);
    }
    if (ra_lbu(c + 0x1C3u) != 0u && (ra_lhu(c) & 4u) && ra_lb(c + 0x1FCu) > 0) {
        A0 = c + 0x1ECu;
        A1 = c + 0x1C8u;
        A2 = c + 0x10Cu;
        ra_call_exact(cpu, 0x20u, 0x80013E90u, 0x80068B18u);
    }
    S0 = c + 0x164u;
    A0 = c + 0x164u;
    A1 = c + 0x154u;
    A2 = 1u;
    ra_call_exact(cpu, 0x20u, 0x80013B60u, 0x80068B2Cu);
    A0 = c + 0x164u;
    A1 = c + 0x10Cu;
    A2 = 1u;
    ra_call_exact(cpu, 0x20u, 0x80013B60u, 0x80068B3Cu);
    RA = ra_lw(frame + 0x1Cu);
    S2 = ra_lw(frame + 0x18u);
    S1 = ra_lw(frame + 0x14u);
    S0 = ra_lw(frame + 0x10u);
    SP = sp;
    return 1;
}
