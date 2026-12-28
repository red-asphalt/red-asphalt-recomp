/* drawdist.c - Modernized longer view (RA24): draw the scenery listed for the
 * segments ahead as well.
 *
 * The race does not cut the track off by distance. Race_RenderFrame (RACE
 * 0x8007ECFC, a0 = camera segment, a1 = view table 0..3) draws the models
 * listed for the camera's segment in a precomputed visibility table: entry
 * = {u16 first segment, u16 last segment, u8 groups, groups of {u8 flag, u8
 * count, count model indices}}, padded to 2 bytes, at D_800565E0[view] + 0xC
 * (+0x8 entry count). Flag 1 groups go to MeshRender (main 0x8001D8F8),
 * flag 0 groups to main 0x8001B764, as (model pointer list, count); model
 * pointers come from D_800566D8, and the model at header +0x1A is skipped.
 * The fog (FogSet) is applied before.
 *
 * These lists cut the view short: scenery further down the road (walls,
 * billboards, buildings) appears only a few segments before the car reaches
 * it. After the original draws, the models listed for the next K segments
 * along the track (segment next links), not already drawn, are drawn the
 * same way, in zero guest time (psx_mod_call_guest_uncharged), so the game's
 * own timing is untouched. Painter's ordering (the ordering table) sorts them
 * behind nearer geometry as usual.
 *
 *   RA_DRAW_AHEAD=K  segments ahead, 0 = the original lists. Default 15 in
 *                    Modernized (run.py --draw-distance N).
 *
 * Checked on L.A. track 1 (jobs/graphics.md, RA24): K 15 / 30 add the
 * missing scenery with no visible ordering errors over a lap, about 8 / 15
 * extra models a frame, no change in speed or in the race simulation.
 */
#include "ra.h"
#include "ra_state.h"

#include "cpu_state.h"
#include "func_override.h"
#include "guest_mem.h"
#include "guest_returns.h"
#include "native_registry.h"
#include "mod_plugins.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define RA_FN_RENDER_FRAME  0x8007ECFCu
#define RA_FN_MESH_RENDER   0x8001D8F8u /* (model list, count): flag 1 groups */
#define RA_FN_MESH_RENDER0  0x8001B764u /* (model list, count): flag 0 groups */
#define RA_VIS_TABLES       0x800565E0u /* RACE: per view, the visibility table */
#define RA_MODEL_TABLE      0x800566D8u /* RACE: model pointer table */
#define MAX_MODELS          256
#define MAX_LIST            60          /* the original's stack list holds 64 */
#define LIST_FRAME          0x200u      /* guest stack carved for the list */
#define RA_DRAW_AHEAD_DEFAULT 15

static const uint32_t k_guard_render[2] = { 0x8F86222Cu, 0x27BDFED8u };

static int s_ahead;
static struct { unsigned frames, calls, models; } s_stats;

/* Mark the models of the entry for `seg` in `set` with bit `mark`
 * (1 = flag-1 group, 2 = flag-0 group). Returns 0 when there is none. */
static int mark_entry(uint32_t table, int32_t count, int seg, uint8_t *set, int as_drawn)
{
    uint32_t p = table + 0xCu;
    for (int32_t k = 0; k < count && k < 1024; ++k) {
        if (!ra_span_ok(p, 5u, 1u)) return 0;
        const int lo = (int)ra_lhu(p), hi = (int)ra_lhu(p + 2u), groups = (int)ra_lbu(p + 4u);
        uint32_t q = p + 5u;
        const int hit = lo <= seg && seg <= hi;
        for (int g = 0; g < groups; ++g) {
            if (!ra_span_ok(q, 2u, 1u)) return 0;
            const int flag = (int)ra_lbu(q), n = (int)ra_lbu(q + 1u);
            if (hit && ra_span_ok(q + 2u, (uint32_t)n ? (uint32_t)n : 1u, 1u)) {
                for (int i = 0; i < n; ++i) {
                    const int m = (int)ra_lbu(q + 2u + (uint32_t)i);
                    set[m] |= (uint8_t)(as_drawn ? 4 : (flag ? 1 : 2));
                }
            }
            q += 2u + (uint32_t)n;
        }
        if (q & 1u) q++;
        if (hit) return 1;
        p = q;
    }
    return 0;
}

static void draw_list(struct CPUState *cpu, uint32_t fn, const uint32_t *ptrs, int n, uint32_t ret)
{
    if (n <= 0) return;
    const uint32_t sp = (cpu->gpr[29] - LIST_FRAME) & ~7u;
    const uint32_t list = sp + 0x10u;
    if (!ra_span_ok(list, (uint32_t)n * 4u, 4u)) return;
    for (int i = 0; i < n; ++i) ra_sw(list + 4u * (uint32_t)i, ptrs[i]);
    const uint32_t saved_sp = cpu->gpr[29];
    cpu->gpr[29] = sp;   /* the callee's frame goes below the list */
    psx_mod_call_guest_uncharged(cpu, fn, ret, list, (uint32_t)n, 0xFFFFFFFFu,
                                 list + 4u * (uint32_t)n, 0u, NULL);
    cpu->gpr[29] = saved_sp;
    s_stats.calls++;
    s_stats.models += (unsigned)n;
}

/* v: the segment, the view and the return address of the call (RA83: this
 * runs from the caller's side when a guest thread switch dropped the wrap). */
static void after_render(struct CPUState *cpu, const uint32_t *v)
{
    const int seg = (int)v[0];
    const uint32_t view = v[1], ret = v[2];
    if (view > 3u || seg < 0 || !ra_span_ok(RA_VIS_TABLES + 4u * view, 4u, 4u) ||
        !ra_span_ok(RA_MODEL_TABLE, 4u, 4u) || !ra_span_ok(RA_TRACK_HEAD, 4u, 4u) ||
        !ra_span_ok(RA_TRACK_SEGS, 4u, 4u))
        return;
    const uint32_t table = ra_lw(RA_VIS_TABLES + 4u * view);
    const uint32_t models = ra_lw(RA_MODEL_TABLE), head = ra_lw(RA_TRACK_HEAD);
    const uint32_t segs = ra_lw(RA_TRACK_SEGS);
    if (!ra_span_ok(table + 8u, 4u, 4u) || !ra_span_ok(head + 0x12u, 2u, 2u) ||
        !ra_span_ok(head + 0x1Au, 2u, 2u))
        return;
    const int32_t count = (int32_t)ra_lw(table + 8u);
    const int nseg = (int)ra_lhu(head + 0x12u), special = ra_lh(head + 0x1Au);
    uint8_t set[MAX_MODELS];
    memset(set, 0, sizeof set);
    mark_entry(table, count, seg, set, 1);          /* already drawn: bit 4 */
    int s = seg;
    for (int k = 0; k < s_ahead; ++k) {
        if (s < 0 || s >= nseg || !ra_span_ok(segs + 0x3Cu * (uint32_t)s + 4u, 2u, 2u)) break;
        const int next = ra_lh(segs + 0x3Cu * (uint32_t)s + 4u);
        if (next == s) break;
        s = next;
        mark_entry(table, count, s, set, 0);
    }
    uint32_t lists[2][MAX_LIST];
    int n[2] = { 0, 0 };
    for (int m = 0; m < MAX_MODELS; ++m) {
        if ((set[m] & 4) || !(set[m] & 3) || m == special) continue;
        if (!ra_span_ok(models + 4u * (uint32_t)m, 4u, 4u)) continue;
        const int which = (set[m] & 1) ? 0 : 1;
        if (n[which] < MAX_LIST) lists[which][n[which]++] = ra_lw(models + 4u * (uint32_t)m);
    }
    draw_list(cpu, RA_FN_MESH_RENDER, lists[0], n[0], ret);
    draw_list(cpu, RA_FN_MESH_RENDER0, lists[1], n[1], ret);
    s_stats.frames++;
}

static RAWrap s_wrap = { .name = "ra.drawdist", .fn = RA_FN_RENDER_FRAME, .after = after_render };

static int wrap_render(struct CPUState *cpu)
{
    s_wrap.v[0] = cpu->gpr[4];
    s_wrap.v[1] = cpu->gpr[5];
    s_wrap.v[2] = cpu->gpr[31];
    return ra_wrap_original(cpu, &s_wrap);
}

static int drawdist_command(const char *args, char *reply, int cap)
{
    (void)args;
    snprintf(reply, (size_t)cap, "ahead=%d frames=%u calls=%u models=%u", s_ahead,
             s_stats.frames, s_stats.calls, s_stats.models);
    return 1;
}

void ra_drawdist_register(void)
{
    if (ra_profile() == RA_PROFILE_VANILLA) return;
    const char *v = getenv("RA_DRAW_AHEAD");
    s_ahead = (v && *v) ? atoi(v) : RA_DRAW_AHEAD_DEFAULT;
    if (s_ahead <= 0) return;
    if (s_ahead > 64) s_ahead = 64;
    const int rc = ra_option_wrap("ra.drawdist", RA_FN_RENDER_FRAME, wrap_render, k_guard_render);
    if (rc != FO_OK) ra_log("drawdist: not registered (func_override error %d)", rc);
    psx_mod_register_command("ra_drawdist", drawdist_command);
    ra_log("drawdist: drawing %d segments ahead", s_ahead);
}
