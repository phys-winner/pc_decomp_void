/* Keep the pinned register model; published flags belong to each guest thread. */
#ifndef VOID_RECOMP_TYPES_H
#define VOID_RECOMP_TYPES_H

#include <windows.h>
#include "../reference/pcrecomp/runtime/recomp32/recomp_types.h"

/* Only the existing condition encoding is shared; this is not a full x87 SW. */
RECOMP_SHARED_DATA int void_fpu_cmp = 1;
void void_fpu_remainder(uint32_t address, int nearest);
#ifdef RECOMP_GENERATED_CODE
#define _fpu_cmp void_fpu_cmp
#endif

#if defined(_MSC_VER)
#define VOID_FLAG_STORAGE __declspec(selectany) __declspec(thread)
#elif defined(__cplusplus)
#define VOID_FLAG_STORAGE __attribute__((weak)) thread_local
#else
#define VOID_FLAG_STORAGE __attribute__((weak)) _Thread_local
#endif

VOID_FLAG_STORAGE uint32_t void_flag_k = 0;
VOID_FLAG_STORAGE uint32_t void_flag_a = 0;
VOID_FLAG_STORAGE uint32_t void_flag_b = 0;
VOID_FLAG_STORAGE uint32_t void_flag_cf = 0;

/* The original transfer macros expand these names at use, after this redirect. */
#define g_flag_k void_flag_k
#define g_flag_a void_flag_a
#define g_flag_b void_flag_b
#define g_flag_cf void_flag_cf

/* The same repaired lowerings are also consumed by the Windows x86 stage. */
RECOMP_SHARED_DATA uint16_t g_fpu_sw = 0, g_fpu_tw = 0xffff;
RECOMP_SHARED_DATA unsigned g_fpu_top_bias = 0;
void void_lift_trap(uint32_t address, const char *instruction);
static inline int void_lift32_span(uintptr_t memory, unsigned bytes, unsigned write, uint32_t pc) {
    uintptr_t end=memory+bytes, at=memory;
    if(end<memory) { void_lift_trap(pc,"x87 environment span overflow"); return 0; }
    while(at<end) {
        MEMORY_BASIC_INFORMATION info;
        if(!VirtualQuery((void *)at,&info,sizeof info) || info.State!=MEM_COMMIT ||
           (info.Protect&(PAGE_GUARD|PAGE_NOACCESS)) ||
           !(info.Protect & (write ? (PAGE_READWRITE|PAGE_WRITECOPY|PAGE_EXECUTE_READWRITE|PAGE_EXECUTE_WRITECOPY) :
             (PAGE_READONLY|PAGE_READWRITE|PAGE_WRITECOPY|PAGE_EXECUTE_READ|PAGE_EXECUTE_READWRITE|PAGE_EXECUTE_WRITECOPY)))) {
            void_lift_trap(pc,"x87 environment requires a complete readable/writable image"); return 0;
        }
        uintptr_t next=(uintptr_t)info.BaseAddress+info.RegionSize;
        if(next<=at) { void_lift_trap(pc,"x87 environment span overflow"); return 0; }
        at=next;
    }
    return 1;
}
#include "../android/runtime/instruction_math.h"
static inline void void_native_fp_push(double *st, int *top, double value) {
    fp_push_impl(st,top,value);
    lift32_clear_c1();
    unsigned p=(g_fpu_top_bias-(unsigned)*top)&7;
    if(((g_fpu_tw>>(2*p))&3)!=3) { --*top; g_fpu_top_bias=(g_fpu_top_bias-1)&7; }
    g_fpu_tw &= ~(3u<<(2*p));
}
static inline double void_native_fp_pop(double *st, int *top) {
    unsigned p=(g_fpu_top_bias-(unsigned)*top)&7;
    unsigned empty=((g_fpu_tw>>(2*p))&3)==3;
    g_fpu_tw |= 3u<<(2*p);
    double value=st[0]; int64_t shadow=g_st_i64[0];
    double result=fp_pop_impl(st,top);
    if(empty) { ++*top; g_fpu_top_bias=(g_fpu_top_bias+1)&7; }
    st[7]=value; g_st_i64[7]=shadow;
    return result;
}
#define fp_push_impl void_native_fp_push
#define fp_pop_impl void_native_fp_pop
#undef fp_xch
#define fp_xch(i) do { double _t=_st[0]; _st[0]=_st[i]; _st[i]=_t; \
    int64_t _s=g_st_i64[0]; g_st_i64[0]=g_st_i64[i]; g_st_i64[i]=_s; lift32_clear_c1(); } while(0)

#undef VOID_FLAG_STORAGE
#endif
