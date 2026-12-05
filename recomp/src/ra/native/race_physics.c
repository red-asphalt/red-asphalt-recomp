/* race_physics.c - native ports of RACE collision and physics leaf routines
 * (RA12).
 *
 * Seven leaf functions of the RACE overlay (no guest calls, no device or GTE
 * access), chosen from the RA15 coverage runs as the most-called matched
 * collision / physics routines of a race. Each is ported from the matching
 * decomp's MATCHED C, cited per function, following that C's abstract-machine
 * order (stores before later loads, so aliasing behaves as in the original)
 * with MIPS wraparound arithmetic (guest_mem.h).
 *
 * RACE.BIN and MENUS.BIN share these addresses: ports.def keys each port to
 * unit "race" with the original's first two instruction words as residency
 * guard, so a port never runs over MENUS code.
 *
 * Decline rules: every guest span is validated BEFORE the first store, so a
 * decline (return 0: the original runs) leaves guest state untouched.
 *
 * $v0: the differential checker compares $v0 strictly, so the void routines
 * leave in it what the original's last instructions leave (noted per port,
 * from the original instructions); callers do not read it.
 */
#include "../guest_mem.h"
#include "cpu_state.h"

#define A0 (cpu->gpr[4])
#define A1 (cpu->gpr[5])
#define A2 (cpu->gpr[6])
#define V0 (cpu->gpr[2])

#define D_800566A0 0x800566A0u   /* TrackHead * (race.h) */
#define D_800566F4 0x800566F4u   /* TrackSeg *, the segment table (main.h) */
#define TRACKSEG_SIZE 0x3Cu

/* abs() of a value that cannot be INT32_MIN at the call site (see each use). */
static inline int32_t iabs(int32_t v) { return v < 0 ? ra_neg(v) : v; }

/* ---------------------------------------------------------------------------
 * race 0x8007F964  TrackSegFlags  (decomp/src/race/race_8007F964.c, 40 bytes)
 *
 * int func_8007F964(int id, int shift, int mask)
 * (D_800566F4[id].flags >> shift) & mask. The record address is formed with
 * unsigned arithmetic, as the decomp does, so id -1 reads the track header
 * bytes before the table exactly as the original. The shift is MIPS srav
 * (low five bits of shift); flags is an unsigned halfword.
 */
int ra_race_seg_flags(CPUState *cpu)
{
    if (!ra_span_ok(D_800566F4, 4u, 4u)) return 0;
    const uint32_t rec = ra_lw(D_800566F4) + A0 * TRACKSEG_SIZE;
    if (!ra_span_ok(rec + 2u, 2u, 2u)) return 0;
    V0 = (ra_lhu(rec + 2u) >> (A1 & 31u)) & A2;
    return 1;
}

/* ---------------------------------------------------------------------------
 * race 0x8007E610  TrackSegNext  (decomp/src/race/race_8007E610.c, 112 bytes)
 *
 * int func_8007E610(int id)
 * -1 when id < 0 or id >= D_800566A0->count (unsigned halfword at +0x12);
 * otherwise n = D_800566F4[id].next (signed halfword at +4), and -1 when
 * segment n is of kind 1 (byte at +0), else n.
 */
int ra_race_seg_next(CPUState *cpu)
{
    const int32_t id = (int32_t)A0;
    if (id < 0) { V0 = (uint32_t)-1; return 1; }
    if (!ra_span_ok(D_800566A0, 4u, 4u)) return 0;
    const uint32_t head = ra_lw(D_800566A0);
    if (!ra_span_ok(head + 0x12u, 2u, 2u)) return 0;
    if (id >= (int32_t)ra_lhu(head + 0x12u)) { V0 = (uint32_t)-1; return 1; }
    if (!ra_span_ok(D_800566F4, 4u, 4u)) return 0;
    const uint32_t segs = ra_lw(D_800566F4);
    const uint32_t rec = segs + (uint32_t)id * TRACKSEG_SIZE;
    if (!ra_span_ok(rec + 4u, 2u, 2u)) return 0;
    const int32_t n = ra_lh(rec + 4u);
    const uint32_t nrec = segs + (uint32_t)n * TRACKSEG_SIZE;
    if (!ra_span_ok(nrec, 1u, 1u)) return 0;
    V0 = ra_lbu(nrec) == 1u ? (uint32_t)-1 : (uint32_t)n;
    return 1;
}

/* ---------------------------------------------------------------------------
 * race 0x80069E44  AngleDecay  (decomp/src/race/race_80069E44.c, 68 bytes)
 *
 * void func_80069E44(short *ang, int v)
 * Reduces the magnitude of the 16-bit angle at ang by v, clamped at 0 and
 * keeping its sign: m = |a| - v; (short)m <= 0 stores 0, otherwise stores
 * (short)m, negated when a < 0. |a| of a sign-extended halfword cannot
 * overflow; m wraps as the original's subu.
 * $v0 on return: m << 16 when 0 is stored, else the stored value (full width).
 */
int ra_race_angle_decay(CPUState *cpu)
{
    const uint32_t ang = A0;
    if (!ra_span_ok(ang, 2u, 2u)) return 0;
    const int32_t a = ra_lh(ang);
    const int32_t m = ra_sub(iabs(a), (int32_t)A1);
    const int16_t s = (int16_t)m;
    if (s <= 0) {
        ra_sh(ang, 0u);
        V0 = (uint32_t)m << 16;
        return 1;
    }
    const int32_t r = a < 0 ? ra_neg(m) : m;
    ra_sh(ang, (uint32_t)r);
    V0 = (uint32_t)r;
    return 1;
}

/* ---------------------------------------------------------------------------
 * race 0x800679F4  MoverPlace  (decomp/src/race/race_800679F4.c, 212 bytes)
 *
 * void func_800679F4(Mover *m, Vec *add)
 * v = dir * scale >> 12 per axis (scale: signed halfword at +0, dir at +4),
 * plus *add when add is not NULL; out (+0x24) = base (+0x14) + v, axis by
 * axis. The original keeps v in a 16-byte frame below $sp (dead_stack 16).
 * $v0 on return: out.z.
 */
int ra_race_mover_place(CPUState *cpu)
{
    const uint32_t m = A0, add = A1;
    if (!ra_span_ok(m, 0x30u, 4u)) return 0;
    if (add && !ra_span_ok(add, 12u, 4u)) return 0;
    int32_t v[3];
    for (unsigned i = 0; i < 3u; i++)
        v[i] = ra_sra(ra_mul((int32_t)ra_lw(m + 4u + 4u * i), ra_lh(m)), 12u);
    if (add) {
        for (unsigned i = 0; i < 3u; i++)
            v[i] = ra_add(v[i], (int32_t)ra_lw(add + 4u * i));
    }
    int32_t o = 0;
    for (unsigned i = 0; i < 3u; i++) {
        o = ra_add((int32_t)ra_lw(m + 0x14u + 4u * i), v[i]);
        ra_sw(m + 0x24u + 4u * i, (uint32_t)o);
    }
    V0 = (uint32_t)o;
    return 1;
}

/* ---------------------------------------------------------------------------
 * race 0x80069E88  VelocityDamp  (decomp/src/race/race_80069E88.c, 344 bytes)
 *
 * void func_80069E88(Obj *o)
 * Damps the velocity at +0x44 by 3482/4096 per axis (product modulo 2^32,
 * as the original's shift/add expansion, then sra 12). When every component
 * is then within (-11, 11) the velocity is cleared and flag 0x40 of the
 * halfword at +0 cleared; otherwise the flag is set. The stored components
 * lie in [-2^19, 2^19), so the magnitudes cannot overflow.
 * $v0 on return: the stored flags halfword.
 */
int ra_race_vel_damp(CPUState *cpu)
{
    const uint32_t o = A0, vel = A0 + 0x44u;
    if (!ra_span_ok(o, 2u, 2u) || !ra_span_ok(vel, 12u, 4u)) return 0;
    for (unsigned i = 0; i < 3u; i++)
        ra_sw(vel + 4u * i, (uint32_t)ra_sra(ra_mul((int32_t)ra_lw(vel + 4u * i), 3482), 12u));
    if (iabs((int32_t)ra_lw(vel)) < 11 && iabs((int32_t)ra_lw(vel + 4u)) < 11 &&
        iabs((int32_t)ra_lw(vel + 8u)) < 11) {
        ra_sw(vel, 0u);
        ra_sw(vel + 4u, 0u);
        ra_sw(vel + 8u, 0u);
        V0 = ra_lhu(o) & 0xFFBFu;
    } else {
        V0 = ra_lhu(o) | 0x40u;
    }
    ra_sh(o, V0);
    return 1;
}

/* ---------------------------------------------------------------------------
 * race 0x800689BC  SteerAccum  (decomp/src/race/race_800689BC.c, 148 bytes)
 *
 * void func_800689BC(char *c, short v)
 * half = |lim| / 2 (lim: signed halfword at +0x1B2; for negative lim the
 * unsigned halving of -lim). When the byte at +0x1AA is 0 and (the halfword
 * at +0x1A8 < 0x43 or v < 0): cur (halfword at +0x204) += v, clamped to
 * [-half, half], stored back. v is the low halfword of $a1 (the original
 * adds the full register and keeps the low 16 bits: the same value).
 * $v0 on return (original register flow): the byte at +0x1AA when it is not
 * 0; (unsigned)cur + $a1 when the update is skipped for v >= 0; otherwise
 * -half when clamped high, 1 when clamped low, 0 when in range.
 */
int ra_race_steer_accum(CPUState *cpu)
{
    const uint32_t c = A0;
    if (!ra_span_ok(c + 0x1A8u, 2u, 2u) || !ra_span_ok(c + 0x1AAu, 1u, 1u) ||
        !ra_span_ok(c + 0x1B2u, 2u, 2u) || !ra_span_ok(c + 0x204u, 2u, 2u))
        return 0;
    const int16_t v = (int16_t)A1;
    const int16_t lim = (int16_t)ra_lh(c + 0x1B2u);
    int16_t cur = (int16_t)ra_lh(c + 0x204u);
    const int16_t half = lim < 0 ? (int16_t)((uint32_t)ra_neg(lim) >> 1) : (int16_t)ra_sra(lim, 1u);
    const int32_t gate = ra_lb(c + 0x1AAu);
    if (gate != 0) { V0 = (uint32_t)gate; return 1; }
    if (!(ra_lh(c + 0x1A8u) < 0x43 || v < 0)) {
        V0 = ra_lhu(c + 0x204u) + A1;
        return 1;
    }
    cur = (int16_t)ra_add(cur, v);
    if (cur > half) {
        cur = half;
        V0 = (uint32_t)ra_neg(half);
    } else if (cur < -(int32_t)half) {
        cur = (int16_t)ra_neg(half);
        V0 = 1u;
    } else {
        V0 = 0u;
    }
    ra_sh(c + 0x204u, (uint16_t)cur);
    return 1;
}

/* ---------------------------------------------------------------------------
 * race 0x8006D6E0  ViewQuadrant  (decomp/src/race/race_8006D6E0.c, 248 bytes)
 *
 * int func_8006D6E0(Obj *o, Car *c)
 * The frame renderer's only call passes the camera record (o) and the
 * followed car's +0x364 record (c): the camera heading n (o + 0x3C) is
 * classified against the car's frame (RA30): d = n . fwd
 * (c + 0xC4) >> 12; 0 when d >= 3000, 3 when d < -2999, otherwise 1 when
 * n . side (c + 0xB4) >> 12 > 0, else 2. Products and sums wrap (mult /
 * addu). The original copies fwd into a 16-byte frame below $sp
 * (dead_stack 16).
 */
int ra_race_view_quadrant(CPUState *cpu)
{
    const uint32_t o = A0, c = A1;
    if (!ra_span_ok(o + 0x3Cu, 12u, 4u) || !ra_span_ok(c + 0xB4u, 12u, 4u) ||
        !ra_span_ok(c + 0xC4u, 16u, 4u))
        return 0;
    const int32_t nx = (int32_t)ra_lw(o + 0x3Cu), ny = (int32_t)ra_lw(o + 0x40u),
                  nz = (int32_t)ra_lw(o + 0x44u);
    const int32_t d = ra_sra(ra_add(ra_add(ra_mul(nx, (int32_t)ra_lw(c + 0xC4u)),
                                           ra_mul(ny, (int32_t)ra_lw(c + 0xC8u))),
                                    ra_mul(nz, (int32_t)ra_lw(c + 0xCCu))), 12u);
    if (d >= 3000) { V0 = 0u; return 1; }
    if (d < -2999) { V0 = 3u; return 1; }
    const int32_t s = ra_sra(ra_add(ra_add(ra_mul(nx, (int32_t)ra_lw(c + 0xB4u)),
                                           ra_mul(ny, (int32_t)ra_lw(c + 0xB8u))),
                                    ra_mul(nz, (int32_t)ra_lw(c + 0xBCu))), 12u);
    V0 = s > 0 ? 1u : 2u;
    return 1;
}
