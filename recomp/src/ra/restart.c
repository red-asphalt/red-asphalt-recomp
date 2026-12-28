/* restart.c - Modernized quick restart (RA27).
 *
 * Hold Select and press Start during a race: the race restarts. The original
 * already has RESTART in its pause menu (Race_PauseMenuInput, RACE
 * 0x800704BC: race state 2 -> 3 -> 0 -> 1 in 39 frames, no reload). This
 * drives exactly that path: Start pauses as usual (Race_ApplyPad stores race
 * state 2), and on the next pause-menu call the title points the cursor at
 * RESTART and hands the handler a Cross press, as a player would.
 *
 * Select switches the camera view on its press edge (preset 0). So that the
 * combo does not also switch the view, Select's press is held back while it
 * is down: released without Start, the press is delivered then (the view
 * switches on release instead); with Start, it is dropped.
 *
 *   RA_QUICK_RESTART=0 turns it off (run.py --quick-restart off).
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
#include <string.h>

#define RA_FN_APPLY_PAD    0x8006B094u /* Race_ApplyPad(Pad *pad, CarElem *car) */
#define RA_FN_PAUSE_INPUT  0x800704BCu /* Race_PauseMenuInput(pad, pressed, held) */
#define PAD_SELECT         0x0100u     /* the game's active-high button word */
#define PAD_START          0x0800u
#define PAD_CROSS          0x0040u
#define PAUSE_LIST         7           /* RA_PAUSE_MENU_STATE: the item list */
#define PAUSE_RESTART      1           /* cursor / state value of RESTART */
#define PENDING_FRAMES     30          /* give up if the pause menu never shows */

/* First two words of each function in RACE.BIN (residency guards). */
static const uint32_t k_guard_apply[2] = { 0x27BDFFE0u, 0xAFB10014u };
static const uint32_t k_guard_pause[2] = { 0x8382211Cu, 0x27BDFFB0u };

static struct {
    uint8_t select_down[RA_CAR_SLOTS]; /* Select held, press not delivered */
    uint8_t combo_used[RA_CAR_SLOTS];  /* Start came during this Select hold */
} s_pad;
static int s_pending;                  /* pause-menu calls left to inject RESTART */
static unsigned s_restarts;            /* for the ra_restart command */

static int demo_playing(void)
{
    return ra_span_ok(RA_DEMO_ACTIVE, 1u, 1u) && ra_lbu(RA_DEMO_ACTIVE) != 0;
}

static int wrap_apply_pad(struct CPUState *cpu)
{
    const uint32_t pad = cpu->gpr[4], car = cpu->gpr[5];
    if (!demo_playing() && ra_span_ok(pad, 4u, 2u) && ra_span_ok(car, 4u, 4u)) {
        const uint32_t slot = ra_lw(car + RA_ELEM_ID);
        if (slot < RA_CAR_SLOTS) {
            uint32_t pressed = ra_lhu(pad), held = ra_lhu(pad + 2u);
            if (held & PAD_SELECT) {
                if (!s_pad.select_down[slot]) {
                    s_pad.select_down[slot] = 1;
                    s_pad.combo_used[slot] = 0;
                }
                pressed &= ~PAD_SELECT;
                if ((pressed & PAD_START) && !s_pad.combo_used[slot]) {
                    s_pad.combo_used[slot] = 1;
                    s_pending = PENDING_FRAMES;   /* Start itself pauses below */
                }
            } else if (s_pad.select_down[slot]) {
                s_pad.select_down[slot] = 0;
                if (!s_pad.combo_used[slot]) pressed |= PAD_SELECT; /* plain tap */
            }
            ra_sh(pad, pressed);
        }
    }
    ra_option_original(cpu, RA_FN_APPLY_PAD);
    return 1;
}

/* Also after a guest thread switch (RA83): a request left pending would
 * restart the race at the player's next pause. */
static void after_restart(struct CPUState *cpu, const uint32_t *v)
{
    (void)cpu;
    (void)v;
    if ((int32_t)ra_lw(RA_PAUSE_MENU_STATE) == PAUSE_RESTART) {
        s_pending = 0;
        s_restarts++;
    }
}

static RAWrap s_wrap = { .name = "ra.restart.pause", .fn = RA_FN_PAUSE_INPUT, .after = after_restart };

static int wrap_pause_input(struct CPUState *cpu)
{
    if (s_pending > 0 && ra_span_ok(RA_PAUSE_MENU_STATE, 4u, 4u) &&
        ra_span_ok(RA_PAUSE_CURSOR, 4u, 4u) && ra_span_ok(RA_RACE_STATE, 4u, 4u)) {
        s_pending--;
        if (ra_lw(RA_RACE_STATE) != RA_RACE_STATE_PAUSED) {
            s_pending = 0;
        } else if ((int32_t)ra_lw(RA_PAUSE_MENU_STATE) == PAUSE_LIST) {
            /* Cursor on RESTART, Cross pressed, Start and Select not held. */
            ra_sw(RA_PAUSE_CURSOR, PAUSE_RESTART);
            cpu->gpr[5] = PAD_CROSS;
            cpu->gpr[6] = PAD_CROSS;
            return ra_wrap_original(cpu, &s_wrap);
        }
    }
    ra_option_original(cpu, RA_FN_PAUSE_INPUT);
    return 1;
}

static int restart_command(const char *args, char *reply, int cap)
{
    (void)args;
    snprintf(reply, (size_t)cap, "enabled=1 restarts=%u pending=%d", s_restarts, s_pending);
    return 1;
}

static void add(const char *id, uint32_t addr, FuncOverrideFn fn, const uint32_t *guard)
{
    const int rc = ra_option_wrap(id, addr, fn, guard);
    if (rc != FO_OK) ra_log("restart: %s not registered (func_override error %d)", id, rc);
}

void ra_restart_register(void)
{
    if (ra_profile() == RA_PROFILE_VANILLA) return;
    const char *v = getenv("RA_QUICK_RESTART");
    if (v && !strcmp(v, "0")) {
        ra_log("restart: quick restart off");
        return;
    }
    add("ra.restart.pad", RA_FN_APPLY_PAD, wrap_apply_pad, k_guard_apply);
    add("ra.restart.pause", RA_FN_PAUSE_INPUT, wrap_pause_input, k_guard_pause);
    psx_mod_register_command("ra_restart", restart_command);
    ra_log("restart: Select + Start restarts a race");
}
