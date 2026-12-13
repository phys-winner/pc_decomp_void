/* dsound.dll ordinal 11. DirectSound is not implemented. Sound.dll's platform
 * entries are native and do not call this import. If a leftover thunk reaches
 * it, the call fails with DSERR_NODRIVER and creates no device, buffer,
 * listener or notification object. A silent success would look like a missing
 * sound card that still "works". */
#include "host.h"

extern uint32_t sound_directsound_create8_guard(void);

WINAPI_ORDINAL("dsound.dll", DirectSoundCreate8, 11, 3)
{
    return sound_directsound_create8_guard();
}
