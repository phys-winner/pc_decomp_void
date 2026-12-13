/* Windows probe frames. The Android libraries do not call these. */
#ifndef D3D9_PROBE_FRAMES_H
#define D3D9_PROBE_FRAMES_H

#include <stdint.h>

int d3d_probe_gles_draw(uint32_t vertex_count);
/* kind: 1 both shaders, 2 vertex missing, 4 pixel missing, 8 fixed-function. */
int d3d_probe_vk_draw(uint32_t vertex_count, int kind);
const char *d3d_probe_gles_version(void);
const char *d3d_probe_vk_device(void);

#endif
