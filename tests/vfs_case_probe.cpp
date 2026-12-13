/* Read the actual original VFS.dll factory and stream, without game startup. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <wchar.h>

typedef void *(__stdcall *factory_fn)(void);
typedef void *(__thiscall *create_fn)(void *, const wchar_t *, int);
typedef void *(__thiscall *open_fn)(void *, const wchar_t *);
typedef uint32_t (__thiscall *read_fn)(void *, void *, uint32_t);
typedef uint32_t (__thiscall *release_fn)(void *);

int wmain(int argc, wchar_t **argv)
{
    if (argc != 3 || sizeof(void *) != 4) return 90;
    HMODULE dll = LoadLibraryExW(argv[1], NULL,
        LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!dll) { printf("load_error=%lu\n", GetLastError()); return 91; }
    factory_fn factory = (factory_fn)GetProcAddress(dll, "_createFactory@0");
    if (!factory) factory = (factory_fn)GetProcAddress(dll, (const char *)1);
    if (!factory) return 92;
    __try {
        void *fac = factory();
        uintptr_t *fvt = *(uintptr_t **)fac;
        void *fs = ((create_fn)fvt[3])(fac, argv[2], 0);
        printf("factory=%p fs=%p\n", fac, fs);
        if (!fs) return 93;
        uintptr_t *vt = *(uintptr_t **)fs;
        const wchar_t *names[] = {L"poema#44.ogg", L"Poema#44.ogg", L"poema#22.ogg", L"Poema#22.ogg"};
        for (int i = 0; i < 4; ++i) {
            void *stream = ((open_fn)vt[5])(fs, names[i]);
            wprintf(L"name=%ls stream=%p ", names[i], stream);
            if (!stream) { puts("missing"); continue; }
            uintptr_t *svt = *(uintptr_t **)stream;
            unsigned char header[64] = {0};
            uint32_t count = ((read_fn)svt[9])(stream, header, sizeof header);
            printf("bytes=%u magic=%c%c%c%c channels=%u rate=%u\n", count,
                header[0], header[1], header[2], header[3], header[39],
                (uint32_t)header[40] | (uint32_t)header[41] << 8 | (uint32_t)header[42] << 16 | (uint32_t)header[43] << 24);
            ((release_fn)svt[2])(stream);
        }
        ((release_fn)vt[2])(fs);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        printf("exception=%08lX\n", GetExceptionCode());
        return 94;
    }
    FreeLibrary(dll);
    return 0;
}
