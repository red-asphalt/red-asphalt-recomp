/* ra_main.c - Red Asphalt title layer entry point.
 *
 * Runs as a constructor in the runtime executable: it selects the profile and
 * registers native ports before the runtime installs the function-override
 * tier at session start (func_override_install). Nothing here touches guest
 * state. Vanilla registers nothing, so it runs exactly the recompiled game.
 */
#include "ra.h"
#include "guest_returns.h"
#include "native_registry.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int s_profile = RA_PROFILE_MODERN;

int ra_profile(void) { return s_profile; }

void ra_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    fputs("[red-asphalt] ", stderr);
    vfprintf(stderr, fmt, ap);
    fputc('\n', stderr);
    va_end(ap);
    fflush(stderr);
}

static void ra_at_exit(void)
{
    if (s_profile != RA_PROFILE_VANILLA) ra_native_write_report();
}

#if defined(__GNUC__) || defined(__clang__)
__attribute__((constructor))
#endif
static void ra_title_init(void)
{
    const char *p = getenv("RA_PROFILE");
    s_profile = (p && !strcmp(p, "vanilla")) ? RA_PROFILE_VANILLA : RA_PROFILE_MODERN;
    ra_presentation_register();   /* inert in Vanilla */
    ra_loading_register();        /* inert in Vanilla */
    ra_demo_register();           /* inert unless RA_DEMO_FILEn is set */
    ra_input_register();          /* inert in Vanilla */
    ra_coverage_register();       /* observation only; RA_COVERAGE=1 */
    if (s_profile == RA_PROFILE_VANILLA) {
        ra_log("profile: Vanilla (original game, no native ports or enhancements)");
        return;
    }
    ra_log("profile: Modernized");
    /* Options before the native ports: one address holds one override, so a
     * port of a function an option wraps would shut the option out (RA40;
     * RA83: every option, and the port runs inside it: ra_option_wrap). */
    ra_catchup_register();
    ra_camera_register();
    ra_restart_register();
    ra_cardisplay_register();
    ra_drawdist_register();
    ra_native_register_all();
    ra_guest_returns_register();   /* after the bodies' resume overrides */
    atexit(ra_at_exit);
}
