/* coverage.c - RA15 runtime reach: which guest functions a run entered.
 *
 * With RA_COVERAGE=1 (any profile; tools/local/coverage.py sets it) the
 * framework's dispatch observer (fntrace.h g_psx_dispatch_observer) counts
 * every entry the dispatcher records (fntrace_record / fntrace_record_tail:
 * calls and tail entries; generated code returns to the dispatcher after
 * each jal) per guest address. At exit the counts go to
 * ra_coverage.json (RA_COVERAGE_REPORT overrides the path). coverage.py maps
 * the addresses to functions and joins them with decomp_index.json and
 * native/ports.def.
 *
 * Units: main-EXE code is keyed by address. RACE.BIN and MENUS.BIN both load
 * at 0x8005DE90, so an entry in that window is credited to the overlay whose
 * code is resident, recognised by two instruction words of its first
 * function (the same residency idea as a port's guard words). An entry while
 * neither is resident counts as "other".
 *
 * Observation only: nothing here writes guest state, so Vanilla stays the
 * original. The count of an address that is a function's entry is that
 * function's call count (continuations inside it are separate addresses).
 */
#include "ra.h"
#include "guest_mem.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern void (*g_psx_dispatch_observer)(uint32_t target);

#define MAIN_LO   0x00010000u        /* SLUS_002.82 text and data (load 0x80010000) */
#define MAIN_HI   0x00054800u
#define OVL_LO    0x0005DE90u        /* OverlayLoad destination of RACE / MENUS */
#define OVL_HI    0x0008A510u        /* end of the larger image (MENUS.BIN) */

/* Residency: the first two words of each overlay's first decomp function. */
#define RACE_ID_ADDR   0x0005E084u   /* RACE func_8005E084 */
#define RACE_ID_W0     0x27BDFF20u
#define RACE_ID_W1     0xAFBF00DCu
#define MENUS_ID_ADDR  0x0005FCDCu   /* MENUS func_8005FCDC */
#define MENUS_ID_W0    0x27BDFFD8u
#define MENUS_ID_W1    0xAFB10014u

enum { U_MAIN, U_RACE, U_MENUS, U_COUNT };
static const char *const k_unit_names[U_COUNT] = { "main", "race", "menus" };
static const uint32_t k_unit_lo[U_COUNT] = { MAIN_LO, OVL_LO, OVL_LO };
static const uint32_t k_unit_hi[U_COUNT] = { MAIN_HI, OVL_HI, OVL_HI };

static uint32_t s_main[(MAIN_HI - MAIN_LO) / 4u];
static uint32_t s_race[(OVL_HI - OVL_LO) / 4u];
static uint32_t s_menus[(OVL_HI - OVL_LO) / 4u];
static uint32_t *const s_counts[U_COUNT] = { s_main, s_race, s_menus };
static uint64_t s_other;      /* overlay window with neither image resident */
static uint64_t s_outside;    /* kernel, BIOS, other RAM */
static uint64_t s_total;

static inline uint32_t ram_word(uint32_t phys)
{
    uint32_t w;
    memcpy(&w, g_psx_ram + phys, 4);
    return w;
}

static void bump(uint32_t *slot)
{
    if (*slot != UINT32_MAX) (*slot)++;
}

static void observe(uint32_t target)
{
    s_total++;
    if ((target & 3u) || !g_psx_ram) { s_outside++; return; }
    uint32_t phys = target & 0x1FFFFFFFu;
    if (phys >= 0x00800000u) { s_outside++; return; }
    phys &= RA_RAM_SIZE - 1u;
    if (phys >= MAIN_LO && phys < MAIN_HI) {
        bump(&s_main[(phys - MAIN_LO) >> 2]);
    } else if (phys >= OVL_LO && phys < OVL_HI) {
        const uint32_t i = (phys - OVL_LO) >> 2;
        if (ram_word(RACE_ID_ADDR) == RACE_ID_W0 && ram_word(RACE_ID_ADDR + 4u) == RACE_ID_W1)
            bump(&s_race[i]);
        else if (ram_word(MENUS_ID_ADDR) == MENUS_ID_W0 && ram_word(MENUS_ID_ADDR + 4u) == MENUS_ID_W1)
            bump(&s_menus[i]);
        else
            s_other++;
    } else {
        s_outside++;
    }
}

static void write_report(void)
{
    const char *path = getenv("RA_COVERAGE_REPORT");
    if (!path || !*path) path = "ra_coverage.json";
    FILE *f = fopen(path, "w");
    if (!f) return;
    fprintf(f, "{\n \"schema\": \"red-asphalt coverage v1\",\n \"profile\": \"%s\",\n"
               " \"entries_total\": %" PRIu64 ",\n \"entries_other_overlay\": %" PRIu64 ",\n"
               " \"entries_outside\": %" PRIu64 ",\n \"units\": {\n",
            ra_profile() == RA_PROFILE_VANILLA ? "vanilla" : "modern", s_total, s_other, s_outside);
    for (int u = 0; u < U_COUNT; u++) {
        fprintf(f, "  \"%s\": {", k_unit_names[u]);
        const uint32_t n = (k_unit_hi[u] - k_unit_lo[u]) / 4u;
        int first = 1;
        for (uint32_t i = 0; i < n; i++) {
            if (!s_counts[u][i]) continue;
            fprintf(f, "%s\"0x%08X\": %u", first ? "" : ", ",
                    (unsigned)(0x80000000u | (k_unit_lo[u] + i * 4u)), (unsigned)s_counts[u][i]);
            first = 0;
        }
        fprintf(f, "}%s\n", u + 1 < U_COUNT ? "," : "");
    }
    fprintf(f, " }\n}\n");
    fclose(f);
}

void ra_coverage_register(void)
{
    const char *e = getenv("RA_COVERAGE");
    if (!e || strcmp(e, "1") != 0) return;
    g_psx_dispatch_observer = observe;
    atexit(write_report);
    ra_log("coverage: counting dispatcher entries (RA15)");
}
