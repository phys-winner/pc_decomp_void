/* Stand-in for android/host/host.h. The probe links production vorbis_native.c
 * without the ARM64 runtime. Include this directory ahead of android/host. */
#pragma once
#include "guest_abi.h"
#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
void void_log(const char *fmt, ...);
void void_host_thread_init(void);
uint32_t void_galloc(uint32_t size);
void void_gfree(uint32_t va);
uint32_t void_call_guest(uint32_t va, int nargs, const uint32_t *args, int stdcall_pops);
#ifndef _SC_NPROCESSORS_ONLN
#define _SC_NPROCESSORS_ONLN 84
#endif
long sysconf(int name);
