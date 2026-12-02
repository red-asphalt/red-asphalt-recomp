/* test_input.c - RA23 controls: the pad transform and the rumble rules of
 * src/ra/input.c, on stub guest RAM (no runtime, no disc).
 *
 * The live path (framework -> NeGcon packet -> the game's converter ->
 * proportional steering) is checked in a running game; see jobs/controls.md.
 */
#include "../../src/ra/input.c"

#include <stdarg.h>

/* ---- stubs for the title and the mod API -------------------------------- */
static int s_profile_stub = RA_PROFILE_MODERN;
int ra_profile(void) { return s_profile_stub; }
void ra_log(const char *fmt, ...) { (void)fmt; }
static PSXModPadTransform s_registered;
int psx_mod_set_pad_transform(uint32_t player, const PSXModPadTransform *t)
{
    if (player != 0 || !t) return 0;
    s_registered = *t;
    return 1;
}
static uint32_t s_rumble_large, s_rumble_calls;
int psx_mod_set_host_rumble(uint32_t player, uint32_t small, uint32_t large)
{
    (void)player; (void)small;
    s_rumble_large = large;
    s_rumble_calls++;
    return 1;
}
int psx_mod_register_activation_plugin(const char *id, PSXModActivationCallback cb) { (void)id; (void)cb; return 1; }
int psx_mod_register_vblank_plugin(const char *id, PSXModVBlankCallback cb) { (void)id; (void)cb; return 1; }
int psx_mod_register_command(const char *name, int (*fn)(const char *, char *, int)) { (void)name; (void)fn; return 1; }

extern uint8_t *g_psx_ram;
static void poke32(uint32_t a, uint32_t v) { memcpy(g_psx_ram + (a & 0x1FFFFFu), &v, 4); }
static void poke16(uint32_t a, uint16_t v) { memcpy(g_psx_ram + (a & 0x1FFFFFu), &v, 2); }

static int failures;
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #c); failures++; } } while (0)

static PSXModPadFrame gamepad(uint32_t buttons, uint32_t lx, uint32_t lt, uint32_t rt)
{
    PSXModPadFrame f;
    memset(&f, 0, sizeof f);
    f.struct_size = sizeof f;
    f.buttons = buttons;
    f.lx = lx; f.ly = f.rx = f.ry = 0x80;
    f.type = PSX_MOD_PAD_DUALSHOCK;
    f.host_flags = PSX_MOD_PAD_HOST_GAMEPAD | PSX_MOD_PAD_HOST_LT | PSX_MOD_PAD_HOST_RT;
    f.host_lt = lt; f.host_rt = rt;
    return f;
}

static PSXModPadOutput stock_of(const PSXModPadFrame *f)
{
    PSXModPadOutput o;
    memset(&o, 0, sizeof o);
    o.struct_size = sizeof o;
    o.buttons = f->buttons; o.type = f->type; o.lx = f->lx; o.ly = f->ly; o.rx = f->rx; o.ry = f->ry;
    return o;
}

static void set_racing(int racing_now)
{
    poke32(RACE_GUARD_ADDR, racing_now ? RACE_GUARD_WORD : 0);
    poke32(RA_RACE_STATE, racing_now ? 1u : 0u);
}

int main(void)
{
    ra_input_activate();
    CHECK(s_registered.transform == transform);
    CHECK(s_registered.allowed_types & PSX_MOD_PAD_TYPE_BIT(PSX_MOD_PAD_NEGCON));

    /* Gamepad outside a race: the stock pad (no NeGcon in the menus). */
    PSXModPadFrame f = gamepad(0xFFFF, 0x00, 0, 255);
    PSXModPadOutput o = stock_of(&f);
    set_racing(0);
    CHECK(transform(&f, &o) == 0);
    poke32(RACE_GUARD_ADDR, RACE_GUARD_WORD);              /* race loaded */

    /* Gamepad: NeGcon, twist from the stick, I / II from the triggers. */
    f = gamepad(0xFFFF, 0x80, 0, 0);
    o = stock_of(&f);
    CHECK(transform(&f, &o) == 1 && o.type == PSX_MOD_PAD_NEGCON);
    CHECK(o.lx == 0x80 && o.negcon_i == 0 && o.negcon_ii == 0 && o.negcon_l == 0);
    f = gamepad(0xFFFF, 0x80 + STEER_DEADZONE, 0, 0); o = stock_of(&f);
    transform(&f, &o); CHECK(o.lx == 0x80);                 /* inside the dead zone */
    f = gamepad(0xFFFF, 0x00, 0, 0); o = stock_of(&f);
    transform(&f, &o); CHECK(o.lx == 0x01);                 /* full left stays full */
    f = gamepad(0xFFFF, 0xFF, 0, 0); o = stock_of(&f);
    transform(&f, &o); CHECK(o.lx == 0xFF);                 /* full right */
    f = gamepad(0xFFFF, 0x40, 0, 0); o = stock_of(&f);
    transform(&f, &o); CHECK(o.lx > 0x40 - 10 && o.lx < 0x50); /* proportional */
    f = gamepad(0xFFFF, 0x80, 255, 255); o = stock_of(&f);
    transform(&f, &o); CHECK(o.negcon_i == ANALOG_MAX && o.negcon_ii == ANALOG_MAX); /* never 0xFF */
    f = gamepad(0xFFFF, 0x80, TRIGGER_DEADZONE, 100); o = stock_of(&f);
    transform(&f, &o); CHECK(o.negcon_ii == 0 && o.negcon_i == 100);
    /* Buttons pass through; the trigger-derived L2 / R2 are released. */
    f = gamepad(0xFFFF & ~(BTN_CROSS | BTN_L2 | BTN_R2 | 0x0001u), 0x80, 200, 200); o = stock_of(&f);
    transform(&f, &o);
    CHECK((o.buttons & BTN_CROSS) == 0 && (o.buttons & 0x0001u) == 0);
    CHECK((o.buttons & (BTN_L2 | BTN_R2)) == (BTN_L2 | BTN_R2));

    /* Analog steering off: a gamepad gets the stock pad. */
    s_analog = 0;
    f = gamepad(0xFFFF, 0x00, 255, 0); o = stock_of(&f);
    CHECK(transform(&f, &o) == 0);
    s_analog = 1;

    /* Keyboard: Up / Down drive only while racing. */
    PSXModPadFrame k = gamepad(0xFFFF & ~BTN_UP, 0x80, 0, 0);
    k.host_flags = 0; k.type = PSX_MOD_PAD_DIGITAL;
    set_racing(0);
    o = stock_of(&k);
    CHECK(transform(&k, &o) == 0);                          /* menus keep Up */
    set_racing(1);
    o = stock_of(&k);
    CHECK(transform(&k, &o) == 1 && (o.buttons & BTN_CROSS) == 0 && (o.buttons & BTN_UP) == 0);
    k.buttons = 0xFFFF & ~BTN_DOWN; o = stock_of(&k);
    CHECK(transform(&k, &o) == 1 && (o.buttons & BTN_R1) == 0 && (o.buttons & BTN_CROSS));
    k.buttons = 0xFFFF; o = stock_of(&k);
    CHECK(transform(&k, &o) == 0);                          /* nothing held: stock */

    /* Rumble: damage to the HUD car, then a wreck. */
    const uint32_t elem = 0x8005D9A0u, body = 0x801B0820u;
    poke32(RA_PHASE, RA_PHASE_RACE);
    poke32(RA_HUD_CAR, elem);
    poke32(elem + RA_ELEM_BODY, body);
    poke16(body + RA_BODY_ARMOUR, 320);
    poke32(body + RA_BODY_FLAGS, 0);
    ra_input_vblank();                                      /* first look: no rumble */
    CHECK(s_rumble_calls == 0);
    poke16(body + RA_BODY_ARMOUR, 290);                     /* a 30-point hit */
    ra_input_vblank();
    CHECK(s_rumble_calls == 1 && s_rumble_large == 210);
    for (int i = 0; i < 12; ++i) ra_input_vblank();
    const uint32_t after_hit = s_rumble_calls;
    CHECK(after_hit == 10);                                 /* 10 frames, then quiet */
    poke32(body + RA_BODY_FLAGS, 2u);                       /* wrecked */
    ra_input_vblank();
    CHECK(s_rumble_large == 255);
    s_rumble = 0;
    poke16(body + RA_BODY_ARMOUR, 100);
    const uint32_t calls = s_rumble_calls;
    for (int i = 0; i < 40; ++i) ra_input_vblank();
    CHECK(s_rumble_calls == calls);                         /* rumble off: no calls */

    if (failures) { fprintf(stderr, "%d failure(s)\n", failures); return 1; }
    puts("input: ok");
    return 0;
}
