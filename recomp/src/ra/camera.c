/* camera.c - Modernized chase-camera options (RA31).
 *
 * The race camera (RACE func_8006D7D8, documentation/06-game-state-map.md)
 * places the chase eye at the car position minus D_80054BB4 along the car's
 * view direction, plus D_80054BAC along the car's up vector, and projects
 * with the GTE screen distance at camera +0x196 (SetGeomScreen in main
 * func_80019564). Three small RACE functions set those values:
 *
 *   func_8006F1B8  D_80054BB4 = 399 (near chase) or 720 (far chase); the
 *                  camera calls it every frame, so a plain RAM write is lost
 *   func_8006F010  view switch: D_80054BAC = D_80054BB0 = 130 / 180
 *   func_8006F198  camera +0x196 / +0x198 = 250 (chase views) or 325 (bumper)
 *
 * Each is wrapped: the original runs, then its result is scaled. The game's
 * own effects (nitro zoom, the 0x800 drift-out) keep working on top of the
 * scaled base. Options, all Modernized only and off by default:
 *
 *   RA_CAM_DISTANCE  chase distance, percent of the original (50..300)
 *   RA_CAM_HEIGHT    chase height, percent of the original (0..400)
 *   RA_CAM_FOV       horizontal field of view of the chase views at 4:3, in
 *                    degrees (40..110; the original is about 65). The bumper
 *                    view keeps its original ratio to the chase views. Wider
 *                    displays add their extra width on top (RA20).
 *
 * Nothing is registered when every option is at its original value, so the
 * default Modernized game runs the original camera code untouched, unless
 * RA_CAM_LIVE=1 (run.py --tweak): then the wraps are always installed and the
 * debug command `ra_camera` changes the options while the game runs:
 *
 *   mod_cmd name=ra_camera args="distance=130 height=110 fov=75"   (fov=0: original)
 *
 * A change applies at once: the distance on the next frame (the setter runs
 * every frame), the height and field of view by rescaling the values the
 * setters last produced (their originals are remembered per call).
 */
#include "ra.h"
#include "ra_state.h"

#include "cpu_state.h"
#include "func_override.h"
#include "guest_mem.h"
#include "guest_returns.h"
#include "native_registry.h"
#include "mod_plugins.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define RA_CAM_DIST_VAR     0x80054BB4u /* chase distance (RACE $gp word) */
#define RA_CAM_HEIGHT_VAR   0x80054BACu /* chase height (RACE $gp word) */
#define RA_FN_CAM_DISTANCE  0x8006F1B8u
#define RA_FN_CAM_VIEW      0x8006F010u
#define RA_FN_CAM_PROJ      0x8006F198u
#define RA_CAM_PROJ         0x196u      /* s16 screen distance; +0x198 its rest value */
#define RA_ORIG_CHASE_H     250.0

/* First two words of each function in RACE.BIN (residency guards). */
static const uint32_t k_guard_distance[2] = { 0x3402018Fu, 0xAF820820u };
static const uint32_t k_guard_view[2]     = { 0x27BDFFE8u, 0x00803821u };
static const uint32_t k_guard_proj[2]     = { 0x90820000u, 0x00000000u };

static int s_distance_pct = 100, s_height_pct = 100;
static double s_proj_scale = 1.0;
static double s_fov = 0.0;
static unsigned s_calls[3];
/* What the original setters produced last (before scaling): the live command
 * rescales from these. 0 = not seen yet. */
static int32_t s_height_base;
static uint32_t s_proj_cam;
static int32_t s_proj_base[2];

static double fov_to_scale(int fov)
{
    if (!fov) return 1.0;
    /* Screen distance for half the 320-pixel width at the requested angle. */
    return (160.0 / tan((double)fov * 3.14159265358979323846 / 360.0)) / RA_ORIG_CHASE_H;
}

static int scale_pct(int32_t v, int pct) { return (int)((int64_t)v * pct / 100); }

/* The scaling runs after the original returned, also when a guest thread
 * switch dropped the wrap (RA83). */
static void after_distance(struct CPUState *cpu, const uint32_t *v)
{
    (void)cpu;
    (void)v;
    s_calls[0]++;
    if (ra_span_ok(RA_CAM_DIST_VAR, 4u, 4u))
        ra_sw(RA_CAM_DIST_VAR, (uint32_t)scale_pct((int32_t)ra_lw(RA_CAM_DIST_VAR), s_distance_pct));
}

static void after_view(struct CPUState *cpu, const uint32_t *v)
{
    const uint32_t cam = v[0];
    (void)cpu;
    s_calls[1]++;
    /* Views 1 / 2 (the chase views) set the height; view 0 leaves it. */
    if (ra_span_ok(cam, 1u, 1u) && ra_lbu(cam) != 0 && ra_span_ok(RA_CAM_HEIGHT_VAR, 4u, 4u)) {
        s_height_base = (int32_t)ra_lw(RA_CAM_HEIGHT_VAR);
        ra_sw(RA_CAM_HEIGHT_VAR, (uint32_t)scale_pct(s_height_base, s_height_pct));
    }
}

static void after_proj(struct CPUState *cpu, const uint32_t *v)
{
    const uint32_t cam = v[0];
    (void)cpu;
    s_calls[2]++;
    if (ra_span_ok(cam + RA_CAM_PROJ, 4u, 2u)) {
        s_proj_cam = cam;
        for (uint32_t k = 0; k < 2; k++) {
            const uint32_t a = cam + RA_CAM_PROJ + 2u * k;
            s_proj_base[k] = ra_lh(a);
            ra_sh(a, (uint32_t)(int32_t)lround(s_proj_base[k] * s_proj_scale));
        }
    }
}

static RAWrap s_wraps[3] = {
    { .name = "ra.camera.distance", .fn = RA_FN_CAM_DISTANCE, .after = after_distance },
    { .name = "ra.camera.height", .fn = RA_FN_CAM_VIEW, .after = after_view },
    { .name = "ra.camera.fov", .fn = RA_FN_CAM_PROJ, .after = after_proj },
};

static int wrap(struct CPUState *cpu, RAWrap *w)
{
    w->v[0] = cpu->gpr[4];   /* the camera (view and proj) */
    return ra_wrap_original(cpu, w);
}

static int wrap_distance(struct CPUState *cpu) { return wrap(cpu, &s_wraps[0]); }
static int wrap_view(struct CPUState *cpu) { return wrap(cpu, &s_wraps[1]); }
static int wrap_proj(struct CPUState *cpu) { return wrap(cpu, &s_wraps[2]); }

static int s_live;

/* Live change (RA_CAM_LIVE): "distance=N height=N fov=N", any subset. */
static void camera_set(const char *args)
{
    int v;
    const char *p;
    if ((p = strstr(args, "distance=")) && sscanf(p + 9, "%d", &v) == 1 && v >= 50 && v <= 300)
        s_distance_pct = v;
    if ((p = strstr(args, "height=")) && sscanf(p + 7, "%d", &v) == 1 && v >= 0 && v <= 400) {
        /* No setter call seen yet (a loaded state): the value in RAM is the
         * original scaled by the current percentage. */
        if (!s_height_base && s_height_pct > 0 && ra_span_ok(RA_CAM_HEIGHT_VAR, 4u, 4u))
            s_height_base = (int32_t)ra_lw(RA_CAM_HEIGHT_VAR) * 100 / s_height_pct;
        s_height_pct = v;
        if (s_height_base && ra_span_ok(RA_CAMERA, 1u, 1u) && ra_lbu(RA_CAMERA) != 0 &&
            ra_span_ok(RA_CAM_HEIGHT_VAR, 4u, 4u))
            ra_sw(RA_CAM_HEIGHT_VAR, (uint32_t)scale_pct(s_height_base, s_height_pct));
    }
    if ((p = strstr(args, "fov=")) && sscanf(p + 4, "%d", &v) == 1 && (v == 0 || (v >= 40 && v <= 110))) {
        if (!s_proj_base[0] && ra_span_ok(RA_CAMERA + RA_CAM_PROJ, 4u, 2u)) {
            s_proj_cam = RA_CAMERA;   /* the race camera; see the height note */
            for (uint32_t k = 0; k < 2; k++)
                s_proj_base[k] = (int32_t)lround(ra_lh(RA_CAMERA + RA_CAM_PROJ + 2u * k) / s_proj_scale);
        }
        s_fov = v;
        s_proj_scale = fov_to_scale(v);
        if (s_proj_cam && s_proj_base[0] && ra_span_ok(s_proj_cam + RA_CAM_PROJ, 4u, 2u))
            for (uint32_t k = 0; k < 2; k++)
                ra_sh(s_proj_cam + RA_CAM_PROJ + 2u * k,
                      (uint32_t)(int32_t)lround(s_proj_base[k] * s_proj_scale));
    }
}

static int camera_command(const char *args, char *reply, int cap)
{
    if (args && *args) {
        if (!s_live) {
            snprintf(reply, (size_t)cap, "error=live camera changes need RA_CAM_LIVE=1 (run.py --tweak)");
            return 1;
        }
        camera_set(args);
    }
    int dist = -1, height = -1, proj = -1, view = -1;
    if (ra_span_ok(RA_CAM_DIST_VAR, 4u, 4u)) dist = (int32_t)ra_lw(RA_CAM_DIST_VAR);
    if (ra_span_ok(RA_CAM_HEIGHT_VAR, 4u, 4u)) height = (int32_t)ra_lw(RA_CAM_HEIGHT_VAR);
    if (ra_span_ok(RA_CAMERA + RA_CAM_PROJ, 2u, 2u)) proj = ra_lh(RA_CAMERA + RA_CAM_PROJ);
    if (ra_span_ok(RA_CAMERA, 1u, 1u)) view = (int)ra_lbu(RA_CAMERA);
    snprintf(reply, (size_t)cap,
             "live=%d distance_pct=%d height_pct=%d fov=%.1f proj_scale=%.4f calls=%u/%u/%u "
             "view=%d distance=%d height=%d proj=%d",
             s_live, s_distance_pct, s_height_pct, s_fov, s_proj_scale, s_calls[0], s_calls[1], s_calls[2],
             view, dist, height, proj);
    return 0;
}

static int env_int(const char *name, int lo, int hi, int def)
{
    const char *v = getenv(name);
    if (!v || !*v) return def;
    char *end = NULL;
    const long n = strtol(v, &end, 10);
    if (*end || n < lo || n > hi) {
        ra_log("camera: ignoring %s=%s (expected %d..%d)", name, v, lo, hi);
        return def;
    }
    return (int)n;
}

static void add(const char *id, uint32_t addr, FuncOverrideFn fn, const uint32_t *guard)
{
    const int rc = ra_option_wrap(id, addr, fn, guard);
    if (rc != FO_OK) ra_log("camera: %s not registered (func_override error %d)", id, rc);
}

void ra_camera_register(void)
{
    if (ra_profile() == RA_PROFILE_VANILLA) return;
    s_distance_pct = env_int("RA_CAM_DISTANCE", 50, 300, 100);
    s_height_pct = env_int("RA_CAM_HEIGHT", 0, 400, 100);
    const int fov = env_int("RA_CAM_FOV", 40, 110, 0);
    s_proj_scale = fov_to_scale(fov);
    s_fov = fov;
    s_live = env_int("RA_CAM_LIVE", 0, 1, 0);
    psx_mod_register_command("ra_camera", camera_command);
    if (s_live || s_distance_pct != 100) add("ra.camera.distance", RA_FN_CAM_DISTANCE, wrap_distance, k_guard_distance);
    if (s_live || s_height_pct != 100) add("ra.camera.height", RA_FN_CAM_VIEW, wrap_view, k_guard_view);
    if (s_live || fov) add("ra.camera.fov", RA_FN_CAM_PROJ, wrap_proj, k_guard_proj);
    if (s_live) ra_log("camera: live tuning on (ra_camera command)");
    if (s_distance_pct != 100 || s_height_pct != 100 || fov)
        ra_log("camera: distance %d%%, height %d%%, fov %s", s_distance_pct, s_height_pct,
               fov ? getenv("RA_CAM_FOV") : "original");
}
