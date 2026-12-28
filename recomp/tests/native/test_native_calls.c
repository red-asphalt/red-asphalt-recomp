/* test_native_calls.c - host test: RA14 call-making RACE ports vs the
 * decomp's matched C, with the callees replaced by test doubles.
 *
 * The oracle is the decomp's own source of each port (race_<addr>.c),
 * compiled for the host. Its callees (func_800679F4, func_80067058, ...) are
 * defined here as doubles; the port's ra_call() is defined here too and runs
 * the same doubles on the stub guest RAM. Each double logs its call (target,
 * arguments as block offsets, the bytes a pointer argument points to) and
 * applies a pseudo-random effect drawn from a per-case stream, identical on
 * both sides. A case passes when both sides make the same calls in the same
 * order with the same arguments and end with the same bytes in every record.
 * The port side also checks each call's $ra and $sp (the original's call
 * site and frame).
 *
 * What this proves: the port's own logic and call protocol. The callees
 * themselves are checked in the game (callrec.c record / replay).
 */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "cpu_state.h"
#include "guest_mem.h"

int ra_race_car_move_step(CPUState *cpu);
int ra_race_steer_oscillate(CPUState *cpu);
int ra_race_body_lerp(CPUState *cpu);

/* Oracles (decomp). */
void func_80066B10(unsigned char *car, void *d, int *heading);
void func_800688F0(char *o, int v);
void func_80068AA4(char *c, char *to);

static uint64_t s_rng = 0x9E3779B97F4A7C15ull;
static uint32_t rnd(void)
{
    s_rng ^= s_rng << 13; s_rng ^= s_rng >> 7; s_rng ^= s_rng << 17;
    return (uint32_t)(s_rng >> 16);
}

/* ---- the data block: host copy (oracle) and guest copy (port) ---------- */
#define BLOCK   0x1000u
#define G_BLOCK 0x80120000u
#define G_SP    0x801FFF00u
static _Alignas(16) uint8_t s_host[BLOCK];

static uint8_t *G(uint32_t a, uint32_t n) { return ra_span(a, n, 1u); }

/* ---- call log ------------------------------------------------------------ */
typedef struct {
    uint32_t target, arg[3];
    uint8_t  in[12];          /* bytes behind a stack argument (input), if any */
    int      stack_arg;       /* index of an argument pointing at a stack local, or -1 */
} Call;
typedef struct { Call c[8]; int n; uint64_t rng; } Log;
static Log s_log[2];          /* 0 oracle, 1 port */
static int s_side;

/* Canonical form of a pointer argument: block offset + 1, or 0 for a
 * pointer outside the block (a stack local). */
static uint32_t canon(int side, uintptr_t p)
{
    if (side == 0) {
        if (p >= (uintptr_t)s_host && p < (uintptr_t)s_host + BLOCK) return (uint32_t)(p - (uintptr_t)s_host) + 1u;
        return 0u;
    }
    if (p >= G_BLOCK && p < G_BLOCK + BLOCK) return (uint32_t)(p - G_BLOCK) + 1u;
    return 0u;
}

/* Host pointer of an argument on either side. */
static uint8_t *hp(int side, uintptr_t p, uint32_t n)
{
    return side == 0 ? (uint8_t *)p : G((uint32_t)p, n);
}

static uint32_t next(void)    /* per-side copy of the effect stream */
{
    uint64_t save = s_rng;
    s_rng = s_log[s_side].rng;
    uint32_t r = rnd();
    s_log[s_side].rng = s_rng;
    s_rng = save;
    return r;
}

static Call *log_call(uint32_t target, uintptr_t a0, uintptr_t a1, uintptr_t a2, int nptr)
{
    Log *l = &s_log[s_side];
    Call *c = &l->c[l->n < 8 ? l->n : 7];
    l->n++;
    memset(c, 0, sizeof *c);
    c->target = target;
    c->stack_arg = -1;
    const uintptr_t a[3] = { a0, a1, a2 };
    for (int i = 0; i < 3; i++) {
        if (i < nptr) {
            c->arg[i] = canon(s_side, a[i]);
            if (!c->arg[i] && c->stack_arg < 0) c->stack_arg = i;
        } else {
            c->arg[i] = (uint32_t)a[i];
        }
    }
    return c;
}

static void put32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }
static void put16(uint8_t *p, uint32_t v) { uint16_t s = (uint16_t)v; memcpy(p, &s, 2); }

/* ---- doubles: one body per callee, run on host pointers ---------------- */
static uint32_t d_mover_place(uintptr_t pos, uintptr_t add)
{
    Call *c = log_call(0x800679F4u, pos, add, 0, 2);
    uint8_t *a = hp(s_side, add, 12);
    memcpy(c->in, a, 12);
    uint8_t *p = hp(s_side, pos, 12);
    for (int i = 0; i < 3; i++) { uint32_t v; memcpy(&v, a + 4 * i, 4); put32(p + 4 * i, v ^ next()); }
    return next();
}
static uint32_t d_car_update(uintptr_t car)
{
    log_call(0x80067058u, car, 0, 0, 1);
    uint8_t *p = hp(s_side, car, 0x500);
    put16(p + 0x45C, next());              /* the flags VelocityDamp gets next */
    put32(p + 0x4A0 + 4 * (next() % 3u), next());
    return next();
}
static uint32_t d_vel_damp(uintptr_t w)
{
    log_call(0x80069E88u, w, 0, 0, 1);
    put32(hp(s_side, w, 0x48) + 0x44, next());
    return next();
}
static uint32_t d_osc(uintptr_t out, uintptr_t osc)
{
    log_call(0x80067AC8u, out, osc, 0, 2);
    put16(hp(s_side, out, 2), next());
    put16(hp(s_side, osc, 2), next());     /* the oscillator angle */
    return next() & 1u;
}
static uint32_t d_lerp(uintptr_t l, uintptr_t to, uintptr_t out)
{
    log_call(0x80013E90u, l, to, out, 3);
    uint8_t *o = hp(s_side, out, 12);
    for (int i = 0; i < 3; i++) put32(o + 4 * i, next());
    /* out is c + 0x164 or c + 0x10C: flip the bytes the port tests after
     * its first call (c[0x1C3], flag 4, c[0x1FC]). */
    const uint32_t off = canon(s_side, out);
    if (off == 0x100u + 0x164u + 1u) {
        uint8_t *c = hp(s_side, out - 0x164u, 0x200);
        c[0x1C3] = (uint8_t)(next() & 1u);
        c[0x1FC] = (uint8_t)next();
        put16(c, next());
    }
    return next();
}
static uint32_t d_matrix(uintptr_t n, uintptr_t v, uint32_t flag)
{
    log_call(0x80013B60u, n, v, flag, 2);
    uint8_t *p = hp(s_side, v, 12);
    for (int i = 0; i < 3; i++) put32(p + 4 * i, next());
    return next();
}

/* Oracle-side callee symbols. */
void func_800679F4(void *pos, void *v) { d_mover_place((uintptr_t)pos, (uintptr_t)v); }
void func_80067058(unsigned char *car) { d_car_update((uintptr_t)car); }
void func_80069E88(void *p) { d_vel_damp((uintptr_t)p); }
unsigned char func_80067AC8(short *out, void *osc) { return (unsigned char)d_osc((uintptr_t)out, (uintptr_t)osc); }
void func_80013E90(void *l, void *to, void *out) { d_lerp((uintptr_t)l, (uintptr_t)to, (uintptr_t)out); }
void func_80013B60(void *n, void *v, unsigned char flag) { d_matrix((uintptr_t)n, (uintptr_t)v, flag); }

/* Port side: ra_call_exact (guest_returns.c and callrec.c are not linked). */
static uint32_t s_entry_sp, s_last_site;
static int s_bad_site;
static const struct { uint32_t target, site, frame; } k_sites[] = {
    { 0x800679F4u, 0x80066B64u, 0x28u }, { 0x80067058u, 0x80066B6Cu, 0x28u },
    { 0x80069E88u, 0x80066B78u, 0x28u }, { 0x80067AC8u, 0x80068970u, 0x30u },
    { 0x80013E90u, 0x80068AD8u, 0x20u }, { 0x80013E90u, 0x80068B18u, 0x20u },
    { 0x80013B60u, 0x80068B2Cu, 0x20u }, { 0x80013B60u, 0x80068B3Cu, 0x20u },
};
#define ENTRY_RA 0x80012345u
static uint32_t s_entry_s[3];              /* $s0-$s2 at entry */
/* RA83: the original's saves are in its frame at every call: the offsets of
 * $s0, $s1, $s2 (0: not saved, so untouched) and $ra. */
static int frame_saved(const CPUState *cpu, uint32_t frame)
{
    static const struct { uint32_t frame, off[4]; } k[] = {
        { 0x28u, { 0x20u, 0u, 0u, 0x24u } }, { 0x30u, { 0x20u, 0x24u, 0u, 0x28u } },
        { 0x20u, { 0x10u, 0x14u, 0x18u, 0x1Cu } },
    };
    for (size_t i = 0; i < sizeof k / sizeof k[0]; i++) {
        if (k[i].frame != frame) continue;
        for (int r = 0; r < 4; r++) {
            const uint32_t want = r < 3 ? s_entry_s[r] : ENTRY_RA;
            uint32_t have = cpu->gpr[16 + r];
            if (k[i].off[r]) memcpy(&have, G(cpu->gpr[29] + k[i].off[r], 4), 4);
            else if (r == 3) return 0;
            if (have != want) return 0;
        }
        return 1;
    }
    return 0;
}

uint32_t ra_call_exact(CPUState *cpu, uint32_t frame, uint32_t target, uint32_t site_ra)
{
    int ok = 0;
    for (size_t i = 0; i < sizeof k_sites / sizeof k_sites[0]; i++)
        ok |= k_sites[i].target == target && k_sites[i].site == site_ra &&
              cpu->gpr[29] == s_entry_sp - k_sites[i].frame && frame == k_sites[i].frame;
    ok = ok && frame_saved(cpu, frame);
    /* None of these functions loops: its call sites come in address order. */
    ok = ok && site_ra > s_last_site;
    s_last_site = site_ra;
    s_bad_site += !ok;
    const uint32_t a0 = cpu->gpr[4], a1 = cpu->gpr[5], a2 = cpu->gpr[6];
    uint32_t r;
    switch (target) {
    case 0x800679F4u: r = d_mover_place(a0, a1); break;
    case 0x80067058u: r = d_car_update(a0); break;
    case 0x80069E88u: r = d_vel_damp(a0); break;
    case 0x80067AC8u: r = d_osc(a0, a1) | 0xA500u; break;   /* the caller keeps the low byte */
    case 0x80013E90u: r = d_lerp(a0, a1, a2); break;
    case 0x80013B60u: r = d_matrix(a0, a1, a2); break;
    default: r = 0; s_bad_site++; break;
    }
    cpu->gpr[2] = r;
    return r;
}

/* ---- cases ----------------------------------------------------------------- */
#define FAIL(...) do { if (fails < 5) { printf(__VA_ARGS__); } fails++; } while (0)

static void new_block(void)
{
    for (uint32_t i = 0; i < BLOCK; i++) s_host[i] = (uint8_t)rnd();
    memcpy(G(G_BLOCK, BLOCK), s_host, BLOCK);
}

static int logs_equal(void)
{
    const Log *a = &s_log[0], *b = &s_log[1];
    if (a->n != b->n) return 0;
    for (int i = 0; i < a->n && i < 8; i++) {
        const Call *x = &a->c[i], *y = &b->c[i];
        if (x->target != y->target || x->stack_arg != y->stack_arg) return 0;
        if (memcmp(x->arg, y->arg, sizeof x->arg) || memcmp(x->in, y->in, sizeof x->in)) return 0;
    }
    return 1;
}

static int run_case(int which)
{
    new_block();
    const uint64_t stream = ((uint64_t)rnd() << 32) | rnd() | 1u;
    s_log[0] = (Log){ .n = 0, .rng = stream };
    s_log[1] = (Log){ .n = 0, .rng = stream };
    CPUState cpu;
    memset(&cpu, 0, sizeof cpu);
    cpu.gpr[29] = s_entry_sp = G_SP;
    s_last_site = 0;
    cpu.gpr[31] = ENTRY_RA;
    for (int i = 0; i < 3; i++) cpu.gpr[16 + i] = s_entry_s[i] = rnd();
    const uint32_t obj = 0x100u;
    int handled = 0;
    s_side = 0;
    if (which == 0) {
        func_80066B10(s_host + obj, s_host + 0x800, NULL);
        s_side = 1;
        cpu.gpr[4] = G_BLOCK + obj; cpu.gpr[5] = G_BLOCK + 0x800; cpu.gpr[6] = 0;
        handled = ra_race_car_move_step(&cpu);
    } else if (which == 1) {
        int32_t v = (int32_t)rnd();
        if (rnd() & 1u) v = (int32_t)(rnd() % 0x20000u) - 0x10000;
        if ((rnd() & 3u) == 0u) put16(s_host + obj + 0x1B2, rnd() % 3u == 0 ? 0x8000u : rnd() % 64u);
        memcpy(G(G_BLOCK, BLOCK), s_host, BLOCK);
        func_800688F0((char *)s_host + obj, v);
        s_side = 1;
        cpu.gpr[4] = G_BLOCK + obj; cpu.gpr[5] = (uint32_t)v;
        handled = ra_race_steer_oscillate(&cpu);
    } else {
        if (rnd() & 1u) s_host[obj + 0x1E8] = 0;
        if (rnd() & 1u) s_host[obj + 0x1C3] = 0;
        memcpy(G(G_BLOCK, BLOCK), s_host, BLOCK);
        func_80068AA4((char *)s_host + obj, (char *)s_host + 0x900);
        s_side = 1;
        cpu.gpr[4] = G_BLOCK + obj; cpu.gpr[5] = G_BLOCK + 0x900;
        handled = ra_race_body_lerp(&cpu);
    }
    if (!handled) return -1;
    if (cpu.gpr[29] != G_SP || cpu.gpr[31] != ENTRY_RA || memcmp(&cpu.gpr[16], s_entry_s, sizeof s_entry_s))
        return 1;
    if (!logs_equal()) return 2;
    if (memcmp(G(G_BLOCK, BLOCK), s_host, BLOCK)) return 3;
    return 0;
}

int main(void)
{
    static const char *names[3] = { "CarMoveStep", "SteerOscillate", "BodyLerp" };
    int total = 0;
    for (int w = 0; w < 3; w++) {
        int fails = 0, declined = 0, calls = 0;
        s_bad_site = 0;
        for (int i = 0; i < 100000; i++) {
            const int r = run_case(w);
            calls += s_log[1].n;
            if (r < 0) { declined++; continue; }
            if (r) FAIL("%s case %d: %s\n", names[w], i,
                        r == 1 ? "$sp, $ra or $s0-$s2 not restored" : r == 2 ? "calls differ" : "memory differs");
        }
        if (s_bad_site) FAIL("%s: %d calls with a wrong $ra, $sp or saved register\n", names[w], s_bad_site);
        printf("%s: 100000 cases, %d calls, %d declined, %d failures\n", names[w], calls, declined, fails);
        total += fails;
    }
    return total ? 1 : 0;
}
