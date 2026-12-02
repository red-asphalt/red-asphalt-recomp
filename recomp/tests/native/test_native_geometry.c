/* test_native_geometry.c - host test: native ports vs the decomp's matched C.
 *
 * The oracle is the matching decomp's own source (decomp/src/main/
 * main_8001448C.c and main_8001476C.c), compiled for the host with -fwrapv
 * into decomp_oracle.c's translation units. Matched C reproduces the original
 * machine code under the original compiler, so on inputs without host-only
 * hazards its host behavior is the reference. Each case places the same
 * records in a stub guest RAM for the port and in host memory for the oracle,
 * then compares results and every output word. Cases where the port declines
 * (special divisions) are counted, not compared.
 *
 * Build/run: cmake --build <build> --target ra-native-test && ctest -R ra_native
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cpu_state.h"
#include "guest_mem.h"

int ra_main_seg_intersect_xz(CPUState *cpu);
int ra_main_seg_plane_intersect(CPUState *cpu);

/* Oracles (decomp sources, compiled by CMake from RA_DECOMP_ROOT). */
typedef struct { int32_t x, y, z; } V3;
typedef struct { int32_t vx, vy, vz, pad; } V4;
int func_8001448C(V4 *out, int *t, V3 *p1, V3 *p2, V4 *p3, V4 *p4);
int func_8001476C(V3 *n, V3 *p, V3 *a, V3 *b, V3 *out, unsigned char twoSided, unsigned char wantDist);
extern int D_80054A40;

static uint64_t s_rng = 0x9E3779B97F4A7C15ull;
static uint32_t rnd(void)
{
    s_rng ^= s_rng << 13; s_rng ^= s_rng >> 7; s_rng ^= s_rng << 17;
    return (uint32_t)(s_rng >> 16);
}
/* Mix of small fixed-point coordinates (the game's range), large values and
 * exact edge values, so overflow and boundary behavior are exercised. */
static int32_t coord(void)
{
    switch (rnd() % 8u) {
    case 0: return (int32_t)rnd();
    case 1: return (int32_t)(rnd() % 3u) - 1;
    case 2: return (int32_t)(rnd() % 0x2000u) - 0x1000;
    default: return (int32_t)(rnd() % 0x200000u) - 0x100000;
    }
}

#define G_OUT  0x80100000u
#define G_T    0x80100010u
#define G_P1   0x80100020u
#define G_P2   0x80100030u
#define G_P3   0x80100040u
#define G_P4   0x80100050u
#define G_SP   0x801FFF00u
#define G_FLAG 0x80054A40u

static void put_words(uint32_t a, const int32_t *w, int n)
{
    for (int i = 0; i < n; i++) memcpy(ra_span(a + 4u * (uint32_t)i, 4u, 4u), &w[i], 4);
}
static int32_t get_word(uint32_t a)
{
    int32_t v; memcpy(&v, ra_span(a, 4u, 4u), 4); return v;
}

static int test_intersect(int cases)
{
    int fails = 0, declined = 0;
    for (int i = 0; i < cases; i++) {
        V3 p1 = { coord(), coord(), coord() }, p2 = { coord(), coord(), coord() };
        V4 p3 = { coord(), coord(), coord(), 0 }, p4 = { coord(), coord(), coord(), 0 };
        if (rnd() % 4u == 0) { p2.x = p1.x; p4.vz = p3.vz; }   /* degenerate */
        const int use_out = (int)(rnd() % 8u) != 0, use_t = (int)(rnd() % 2u);
        V4 out = { 0x11111111, 0x22222222, 0x33333333, 0x44444444 };
        int t = 0x55555555;
        const int expect = func_8001448C(use_out ? &out : NULL, use_t ? &t : NULL, &p1, &p2, &p3, &p4);

        memset(g_psx_ram, 0xCD, 0x200u);
        int32_t o0[4] = { 0x11111111, 0x22222222, 0x33333333, 0x44444444 }, t0 = 0x55555555;
        put_words(G_OUT, o0, 4); put_words(G_T, &t0, 1);
        put_words(G_P1, &p1.x, 3); put_words(G_P2, &p2.x, 3);
        put_words(G_P3, &p3.vx, 4); put_words(G_P4, &p4.vx, 4);
        const int32_t stack[2] = { (int32_t)G_P3, (int32_t)G_P4 };
        put_words(G_SP + 16u, stack, 2);
        CPUState cpu; memset(&cpu, 0, sizeof cpu);
        cpu.gpr[4] = use_out ? G_OUT : 0u; cpu.gpr[5] = use_t ? G_T : 0u;
        cpu.gpr[6] = G_P1; cpu.gpr[7] = G_P2; cpu.gpr[29] = G_SP;
        if (!ra_main_seg_intersect_xz(&cpu)) { declined++; continue; }
        const int got = (int)cpu.gpr[2];
        int bad = got != expect;
        if (use_out) bad |= get_word(G_OUT) != out.vx || get_word(G_OUT + 8u) != out.vz ||
                            get_word(G_OUT + 4u) != out.vy;
        if (use_t) bad |= get_word(G_T) != t;
        if (bad && fails++ < 5)
            printf("SegIntersectXZ case %d: got %d expect %d\n", i, got, expect);
    }
    printf("SegIntersectXZ: %d cases, %d declined, %d failures\n", cases, declined, fails);
    return fails;
}

static int test_plane(int cases)
{
    int fails = 0, declined = 0;
    for (int i = 0; i < cases; i++) {
        V3 n = { coord() % 0x1001, coord() % 0x1001, coord() % 0x1001 };
        V3 p = { coord(), coord(), coord() }, a = { coord(), coord(), coord() }, b = { coord(), coord(), coord() };
        if (rnd() % 4u == 0) b = a;                              /* parallel: db == 0 */
        const unsigned char two = (unsigned char)(rnd() % 2u), want = (unsigned char)(rnd() % 2u);
        V3 out = { 0x11111111, 0x22222222, 0x33333333 };
        D_80054A40 = 0x77777777;
        const int expect = func_8001476C(&n, &p, &a, &b, &out, two, want);
        const int expect_flag = D_80054A40;

        memset(g_psx_ram, 0xCD, 0x200u);
        const int32_t o0[3] = { 0x11111111, 0x22222222, 0x33333333 }, f0 = 0x77777777;
        put_words(G_OUT, o0, 3); put_words(G_FLAG, &f0, 1);
        put_words(G_P1, &n.x, 3); put_words(G_P2, &p.x, 3);
        put_words(G_P3, &a.x, 3); put_words(G_P4, &b.x, 3);
        /* Stack args: out at +16, twoSided at +20, wantDist at +24; the
         * upper bytes are garbage, as a caller's promoted char may leave. */
        const int32_t stack[3] = { (int32_t)G_OUT, (int32_t)(0xAB00u | two), (int32_t)(0xCD00u | want) };
        put_words(G_SP + 16u, stack, 3);
        CPUState cpu; memset(&cpu, 0, sizeof cpu);
        cpu.gpr[4] = G_P1; cpu.gpr[5] = G_P2; cpu.gpr[6] = G_P3; cpu.gpr[7] = G_P4; cpu.gpr[29] = G_SP;
        if (!ra_main_seg_plane_intersect(&cpu)) { declined++; continue; }
        const int got = (int)cpu.gpr[2];
        int bad = got != expect || get_word(G_FLAG) != expect_flag;
        for (int w = 0; w < 3; w++) bad |= get_word(G_OUT + 4u * (uint32_t)w) != (&out.x)[w];
        if (bad && fails++ < 5)
            printf("SegPlaneIntersect case %d: got %d expect %d flag %d/%d\n", i, got, expect,
                   get_word(G_FLAG), expect_flag);
    }
    printf("SegPlaneIntersect: %d cases, %d declined, %d failures\n", cases, declined, fails);
    return fails;
}

int main(int argc, char **argv)
{
    const int cases = argc > 1 ? atoi(argv[1]) : 200000;
    int fails = test_intersect(cases) + test_plane(cases);
    printf(fails ? "FAIL\n" : "OK\n");
    return fails ? 1 : 0;
}
