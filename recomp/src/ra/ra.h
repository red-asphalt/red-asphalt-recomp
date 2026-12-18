/* ra.h - Red Asphalt title layer: profile and logging. */
#ifndef RA_RA_H
#define RA_RA_H

#ifdef __cplusplus
extern "C" {
#endif

/* Profiles (documentation/01-architecture-and-roadmap.md):
 *   RA_PROFILE_MODERN   default: native ports and enhancements as configured
 *   RA_PROFILE_VANILLA  RA_PROFILE=vanilla (run.py --vanilla): the faithful
 *                       original; the title layer registers nothing */
enum { RA_PROFILE_MODERN = 0, RA_PROFILE_VANILLA = 1 };
int ra_profile(void);

/* presentation.c: registers the ra.* activation plugins named by the title's
 * mod packages. Registered in every profile (a package must find its plugin);
 * each callback does nothing in Vanilla. */
void ra_presentation_register(void);

/* camera.c: chase-camera options (RA_CAM_DISTANCE / _HEIGHT / _FOV), Modernized
 * only; registers nothing at the original values. */
void ra_camera_register(void);

/* loading.c: the ra.loading activation plugin (RA26 fast loading). Registered
 * in every profile, as the widescreen plugin; inert in Vanilla. */
void ra_loading_register(void);

/* demo.c: the ra.demo activation plugin (custom demo files, RA_DEMO_FILE0..2).
 * Test tooling: registered in every profile, inert unless a variable is set. */
void ra_demo_register(void);

/* restart.c: Modernized quick restart, Select + Start in a race (RA27). */
void ra_restart_register(void);
/* cardisplay.c: Modernized fix for the hidden car display's car load (RA68). */
void ra_cardisplay_register(void);

/* input.c: the ra.input plugin (RA23): NeGcon analog steering from a gamepad,
 * arrow-key driving, rumble. Registered in every profile; inert in Vanilla. */
void ra_input_register(void);

/* drawdist.c: RA24 longer view, scenery of the next K segments (RA_DRAW_AHEAD,
 * Modernized default 15). */
void ra_drawdist_register(void);

/* catchup.c: Modernized option RA_CATCH_UP=0, AI catch-up off (RA29); the
 * default registers nothing. */
void ra_catchup_register(void);

/* coverage.c: RA15 runtime reach, per-address dispatcher entry counts written
 * to ra_coverage.json at exit. Any profile, only with RA_COVERAGE=1; observes
 * and never writes guest state. */
void ra_coverage_register(void);

void ra_log(const char *fmt, ...)
#if defined(__GNUC__)
    __attribute__((format(printf, 1, 2)))
#endif
    ;

#ifdef __cplusplus
}
#endif
#endif
