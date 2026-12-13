/* Independent stb decode. Symbols are renamed so they do not collide with
 * the copy inside production vorbis_native.c. */
#define STB_VORBIS_NO_STDIO
#define STB_VORBIS_NO_PUSHDATA_API
#define stb_vorbis_close probe_stb_close
#define stb_vorbis_get_sample_offset probe_stb_get_sample_offset
#define stb_vorbis_get_info probe_stb_get_info
#define stb_vorbis_get_comment probe_stb_get_comment
#define stb_vorbis_get_error probe_stb_get_error
#define stb_vorbis_get_file_offset probe_stb_get_file_offset
#define stb_vorbis_seek_frame probe_stb_seek_frame
#define stb_vorbis_stream_length_in_samples probe_stb_stream_length_in_samples
#define stb_vorbis_seek probe_stb_seek
#define stb_vorbis_get_frame_float probe_stb_get_frame_float
#define stb_vorbis_seek_start probe_stb_seek_start
#define stb_vorbis_stream_length_in_seconds probe_stb_stream_length_in_seconds
#define stb_vorbis_open_memory probe_stb_open_memory
#define stb_vorbis_get_frame_short probe_stb_get_frame_short
#define stb_vorbis_get_frame_short_interleaved probe_stb_get_frame_short_interleaved
#define stb_vorbis_get_samples_short_interleaved probe_stb_get_samples_short_interleaved
#define stb_vorbis_get_samples_short probe_stb_get_samples_short
#define stb_vorbis_decode_memory probe_stb_decode_memory
#define stb_vorbis_get_samples_float_interleaved probe_stb_get_samples_float_interleaved
#define stb_vorbis_get_samples_float probe_stb_get_samples_float
#define stb_vorbis_open_filename probe_stb_open_filename
#define stb_vorbis_open_file probe_stb_open_file
#define stb_vorbis_open_file_section probe_stb_open_file_section
#define stb_vorbis_decode_filename probe_stb_decode_filename
#include "../reference/stb/stb_vorbis.c"
#include <stdlib.h>
#include <string.h>

int probe_expect_pcm(const unsigned char *data, int len, int *channels, int *rate,
                      unsigned *frames, short **pcm)
{
    int err = 0;
    stb_vorbis *v = probe_stb_open_memory(data, len, &err, NULL);
    if (!v) return err ? err : -1;
    stb_vorbis_info info = probe_stb_get_info(v);
    unsigned total = probe_stb_stream_length_in_samples(v);
    size_t bytes = (size_t)total * (size_t)info.channels * 2u;
    short *out = bytes ? (short *)malloc(bytes) : NULL;
    if (total && !out) { probe_stb_close(v); return -1; }
    int got = probe_stb_get_samples_short_interleaved(v, info.channels, out, (int)(total * info.channels));
    probe_stb_close(v);
    if (got != (int)total) { free(out); return -1; }
    *channels = info.channels;
    *rate = (int)info.sample_rate;
    *frames = total;
    *pcm = out;
    return 0;
}
