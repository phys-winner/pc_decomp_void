"""Audible harvest haptics go through Sound.dll's native play entry.

The counter is void_sound_event_playing in sound_platform.c. tests/sound_platform_probe.c
calls SOUND_VOICE_PLAY / SOUND_VOICE_HOLD / SOUND_VOICE_VOLUME on real voices.
"""
from test_sound_platform import main


if __name__ == "__main__":
    main()
