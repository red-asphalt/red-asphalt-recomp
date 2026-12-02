/* guest_mem_stub.c - stub guest RAM/scratchpad for host-only port tests. */
#include <stdint.h>

static uint8_t s_ram[0x200000];
static uint8_t s_scratch[0x400];
uint8_t *g_psx_ram = s_ram;
uint8_t *g_psx_scratchpad = s_scratch;
