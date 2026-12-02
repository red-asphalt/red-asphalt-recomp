/* main_geometry.c - native ports of main-EXE collision geometry routines.
 *
 * Both routines are pure leaf functions (no calls, no device access) used by
 * the RACE overlay's collision code. They are ported from the matching
 * decomp's MATCHED C, whose C semantics under the original compiler equal
 * the original machine code. The ports follow that C's abstract-machine
 * order literally - including re-reading inputs after a store, because the
 * output may alias an input - with MIPS wraparound arithmetic (guest_mem.h).
 *
 * Decline rules: every guest span is validated and every special division
 * (x / 0, INT_MIN / -1, which would trap on the host) is detected BEFORE the
 * first store, so a decline leaves guest state untouched.
 */
#include "../guest_mem.h"
#include "cpu_state.h"

#define A0 (cpu->gpr[4])
#define A1 (cpu->gpr[5])
#define A2 (cpu->gpr[6])
#define A3 (cpu->gpr[7])
#define SP (cpu->gpr[29])

/* ---------------------------------------------------------------------------
 * main 0x8001448C  SegIntersectXZ  (decomp/src/main/main_8001448C.c, 736 bytes)
 *
 * int func_8001448C(VECTOR *out, int *t, Vec3 *p1, Vec3 *p2, VECTOR *p3, VECTOR *p4)
 * Intersects segment p1-p2 with segment p3-p4 in the x/z plane. Returns 0 when
 * the bounding boxes or the cross-product range checks reject the pair, 2 when
 * the pair passes and the denominator is zero, otherwise 1; out receives the
 * rounded intersection point, and t (when out is given) its 12-bit fraction.
 * x is at +0 and z at +8 in all four point records.
 */
int ra_main_seg_intersect_xz(CPUState *cpu)
{
    const uint32_t out = A0, t = A1, p1 = A2, p2 = A3;
    if (!ra_span_ok(SP + 16u, 8u, 4u)) return 0;
    const uint32_t p3 = ra_lw(SP + 16u), p4 = ra_lw(SP + 20u);
    if (!ra_span_ok(p1, 12u, 4u) || !ra_span_ok(p2, 12u, 4u) ||
        !ra_span_ok(p3, 12u, 4u) || !ra_span_ok(p4, 12u, 4u))
        return 0;

    const int32_t p1x = (int32_t)ra_lw(p1), p2x = (int32_t)ra_lw(p2);
    const int32_t p3x = (int32_t)ra_lw(p3), p4x = (int32_t)ra_lw(p4);
    const int32_t ax = ra_sub(p2x, p1x);
    const int32_t bx = ra_sub(p3x, p4x);
    int32_t lo, hi;
    if (ax < 0) { lo = p2x; hi = p1x; } else { lo = p1x; hi = p2x; }
    if (bx > 0) {
        if (hi < p4x || p3x < lo) goto ret0;
    } else if (hi < p3x || p4x < lo) {
        goto ret0;
    }

    const int32_t p1z = (int32_t)ra_lw(p1 + 8u), p2z = (int32_t)ra_lw(p2 + 8u);
    const int32_t p3z = (int32_t)ra_lw(p3 + 8u), p4z = (int32_t)ra_lw(p4 + 8u);
    const int32_t az = ra_sub(p2z, p1z);
    const int32_t bz = ra_sub(p3z, p4z);
    if (az < 0) { lo = p2z; hi = p1z; } else { lo = p1z; hi = p2z; }
    if (bz > 0) {
        if (hi < p4z || p3z < lo) goto ret0;
    } else if (hi < p3z || p4z < lo) {
        goto ret0;
    }

    const int32_t cx = ra_sub(p1x, p3x);
    const int32_t cz = ra_sub(p1z, p3z);
    const int32_t d = ra_sub(ra_mul(bz, cx), ra_mul(bx, cz));
    const int32_t f = ra_sub(ra_mul(az, bx), ra_mul(ax, bz));
    if (f > 0) {
        if (d < 0 || f < d) goto ret0;
    } else if (d > 0 || d < f) {
        goto ret0;
    }
    const int32_t e = ra_sub(ra_mul(ax, cz), ra_mul(az, cx));
    if (f > 0) {
        if (e < 0 || f < e) goto ret0;
    } else if (e > 0 || e < f) {
        goto ret0;
    }
    if (f == 0) {
        cpu->gpr[2] = 2u;
        return 1;
    }
    if (out != 0u) {
        const int32_t half_f = ra_sra(f, 1), half_negf = ra_sra(ra_neg(f), 1);
        const int32_t numx = ra_mul(d, ax), numz = ra_mul(d, az);
        const int32_t nx = ra_add(numx, (numx ^ f) >= 0 ? half_f : half_negf);
        const int32_t nz = ra_add(numz, (numz ^ f) >= 0 ? half_f : half_negf);
        const int32_t dt = ra_shl(d, 12);
        if (ra_div_special(nx, f) || ra_div_special(nz, f) || ra_div_special(dt, f)) return 0;
        if (!ra_span_ok(out, 12u, 4u)) return 0;
        if (t != 0u && !ra_span_ok(t, 4u, 4u)) return 0;
        /* p1->x / p1->z are read at the statement that uses them: out may alias p1. */
        ra_sw(out, (uint32_t)ra_add((int32_t)ra_lw(p1), nx / f));
        ra_sw(out + 8u, (uint32_t)ra_add((int32_t)ra_lw(p1 + 8u), nz / f));
        if (t != 0u) ra_sw(t, (uint32_t)(dt / f));
    }
    cpu->gpr[2] = 1u;
    return 1;
ret0:
    cpu->gpr[2] = 0u;
    return 1;
}

/* ---------------------------------------------------------------------------
 * main 0x8001476C  SegPlaneIntersect  (decomp/src/main/main_8001476C.c, 724 bytes)
 *
 * int func_8001476C(VEC3 *n, VEC3 *p, VEC3 *a, VEC3 *b, VEC3 *out,
 *                   unsigned char twoSided, unsigned char wantDist)
 * Intersects segment a-b with the plane through p with 4.12 fixed-point normal
 * n. D_80054A40 ($gp+0x6AC) is cleared on entry and set to 1 when the segment
 * is parallel to the plane. On a hit, out receives the intersection point and
 * the result is -distance(a) (or |distance(b)| when wantDist); otherwise 0.
 */
#define RA_D_80054A40 0x80054A40u

static int32_t dot3(uint32_t n, int32_t x, int32_t y, int32_t z)
{
    return ra_add(ra_add(ra_mul((int32_t)ra_lw(n), x), ra_mul((int32_t)ra_lw(n + 4u), y)),
                  ra_mul((int32_t)ra_lw(n + 8u), z));
}

int ra_main_seg_plane_intersect(CPUState *cpu)
{
    const uint32_t n = A0, p = A1, a = A2, b = A3;
    if (!ra_span_ok(SP + 16u, 12u, 4u)) return 0;
    const uint32_t out = ra_lw(SP + 16u);
    const uint32_t two_sided = ra_lbu(SP + 20u), want_dist = ra_lbu(SP + 24u);
    if (!ra_span_ok(n, 12u, 4u) || !ra_span_ok(p, 12u, 4u) ||
        !ra_span_ok(a, 12u, 4u) || !ra_span_ok(b, 12u, 4u))
        return 0;
    /* The flag store precedes the reads of n; inputs overlapping the flag
     * word would observe it. Leave that (never seen) case to the original. */
    for (uint32_t s = 0; s < 4u; s++) {
        const uint32_t base = (s == 0 ? n : s == 1 ? p : s == 2 ? a : b) & 0x1FFFFFu;
        const uint32_t flag = RA_D_80054A40 & 0x1FFFFFu;
        if (base < flag + 4u && flag < base + 12u) return 0;
    }

    int32_t dx = ra_sub((int32_t)ra_lw(b), (int32_t)ra_lw(a));
    int32_t dy = ra_sub((int32_t)ra_lw(b + 4u), (int32_t)ra_lw(a + 4u));
    int32_t dz = ra_sub((int32_t)ra_lw(b + 8u), (int32_t)ra_lw(a + 8u));
    const int32_t ex = ra_sub((int32_t)ra_lw(a), (int32_t)ra_lw(p));
    const int32_t ey = ra_sub((int32_t)ra_lw(a + 4u), (int32_t)ra_lw(p + 4u));
    const int32_t ez = ra_sub((int32_t)ra_lw(a + 8u), (int32_t)ra_lw(p + 8u));
    const int32_t da = ra_neg(ra_sra(dot3(n, ex, ey, ez), 12));
    const int32_t db = ra_sra(dot3(n, dx, dy, dz), 12);

    uint32_t flag = 0u;
    int32_t result = 0;
    int hit = 0;
    if ((da ^ db) < 0) {
        result = 0;
    } else if (!two_sided && db > 0) {
        result = 0;
    } else if (db == 0) {
        flag = 1u;
        result = 0;
    } else if ((db > 0 && db < da) || (db < 0 && da < db)) {
        result = 0;
    } else {
        hit = 1;
    }

    if (!hit) {
        ra_sw(RA_D_80054A40, flag);
        cpu->gpr[2] = (uint32_t)result;
        return 1;
    }

    const int32_t num = ra_shl(da, 12);
    if (ra_div_special(num, db) || !ra_span_ok(out, 12u, 4u)) return 0;
    const int32_t q = num / db;
    dx = ra_sra(ra_mul(dx, q), 12);
    dy = ra_sra(ra_mul(dy, q), 12);
    dz = ra_sra(ra_mul(dz, q), 12);

    ra_sw(RA_D_80054A40, 0u);
    /* Each a->? is read after the previous out store: out may alias a. */
    ra_sw(out, (uint32_t)ra_add((int32_t)ra_lw(a), dx));
    ra_sw(out + 4u, (uint32_t)ra_add((int32_t)ra_lw(a + 4u), dy));
    ra_sw(out + 8u, (uint32_t)ra_add((int32_t)ra_lw(a + 8u), dz));
    if (!want_dist) {
        cpu->gpr[2] = (uint32_t)ra_neg(da);
        return 1;
    }
    const int32_t fx = ra_sub((int32_t)ra_lw(b), (int32_t)ra_lw(p));
    const int32_t fy = ra_sub((int32_t)ra_lw(b + 4u), (int32_t)ra_lw(p + 4u));
    const int32_t fz = ra_sub((int32_t)ra_lw(b + 8u), (int32_t)ra_lw(p + 8u));
    /* f . n in the decomp's operand order (f.x * n->x + ...): same sum. */
    const int32_t tt = ra_sra(dot3(n, fx, fy, fz), 12);
    cpu->gpr[2] = (uint32_t)(tt < 0 ? ra_neg(tt) : tt);
    return 1;
}
