/* Windows stand-in for the guest machine, used only by tests/test_native_draw.py.
 * The Android build does not include this header. */
#ifndef D3D9_PROBE_ABI_H
#define D3D9_PROBE_ABI_H

#include <stdint.h>

#define D3D_OK 0u

extern uint32_t g_esp, g_eax;
extern uint32_t guest_words[];

#define MEM32(addr) (guest_words[(uint32_t)(addr) >> 2])
#define GPTR(va) ((void *)((uint8_t *)guest_words + (uint32_t)(va)))
#define ARG(i) MEM32(g_esp + 4u + 4u * (uint32_t)(i))

typedef struct void_com_object {
    void *cls;
    uint32_t guest;
    int refs;
    void (*destroy)(struct void_com_object *);
} void_com_object;

typedef struct d3d_vertex_element {
    uint16_t stream, offset;
    uint8_t type, method, usage, usage_index;
} d3d_vertex_element;

typedef struct d3d_decl {
    int count;
    d3d_vertex_element elements[64];
} d3d_decl;

typedef struct d3d_state {
    void *streams[16];
    uint32_t stream_offset[16], stream_stride[16];
    void *indices;
    void *decl;
    void *vs, *ps;
} d3d_state;

struct d3d_device {
    d3d_state st;
    uint32_t pp[14];
    uint32_t frame;
};

typedef struct { void_com_object com; d3d_device *dev; } swapchain_t;

void *void_com_host(uint32_t guest_this);
void d3d_ref_set(void **slot, void *object);

#endif
