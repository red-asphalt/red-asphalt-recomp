/* cardisplay.c - Modernized fix for the hidden car display (RA68, RA59).
 *
 * The title menu's hidden car display (hold L2 + R1, then Triangle Triangle
 * Up Up Left Right Down Down Cross Cross) loads a car on Cross through
 * menus 0x800712B4 -> 0x80016C64 -> 0x80017924. With no buffer set, the CD
 * reader 0x80024410 allocates the car's CDF its exact size (0x80012704,
 * called at 0x800244BC); the loader then reads the car's guns model to the
 * position it has reached inside the CDF, past the block's end, over the
 * next free block's header, and the next allocation never returns (RA59:
 * the original game's behaviour). The garage passes a 48 KB buffer
 * (menus 0x8005FFE8 allocates 0xC000 into D_8005636C) through
 * func_80017918 first, so the CDF and its guns fit.
 *
 * Here the display's CDF block gets the garage's size: after a Cross on the
 * display (0x800712B4 called), the reader's allocation of a file without a
 * destination asks for at least 0xC000 bytes, from the game's own
 * allocator, while D_8005636C is 0 (no garage buffer). The block holds the
 * CDF and its guns and is freed as the original frees it. Only code before
 * the original call runs here: a guest thread switch drops host frames
 * (documentation/03-hybrid-decomp-bridge.md "Thread switches"), and the CD
 * reads switch threads.
 *
 *   RA_CAR_DISPLAY_FIX=0 turns it off (run.py --car-display-fix off).
 *
 * Modernized only. Check runs that record main 0x80012704 as a callee
 * register that address first; the fix then stays off (logged).
 */
#include "ra.h"
#include "ra_state.h"

#include "cpu_state.h"
#include "func_override.h"
#include "guest_mem.h"
#include "mod_plugins.h"
#include "native_registry.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define RA_FN_DISPLAY_LOAD  0x800712B4u /* menus: load and show car a0 (Cross) */
#define RA_FN_ALLOC         0x80012704u /* main: heap allocation, a0 = size */
#define RA_READER_ALLOC_RA  0x800244C4u /* return address of the reader's call */
#define RA_GARAGE_BUFFER    0x8005636Cu /* menus: the garage's 48 KB buffer, or 0 */
#define BLOCK_SIZE          0xC000u     /* the garage's buffer size */
#define ARM_FRAMES          1800        /* give up if no such allocation comes */

/* First two words of each function (residency guards). */
static const uint32_t k_guard_load[2] = { 0x27BDFF90u, 0xAFB20060u };
static const uint32_t k_guard_alloc[2] = { 0x27BDFFD8u, 0xAFB10014u };

static int s_armed;         /* frames left to wait for the CDF allocation */
static unsigned s_loads;    /* display loads seen */
static unsigned s_grown;    /* CDF blocks given the garage's size */
static uint32_t s_last;     /* the last block's original size */

static int wrap_load(struct CPUState *cpu)
{
    s_loads++;
    s_armed = ARM_FRAMES;
    ra_option_original(cpu, RA_FN_DISPLAY_LOAD);
    return 1;
}

static int wrap_alloc(struct CPUState *cpu)
{
    if (s_armed > 0 && cpu->gpr[31] == RA_READER_ALLOC_RA &&
        ra_span_ok(RA_GARAGE_BUFFER, 4u, 4u) && ra_lw(RA_GARAGE_BUFFER) == 0u) {
        s_armed = 0;
        s_last = cpu->gpr[4];
        if (cpu->gpr[4] < BLOCK_SIZE) {
            cpu->gpr[4] = BLOCK_SIZE;
            s_grown++;
        }
    }
    ra_option_original(cpu, RA_FN_ALLOC);
    return 1;
}

static void disarm_vblank(void)
{
    if (s_armed > 0) s_armed--;
}

static int display_command(const char *args, char *reply, int cap)
{
    (void)args;
    snprintf(reply, (size_t)cap, "enabled=1 loads=%u grown=%u last=0x%X armed=%d",
             s_loads, s_grown, (unsigned)s_last, s_armed);
    return 1;
}

static int add(const char *id, uint32_t addr, FuncOverrideFn fn, const uint32_t *guard)
{
    const int rc = ra_option_wrap(id, addr, fn, guard);
    if (rc != FO_OK) ra_log("cardisplay: %s not registered (func_override error %d)", id, rc);
    return rc == FO_OK;
}

void ra_cardisplay_register(void)
{
    if (ra_profile() == RA_PROFILE_VANILLA) return;
    const char *v = getenv("RA_CAR_DISPLAY_FIX");
    if (v && !strcmp(v, "0")) {
        ra_log("cardisplay: hidden car display fix off");
        return;
    }
    if (!add("ra.cardisplay.alloc", RA_FN_ALLOC, wrap_alloc, k_guard_alloc)) return;
    if (!add("ra.cardisplay.load", RA_FN_DISPLAY_LOAD, wrap_load, k_guard_load)) return;
    psx_mod_register_vblank_plugin("ra.cardisplay", disarm_vblank);
    psx_mod_register_command("ra_cardisplay", display_command);
    ra_log("cardisplay: the hidden car display's car gets the garage's block size");
}
