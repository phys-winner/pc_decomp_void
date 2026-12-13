/* Shared guest window for the source-load probe and vorbis_native.c.
 * Addresses below one page are unmapped, matching the device window whose
 * base is 0x2000000000 (guest 0x61 faults at host 0x2000000061). */
#pragma once
#include <stdint.h>
#define SOUND_GUEST_BYTES (16u << 20)
extern uint8_t sound_guest[SOUND_GUEST_BYTES];
extern uint32_t g_eax, g_ecx, g_edx, g_ebx, g_esi, g_edi, g_ebp, g_esp;
#define GPTR(a) (sound_guest + ((uint32_t)(a) & (SOUND_GUEST_BYTES - 1u)))
#define MEM8(a) (*(uint8_t *)GPTR(a))
#define MEM16(a) (*(uint16_t *)GPTR(a))
#define MEM32(a) (*(uint32_t *)GPTR(a))
uint32_t sound_guest_alloc(uint32_t size);
void sound_guest_check(void);
