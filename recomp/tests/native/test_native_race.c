/* test_native_race.c - host test: RA12 RACE ports vs the decomp's matched C.
 *
 * The oracles are the matching decomp's own sources (decomp/src/race/
 * race_<addr>.c), compiled for the host by CMake (RA_DECOMP_ROOT) with the
 * original toolchain's plain-char signedness (-funsigned-char) and -fwrapv.
 * Each case places identical bytes in host memory (for the oracle) and in a
 * stub guest RAM (for the port), runs both, and compares the result and
 * every byte of the records involved. Cases where the port declines are
 * counted, not compared. The oracle's structs hold only int / short / char
 * fields (VECTOR's long is 32-bit on the LLP64 Windows host this runs on),
 * so host and guest layouts agree.
 *
 * Build/run: cmake --build <build> --target ra-native-test && ctest -R ra_native
 */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "cpu_state.h"
#include "guest_mem.h"

int ra_race_seg_flags(CPUState *cpu);
int ra_race_seg_next(CPUState *cpu);
int ra_race_angle_decay(CPUState *cpu);
int ra_race_mover_place(CPUState *cpu);
int ra_race_vel_damp(CPUState *cpu);
int ra_race_steer_accum(CPUState *cpu);
int ra_race_view_quadrant(CPUState *cpu);

/* Oracles. */
int func_8007F964(int id, int shift, int mask);
int func_8007E610(int id);
void func_80069E44(short *ang, int v);
void func_800679F4(void *m, void *add);
void func_80069E88(void *o);
void func_800689BC(char *c, short v);
int func_8006D6E0(void *o, void *c);
extern unsigned char *D_800566F4;   /* TrackSeg * in the decomp */
extern unsigned char *D_800566A0;   /* TrackHead * in the decomp */

static uint64_t s_rng = 0xD1B54A32D192ED03ull;
static uint32_t rnd(void)
{
    s_rng ^= s_rng << 13; s_rng ^= s_rng >> 7; s_rng ^= s_rng << 17;
    return (uint32_t)(s_rng >> 16);
}
/* Game-range fixed-point values, small values, edges and raw words. */
static int32_t val(void)
{
    static const int32_t edges[] = { 0, 1, -1, 10, 11, -10, -11, 4096, -4096, 32767, -32768,
                                     0x7FFFFFFF, (int32_t)0x80000000 };
    switch (rnd() % 8u) {
    case 0: return (int32_t)rnd();
    case 1: return edges[rnd() % (sizeof edges / sizeof edges[0])];
    case 2: return (int32_t)(rnd() % 64u) - 32;
    case 3: return (int32_t)(rnd() % 0x10000u) - 0x8000;
    default: return (int32_t)(rnd() % 0x100000u) - 0x80000;
    }
}
static void fill(uint8_t *p, size_t n) { for (size_t i = 0; i < n; i++) p[i] = (uint8_t)rnd(); }
static void put32(uint8_t *p, int32_t v) { memcpy(p, &v, 4); }
static void put16(uint8_t *p, int32_t v) { int16_t s = (int16_t)v; memcpy(p, &s, 2); }

static uint8_t *G(uint32_t a, uint32_t n) { return ra_span(a, n, 1u); }
static void to_guest(uint32_t a, const uint8_t *h, uint32_t n) { memcpy(G(a, n), h, n); }
static int same(uint32_t a, const uint8_t *h, uint32_t n) { return memcmp(G(a, n), h, n) == 0; }

static CPUState call4(uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3)
{
    CPUState c; memset(&c, 0, sizeof c);
    c.gpr[4] = a0; c.gpr[5] = a1; c.gpr[6] = a2; c.gpr[7] = a3; c.gpr[29] = 0x801FFF00u;
    return c;
}

#define FAIL(...) do { if (fails < 5) { printf(__VA_ARGS__); } fails++; } while (0)

/* ---- track segment table (TrackSegFlags, TrackSegNext) ---------------- */
#define NSEG    64
#define SEG     0x3C
#define PACK_SZ (0x188 + NSEG * SEG)
#define G_PACK  0x80110000u
static _Alignas(4) uint8_t s_pack[PACK_SZ];

static void new_track(void)
{
    fill(s_pack, PACK_SZ);
    put16(s_pack + 0x12, (int32_t)(rnd() % (NSEG + 1u)));        /* count */
    for (int i = -1; i < NSEG; i++) {                              /* -1: header bytes */
        uint8_t *r = s_pack + 0x188 + i * SEG;
        if (i >= 0) put16(r + 4, (int32_t)(rnd() % (NSEG + 1u)) - 1);   /* next in [-1, NSEG) */
        r[0] = (uint8_t)(rnd() % 3u);                              /* kind 0..2 */
    }
    D_800566A0 = s_pack;
    D_800566F4 = s_pack + 0x188;
    to_guest(G_PACK, s_pack, PACK_SZ);
    const int32_t head = (int32_t)G_PACK, segs = (int32_t)(G_PACK + 0x188u);
    memcpy(G(0x800566A0u, 4), &head, 4);
    memcpy(G(0x800566F4u, 4), &segs, 4);
}

static int test_track(int cases)
{
    int fails = 0;
    for (int i = 0; i < cases; i++) {
        if (i % 64 == 0) new_track();
        const int id = (int)(rnd() % (NSEG + 1u)) - 1, shift = (int)(rnd() % 32u);
        const int mask = (rnd() % 2u) ? (int)rnd() : (int)(rnd() % 0x100u);
        CPUState c = call4((uint32_t)id, (uint32_t)shift, (uint32_t)mask, 0);
        const int want = func_8007F964(id, shift, mask);
        if (!ra_race_seg_flags(&c)) FAIL("seg_flags declined id %d\n", id);
        else if ((int32_t)c.gpr[2] != want) FAIL("seg_flags id %d shift %d: %d != %d\n", id, shift, (int)c.gpr[2], want);

        const int id2 = (int)(rnd() % (NSEG + 8u)) - 4;
        c = call4((uint32_t)id2, 0, 0, 0);
        const int want2 = func_8007E610(id2);
        if (!ra_race_seg_next(&c)) FAIL("seg_next declined id %d\n", id2);
        else if ((int32_t)c.gpr[2] != want2) FAIL("seg_next id %d: %d != %d\n", id2, (int)c.gpr[2], want2);
        if (!same(G_PACK, s_pack, PACK_SZ)) FAIL("track pack changed\n");
    }
    printf("TrackSegFlags / TrackSegNext: %d cases, %d failures\n", cases, fails);
    return fails;
}

/* ---- AngleDecay --------------------------------------------------------- */
#define G_REC 0x80120000u
static int test_angle(int cases)
{
    int fails = 0;
    for (int i = 0; i < cases; i++) {
        _Alignas(4) uint8_t h[8]; fill(h, sizeof h);
        put16(h + 2, val());
        const int v = (rnd() % 8u) ? (int16_t)val() : val();   /* callers pass shorts */
        to_guest(G_REC, h, sizeof h);
        func_80069E44((short *)(h + 2), v);
        CPUState c = call4(G_REC + 2u, (uint32_t)v, 0, 0);
        if (!ra_race_angle_decay(&c)) { FAIL("angle declined\n"); continue; }
        if (!same(G_REC, h, sizeof h)) FAIL("angle a %d v %d differs\n", (int)*(int16_t *)(G(G_REC + 2u, 2)), v);
    }
    printf("AngleDecay: %d cases, %d failures\n", cases, fails);
    return fails;
}

/* ---- MoverPlace --------------------------------------------------------- */
static int test_mover(int cases)
{
    int fails = 0;
    for (int i = 0; i < cases; i++) {
        _Alignas(4) uint8_t h[0x60]; fill(h, sizeof h);
        for (int k = 0; k < 0x60; k += 4) put32(h + k, val());
        put16(h, val());                                       /* scale */
        /* add: NULL, a separate record, or overlapping base / out (aliasing). */
        const uint32_t pick = rnd() % 6u;
        const uint32_t add_off = pick == 0 ? 0u : pick == 1 ? 0x14u : pick == 2 ? 0x24u :
                                 pick == 3 ? 0x1Cu : 0x40u;
        to_guest(G_REC, h, sizeof h);
        func_800679F4(h, add_off ? h + add_off : NULL);
        CPUState c = call4(G_REC, add_off ? G_REC + add_off : 0u, 0, 0);
        if (!ra_race_mover_place(&c)) { FAIL("mover declined\n"); continue; }
        if (!same(G_REC, h, sizeof h)) FAIL("mover case %d (add +0x%X) differs\n", i, (unsigned)add_off);
        int32_t outz; memcpy(&outz, h + 0x2C, 4);
        if ((int32_t)c.gpr[2] != outz) FAIL("mover $v0 %d != out.z %d\n", (int)c.gpr[2], (int)outz);
    }
    printf("MoverPlace: %d cases, %d failures\n", cases, fails);
    return fails;
}

/* ---- VelocityDamp ------------------------------------------------------- */
static int test_vel(int cases)
{
    int fails = 0;
    for (int i = 0; i < cases; i++) {
        _Alignas(4) uint8_t h[0x58]; fill(h, sizeof h);
        for (int k = 0; k < 3; k++) {
            const uint32_t r = rnd() % 4u;
            put32(h + 0x44 + 4 * k, r == 0 ? (int32_t)(rnd() % 27u) - 13 : r == 1 ? (int32_t)(rnd() % 40u) - 20 : val());
        }
        to_guest(G_REC, h, sizeof h);
        func_80069E88(h);
        CPUState c = call4(G_REC, 0, 0, 0);
        if (!ra_race_vel_damp(&c)) { FAIL("vel declined\n"); continue; }
        if (!same(G_REC, h, sizeof h)) FAIL("vel case %d differs\n", i);
        uint16_t fl; memcpy(&fl, h, 2);
        if (c.gpr[2] != fl) FAIL("vel $v0 %08X != flags %04X\n", (unsigned)c.gpr[2], fl);
    }
    printf("VelocityDamp: %d cases, %d failures\n", cases, fails);
    return fails;
}

/* ---- SteerAccum --------------------------------------------------------- */
static int test_steer(int cases)
{
    int fails = 0;
    for (int i = 0; i < cases; i++) {
        _Alignas(4) uint8_t h[0x210]; fill(h, sizeof h);
        put16(h + 0x1B2, val());                               /* lim */
        put16(h + 0x204, val());                               /* cur */
        put16(h + 0x1A8, (rnd() % 2u) ? 0x40 + (int32_t)(rnd() % 8u) : val());
        h[0x1AA] = (rnd() % 4u) ? 0 : (uint8_t)rnd();
        const int32_t v32 = (rnd() % 4u) ? (int16_t)val() : val();   /* garbage upper bits too */
        to_guest(G_REC, h, sizeof h);
        func_800689BC((char *)h, (short)v32);
        CPUState c = call4(G_REC, (uint32_t)v32, 0, 0);
        if (!ra_race_steer_accum(&c)) { FAIL("steer declined\n"); continue; }
        if (!same(G_REC, h, sizeof h)) FAIL("steer case %d differs\n", i);
    }
    printf("SteerAccum: %d cases, %d failures\n", cases, fails);
    return fails;
}

/* ---- ViewQuadrant -------------------------------------------------------- */
static int test_view(int cases)
{
    int fails = 0;
    for (int i = 0; i < cases; i++) {
        _Alignas(4) uint8_t o[0x50], car[0xE0];
        fill(o, sizeof o); fill(car, sizeof car);
        for (int k = 0; k < 3; k++) {
            put32(o + 0x3C + 4 * k, (rnd() % 4u) ? (int32_t)(rnd() % 8193u) - 4096 : val());
            put32(car + 0xB4 + 4 * k, (rnd() % 4u) ? (int32_t)(rnd() % 8193u) - 4096 : val());
            put32(car + 0xC4 + 4 * k, (rnd() % 4u) ? (int32_t)(rnd() % 8193u) - 4096 : val());
        }
        if (rnd() % 4u == 0) {   /* exact thresholds: d = fwd.x for n = (4096, 0, 0) */
            static const int32_t d[] = { 2999, 3000, 3001, -2998, -2999, -3000 };
            put32(o + 0x3C, 4096); put32(o + 0x40, 0); put32(o + 0x44, 0);
            put32(car + 0xC4, d[rnd() % 6u]);
            put32(car + 0xB4, (int32_t)(rnd() % 3u) - 1);
        }
        to_guest(G_REC, o, sizeof o);
        to_guest(G_REC + 0x100u, car, sizeof car);
        const int want = func_8006D6E0(o, car);
        CPUState c = call4(G_REC, G_REC + 0x100u, 0, 0);
        if (!ra_race_view_quadrant(&c)) { FAIL("view declined\n"); continue; }
        if ((int32_t)c.gpr[2] != want) FAIL("hit case %d: %d != %d\n", i, (int)c.gpr[2], want);
        if (!same(G_REC, o, sizeof o) || !same(G_REC + 0x100u, car, sizeof car)) FAIL("hit changed memory\n");
    }
    printf("ViewQuadrant: %d cases, %d failures\n", cases, fails);
    return fails;
}

/* Declines: a record outside guest RAM must leave state untouched. */
static int test_declines(void)
{
    int fails = 0;
    CPUState c = call4(0x1F801000u, 5, 0, 0);       /* I/O ports: never a valid span */
    const CPUState before = c;
    if (ra_race_angle_decay(&c) || ra_race_mover_place(&c) || ra_race_vel_damp(&c) ||
        ra_race_steer_accum(&c) || ra_race_view_quadrant(&c))
        FAIL("a port handled an invalid record\n");
    if (memcmp(&c, &before, sizeof c)) FAIL("a declining port changed registers\n");
    printf("declines: %d failures\n", fails);
    return fails;
}

int main(void)
{
    int fails = 0;
    fails += test_track(200000);
    fails += test_angle(200000);
    fails += test_mover(200000);
    fails += test_vel(200000);
    fails += test_steer(200000);
    fails += test_view(200000);
    fails += test_declines();
    printf(fails ? "FAILED: %d\n" : "all passed\n", fails);
    return fails ? 1 : 0;
}
