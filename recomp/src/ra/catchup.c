/* catchup.c - Modernized option: turn off the AI's catch-up (RA29).
 *
 * The original holds every AI car to one of five speed caps by its segment
 * gap to the best-placed human (RA34, documentation/06-game-state-map.md,
 * "Computer-driven cars"): Race_AiPace (RACE 0x80077C40) runs once per AI
 * car per frame, compares the gap with the four limits at 0x800564F0 (5, 1,
 * -1, -5 segments) and stores the band's pace (AI record +0x6C) as the
 * car's speed cap. Cars far ahead get the slowest cap and no random nitro,
 * cars far behind the fastest.
 *
 * With catch-up off, the limits are widened to +/-0x7FFF around each call,
 * so every car takes the middle band ("level with the player") whatever
 * the gap: its own pace, the level-pace nitro chance. The game's limits are
 * put back after the call, so nothing else sees the change. The rabbits
 * (slots 3 and 4) already have one pace in all five bands; their quarter-lap
 * slowdowns and the manoeuvres are untouched.
 *
 *   RA_CATCH_UP=0  catch-up off (run.py --catch-up off). Default: on, the
 *                  original; nothing is registered.
 *
 * Modernized only. Off while a demo plays (0x80054E22), so recorded demos
 * replay unchanged.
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

#define RA_FN_AI_PACE 0x80077C40u

static const uint32_t k_guard_pace[2] = { 0x27BDFFD0u, 0xAFB30024u };
static unsigned s_calls, s_demo_calls;

static int demo_playing(void)
{
    return ra_span_ok(RA_DEMO_ACTIVE, 1u, 1u) && ra_lbu(RA_DEMO_ACTIVE) != 0;
}

/* The game's limits back, also after a guest thread switch (RA83). */
static void after_pace(struct CPUState *cpu, const uint32_t *v)
{
    (void)cpu;
    for (uint32_t i = 0; i < 4u; ++i) ra_sw(RA_AI_BAND_LIMITS + 4u * i, v[i]);
    s_calls++;
}

static RAWrap s_wrap = { .name = "ra.catchup", .fn = RA_FN_AI_PACE, .after = after_pace };

static int wrap_pace(struct CPUState *cpu)
{
    if (demo_playing() || !ra_span_ok(RA_AI_BAND_LIMITS, 16u, 4u)) {
        s_demo_calls++;
        ra_option_original(cpu, RA_FN_AI_PACE);
        return 1;
    }
    for (uint32_t i = 0; i < 4u; ++i) s_wrap.v[i] = ra_lw(RA_AI_BAND_LIMITS + 4u * i);
    ra_sw(RA_AI_BAND_LIMITS + 0x0u, 0x7FFFu);                /* band 0 only beyond this */
    ra_sw(RA_AI_BAND_LIMITS + 0x4u, 0x7FFEu);                /* band 1 */
    ra_sw(RA_AI_BAND_LIMITS + 0x8u, (uint32_t)-0x7FFF);      /* band 2 down to here */
    ra_sw(RA_AI_BAND_LIMITS + 0xCu, (uint32_t)-0x8000);      /* band 3 */
    return ra_wrap_original(cpu, &s_wrap);
}

static int catchup_command(const char *args, char *reply, int cap)
{
    (void)args;
    snprintf(reply, (size_t)cap, "catch_up=off calls=%u demo_calls=%u", s_calls, s_demo_calls);
    return 1;
}

void ra_catchup_register(void)
{
    if (ra_profile() == RA_PROFILE_VANILLA) return;
    const char *v = getenv("RA_CATCH_UP");
    if (!v || !*v || atoi(v) != 0) return;   /* default: the original catch-up */
    const int rc = ra_option_wrap("ra.catchup", RA_FN_AI_PACE, wrap_pace, k_guard_pace);
    if (rc != FO_OK) {
        ra_log("catchup: not registered (func_override error %d)", rc);
        return;
    }
    psx_mod_register_command("ra_catchup", catchup_command);
    ra_log("catchup: AI catch-up off");
}
