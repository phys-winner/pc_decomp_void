/* Native Sound.dll platform. Guest code enters these symbols; they drive PCM
 * voices. Nothing here builds a DirectSound device, buffer, listener or notify
 * interface. 2009 names are the default. A Tension build's release_overrides.h
 * (included first) replaces a macro when the twin was recorded. */
#ifndef VOID_SOUND_PLATFORM_H
#define VOID_SOUND_PLATFORM_H

#include <stdint.h>

#define SOUND_PLAT_CAT(a, b) a##b
#define SOUND_PLAT_LIFT(name) SOUND_PLAT_CAT(name, _lifted)

#ifndef SOUND_MANAGER_INIT
#ifdef VOID_RELEASE
#define SOUND_MANAGER_INIT sub_14060F30
#else
#define SOUND_MANAGER_INIT sub_14060CE0
#endif
#endif
#ifndef SOUND_MANAGER_DTOR
#ifdef VOID_RELEASE
#define SOUND_MANAGER_DTOR sub_140606B0
#else
#define SOUND_MANAGER_DTOR sub_14060460
#endif
#endif
#ifndef SOUND_MANAGER_DTOR_LIFTED
#define SOUND_MANAGER_DTOR_LIFTED SOUND_PLAT_LIFT(SOUND_MANAGER_DTOR)
#endif

#ifndef SOUND_STREAM_INIT
#ifdef VOID_RELEASE
#define SOUND_STREAM_INIT sub_1405EFD0
#else
#define SOUND_STREAM_INIT sub_1405ED80
#endif
#endif
#ifndef SOUND_STREAM_DTOR
#ifdef VOID_RELEASE
#define SOUND_STREAM_DTOR sub_1405EC10
#else
#define SOUND_STREAM_DTOR sub_1405E9C0
#endif
#endif
#ifndef SOUND_STREAM_DTOR_LIFTED
#define SOUND_STREAM_DTOR_LIFTED SOUND_PLAT_LIFT(SOUND_STREAM_DTOR)
#endif

#ifndef SOUND_LOAD_3D
#ifdef VOID_RELEASE
#define SOUND_LOAD_3D sub_14062230
#else
#define SOUND_LOAD_3D sub_14061FE0
#endif
#endif
#ifndef SOUND_LOAD_2D
#ifdef VOID_RELEASE
#define SOUND_LOAD_2D sub_14062680
#else
#define SOUND_LOAD_2D sub_14062430
#endif
#endif
#ifndef SOUND_FX_CLONE
#ifdef VOID_RELEASE
#define SOUND_FX_CLONE sub_14060390
#else
#define SOUND_FX_CLONE sub_14060140
#endif
#endif
#ifndef SOUND_INST_3D
#ifdef VOID_RELEASE
#define SOUND_INST_3D sub_140619E0
#else
#define SOUND_INST_3D sub_14061790
#endif
#endif
#ifndef SOUND_INST_2D
#ifdef VOID_RELEASE
#define SOUND_INST_2D sub_14062A90
#else
#define SOUND_INST_2D sub_14062840
#endif
#endif
#ifndef SOUND_INST_3D_DTOR
#ifdef VOID_RELEASE
#define SOUND_INST_3D_DTOR sub_14061960
#else
#define SOUND_INST_3D_DTOR sub_14061710
#endif
#endif
#ifndef SOUND_INST_3D_DTOR_LIFTED
#define SOUND_INST_3D_DTOR_LIFTED SOUND_PLAT_LIFT(SOUND_INST_3D_DTOR)
#endif
#ifndef SOUND_INST_2D_DTOR
#ifdef VOID_RELEASE
#define SOUND_INST_2D_DTOR sub_14062A30
#else
#define SOUND_INST_2D_DTOR sub_140627E0
#endif
#endif
#ifndef SOUND_INST_2D_DTOR_LIFTED
#define SOUND_INST_2D_DTOR_LIFTED SOUND_PLAT_LIFT(SOUND_INST_2D_DTOR)
#endif
#ifndef SOUND_SOURCE_DTOR
#ifdef VOID_RELEASE
#define SOUND_SOURCE_DTOR sub_1400A2C0
#else
#define SOUND_SOURCE_DTOR sub_1400A120
#endif
#endif
#ifndef SOUND_SOURCE_DTOR_LIFTED
#define SOUND_SOURCE_DTOR_LIFTED SOUND_PLAT_LIFT(SOUND_SOURCE_DTOR)
#endif
#ifndef SOUND_SOURCE_2D_DTOR
#ifdef VOID_RELEASE
#define SOUND_SOURCE_2D_DTOR sub_14006A50
#else
#define SOUND_SOURCE_2D_DTOR sub_14006A30
#endif
#endif
#ifndef SOUND_SOURCE_2D_DTOR_LIFTED
#define SOUND_SOURCE_2D_DTOR_LIFTED SOUND_PLAT_LIFT(SOUND_SOURCE_2D_DTOR)
#endif

#ifndef SOUND_STREAM_CURSOR
#ifdef VOID_RELEASE
#define SOUND_STREAM_CURSOR sub_1405EAC0
#else
#define SOUND_STREAM_CURSOR sub_1405E870
#endif
#endif
#ifndef SOUND_STREAM_PLAY
#ifdef VOID_RELEASE
#define SOUND_STREAM_PLAY sub_1405EDB0
#else
#define SOUND_STREAM_PLAY sub_1405EB60
#endif
#endif
#ifndef SOUND_CHANNEL_FREQUENCY
#ifdef VOID_RELEASE
#define SOUND_CHANNEL_FREQUENCY sub_1405E790
#else
#define SOUND_CHANNEL_FREQUENCY sub_1405E540
#endif
#endif
#ifndef SOUND_CHANNEL_VOLUME
#ifdef VOID_RELEASE
#define SOUND_CHANNEL_VOLUME sub_1405E800
#else
#define SOUND_CHANNEL_VOLUME sub_1405E5B0
#endif
#endif
#ifndef SOUND_VOICE_VOLUME
#ifdef VOID_RELEASE
#define SOUND_VOICE_VOLUME sub_1400A0E0
#else
#define SOUND_VOICE_VOLUME sub_14009FC0
#endif
#endif
#ifndef SOUND_VOICE_PLAY
#ifdef VOID_RELEASE
#define SOUND_VOICE_PLAY sub_1400A6E0
#else
#define SOUND_VOICE_PLAY sub_1400A6F0
#endif
#endif
#ifndef SOUND_VOICE_HOLD
#ifdef VOID_RELEASE
#define SOUND_VOICE_HOLD sub_14009EA0
#else
#define SOUND_VOICE_HOLD sub_1400A370
#endif
#endif
#ifndef SOUND_VOICE_SEEK
#ifdef VOID_RELEASE
#define SOUND_VOICE_SEEK sub_1400A460
#else
#define SOUND_VOICE_SEEK sub_1400A3F0
#endif
#endif
#ifndef SOUND_VOICE_FREQUENCY
#ifdef VOID_RELEASE
#define SOUND_VOICE_FREQUENCY sub_1400A660
#else
#define SOUND_VOICE_FREQUENCY sub_1400A600
#endif
#endif
#ifndef SOUND_VOICE_DURATION
#ifdef VOID_RELEASE
#define SOUND_VOICE_DURATION sub_140074A0
#else
#define SOUND_VOICE_DURATION sub_1400A1A0
#endif
#endif
#ifndef SOUND_VOICE_STATUS
#ifdef VOID_RELEASE
#define SOUND_VOICE_STATUS sub_14009F20
#else
#define SOUND_VOICE_STATUS sub_14009E00
#endif
#endif
#ifndef SOUND_LISTENER_SET
#ifdef VOID_RELEASE
#define SOUND_LISTENER_SET sub_14060230
#else
#define SOUND_LISTENER_SET sub_1405FFE0
#endif
#endif
#ifndef SOUND_LISTENER_GET
#ifdef VOID_RELEASE
#define SOUND_LISTENER_GET sub_14060310
#else
#define SOUND_LISTENER_GET sub_140600C0
#endif
#endif
#ifndef SOUND_3D_GET_DISTANCE
#ifdef VOID_RELEASE
#define SOUND_3D_GET_DISTANCE sub_140618A0
#else
#define SOUND_3D_GET_DISTANCE sub_14061650
#endif
#endif
#ifndef SOUND_3D_SET_POSITION
#ifdef VOID_RELEASE
#define SOUND_3D_SET_POSITION sub_140618F0
#else
#define SOUND_3D_SET_POSITION sub_140616A0
#endif
#endif
#ifndef SOUND_3D_GET_POSITION
#ifdef VOID_RELEASE
#define SOUND_3D_GET_POSITION sub_14061920
#else
#define SOUND_3D_GET_POSITION sub_140616D0
#endif
#endif
#ifndef SOUND_CHANNEL_REFILL
#ifdef VOID_RELEASE
#define SOUND_CHANNEL_REFILL sub_1405F7B0
#else
#define SOUND_CHANNEL_REFILL sub_1405F560
#endif
#endif
#ifndef SOUND_CHANNEL_RUN
#ifdef VOID_RELEASE
#define SOUND_CHANNEL_RUN sub_1405F9E0
#else
#define SOUND_CHANNEL_RUN sub_1405F790
#endif
#endif
#ifndef SOUND_OUTPUT_COMMIT
#ifdef VOID_RELEASE
#define SOUND_OUTPUT_COMMIT sub_1405E990
#else
#define SOUND_OUTPUT_COMMIT sub_1405E740
#endif
#endif
/* Registrar: ret 0xC. Poller: the sound thread calls it, ret 4. */
#ifndef SOUND_NOTIFY_REGISTER
#ifdef VOID_RELEASE
#define SOUND_NOTIFY_REGISTER sub_1405DCA0
#else
#define SOUND_NOTIFY_REGISTER sub_1405DA50
#endif
#endif
#ifndef SOUND_NOTIFY_POLL
#ifdef VOID_RELEASE
#define SOUND_NOTIFY_POLL sub_1405DB50
#else
#define SOUND_NOTIFY_POLL sub_1405D900
#endif
#endif

/* Guest helpers the platform calls. These stay lifted. */
#ifdef VOID_RELEASE
#define VA_HEAP_ALLOC 0x1405D070u
#define VA_HEAP_FREE 0x1405D190u
#define VA_OPERATOR_NEW 0x1405D930u
#define VA_ARRAY_NEW 0x1405D8C0u
#define VA_THREAD_CTOR 0x1405E620u
#define VA_THREAD_DTOR 0x1405E070u
#define VA_EH_VECTOR 0x14043B6Du
#define VA_ELEM_CTOR 0x1405F760u
#define VA_ELEM_DTOR 0x1405F6C0u
#define VA_ELEM_INIT 0x1405F440u
#define VA_CHAN_FILL 0x1405F840u
#define VA_CHAN_TAIL 0x14061570u
#define VA_NOTIFY_DROP 0x1405DC10u
#define VA_LOCK 0x1400AC80u
#define VA_THROW 0x14044CCBu
#define VA_EXCEPTION_CTOR 0x14043306u
#define VA_BASE_2D 0x14009F60u
#define VA_BASE_3D 0x1400A4D0u
#define VA_POST_INST 0x14061300u
#define VA_FILE_OPEN 0x14061700u
#define VA_FILE_CLOSE 0x14061510u
#define VA_DECODE 0x14061690u
#define VA_MIXER 0x1405E8D0u
#define VA_PCM_TOTAL 0x1400F6F0u
#else
#define VA_HEAP_ALLOC 0x1405CE20u
#define VA_HEAP_FREE 0x1405CF40u
#define VA_OPERATOR_NEW 0x1405D6E0u
#define VA_ARRAY_NEW 0x1405D670u
#define VA_THREAD_CTOR 0x1405E3D0u
#define VA_THREAD_DTOR 0x1405DE20u
#define VA_EH_VECTOR 0x14043B62u
#define VA_ELEM_CTOR 0x1405F510u
#define VA_ELEM_DTOR 0x1405F470u
#define VA_ELEM_INIT 0x1405F1F0u
#define VA_CHAN_FILL 0x1405F5F0u
#define VA_CHAN_TAIL 0x14061320u
#define VA_NOTIFY_DROP 0x1405D9C0u
#define VA_LOCK 0x1400ACA0u
#define VA_THROW 0x14044C5Bu
#define VA_EXCEPTION_CTOR 0x140432ABu
#define VA_BASE_2D 0x14009E40u
#define VA_BASE_3D 0x1400A460u
#define VA_POST_INST 0x140610B0u
#define VA_FILE_OPEN 0x140614B0u
#define VA_FILE_CLOSE 0x140612C0u
#define VA_DECODE 0x14061440u
#define VA_MIXER 0x1405E680u
#define VA_PCM_TOTAL 0x1400F6D0u
#endif

/* Unexpected DirectSoundCreate8 calls. A normal run stays at 0. */
extern uint32_t sound_ds_create_attempts;
uint32_t sound_directsound_create8_guard(void);

#endif
