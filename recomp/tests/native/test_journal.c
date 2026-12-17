/* test_journal.c - RA13: the write journal behind decomp bodies compiled in
 * place (guest_mem.c), on stub guest RAM (no runtime, no disc).
 *
 * A body's stores are journalled; an unmapped access rolls them back and
 * long-jumps to the wrapper. With RA_TEST_BODIES the decomp's own
 * memset / strlen / strcmp models (decomp/src_nonmatching/models/) run too,
 * including a fill that runs off the end of RAM and must leave RAM as it was.
 */
#include "guest_mem.h"

#include <setjmp.h>
#include <stdio.h>
#include <string.h>

typedef unsigned int psx_u32;
psx_u32 psx_r8(psx_u32 site, psx_u32 addr);
psx_u32 psx_r32(psx_u32 site, psx_u32 addr);
void psx_w8(psx_u32 site, psx_u32 addr, psx_u32 value);
void psx_w16(psx_u32 site, psx_u32 addr, psx_u32 value);
void psx_w32(psx_u32 site, psx_u32 addr, psx_u32 value);
void psx_swl(psx_u32 site, psx_u32 addr, psx_u32 value);

extern uint8_t *g_psx_ram;

static int s_fail;
#define CHECK(c, ...) do { if (!(c)) { s_fail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static uint8_t s_before[0x200000];

static void fill_pattern(void)
{
    for (uint32_t i = 0; i < 0x200000u; i++) g_psx_ram[i] = (uint8_t)(i * 7u + 3u);
    memcpy(s_before, g_psx_ram, sizeof s_before);
}

/* Several stores of every width, then an access outside RAM. */
static int stores_then_stop(void)
{
    jmp_buf *jb = ra_psx_journal_begin();
    if (setjmp(*jb)) return 0;
    psx_w32(0x80000100u, 0x80001000u, 0x11223344u);
    psx_w16(0x80000104u, 0x80001004u, 0x5566u);
    psx_w8(0x80000108u, 0x80001006u, 0x77u);
    psx_w32(0x8000010Cu, 0x80001000u, 0xAABBCCDDu);   /* same word twice */
    psx_swl(0x80000110u, 0x80001009u, 0xDEADBEEFu);
    (void)psx_r32(0x80000114u, 0x00800000u);         /* unmapped: stop */
    ra_psx_journal_end();
    return 1;
}

static int stores_no_stop(void)
{
    jmp_buf *jb = ra_psx_journal_begin();
    if (setjmp(*jb)) return 0;
    psx_w32(0x80000100u, 0x80002000u, 0x01020304u);
    ra_psx_journal_end();
    return 1;
}

#ifdef RA_TEST_BODIES
psx_u32 func_800288F0_guest(psx_u32 dst, psx_u32 value, psx_u32 size);
int func_80028A08_guest(psx_u32 s1, psx_u32 s2);
int func_80028AB0_guest(psx_u32 s);

static int memset_body(psx_u32 dst, psx_u32 value, psx_u32 size, psx_u32 *ret)
{
    jmp_buf *jb = ra_psx_journal_begin();
    if (setjmp(*jb)) return 0;
    *ret = func_800288F0_guest(dst, value, size);
    ra_psx_journal_end();
    return 1;
}

static void bodies(void)
{
    psx_u32 r = 0;
    fill_pattern();
    CHECK(memset_body(0x80003000u, 0x1234u, 16u, &r) == 1 && r == 0x80003000u, "memset ran (ret 0x%X)", r);
    for (int i = 0; i < 16; i++) CHECK(g_psx_ram[0x3000 + i] == 0x34u, "memset byte %d", i);
    CHECK(g_psx_ram[0x3010] == s_before[0x3010], "memset stopped at its size");
    CHECK(memset_body(0u, 1u, 4u, &r) == 1 && r == 0u, "memset of a null destination returns 0");
    fill_pattern();
    /* RAM is mirrored through the first 8 MiB; past the last mirror
     * (0x80800000) is unmapped: 8 bytes are written, then a stop rolls them
     * back and the port declines. */
    CHECK(memset_body(0x807FFFF8u, 0u, 32u, &r) == 0, "memset past RAM declines");
    CHECK(memcmp(g_psx_ram, s_before, sizeof s_before) == 0, "memset past RAM left RAM unchanged");

    memcpy(g_psx_ram + 0x4000, "hello\0hellp\0", 12);
    CHECK(func_80028AB0_guest(0x80004000u) == 5, "strlen");
    CHECK(func_80028AB0_guest(0u) == 0, "strlen of null");
    CHECK(func_80028A08_guest(0x80004000u, 0x80004000u) == 0, "strcmp equal");
    CHECK(func_80028A08_guest(0x80004000u, 0x80004006u) == 'o' - 'p', "strcmp difference");
}
#endif

int main(void)
{
    fill_pattern();
    CHECK(stores_then_stop() == 0, "a stop long-jumps to the wrapper");
    CHECK(memcmp(g_psx_ram, s_before, sizeof s_before) == 0, "a stop rolls back every store");

    CHECK(stores_no_stop() == 1, "a body without a stop completes");
    CHECK(g_psx_ram[0x2000] == 0x04u && g_psx_ram[0x2003] == 0x01u, "its store stays");
    fill_pattern();
    psx_w8(0x80000200u, 0x80005000u, 0x99u);           /* no journal open: plain store */
    CHECK(g_psx_ram[0x5000] == 0x99u, "stores outside a journal still write");
    /* RA65: the report lists the stop: its site, kind, address and count. */
    CHECK(stores_then_stop() == 0, "a second stop at the same site");
    {
        char buf[512] = { 0 };
        FILE *f = tmpfile();
        CHECK(f != NULL, "tmpfile");
        if (f) {
            ra_psx_write_stop_report(f);
            rewind(f);
            const size_t n = fread(buf, 1, sizeof buf - 1u, f);
            buf[n] = 0;
            fclose(f);
        }
        CHECK(strstr(buf, "\"site\": \"0x80000114\", \"what\": \"r32\", \"last_addr\": \"0x00800000\", \"count\": 2") != NULL,
              "body_stops lists the stop: %s", buf);
        CHECK(strstr(buf, "\"body_stops_other\": 0") != NULL, "no other stops: %s", buf);
    }
#ifdef RA_TEST_BODIES
    bodies();
#endif
    printf("%s\n", s_fail ? "journal test FAILED" : "journal test OK");
    return s_fail ? 1 : 0;
}
