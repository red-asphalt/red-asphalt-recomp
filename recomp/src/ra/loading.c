/* loading.c - Modernized fast loading (RA26).
 *
 * Red Asphalt's loading screens wait on CD data reads: the "Now loading"
 * screen before a race took 617 frames (11.9 s) at authentic 2x CD timing,
 * 284 frames (4.7 s) with data reads 8 times faster, and no less with the
 * instant scheduler or host pacing on top (the rest is the game's own work).
 * So Modernized makes guest CD data reads 8 times faster
 * (psx_mod_set_disc_speed). The runtime keeps XA streaming (the movies),
 * STR video read as data (the after-race panel, AFTRMTH*.STR; framework
 * patch item 4) and CD-DA (the race music) at authentic timing; the movies
 * play frame for frame as in the original and the race music and
 * differential checks were unchanged (jobs/qol.md).
 *
 *   RA_DISC_SPEED   1 authentic, 2..1024 that many times faster, 0 the bounded
 *                   instant scheduler. Default 8 in Modernized
 *                   (run.py --fast-loads off sets 1).
 *
 * Armed in the activation plugin, before boot. Vanilla: authentic timing.
 */
#include "ra.h"

#include "mod_plugins.h"

#include <stdlib.h>

#define RA_DISC_SPEED_DEFAULT 8

static int disc_speed(void)
{
    const char *v = getenv("RA_DISC_SPEED");
    if (!v || !*v) return RA_DISC_SPEED_DEFAULT;
    char *end = NULL;
    const long n = strtol(v, &end, 10);
    if (*end || n < 0 || n > (long)PSX_MOD_DISC_SPEED_MAX) {
        ra_log("loading: ignoring RA_DISC_SPEED=%s (expected 0..%u)", v, PSX_MOD_DISC_SPEED_MAX);
        return RA_DISC_SPEED_DEFAULT;
    }
    return (int)n;
}

static void ra_loading_activate(void)
{
    if (ra_profile() == RA_PROFILE_VANILLA) return;
    const int speed = disc_speed();
    if (speed == 1) return;
    const int rc = psx_mod_set_disc_speed((uint32_t)speed, 32u);
    if (speed)
        ra_log("loading: CD data reads x%d (rc %d)", speed, rc);
    else
        ra_log("loading: CD data reads instant (rc %d)", rc);
}

void ra_loading_register(void)
{
    psx_mod_register_activation_plugin("ra.loading", ra_loading_activate);
}
