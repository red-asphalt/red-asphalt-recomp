/* demo.c - custom demo files for repeatable races (RA30 test tooling).
 *
 * OPTIONS > DEMO plays SPLASH/DEMO0..2.SCR in order (Race_DemoLoad
 * 0x8007D5D4, Race_FeedPads 0x8007D764; format in
 * documentation/06-game-state-map.md, Demos). This activation plugin swaps
 * one or more of those files for a file built by tools/local/demo_scr.py:
 *
 *   RA_DEMO_FILE0 / RA_DEMO_FILE1 / RA_DEMO_FILE2   path to a .SCR file
 *   (run.py --demo-file 0=drive.scr; demo_run.py sets it for you)
 *
 * The framework copies the bytes into a new disc extent and points the
 * file's directory record at it. Red Asphalt does not search the disc
 * directory, though: it reads files through its own table in the main
 * executable (0x80049260, 0x18 bytes per file: name, LBA +0x10, size +0x14;
 * lookup at main 0x80023EE0). So once the game has booted, a VBlank
 * callback points the DEMOn.SCR entries at the new extent, but only while
 * an entry still holds the original LBA and size. Test tooling: active in
 * any profile, but only when a variable is set; nothing changes otherwise.
 * The file is a host input, so a session that uses it is not
 * netplay-compatible.
 *
 * End state: while a demo race is racing (race state 1), each VBlank copies
 * the demo position, kills / deaths and every car's rank, laps, armour,
 * segments to the finish and position; the copy stops changing when the race
 * leaves state 1, so `mod_cmd name=ra_demo args=end` reports the last racing
 * frame exactly (demo_run.py digests it); the demo's frame and entry
 * positions follow playback to its end. Read-only on guest memory.
 */
#include "ra.h"
#include "ra_state.h"

#include "mod_plugins.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define DEMO_RECORD_SIZE 0x98u
#define DEMO_MAX_BYTES   (1u << 20)

/* Per-slot outcome for the ra_demo debug command (stderr is not always
 * captured): 0 not requested, 1 replaced, negative = why it was not. */
static struct {
    int state;
    long bytes;
    unsigned lba;                /* new extent */
    uint32_t orig_lba, orig_size; /* the disc's own extent (file table guard) */
    uint32_t entry;              /* file-table entry address, 0 until found */
    int table_writes;
} s_slot[3];

#define FILE_TABLE       0x80049260u /* main data: {char name[16]; u32 lba; u32 size;} */
#define FILE_TABLE_SIZE  0x18u
#define FILE_TABLE_MAX   600u       /* 520 entries on the USA disc */

/* The same checks as demo_scr.py's parser: counts, then entries that fit. */
static int demo_valid(const uint8_t *b, long n)
{
    if (n < (long)DEMO_RECORD_SIZE + 4) return 0;
    const int frames = (int16_t)(b[0x98] | b[0x99] << 8);
    const int entries = (int16_t)(b[0x9A] | b[0x9B] << 8);
    if (frames <= 0 || entries <= 0) return 0;
    const long pads = 0x9C + (frames + 3) / 4 * 4;
    return pads + 8L * entries <= n;
}

static void demo_replace(int slot, const char *host_path)
{
    FILE *f = fopen(host_path, "rb");
    if (!f) {
        ra_log("demo: cannot open %s", host_path);
        s_slot[slot].state = -1;
        return;
    }
    uint8_t *buf = malloc(DEMO_MAX_BYTES);
    long n = buf ? (long)fread(buf, 1, DEMO_MAX_BYTES, f) : 0;
    const int more = buf && fgetc(f) != EOF;
    fclose(f);
    if (!buf || more || !demo_valid(buf, n)) {
        ra_log("demo: %s is not a demo file (or larger than 1 MB)", host_path);
        s_slot[slot].state = -2;
        free(buf);
        return;
    }
    char disc_path[32];
    snprintf(disc_path, sizeof disc_path, "SPLASH/DEMO%d.SCR", slot);
    uint32_t lba = 0;
    s_slot[slot].bytes = n;
    if (!psx_mod_disc_file_extent(disc_path, &s_slot[slot].orig_lba, &s_slot[slot].orig_size)) {
        ra_log("demo: %s is not on the disc", disc_path);
        s_slot[slot].state = -3;
        free(buf);
        return;
    }
    if (psx_mod_replace_disc_file(disc_path, buf, (uint32_t)n, &lba)) {
        s_slot[slot].state = 1;
        s_slot[slot].lba = (unsigned)lba;
        ra_log("demo: %s <- %s (%ld bytes, LBA %u)", disc_path, host_path, n, (unsigned)lba);
    } else {
        s_slot[slot].state = -3;
        ra_log("demo: replacing %s failed", disc_path);
    }
    free(buf);
}

static void ra_demo_activate(void)
{
    for (int slot = 0; slot < 3; ++slot) {
        char name[16];
        snprintf(name, sizeof name, "RA_DEMO_FILE%d", slot);
        const char *path = getenv(name);
        if (path && *path) demo_replace(slot, path);
    }
}

static int entry_is(uint32_t at, const char *name)
{
    for (int i = 0; i < 16; ++i) {
        const uint8_t c = psx_mod_read_byte(at + (uint32_t)i);
        if (c != (uint8_t)name[i]) return 0;
        if (!c) return 1;
    }
    return 0;
}

static void end_state_vblank(void);

/* Point the game's file-table entries at the replaced extents (see top). */
static void ra_demo_vblank(void)
{
    if (!psx_mod_game_started()) return;
    end_state_vblank();
    for (int slot = 0; slot < 3; ++slot) {
        if (s_slot[slot].state != 1) continue;
        if (!s_slot[slot].entry) {
            char name[16];
            snprintf(name, sizeof name, "DEMO%d.SCR", slot);
            for (uint32_t i = 0; i < FILE_TABLE_MAX && !s_slot[slot].entry; ++i)
                if (entry_is(FILE_TABLE + i * FILE_TABLE_SIZE, name))
                    s_slot[slot].entry = FILE_TABLE + i * FILE_TABLE_SIZE;
            if (!s_slot[slot].entry) continue;
        }
        const uint32_t e = s_slot[slot].entry;
        if (psx_mod_read_word(e + 0x10) == s_slot[slot].orig_lba &&
            psx_mod_read_word(e + 0x14) == s_slot[slot].orig_size) {
            psx_mod_write_word(e + 0x10, s_slot[slot].lba);
            psx_mod_write_word(e + 0x14, (uint32_t)s_slot[slot].bytes);
            s_slot[slot].table_writes++;
        }
    }
}

/* ---- end state of a demo race (see top) ---------------------------------- */
#define RACE_GUARD_ADDR  0x8007D764u
#define RACE_GUARD_WORD  0x93820A8Eu
#define RA_DEATHS_P1     0x80098E1Cu
#define CARS             7

static struct {
    unsigned races, racing_vblanks;
    int racing;
    int16_t frame_index, entry_index, kills[3];
    struct { int present; uint8_t rank, laps; int16_t armour, to_finish; int32_t pos[3]; } car[CARS];
} s_end;

static int16_t rd16(uint32_t a) { return (int16_t)psx_mod_read_half(a); }

static void end_state_vblank(void)
{
    const int demo = psx_mod_read_word(RACE_GUARD_ADDR) == RACE_GUARD_WORD &&
                     psx_mod_read_byte(RA_DEMO_ACTIVE) == 1;
    const int racing = demo && psx_mod_read_word(RA_RACE_STATE) == 1u;
    /* The game reads its last pad entries just after leaving state 1: the
     * playback position follows the demo while it is active. */
    if (demo && s_end.races) {
        const int16_t fi = rd16(RA_DEMO_FRAME_INDEX), ei = rd16(RA_DEMO_ENTRY_INDEX);
        if (ei >= s_end.entry_index) { s_end.frame_index = fi; s_end.entry_index = ei; }
    }
    if (!racing) { s_end.racing = 0; return; }
    if (!s_end.racing) {
        s_end.races++; s_end.racing_vblanks = 0;
        s_end.frame_index = rd16(RA_DEMO_FRAME_INDEX);
        s_end.entry_index = rd16(RA_DEMO_ENTRY_INDEX);
    }
    s_end.racing = 1;
    s_end.racing_vblanks++;
    s_end.kills[0] = rd16(RA_KILLS_P1);
    s_end.kills[1] = rd16(RA_KILLS_P2);
    s_end.kills[2] = rd16(RA_DEATHS_P1);
    for (int i = 0; i < CARS; ++i) {
        const uint32_t elem = psx_mod_read_word(RA_CAR_TABLE + 4u * (uint32_t)i);
        const uint32_t body = elem ? psx_mod_read_word(elem + RA_ELEM_BODY) : 0;
        s_end.car[i].present = body != 0;
        if (!body) continue;
        s_end.car[i].rank = psx_mod_read_byte(body + RA_BODY_RANK);
        s_end.car[i].laps = psx_mod_read_byte(body + RA_BODY_LAPS_TO_GO);
        s_end.car[i].armour = rd16(body + RA_BODY_ARMOUR);
        s_end.car[i].to_finish = rd16(body + RA_BODY_TO_FINISH);
        for (int k = 0; k < 3; ++k)
            s_end.car[i].pos[k] = (int32_t)psx_mod_read_word(body + RA_BODY_POS + 4u * (uint32_t)k);
    }
}

static int end_state_reply(char *reply, int cap)
{
    int n = snprintf(reply, (size_t)cap, "races=%u racing=%d racing_vblanks=%u frame=%d entries=%d kills=%d,%d,%d",
                     s_end.races, s_end.racing, s_end.racing_vblanks, s_end.frame_index,
                     s_end.entry_index, s_end.kills[0], s_end.kills[1], s_end.kills[2]);
    for (int i = 0; i < CARS && n > 0 && n < cap; ++i)
        if (s_end.car[i].present)
            n += snprintf(reply + n, (size_t)(cap - n), " car%d=%u,%u,%d,%d,%d,%d,%d", i,
                          s_end.car[i].rank, s_end.car[i].laps, s_end.car[i].armour,
                          s_end.car[i].to_finish, (int)s_end.car[i].pos[0],
                          (int)s_end.car[i].pos[1], (int)s_end.car[i].pos[2]);
    return 1;
}

/* mod_cmd name=ra_demo: per slot, state (0 none, 1 replaced, -1 cannot
 * open, -2 not a demo file, -3 replacement refused), size, new LBA, the
 * file-table entry and how often it was pointed at the new extent.
 * args=end: the end state of the last demo race (see top): car<i>=rank,
 * laps to go, armour, segments to finish, x, y, z. */
static int demo_command(const char *args, char *reply, int cap)
{
    if (args && !strcmp(args, "end")) return end_state_reply(reply, cap);
    int n = 0;
    for (int slot = 0; slot < 3 && n < cap; ++slot)
        n += snprintf(reply + n, (size_t)(cap - n),
                      "%sslot%d=%d bytes%d=%ld lba%d=%u entry%d=0x%08X table_writes%d=%d",
                      slot ? " " : "", slot, s_slot[slot].state, slot, s_slot[slot].bytes,
                      slot, s_slot[slot].lba, slot, (unsigned)s_slot[slot].entry,
                      slot, s_slot[slot].table_writes);
    return 1;
}

void ra_demo_register(void)
{
    psx_mod_register_activation_plugin("ra.demo", ra_demo_activate);
    psx_mod_register_vblank_plugin("ra.demo", ra_demo_vblank);
    psx_mod_register_command("ra_demo", demo_command);
}
