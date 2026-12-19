# CLAUDE.md

Current release: **1.0-release**, Android `versionCode=10` (2026-12-19).
The signed APK, SHA-256 sidecar and release receipt are in `pub/`.
Build and validation logs are in `build/release-1.0-release/`.
The r6 candidate descriptions below are historical device evidence;
this release does not establish new gameplay acceptance. Tension items 23/24 remain open.

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project rules (from the user)

- **Port parity covers both The Void (2009) and Tension (2008)**. Apply and verify launcher,
  renderer, texture, offline shader, native replacement and crash-report changes in both.
  Launcher QA opens only the launcher. The owner verifies gameplay separately.
  Host code is shared by both libraries: put 2009-only native changes under `#ifndef VOID_RELEASE`
  (the Tension build defines `VOID_RELEASE`), and gate Java changes on the release
  (`GameActivity.Release.library`: `"void"` is 2009, `"void_tension"` is 2008).
- **Every 2009 change that 2008 would need goes into [TECHDEBT-2008.md](TECHDEBT-2008.md)**
  (what, where, why it is not ported, what porting needs). 2008 tech debt is kept only there.
- **Commits** happen only when the user asks. Before committing:
  1. read TECHDEBT-2008.md and tell the user which items are open;
  2. make sure no committed file carries personal data: device serials (adb serials such as
     those in `adb devices`), local network IPs/ports, user names, e-mail addresses, Windows user paths
     (`C:/Users/<name>`), private keys. Already tracked offenders to check: `port.json` (`device`),
     `STATE.md` (device serials, LAN addresses). Write "the test phone (POCO X3 NFC)" instead of a serial.
  3. Sign release commits with the user's configured GPG key and public GitHub identity.
     Keep private keys and personal machine details outside the repository.
- `android/debug.keystore` is a protected build input (the APK update key): never delete or regenerate it.
- Test only on the phone the user names; other phones attached to adb are someone else's.
  Do not touch the player's own `userdata`/saves: use a QA profile folder next to it.
  The device the owner named on 2 December 2026 is the test e-ink tablet
  (Onyx Boox Galileo 3: Android 11, Adreno 610, 2.69 GB RAM). Notes naming other
  phones describe other builds.

## What this is

A static recompilation of The Void (Ice-Pick Lodge, 2008/2009, 32-bit Windows) to ARM64 Android.
The game's x86 DLLs/EXE are lifted function by function into C (`generated/<module>-x86/*.c`, not in Git),
compiled with the NDK together with a Win32/Direct3D 9/DirectSound/PhysX high-level emulation host
into one shared library, and run by a Java app without Gradle. The original game files are an
input the player supplies; nothing from the game is committed. `README.md` is in English;
`CHANGELOG.md` is in Russian. `STATE.md` and `research/` are local, ignored working notes.

## Commands

All commands run from the repository root (Windows; Python 3.13, NDK 27 under the Android SDK, JDK).

```powershell
python -B tools/build_android.py --shared --jobs 4                     # 2009 libvoid.so (build/arm64)
python -B tools/build_android.py --shared --jobs 4 --release tension   # 2008 libvoid_tension.so (build/arm64-tension)
python -B tools/build_game_apk.py --skip-native --no-publish           # APK from both built libraries -> build/android-game/the-void.apk
python -B tests/test_apk_package.py --no-publish                       # signature, 16 KB alignment, xz streams, assets
adb -s <serial> install -r build/android-game/the-void.apk             # keep data; same signing key
```

- `build_android.py` reuses objects by SHA-256 fingerprint: a host-only change recompiles a few files
  and relinks (~1 min); a header in `android/runtime` or `android/host/*.h` recompiles more.
  Both libraries must be rebuilt when shared host code changes, before packaging.
- `build_game_apk.py` without `--no-publish` also copies a signed APK to `pub/` (a release step: only on request).
  It packs the libraries as xz (cached in `build/native-xz`), `build/shadercache/results`,
  `build/overrides` (patched game scripts), `lib/arm64-v8a/libvoidxz.so` and `libtexconv.so`.
- Patched game scripts/strings: `python -B tools/patch_scripts.py` regenerates `build/overrides`
  (the in-game options pages come from `tools/patch_options.py`).
- Offline shader inputs: `tools/build_shader_cache.py` and `tools/shaderlib_native.py`.
  The normal Android build reads the packed library; it does not compile missing HLSL.
- Dependencies: `tools/fetch_dependencies.ps1` (pinned in `dependencies.json`; `reference/astcenc` and
  `reference/etcpak` are pinned upstream Git submodules).
- Windows x86 stage (earlier work, see README): `tools/build_x86.ps1 -Sound`, `tools/run_x86.ps1 -Sound`.
- `python -B tools/measure_common_lib.py --jobs 4` rebuilds the common-library report.
  The current decision is omit: 11 lifted modules, no identical transformed file in a
  module, r3 neutral host upper bound 702424 bytes (LZMA preset 6: 177372) against a
  fixed 16 MiB bar. An engine link rejects `libvoid_common.so` on the command line.
  That measurement is not a PSS figure. One process loads one edition.
- Local r6 candidate of 2 December 2026, not published:
  `build/android-game/the-void.apk`, 354725126 bytes, SHA-256
  `4879cd4780e2b5f548d0794b7ab3a54e79b543e916f7708dcbda1be3e777f876`,
  `0.5-dev` / `versionCode` 8, minSdk 26, same certificate as
  `pub/the-void-0.5-dev-3a3a0347.apk` (182787687 bytes, no shader library).
  Engines: `build/arm64/libvoid.so` 312779760 bytes
  `4a67e218937a2d61a9959009b1de4b457517d3646c2a278f3043e9018a5a4cd4`,
  `build/arm64-tension/libvoid_tension.so` 457906864 bytes
  `6cb2d217fe7a6db58b470c049c093fcada70799c24337a4f7636655d205dcdc4`.
  Both are AArch64, LOAD 16 KiB, no PT_TLS/STT_TLS, no `DT_NEEDED` of a common library.
  `python -B tests/test_apk_package.py --no-publish` and
  the shared launcher's `shader_apk.py` passed, as did Android API Java compilation,
  nine audio tests, scene/stand-in, GLES D3DCOLOR, warm/cache, precision and overlay tests.
  The package test scans decompressed engine bytes. Lifted images shipped
  from a release tree are `.dll` and `.exe` only, and `d3dx9_36.dll` stays excluded.
  On the tablet, controlled 2009 r6 GLES averaged 22.1 fps at the start scene
  (r5: 22.3), with zero shader misses; the r5 tree garden also had zero misses.
  2009 AAudio callbacks/nonzero PCM, same-PID Home resume and normal quit passed.
  System Vulkan presented the r6 start scene at 9.8 fps; an exploratory hang was
  not reproduced on replay. Skinning close-up acceptance and speaker audibility remain open.
  Tension r5 reached control with zero misses at 12.4–15.1 fps, then was killed
  by the low-memory killer on Home near 1.26 GB PSS on 2.69 GB RAM; no r6 Tension
  device run or same-PID resume acceptance. `android/port.json` offers `gles` only.
  Receipts: `build/session-20261202/build-r6/receipt.json`, `device-r5/receipt.json`,
  `device-r6/receipt.json` and `device-r6b/receipt.json` under that session.

Tests are standalone scripts; run one with `python -B tests/test_<name>.py` (a few are unittest-based and
accept `-k`). Many need local inputs: the original game under `original/`, `port.json`'s Steam
directory, `generated/`, or build artifacts (`build/runtime-assets`, `build/native-ui`); a missing
input fails with FileNotFoundError, which is an environment gap, not a regression. Java changes:
`python -B tests/test_shader_progress.py` compiles every Java source against the real Android API.

## Architecture

- **Lifting** (`tools/lift_*.py`, catalogs `config/<Module>.functions.json`, jump tables): each module is
  rebased (RendererD3D at `0x16000000`, Engine `0x11000000`, FS/VFS `0x12/0x13000000`, the lifted
  Microsoft d3dx9_36 compiler at `0x1A000000`; IDA databases use the original bases, e.g. RendererD3D
  `0x10000000`, so `sub_16207990` in a profile is `0x10207990` in IDA). Generated C keeps x86 state in
  globals (`g_eax`, `g_esp`, lazy flags `g_flag_k/a/b/cf`, x87 `g_st`/`g_fp_top`) declared in
  `android/runtime/recomp_types.h`; guest memory is a 4 GB reservation (`MEM32`, `GPTR`).
- **Native overrides**: a function listed in `NATIVE_OVERRIDES` (tools/build_android.py; a release's list is
  `native_overrides` in `generated/<release>/release.json`) is renamed `<name>_lifted` and replaced by a host C function of
  the same name, which must leave the guest state exactly as the original would (stack/ESP after `ret n`,
  callee-saved registers, flags when consumed) and usually falls back to `_lifted` when its checks fail.
  Examples: `android/host/renderer_region_native.c`, `physx.c` (`sub_110DE7C0`), `renderer_native.c`.
  Host files name the overridden functions and the image constants they read through macros (2009 values
  under `#ifndef VOID_RELEASE`); for a release `tools/lift_release.py --finish` writes them into
  `generated/<release>/release_overrides.h` from the release's twins of the 2009 bodies (same bytes but for
  relocated fields and outside branches, found by content; `TWINS` there), so an override whose twin is
  missing simply is not compiled for that release. Shared modules (the lifted compiler) come from the 2009 stage.
  The current Tension finish is deterministic: 101938 dispatch entries, 85 native overrides, 62 twins.
  Six Sound destructors differ by a GS cookie and are pinned when the original Sound.dll digest matches;
  `SOUND_MANAGER_INIT` is pinned because the primary buffer flags differ (`0x19` / `0x11`). The native
  constructor does not create that buffer. `sub_140602C0` is not a lifted function and is not an override.
- **Host** (`android/host`): Win32 APIs, threads, files/VFS (`files.c`), COM objects (`com.c`),
  Direct3D 9 on GLES 3.2 and a Vulkan backend the launcher does not offer
  (`d3d9_*.c`, `d3d9_vk*.c`). D3DX (`d3dx9.c`) still loads textures and the profile effect
  databases. Sound.dll's platform boundary is native PCM voices into AAudio
  (`sound_platform.c`, `sound_pcm.c`, `void_audio.c`, output rate 48000). The engine
  decoder and mixer stay. `dsound.c` is only the `DirectSoundCreate8` import: it logs and
  returns `DSERR_NODRIVER`, and the normal path leaves the attempt counter at 0.
  First play ensures the backend after releasing the PCM/platform locks; the sound
  poll recovers paused/disconnected output. `SOUND_STREAM_INIT` supplies EDI = stream+8
  and EBX = manager to registration. JNI resume restarts playing voices even without
  guest polls, pairing the accepted pause with a start or reopening on failure.
  Vorbis MDCT remains the override in `sound_native.c`. PhysX glue (`physx.c`), touch HUD
  (`hud.c`), entry and JNI (`android_main.c`). A guest stream is destroyed on the sound
  thread after the poll returns; a PCM commit checks the voice id and its open epoch.
  `void_log` writes `<profile>/void.log`; the game's own log is `<profile>/Documents/My Games/<title>/LogFiles/game.log`.
  The file half of `void_log` is an async 1 MiB ring drained about every 20 ms. Slow
  `ReadFile` / `WriteFile` work drops the guest machine only after the descriptor and
  the byte range are pinned. Those host probes passed. They are not a frame-rate result.
- **App** (`android/app/src/org/thevoid/port`): `Launcher` (game folder, unpacking, options, texture
  conversion card, optional **Free space** card), `GameActivity` (starts the native game, settings into the game's `settings.xml`),
  `Controls` (touch layer), `Settings` (SharedPreferences `touch` + the game's `Port*` props),
  `NativeLibrary` (unpacks the selected edition only; no `libvoid_common.so`), `Images` (lifted PE images),
  `DataCleanup` / `DataCleanupCard` (paired 22 kHz banks and the obsolete shader allowlist; a per-install
  marker forces 44100 Hz assets, including over a stale 22 preference), `InstallUse` (one kernel lease
  for the install, including same-inode paths whose canonical strings differ). Script overrides hash the
  loose file that will actually be read. For Tension, root `Properties`, `Sounds` and `Textures` apply
  only when that whole directory is absent under `data`. Profile patches win. The cleanup card and the
  root-translation UI were checked with Tension on the tablet; plan/Cancel and
  cleanup preserved retained file hashes (r4 receipts). No unique-22 device fixture existed.
- **Profiles** (`Layout.java`, as in Heroes V): `/sdcard/TheVoid` holds the games `game`, `game-tension` and the
  writable profiles `userdata`, `userdata-tension` beside them; the launcher moves earlier layouts there by renames
  (QA runs use another folder name in the same place, passed as `--es userdata userdata-NAME`). Live debug commands: append lines to `<profile>/live.txt`
  (e.g. `console /go 18`, `camera N`, `move dx dy`); `[location]`, `[gl] frame` and `[camera]` lines in
  void.log are what the benchmark scripts read.
- **Shaders**: The APK stores `assets/void_shaderlib.bin` (ZIP_STORED) from
  `build/shaderlib/void_shaderlib_native.bin`, 189036090 bytes, SHA-256
  `1e05e99c1f1c998fe278093818a0a4f3a9cab399802adcb8e66a4e5da820929e` (magic `VSLN`).
  `python -B tools/build_shader_cache.py --packed` compiles the packed finals (flags 0x8410) of the
  collected preliminary requests (0x4412); `tools/shader_layouts.py` holds the renderer's packing rule.
  `python -B tools/shaderlib_native.py --runtime-results` indexes retained PC stage compiler
  answers and compiles both editions' Sprout (tree) preliminary SM3, final SM3 and fallback SM2 requests offline.
  GLSL ES and SPIR-V are compressed, deduplicated and decoded into a 48-slot cache keyed by
  module id plus library generation. A shader that keeps GLSL keeps its own copy. Thirty-seven
  fixed-function keys are prebuilt; an unknown varying mask uses the nearest covering prefix
  and is logged once. The SM2 Sprout update preserves all 37368 previously packed SPIR-V
  modules byte-for-byte. `spirv-val --target-env vulkan1.0` accepted all ten additions. Shipped PE images carry
  16-byte `VISR` references in place of the known instruction blobs. Create normalizes a hit
  to a 32-byte `VSTK` token. The normal Android build does not compile HLSL or translate
  bytecode, and the packager omits `shaderpack.bin`, the old shader-cache assets, the lifted
  compiler service and DXVK. Profile effect databases under the game's `Void/Cache` are still
  seeded and read (`effects30*`, `vs*.db`, `ps*.db`, `custom.*`). Both pass builders
  (`sub_161FCEC0` in 2009, `sub_161FCA20` in Tension, `renderer_native.c`) finish synchronously:
  their callers can cache partial passes even when AL reports failure. D3DX queries
  ordered input semantics directly from VSTK reflection, preserving the guest's final
  varying layout. Programmable GLES vertex GLSL decodes every D3DCOLOR input from the actual
  vertex declaration, including BLENDWEIGHT, NORMAL/TANGENT and COLOR. The library's
  preconverted COLOR-swizzled alternate is no longer read. Fixed-function BGRA bits
  256/512 and the depth remap from 0..1 to -1..1 remain. An explicit Vulkan clear is
  clipped to the viewport and, when enabled, the scissor. The port's minimum Vulkan
  version stays 1.1. Turnip and a physical Vulkan 1.0 device remain unverified in
  this candidate. r6 has tablet start-scene pictures; corrected animated
  skinning on Adreno remains owner-unverified. GL program recipes remain `build/shaderwarm`
  (`tools/merge_shader_recipes.py` merges phones' `files/shaderwarm`).
- **Textures**: Adreno 6xx has no S3TC; DXT is decoded to RGBA8 at load unless the launcher converted the
  game's textures into `<game>/data/port-textures.tvt` (ETC2 or ASTC, `android/texconv`, format in `tvtx.h`).
