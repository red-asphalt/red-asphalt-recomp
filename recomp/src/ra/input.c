/* input.c - Modernized controls (RA23): analog steering, keyboard driving,
 * rumble.
 *
 * Red Asphalt reads analog input from one controller type only: the NeGcon
 * (type 0x23). Its pad converter (main 0x80023264) turns the twist into the
 * steer byte (0x80 centre; scaled by the CONTROLLER CONFIG wheel
 * calibration when the profile has one), I into gas and II into brake, and
 * Race_ApplyPad (RACE 0x8006B094) steers proportionally from it (gas and
 * brake count from 0x10). Every other pad, the DualShock included, is
 * digital to the game. So with a gamepad assigned, player 1 is presented as
 * a NeGcon through the framework's pad transform:
 *
 *   left stick X    -> twist (proportional steering), small dead zone
 *   right trigger   -> I (gas), left trigger -> II (brake)
 *   every button    -> passed through (Select camera, weapons, nitro, D-pad)
 *
 * The NeGcon is presented only while the RACE overlay is loaded: in the
 * menus the game would see an uncalibrated wheel and force its CONTROLLER
 * CONFIG calibration screen. Races run with the profile's button preset
 * (Cross accelerates in preset 0) plus the analog bytes, and the converter
 * uses the twist as is when no calibration is stored.
 *
 * I and II stop at 0xFE: the converter turns a full 0xFF into Cross / Square,
 * and Square fires weapon 1. The L2 / R2 bits the framework derives from the
 * triggers are released, as the triggers are gas and brake here.
 *
 * Keyboard only (no gamepad): the pad stays digital; while racing (race
 * state 1) Up also presses Cross (accelerate) and Down also presses R1
 * (brake), so the arrow keys drive. Menus and the pause menu keep Up / Down.
 *
 * Rumble: the game sends no vibration, so the title supplies it
 * (psx_mod_set_host_rumble): player 1's car taking damage rumbles in
 * proportion to the hit, a wreck rumbles hard.
 *
 *   RA_ANALOG_STEERING=0  digital pad with a gamepad too (run.py --analog-steering off)
 *   RA_RUMBLE=0           no rumble (run.py --rumble off)
 *
 * Modernized only: Vanilla registers nothing and keeps the faithful pad.
 */
#include "ra.h"
#include "ra_state.h"

#include "guest_mem.h"
#include "mod_plugins.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Pad word bits (SIO order, active low in frames and outputs). */
#define BTN_L2     0x0100u
#define BTN_R2     0x0200u
#define BTN_R1     0x0800u
#define BTN_UP     0x0010u
#define BTN_DOWN   0x0040u
#define BTN_CROSS  0x4000u

#define STEER_DEADZONE   10   /* stick units (0..127) ignored around the centre */
#define TRIGGER_DEADZONE 24   /* trigger units (0..255) ignored */
#define ANALOG_MAX       0xFE /* 0xFF would add Cross / Square in the converter */

#define RACE_GUARD_ADDR  0x8007D764u
#define RACE_GUARD_WORD  0x93820A8Eu

static int s_analog = 1, s_rumble = 1;
static struct { unsigned frames_negcon, frames_keyboard, rumbles; } s_stats;
static PSXModPadFrame s_last_in;   /* last transform input / output, for ra_input */
static PSXModPadOutput s_last_out;

static int race_resident(void)
{
    return ra_span_ok(RACE_GUARD_ADDR, 4u, 4u) && ra_lw(RACE_GUARD_ADDR) == RACE_GUARD_WORD;
}

static int racing(void)
{
    return race_resident() && ra_span_ok(RA_RACE_STATE, 4u, 4u) && ra_lw(RA_RACE_STATE) == 1u;
}

static uint32_t axis_with_deadzone(uint32_t v)
{
    int s = (int)v - 0x80;
    const int mag = s < 0 ? -s : s;
    if (mag <= STEER_DEADZONE) return 0x80;
    /* Rescale so the edge of the dead zone is 0 and full deflection stays full. */
    int out = (mag - STEER_DEADZONE) * 127 / (127 - STEER_DEADZONE);
    if (out > 127) out = 127;
    return (uint32_t)(0x80 + (s < 0 ? -out : out)) & 0xFFu;
}

static uint32_t trigger(uint32_t v)
{
    if (v <= TRIGGER_DEADZONE) return 0;
    return v > ANALOG_MAX ? ANALOG_MAX : v;
}

static int transform_inner(const PSXModPadFrame *f, PSXModPadOutput *out);

static int transform(const PSXModPadFrame *f, PSXModPadOutput *out)
{
    const int rc = transform_inner(f, out);
    s_last_in = *f;
    s_last_out = *out;
    return rc;
}

static int transform_inner(const PSXModPadFrame *f, PSXModPadOutput *out)
{
    /* Only while the race is loaded: shown a NeGcon in the menus, the game
     * forces its CONTROLLER CONFIG wheel calibration (main loop phase 0x11
     * when no calibration is stored), and the menus need none of this. */
    if (s_analog && (f->host_flags & PSX_MOD_PAD_HOST_GAMEPAD) && race_resident()) {
        uint32_t buttons = f->buttons & 0xFFFFu;
        if (f->host_flags & PSX_MOD_PAD_HOST_LT) buttons |= BTN_L2;   /* released */
        if (f->host_flags & PSX_MOD_PAD_HOST_RT) buttons |= BTN_R2;
        out->type = PSX_MOD_PAD_NEGCON;
        out->buttons = buttons;
        out->lx = axis_with_deadzone(f->lx);
        out->ly = out->rx = out->ry = 0x80;
        out->negcon_i = (f->host_flags & PSX_MOD_PAD_HOST_RT) ? trigger(f->host_rt) : 0;
        out->negcon_ii = (f->host_flags & PSX_MOD_PAD_HOST_LT) ? trigger(f->host_lt) : 0;
        out->negcon_l = 0;
        s_stats.frames_negcon++;
        return 1;
    }
    if (f->host_flags & PSX_MOD_PAD_HOST_GAMEPAD) return 0;   /* analog off: stock pad */
    /* Keyboard: arrow keys drive while racing. */
    if (!racing()) return 0;
    uint32_t buttons = out->buttons;
    if (!(buttons & BTN_UP)) buttons &= ~BTN_CROSS;
    if (!(buttons & BTN_DOWN)) buttons &= ~BTN_R1;
    if (buttons == out->buttons) return 0;
    out->buttons = buttons;
    s_stats.frames_keyboard++;
    return 1;
}

/* ---- rumble ------------------------------------------------------------- */
static struct { int armour, wrecked, frames, large; uint32_t body; } s_rb;

static void rumble_vblank(void)
{
    if (!s_rumble) return;
    int on = 0;
    if (race_resident() && ra_span_ok(RA_PHASE, 4u, 4u) && ra_lw(RA_PHASE) == RA_PHASE_RACE &&
        ra_span_ok(RA_HUD_CAR, 4u, 4u)) {
        const uint32_t elem = ra_lw(RA_HUD_CAR);
        if (ra_span_ok(elem + RA_ELEM_BODY, 4u, 4u)) {
            const uint32_t body = ra_lw(elem + RA_ELEM_BODY);
            if (ra_span_ok(body, 0x10u, 4u)) {
                const int armour = ra_lh(body + RA_BODY_ARMOUR);
                const int wrecked = (ra_lw(body + RA_BODY_FLAGS) & 2u) != 0;
                if (body == s_rb.body) {
                    if (wrecked && !s_rb.wrecked) {
                        s_rb.frames = 30; s_rb.large = 255; s_stats.rumbles++;
                    } else if (armour < s_rb.armour && !wrecked) {
                        const int hit = s_rb.armour - armour;
                        const int large = 90 + hit * 4;
                        if (large > s_rb.large || !s_rb.frames) s_rb.large = large > 255 ? 255 : large;
                        s_rb.frames = 10; s_stats.rumbles++;
                    }
                }
                s_rb.body = body; s_rb.armour = armour; s_rb.wrecked = wrecked;
                on = 1;
            }
        }
    }
    if (!on) { s_rb.body = 0; s_rb.frames = 0; return; }
    if (s_rb.frames > 0) {
        psx_mod_set_host_rumble(0, s_rb.frames > 20 ? 1u : 0u, (uint32_t)s_rb.large);
        s_rb.frames--;
        if (!s_rb.frames) s_rb.large = 0;
    }
}

static void ra_input_activate(void)
{
    if (ra_profile() == RA_PROFILE_VANILLA) return;
    const char *a = getenv("RA_ANALOG_STEERING");
    const char *r = getenv("RA_RUMBLE");
    s_analog = !(a && !strcmp(a, "0"));
    s_rumble = !(r && !strcmp(r, "0"));
    PSXModPadTransform t;
    memset(&t, 0, sizeof t);
    t.struct_size = sizeof t;
    t.allowed_types = PSX_MOD_PAD_TYPE_BIT(PSX_MOD_PAD_DIGITAL) | PSX_MOD_PAD_TYPE_BIT(PSX_MOD_PAD_NEGCON);
    t.initial_type = PSX_MOD_PAD_DIGITAL;
    t.transform = transform;
    if (!psx_mod_set_pad_transform(0, &t)) ra_log("input: pad transform refused");
    ra_log("input: analog steering %s, rumble %s", s_analog ? "on" : "off", s_rumble ? "on" : "off");
}

static void ra_input_vblank(void)
{
    if (ra_profile() == RA_PROFILE_VANILLA) return;
    rumble_vblank();
}

static int input_command(const char *args, char *reply, int cap)
{
    (void)args;
    snprintf(reply, (size_t)cap, "analog=%d rumble=%d negcon_frames=%u keyboard_frames=%u rumbles=%u "
             "in_buttons=0x%04X in_lx=%u in_type=%u in_flags=%u in_lt=%u in_rt=%u "
             "out_type=%u out_buttons=0x%04X out_lx=%u out_i=%u out_ii=%u",
             s_analog, s_rumble, s_stats.frames_negcon, s_stats.frames_keyboard, s_stats.rumbles,
             s_last_in.buttons, s_last_in.lx, s_last_in.type, s_last_in.host_flags, s_last_in.host_lt,
             s_last_in.host_rt, s_last_out.type, s_last_out.buttons, s_last_out.lx, s_last_out.negcon_i,
             s_last_out.negcon_ii);
    return 1;
}

void ra_input_register(void)
{
    psx_mod_register_activation_plugin("ra.input", ra_input_activate);
    psx_mod_register_vblank_plugin("ra.input", ra_input_vblank);
    psx_mod_register_command("ra_input", input_command);
}
