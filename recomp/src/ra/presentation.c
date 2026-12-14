/* presentation.c - Modernized presentation options (RA20 widescreen).
 *
 * On PSX the framework keeps the display at 4:3 unless a trusted activation
 * plugin selects another aspect before the window exists. The preloaded
 * package redasphalt.presentation.widescreen enables the plugin "ra.widescreen";
 * it acts only in the Modernized profile, at the aspect RA_WIDESCREEN names
 * (run.py --widescreen; 16:9 when unset, as a release launched directly). The runtime then renders natively wide
 * (game.toml [widescreen]): the GTE projection is unchanged, so everything in
 * the original 4:3 area stays where it was and the extra columns at both sides
 * are real rendering. gte_game_mode classifies frames with a 3D world as
 * gameplay, so the front end, movies and other 2D screens stay 4:3.
 *
 * HUD anchoring. Native-wide leaves screen-space HUD at its 4:3 position, inset
 * from the wide edges by the reveal. Red Asphalt builds its race HUD in fixed
 * packet buffers in RAM (0x00056000..0x00094000: the rank/nitro/kills text,
 * armour gauge, lap and bonus timers, kill counter, speedometer, radar, weapon
 * lamps and the two side gauges); world polygons come from the per-frame
 * primitive buffers above 0x000D0000 (GP0 attribution capture, 2026-11-30).
 * The number glyphs are double-buffered: 0x9077C.. and 0x920CC.. on
 * alternate frames.
 * A wrap of libgpu DrawOTag (main 0x800344C8, identified by its
 * "DrawOTag(%08x)..." debug string) walks the ordering table it is about to
 * submit and anchors each HUD packet with psx_mod_anchor_hud_primitive:
 * left half to the left edge, right half to the right edge, and the centre
 * pieces (the armour gauge, anything centred on the screen) stay centred; a
 * centred text run (WRONG WAY!, one packet per glyph) stays centred whole. The
 * guest packets, the OT and guest timing are untouched: the runtime translates
 * the tagged packets in its wide surface only, and the tags are word-guarded
 * and expire after two frames.
 */
#include "ra.h"

#include "cpu_state.h"
#include "func_override.h"
#include "guest_mem.h"
#include "mod_plugins.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* RA_WIDESCREEN (run.py --widescreen) wins; without it, Modernized is 16:9
 * (a release launched directly, RA06). */
static const char *ra_widescreen_setting(void)
{
    const char *wide = getenv("RA_WIDESCREEN");
    return (wide && *wide) ? wide : "16:9";
}

static int ra_widescreen_requested(void)
{
    return ra_profile() != RA_PROFILE_VANILLA && strcmp(ra_widescreen_setting(), "off") != 0;
}

static int ra_retained_scene(void);

static void ra_widescreen_activate(void)
{
    const char *wide = ra_widescreen_setting();
    if (!ra_widescreen_requested())
        return;
    /* Session-owned presentation state: the runtime clears it before every
     * activation, so it is set here. Consulted only in native-wide mode. */
    psx_mod_set_retained_scene_predicate(ra_retained_scene);
    if (!strcmp(wide, "auto")) {
        /* Follow the window between 4:3 and 21:9, opening at 16:9. */
        psx_mod_set_fixed_display_aspect(16, 9);
        psx_mod_set_adaptive_display_aspect(21, 9);
        ra_log("widescreen: auto (window aspect, 4:3 to 21:9)");
        return;
    }
    unsigned num = 0, den = 0;
    char tail = 0;
    if (sscanf(wide, "%u:%u%c", &num, &den, &tail) != 2 || !den || num * 3 < den * 4) {
        ra_log("widescreen: ignoring RA_WIDESCREEN=%s (expected W:H at least 4:3, auto or off)", wide);
        return;
    }
    if (psx_mod_set_fixed_display_aspect(num, den))
        ra_log("widescreen: %u:%u", num, den);
    else
        ra_log("widescreen: runtime refused %u:%u", num, den);
}

/* ---- HUD anchoring --------------------------------------------------------- */

#define RA_DRAWOTAG        0x800344C8u
#define RA_HUD_PACKET_LO   0x00056000u   /* physical, inclusive */
#define RA_HUD_PACKET_HI   0x00094000u   /* physical, exclusive */
#define RA_OT_WALK_MAX     16384u

/* DrawOTag's first two words: lui v0,0x8005 ; lbu v0,-0x17C2(v0). */
static const uint32_t k_drawotag_guard[2] = { 0x3C028005u, 0x9042E83Eu };

static int s_hud_enabled;
/* Last frame's counts, for the ra_hud debug command (diagnostics only). */
static volatile uint32_t s_hud_calls, s_hud_left, s_hud_right, s_hud_centre, s_hud_walk_cut;
static volatile uint32_t s_hud_run_centred, s_hud_run_frames;
/* Box and size of the last centred run (ra_hud). */
static volatile int s_run_last[5];
/* Last frame's anchored pieces (ra_hud pieces). */
#define RA_PIECE_LOG 48
static volatile int s_plog_n, s_plog[RA_PIECE_LOG][5];

static int sx11(uint32_t xy) { return ((int32_t)(xy << 21)) >> 21; }
static int sy11(uint32_t xy) { return ((int32_t)((xy >> 16) << 21)) >> 21; }

/* Bounding box of the first drawing command in a packet whose `n` command
 * words start at `w`. Returns the index of that command, or -1. */
static int ra_packet_bbox(const uint32_t *w, unsigned n, int bb[4])
{
    for (unsigned i = 0; i < n; i++) {
        const uint32_t op = w[i] >> 24;
        int rect_w = 0, rect_h = 0;
        if (op >= 0x20 && op < 0x40) {                 /* polygon */
            /* Vertex v's xy is at i+1+v*stride: gouraud vertices after the
             * first carry a colour word before xy, textured ones a uv after. */
            const int gouraud = (op & 0x10) != 0, tex = (op & 0x04) != 0;
            const unsigned nv = (op & 0x08) ? 4u : 3u;
            const unsigned stride = 1u + (gouraud ? 1u : 0u) + (tex ? 1u : 0u);
            const unsigned need = 1u + nv * stride - (gouraud ? 1u : 0u);
            if (i + need > n) return -1;
            bb[0] = bb[1] = 1 << 20; bb[2] = bb[3] = -(1 << 20);
            for (unsigned v = 0; v < nv; v++) {
                const unsigned k = i + 1u + v * stride;
                const uint32_t xy = w[k];
                const int x = sx11(xy), y = sy11(xy);
                if (x < bb[0]) bb[0] = x;
                if (y < bb[1]) bb[1] = y;
                if (x > bb[2]) bb[2] = x;
                if (y > bb[3]) bb[3] = y;
            }
            return (int)i;
        }
        if (op >= 0x40 && op < 0x60) {                 /* line: first segment */
            const int gouraud = (op & 0x10) != 0;
            unsigned k1 = i + 1, k2 = i + (gouraud ? 3u : 2u);
            if (k2 >= n) return -1;
            const int x1 = sx11(w[k1]), y1 = sy11(w[k1]), x2 = sx11(w[k2]), y2 = sy11(w[k2]);
            bb[0] = x1 < x2 ? x1 : x2; bb[2] = x1 < x2 ? x2 : x1;
            bb[1] = y1 < y2 ? y1 : y2; bb[3] = y1 < y2 ? y2 : y1;
            return (int)i;
        }
        if (op >= 0x60 && op < 0x80) {                 /* rectangle */
            const int tex = (op & 0x04) != 0;
            const unsigned size = (op >> 3) & 3u;
            unsigned k = i + 1;
            if (k >= n) return -1;
            const int x = sx11(w[k]), y = sy11(w[k]);
            if (size == 0) {
                unsigned ks = i + 2 + (tex ? 1u : 0u);
                if (ks >= n) return -1;
                rect_w = (int)(w[ks] & 0x3FFu);
                rect_h = (int)((w[ks] >> 16) & 0x1FFu);
            } else {
                rect_w = rect_h = size == 1 ? 1 : size == 2 ? 8 : 16;
            }
            bb[0] = x; bb[1] = y; bb[2] = x + rect_w; bb[3] = y + rect_h;
            return (int)i;
        }
        if (op >= 0xE1 && op <= 0xE6) continue;        /* environment words */
        if (op == 0x00 || op == 0x01) continue;        /* nop, cache clear */
        return -1;                                     /* fills, copies, other */
    }
    return -1;
}

/* Which edge a HUD piece belongs to, in canonical display coordinates. */
static int ra_hud_edge(const int bb[4], int dw, int dh)
{
    const int cx2 = bb[0] + bb[2];                     /* 2 * centre x */
    /* The armour gauge: the top centre block (x 105..215, y 4..36 at 320x240). */
    if (bb[3] * 240 <= 40 * dh && bb[0] * 320 >= 100 * dw && bb[2] * 320 <= 216 * dw)
        return 0;
    /* Anything centred on the screen (countdown, messages) stays centred. */
    if ((cx2 - dw) * 320 <= 80 * dw && (dw - cx2) * 320 <= 80 * dw)
        return 0;
    return cx2 < dw ? -1 : 1;
}

/* Screen overlay pieces. The explosion flash is drawn from these buffers as
 * four translucent Gouraud quads, one per screen quarter (x 0..160 / 160..320,
 * y 4..132 / 132..260; opcode 0x3A, captured with the ra_hud log below), and
 * the fade is one full-screen flat quad. They are not HUD: anchoring the
 * quarters to the edges pushed the halves apart and left an unlit band in the
 * middle. HUD pieces are all well under half the display in both directions,
 * so a piece at least half as wide or as tall as the display is an overlay:
 * it keeps its position, and each outer side that lies on the canonical
 * display edge grows to the wide edge (reveal-edge tag; the runtime draws only
 * the added band, with the packet's own colours and blend). Full-screen quads
 * (the end-of-race fade) are widened by the runtime itself and are not tagged:
 * a tag drew their side bands a second time. Last seen overlay pieces are kept
 * for the ra_hud command. */
#define RA_OVERLAY_LOG 8
static volatile uint32_t s_ovl_frames, s_ovl_n;
static volatile uint32_t s_ovl_addr[RA_OVERLAY_LOG], s_ovl_op[RA_OVERLAY_LOG];
static volatile int s_ovl_bb[RA_OVERLAY_LOG][4];

static int ra_overlay_piece(const int bb[4], int dw, int dh)
{
    return (bb[2] - bb[0]) * 2 >= dw || (bb[3] - bb[1]) * 2 >= dh;
}

/* Centred text runs. A centred message (WRONG WAY!) is one packet per glyph
 * in the same buffers; by its own centre each glyph went to the nearer edge,
 * so the word was torn apart (WR at the left edge, ONG W centred, AY! at the
 * right). HUD pieces in one row with small gaps form a run; a run that
 * crosses the screen centre and is centred on it stays centred as a whole.
 * The edge HUD never forms such a run: its left and right groups are far
 * apart, and the armour gauge (already centred) does not join runs. */
#define RA_HUD_PIECES_MAX  192
#define RA_RUN_GAP         16     /* canonical px between glyphs in a run */
#define RA_RUN_CENTRE_TOL  24     /* canonical px off the screen centre */

struct ra_hud_piece {
    uint32_t prim;
    int bb[4];
    int edge;
    int run;
};

static int ra_run_root(struct ra_hud_piece *pc, int i)
{
    while (pc[i].run != i) {
        pc[i].run = pc[pc[i].run].run;
        i = pc[i].run;
    }
    return i;
}

static int ra_same_row(const int a[4], const int b[4], int gap)
{
    const int oy = (a[3] < b[3] ? a[3] : b[3]) - (a[1] > b[1] ? a[1] : b[1]);
    const int ha = a[3] - a[1], hb = b[3] - b[1];
    const int hmin = ha < hb ? ha : hb;
    if (hmin <= 0 || oy * 2 < hmin)
        return 0;
    return b[0] <= a[2] + gap && a[0] <= b[2] + gap;
}

/* Pieces of a centred run get edge 0. Returns the number of pieces moved to
 * the centre by this rule. */
static uint32_t ra_centre_runs(struct ra_hud_piece *pc, int n, int dw)
{
    const int gap = RA_RUN_GAP * dw / 320, tol = RA_RUN_CENTRE_TOL * dw / 320;
    for (int i = 0; i < n; i++) pc[i].run = i;
    for (int i = 0; i < n; i++) {
        /* A wide centred piece (the armour gauge) never bridges runs. */
        if (pc[i].edge == 0 && (pc[i].bb[2] - pc[i].bb[0]) * 320 > 60 * dw) continue;
        for (int j = i + 1; j < n; j++) {
            if (pc[j].edge == 0 && (pc[j].bb[2] - pc[j].bb[0]) * 320 > 60 * dw) continue;
            if (!ra_same_row(pc[i].bb, pc[j].bb, gap)) continue;
            const int ra = ra_run_root(pc, i), rb = ra_run_root(pc, j);
            if (ra != rb) pc[rb].run = ra;
        }
    }
    uint32_t moved = 0;
    for (int r = 0; r < n; r++) {
        if (ra_run_root(pc, r) != r) continue;
        int lo = 1 << 20, hi = -(1 << 20), members = 0;
        for (int i = 0; i < n; i++)
            if (ra_run_root(pc, i) == r) {
                if (pc[i].bb[0] < lo) lo = pc[i].bb[0];
                if (pc[i].bb[2] > hi) hi = pc[i].bb[2];
                members++;
            }
        const int c2 = lo + hi;
        if (members < 2 || lo * 2 >= dw || hi * 2 <= dw || c2 - dw > 2 * tol || dw - c2 > 2 * tol)
            continue;
        int top = 1 << 20, bottom = -(1 << 20);
        for (int i = 0; i < n; i++)
            if (ra_run_root(pc, i) == r) {
                if (pc[i].bb[1] < top) top = pc[i].bb[1];
                if (pc[i].bb[3] > bottom) bottom = pc[i].bb[3];
                if (pc[i].edge != 0) {
                    pc[i].edge = 0;
                    moved++;
                }
            }
        s_run_last[0] = lo; s_run_last[1] = hi; s_run_last[2] = top; s_run_last[3] = bottom;
        s_run_last[4] = members;
    }
    return moved;
}

static int ra_race_resident(void);
static int ra_race_paused(void);

static int ra_drawotag_wrap(struct CPUState *cpu)
{
    /* Race frames only. The front end (MENUS overlay) builds its text, help
     * boxes and panels in the same RAM range, and the configured margin stays
     * nonzero there, so without the residency check its glyph runs were split
     * to the edges (garbled help box). The pause menu builds its centred text
     * in these buffers too and the race HUD is not drawn while paused. */
    if (psx_mod_widescreen_view_x_margin() > 0 && ra_race_resident() && !ra_race_paused()) {
        const int dw = (int)psx_mod_display_width(), dh = (int)psx_mod_display_height();
        static struct ra_hud_piece pc[RA_HUD_PIECES_MAX];
        int npc = 0;
        uint32_t left = 0, right = 0, centre = 0, cut = 0, ovl = 0, runs = 0;
        uint32_t p = cpu->gpr[4] & 0x1FFFFFu;
        if (dw > 0 && dh > 0) {
            for (uint32_t steps = 0;; steps++) {
                if (steps >= RA_OT_WALK_MAX) { cut = 1; break; }
                if (!ra_span_ok(0x80000000u | p, 4u, 4u)) break;
                const uint32_t hdr = ra_lw(0x80000000u | p);
                const unsigned n = hdr >> 24;
                if (n && p >= RA_HUD_PACKET_LO && p < RA_HUD_PACKET_HI && n <= 16u &&
                    ra_span_ok(0x80000000u | (p + 4u), n * 4u, 4u)) {
                    uint32_t w[16];
                    for (unsigned i = 0; i < n; i++) w[i] = ra_lw(0x80000000u | (p + 4u + 4u * i));
                    int bb[4];
                    const int k = ra_packet_bbox(w, n, bb);
                    /* The runtime keys tags on prim + 4 = the draw command. */
                    const uint32_t prim = 0x80000000u | (p + 4u * (uint32_t)(k >= 0 ? k : 0));
                    if (k >= 0 && ra_overlay_piece(bb, dw, dh)) {
                        const int edges = (bb[0] <= 0 ? PSX_MOD_REVEAL_EDGE_LEFT : 0) |
                                          (bb[2] >= dw ? PSX_MOD_REVEAL_EDGE_RIGHT : 0);
                        const int full = bb[0] <= 0 && bb[2] >= dw && bb[1] <= 0 && bb[3] >= dh;
                        if (edges && !full)
                            psx_mod_tag_reveal_edge_quad(prim, edges);
                        if (ovl < RA_OVERLAY_LOG) {
                            s_ovl_addr[ovl] = prim;
                            s_ovl_op[ovl] = w[k] >> 24;
                            for (int j = 0; j < 4; j++) s_ovl_bb[ovl][j] = bb[j];
                        }
                        ovl++;
                    } else if (k >= 0) {
                        const int edge = ra_hud_edge(bb, dw, dh);
                        if (npc < RA_HUD_PIECES_MAX) {
                            pc[npc].prim = prim;
                            pc[npc].edge = edge;
                            for (int j = 0; j < 4; j++) pc[npc].bb[j] = bb[j];
                            npc++;
                        } else {
                            /* More pieces than ever seen in a race frame:
                             * the rest are anchored one by one. */
                            psx_mod_anchor_hud_primitive(prim, edge);
                            if (edge < 0) left++; else if (edge > 0) right++; else centre++;
                        }
                    }
                }
                const uint32_t next = hdr & 0xFFFFFFu;
                if (next == 0xFFFFFFu) break;
                p = next & 0x1FFFFFu;
            }
            runs = ra_centre_runs(pc, npc, dw);
            s_plog_n = npc < RA_PIECE_LOG ? npc : RA_PIECE_LOG;
            for (int i = 0; i < s_plog_n; i++) {
                for (int j = 0; j < 4; j++) s_plog[i][j] = pc[i].bb[j];
                s_plog[i][4] = pc[i].edge;
            }
            for (int i = 0; i < npc; i++) {
                psx_mod_anchor_hud_primitive(pc[i].prim, pc[i].edge);
                if (pc[i].edge < 0) left++; else if (pc[i].edge > 0) right++; else centre++;
            }
        }
        s_hud_calls++;
        s_hud_left = left; s_hud_right = right; s_hud_centre = centre; s_hud_walk_cut += cut;
        s_hud_run_centred = runs;
        if (runs) s_hud_run_frames++;
        if (ovl) { s_ovl_frames++; s_ovl_n = ovl; }
    }
    /* The original queues the list exactly as before and accrues its own
     * cycles; the walk above only reads guest RAM. */
    func_override_call_original(cpu);
    return 1;
}

/* ---- Pause menu and race end keep the wide view -----------------------------
 *
 * D_800543A4 is the race state (decomp RACE 0x8006B094, 0x8007D764): 1 while
 * racing, 2 while paused (Start), 5 at the finish, 8 when the race is over.
 * While paused, and once the race is over, the game stops projecting the world
 * and draws over the retained race frame (the pause menu; the end-of-race fade,
 * one full-screen translucent flat quad), so the GTE gameplay detector falls
 * back to 4:3 after its hysteresis: the race pillarboxed, the fade covered only
 * the 4:3 area and the HUD, still anchored to the wide edges, was cut off at
 * the sides. Holding the presentation classification for exactly these states
 * keeps the frame wide until the RACE overlay leaves. Guarded by the first
 * words of RACE func_8007D764 (which reads D_800543A4), so the state word is
 * only trusted while the RACE overlay is resident. */
#define RA_RACE_STATE      0x800543A4u
#define RA_RACE_PAUSED     2u
#define RA_RACE_FINISH     5u
#define RA_RACE_OVER       8u
#define RA_RACE_INPUT_FN   0x8007D764u
static const uint32_t k_race_input_guard[4] = { 0x93820A8Eu, 0x27BDFFC8u, 0xAFB40030u, 0x3C148005u };
static volatile uint32_t s_pause_holds, s_end_holds;

/* The RACE overlay is resident (guarded function words match). */
static int ra_race_resident(void)
{
    if (!ra_span_ok(RA_RACE_INPUT_FN, 16u, 4u))
        return 0;
    for (unsigned i = 0; i < 4; i++)
        if (ra_lw(RA_RACE_INPUT_FN + 4u * i) != k_race_input_guard[i])
            return 0;
    return 1;
}

static int ra_race_paused(void)
{
    if (!ra_race_resident() || !ra_span_ok(RA_RACE_STATE, 4u, 4u))
        return 0;
    return ra_lw(RA_RACE_STATE) == RA_RACE_PAUSED;
}

static int ra_race_ending(void)
{
    if (!ra_race_resident() || !ra_span_ok(RA_RACE_STATE, 4u, 4u))
        return 0;
    const uint32_t st = ra_lw(RA_RACE_STATE);
    return st == RA_RACE_FINISH || st == RA_RACE_OVER;
}

static int ra_retained_scene(void)
{
    if (ra_race_paused()) {
        s_pause_holds++;
        return PSX_MOD_SCENE_HOLD;
    }
    if (ra_race_ending()) {
        s_end_holds++;
        return PSX_MOD_SCENE_HOLD;
    }
    return PSX_MOD_SCENE_RELEASE;
}

static int ra_hud_command(const char *args, char *reply, int cap)
{
    if (args && !strncmp(args, "pieces", 6)) {
        size_t len = (size_t)snprintf(reply, (size_t)cap, "ra_hud pieces=%d", s_plog_n);
        for (int i = 0; i < s_plog_n && len + 1 < (size_t)cap; i++)
            len += (size_t)snprintf(reply + len, (size_t)cap - len, " [x %d..%d y %d..%d e %d]", s_plog[i][0],
                                    s_plog[i][2], s_plog[i][1], s_plog[i][3], s_plog[i][4]);
        return 0;
    }
    snprintf(reply, (size_t)cap,
             "ra_hud: enabled=%d drawotag_calls=%u last_frame left=%u right=%u centre=%u walk_cut=%u margin=%d "
             "paused=%d pause_holds=%u end_holds=%u",
             s_hud_enabled, (unsigned)s_hud_calls, (unsigned)s_hud_left, (unsigned)s_hud_right,
             (unsigned)s_hud_centre, (unsigned)s_hud_walk_cut, (int)psx_mod_widescreen_view_x_margin(),
             ra_race_paused(), (unsigned)s_pause_holds, (unsigned)s_end_holds);
    size_t len = strlen(reply);
    len += (size_t)snprintf(reply + len, (size_t)cap - len,
                            " run_centred=%u run_frames=%u last_run=[x %d..%d y %d..%d n %d]"
                            " overlay_frames=%u last_overlay=%u",
                            (unsigned)s_hud_run_centred, (unsigned)s_hud_run_frames, s_run_last[0], s_run_last[1],
                            s_run_last[2], s_run_last[3], s_run_last[4], (unsigned)s_ovl_frames,
                            (unsigned)s_ovl_n);
    for (uint32_t i = 0; i < s_ovl_n && i < RA_OVERLAY_LOG && len + 1 < (size_t)cap; i++)
        len += (size_t)snprintf(reply + len, (size_t)cap - len, " [%08X op %02X x %d..%d y %d..%d]",
                                (unsigned)s_ovl_addr[i], (unsigned)s_ovl_op[i], s_ovl_bb[i][0],
                                s_ovl_bb[i][2], s_ovl_bb[i][1], s_ovl_bb[i][3]);
    return 0;
}

void ra_presentation_register(void)
{
    psx_mod_register_activation_plugin("ra.widescreen", ra_widescreen_activate);
    psx_mod_register_command("ra_hud", ra_hud_command);
    if (!ra_widescreen_requested())
        return;
    /* RA_WS_HUD=0 (developer) keeps the HUD at its 4:3 positions. */
    const char *hud = getenv("RA_WS_HUD");
    if (hud && !strcmp(hud, "0"))
        return;
    const int rc = func_override_add_guarded("ra.widescreen.hud", RA_DRAWOTAG, ra_drawotag_wrap,
                                             k_drawotag_guard, 2, FO_CREDIT_SELF);
    if (rc == FO_OK)
        s_hud_enabled = 1;
    else
        ra_log("widescreen: HUD anchoring not registered (func_override error %d)", rc);
}
