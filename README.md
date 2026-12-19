# The Void — static recompilation workspace

Current Android version: **1.0-release** (`versionCode=10`). See
[CHANGELOG.md](CHANGELOG.md) for release notes. Versions use
`<major>.<minor>[.<patch>]-release` (development builds up to 0.6 used `-dev`); the Android `versionCode` increases with each release.
Both fields are set in `android/app/AndroidManifest.xml`; rebuilding does not
increment them.

The 1.0-release APK is built from the current sources for both The Void (2009) and
Tension (2008), using the existing update certificate. The signed artifact and
its SHA-256 sidecar are stored in `pub/`; the release receipt is
`pub/the-void-1.0-release.md`. It requires ARM64 Android 8.0 (API 26) or newer,
at least 4 GB of RAM, and the player's original game data.
The launcher offers OpenGL ES only (`android/port.json`); Vulkan is experimental.
The device results below describe earlier development candidates, not a new
1.0-release device acceptance run.

On the test e-ink tablet (Onyx Boox Galileo 3: Android 11, Adreno 610, 2.69 GB RAM),
2009 reached control, movement and normal quit. The controlled r6 start-scene
sample averaged 22.1 fps; the r5 sample averaged 22.3 fps. The r5 tree-garden route
and r6 observed GLES routes emitted zero shader misses. Native AAudio callbacks
and nonzero PCM resumed in the same process after Home in 2009. Speaker output
and physical e-ink motion quality were not assessed. The system Vulkan driver
presented the controlled r6 start scene at 9.8 fps and quit normally. An earlier
exploratory Vulkan route hung; the later replay did not reproduce it.

Tension reached control and movement with zero shader misses at 12.4–15.1 fps
in r5. Home triggered a low-memory kill at about 1.26 GB PSS on this tablet;
the game needs 4 GB of RAM or more; devices with 3 GB RAM or less may be unable to
keep Tension alive in the background, even at Low texture quality. This run used original DXT textures, without a
converted pack; the 2009 runs used ETC2. Tension has not been retested on r6.
The shared GLES skinning correction passed offline tests with game shaders,
including the fault diagnosed in Tension's intro Sister. An animated-character
close-up on the device remains unverified by the owner. Full playthrough,
save/load and the current 2009 body/palette route remain open.

The Android launcher uses the shared base from `PORT_LAUNCHER`, `android/launcher`,
or the sibling `../launcher`, in that order. Its specification is `android/port.json`;
building requires the Android 37 SDK. The Void 2009 and Tension 2008 have separate
cards, game directories and task identities. The launcher's selected language
(English, Russian, German or Polish) also selects the port's UI and added in-game
options on the next game start. The original game's dialogue and strings retain
the installed distribution's language. Both games have the three additional
options pages, using Unicode fonts for the port's labels.
Opening videos can be skipped independently for each game in the launcher;
existing profile choices migrate to those switches. Both games' menus fit
narrower displays, and developer-command dialogs use their own theme.
The launcher's large-address-space option selects a guest address limit of
approximately 2 or 4 GiB in both native libraries, with matching PE flags and
Win32 memory reports. Virtual-memory commits preserve zero-filled reused pages
on 16 KiB hosts and release reservations after a failed commit.

The full game build requires the player's original game files, the local
`generated/` lifted sources and local VFS indices. These inputs are excluded
from Git. To regenerate the base VFS index from the game directory configured
in `port.json`, run:

```powershell
New-Item -ItemType Directory -Force research | Out-Null
python -B tools/build_vfs_index.py
```

Use `--game <game directory> --out research/vfs-index.<language>.json` for
additional installed English, German or Polish copies (`english`, `german`,
`polish`). These indices are used to regenerate localized script overrides;
they remain local even though build tools read them from `research/`.

Build the full APK containing both games (The Void 2009 and Tension 2008) with
`python -B tools/build_game_apk.py`. The outputs are
`build/android-game/the-void.apk` and a signed copy at
`pub/the-void-<version>-<first 8 SHA-256 characters>.apk`.
Use `--no-publish` for local verification without copying to `pub/`, and add
`--skip-native` if both native libraries have already been built. Both build
commands use the existing `android/debug.keystore`. This is a required build
input and must survive project cleanup. A missing or invalid key stops the
build; the build never generates a replacement automatically.
For Java/menu-only changes, `--base-apk <previous signed APK> --no-publish` rebuilds
the launcher, resources and localized menus while preserving both native libraries,
their lifted images and shader caches. Verify that route with
`python -B tests/test_apk_package.py <new APK> --base-apk <previous signed APK> --no-publish`.
Device tools accept `--serial` or `VOID_SERIAL`; `tools/test_probe.ps1 -Android`
accepts `-Serial` or `VOID_SERIAL`.
The packager checks the signature and alignment. Run
`python -B tests/test_apk_package.py` to additionally verify the libraries and
asset indices. The APK strips diagnostic symbols, uses packed Android
relocations and ZIP compression level 9. Diagnostic symbol tables remain in
`build/arm64*/libvoid*.so`. Original game archives, assets and build outputs
are excluded from Git.

Everything lives in `/sdcard/TheVoid`:

| | The Void (2009) | Tension (2008) |
| --- | --- | --- |
| Game files | `game` | `game-tension` |
| Saves, settings, logs, caches | `userdata` | `userdata-tension` |

Replacing a game does not touch its saves. A game folder chosen elsewhere stays
there; its profile is still kept in `/sdcard/TheVoid`. The launcher moves games and
profiles of earlier builds (`/sdcard/TheVoid`, `TheVoid-2`, `<game>/userdata`) into
this layout. Existing files are never overwritten; conflicting originals remain in
the old folder. The editions' profiles are never mixed.

Tension's Russian translation is loose files, read before the game's archives.
Place `Properties`, `Sounds` and `Textures` in the `data` folder of the game
selected in the launcher. Those three names match without regard to case.
The same three folders are also accepted directly in that selected game folder,
and only when the whole matching directory under `data` is absent. A missing
file inside an existing `data` directory does not open the root copy, and the
two trees are never merged. They are not taken from a fixed path, and no other
files (the executable, settings, or the rest of the installation) are read from
a second place. Patched files in the profile still win over both locations.
Known script patches are applied to the loose source that will actually be
read, after that source's content hash.

The launcher card **Free space** (Место на диске) can remove paired lower-quality
sounds and unused old shader files. Quit the game first. Saves and settings
files are left in place.

- **Remove lower-quality sounds** deletes a `22` kHz bank entry only when the
  same relative name exists at `44` kHz and that counterpart is fully readable.
  Files that exist only at `22` kHz stay, and the card lists them. Banks are
  `data/Sounds.vfs`, `data/sounds.<digits>.vfs`, loose `data/Sounds`, and loose
  `data/overrides/Sounds`. A root `Sounds` tree is included only in the same
  case as the translation fallback: `data/Sounds` is not a directory.
- After a finished removal, that installation keeps a `data/.port-audio-44k-only`
  marker. The game then uses the `44.1` kHz assets even when a saved preference
  still says `22`. Another installation is unchanged. The marker is the asset
  choice. AAudio output stays at `48000` Hz and does not read the marker.
- Data published without the `22` kHz sounds needs no marker: when a bank or the
  loose `Sounds` tree holds `#44.ogg` files and no `#22.ogg`, the game uses the
  `44.1` kHz assets and the options show high quality, whatever was saved.
  `tools/build_data_archives.py` makes such ZIP archives from the original ones.
- An interrupted removal is offered again as **Finish removal** or **Discard**.
  The next launch finishes a bank swap that was already in progress, before the
  game reads the archives. A copy that was only prepared stays for those two buttons.
- **Remove unused shader files** deletes the obsolete SM2 effect caches directly
  under `Void/Cache` (`effects20*`, `effects2a*`, `effects2b*` and their headers).
  SM3 caches, `vs*.db`, `ps*.db`, `custom.*` and everything else there stay.
  Old application `shaderpack` / `shadercache` outputs are removed only when
  `shader-assets-retired` is already present. Learned shaders and warm recipes
  stay.

The card's plan, Cancel and completed cleanup were checked on the tablet with
Tension data; retained sound payloads and loose translation files kept their
hashes. The 2009 card also displayed **Nothing to remove** after cleanup.
These inputs contained no unique 22 kHz sounds, so that preservation case was
covered by host tests rather than this device run.

The launcher reports whether the GPU supports the game's DXT textures (S3TC).
If it does not, as on Adreno 6xx, the textures can be converted once to ASTC 4x4
or ETC2. `android/texconv` (`lib/arm64-v8a/libtexconv.so`, using astcenc and etcpak
from `reference/`) writes `data/port-textures.tvt` inside the game folder;
original archives are read only. The game looks up converted textures by their
content. Without a converted copy, DXT is decoded to RGBA at load time as before.

The texture encoders are pinned upstream Git submodules:

- `reference/astcenc`: Arm ASTC Encoder 5.7.0, commit
  `baff485b0ff36d2f95d28961605106502c653966`.
- `reference/etcpak`: etcpak, commit
  `3d716e1550023dc5ff8b602636af8b76584e0b66`, including its bundled bcdec header.

After cloning, initialize them with:

```powershell
git submodule update --init --recursive
```

`tools/fetch_dependencies.ps1` also initializes missing encoder submodules and
checks their revisions against `dependencies.json`. Only the encoder library
sources are compiled; upstream command-line tools are not built. The encoder
sources are unmodified, and their licenses are included in the APK.
`STATE.md` and `research/` are local working notes excluded from Git.

Both game libraries are stored as xz streams in `assets/native`, rather than
`lib/arm64-v8a`. Compression uses LZMA2 with the ARM64 branch filter and independent
128 MiB chunks, one stream per chunk. The dictionary matches the chunk size;
literal context follows 4-byte alignment (`lc=0, lp=2`). Larger chunks improve
compression and reduce the number of parallel tasks during initial unpacking.
Compression requires xz 5.4 or newer, found through `XZ`, PATH, or Git for Windows.
Compressed chunks are cached in `build/native-xz` by the library's SHA-256 and
compression profile. On first launch, the small
`lib/arm64-v8a/libvoidxz.so` (`android/unpack/unpack.c`, using XZ Embedded from
`reference/xz-embedded`) unpacks the selected library in parallel directly into
`files/native/lib*.so`. `NativeLibrary.java` then verifies its SHA-256 stamp and
loads it. A development copy in `files/lib*.so` uploaded with `--push-lib` still
takes precedence.

## Android 0.4-dev

The canonical project folder is `the_void`; the former `pc_decomp_void` working
copy is consolidated here. Its Git metadata is retained under
`.git/legacy-pc-decomp-void`, and its published APK and original D3DX input are
preserved. Current audited sources take precedence over the older publication.

Tension now obtains `bin/win32/Game.exe` and `bin/win32/GameModule.dll` from the
original Polish 2008 distribution during first preparation. Keep the complete
`bin/win32` folder when importing the game. The installer checks each file's
size and SHA-256 before installing it and reports missing or different originals.
Previously installed valid private images can be reused. These two original
files are omitted from the APK. At 0.4-dev the shared D3DX compiler image was bundled
once; r6 excludes it and uses the offline shader library. Other rebased images
remain bundled. The 2009 GameModule image remains necessary for
running German game data with the supported English/Russian executable build.

This version also includes the lessons-audit fixes for both editions: correct
FSINCOS result order, bounded driver program caches, overflow-safe buffer locks,
validated guest virtual-memory ranges, correct EVENT query flush/error handling,
and the verified archive-import and loose replacement-file protections.

The Void 2009 now groups developer commands into eight localized, alphabetically
sorted categories, with manual command entry last. Its Android runtime also
implements checked 94/108-byte x87 FNSAVE/FRSTOR images instead of ignoring those
instructions, preserving the control/status words and exact integer shadows.
The arithmetic model remains double precision with integer shadows; full 80-bit
arithmetic and historical instruction/data pointers are not implemented.
These two changes are not enabled for Tension. See `TECHDEBT-2008.md` for the open
transfers and the remaining limits of device acceptance.

After source cleanup, restore the verified packaging VFS inputs from the retained
original ZIPs if `build/lessons-audit-2026-11-05/input-data` has no VFS files:

```powershell
python -B build/lessons-audit-2026-11-05/restore_inputs.py
python -B tools/build_android.py --shared --jobs 4
python -B tools/build_android.py --shared --jobs 4 --release tension
python -B tools/build_game_apk.py --skip-native --no-publish
python -B tests/test_apk_package.py --no-publish
```

The restoration helper, its four `actions.xml` inputs, VFS indices, generated C,
shader answers/recipes and PGO inputs are retained. Restoration verifies ZIP CRC,
container size and every indexed LP2C entry; it needs about 20 GB of temporary space.
Run it only when the derived VFS files have been removed. Rebuilding does not
publish unless `--no-publish` is omitted.

## Android 0.3.2-dev

These changes are included in **0.3.2-dev** (`versionCode=6`), built on
2026-11-01 with the existing signing key.

Tension's black screen when New Game hands control to the player was caused by
the camera patch reading the wrong script global: `g35` is Tension's colour
cache, while its camera FOV is `g34`. The resulting zero FOV produced NaN in
the camera projection. The patch now resolves the field from each release's
original `getCameraFOV` method. The ordinary New Game route through Tak to the
first 3D scene, movement and turning, Foggy Roots (`/go 3`) and Fort (`/go 14`)
were checked on Honor LLD-L31, Android 9, Mali-T830, with all 8298 Tension DXT
textures converted to ASTC. The installed APK also completed the full preface
without skipping dialogue and accepted touch turning, movement, jumping and
body entry/return. The same APK loaded the garden and Fort scenes.

All remaining transfers in [TECHDEBT-2008.md](TECHDEBT-2008.md) are implemented.
Tension's own pregenerator collected all 115 stock effects. The common answer
pack now contains 114,635 pregenerated responses, including independently
compiled requests with the actual rendering flags. Expected Windows SM3
compiler rejections are retained as errors; no unexpected compiler errors or
cache conflicts were found. All 15,953 unique GPU stages passed translation
through the production MojoShader path. The common GL warmup set contains 530
recipes. Collector requests and thread state are isolated from ordinary
rendering and its negative cache. New effects can still require GL compilation.

Tension now uses native Theora reconstruction and loop filtering, release
specific x87/hot-code transformations, and its own PGO profile. On-device
Theora comparison covered 8,847,361 reconstructed fragments and 15,361 filter
calls with no pixel differences. CPU differential checks covered 181,276
Tension cases and 214,922 cases for 2009. The local profile
`build/pgo/tension.profdata` was collected from the menu, Sister, garden and
mine routes; the builder keeps it separate from the 2009 profile. A matched
performance comparison with PGO disabled has not been performed.

The native target now matches Android API 26, including emulated TLS. Optional
AAudio attributes introduced in API 28 are resolved at runtime, and anisotropic
filtering follows the active GPU's capabilities. Fragment GLSL preserves
full-precision SM3 operations with `highp`; obsolete `mediump` warm recipes are
skipped while the player's cached files are retained.

Developer commands have localized names and parameter help, including the
original heart range 0–20. Collision boundaries are an ordinary command; the
separate level button was removed from this page while quick Teleport remains
in the menu hold panel. The list, heart help and value picker, quick Teleport
entry, and collision rendering were checked in the installed APK on Honor.
The graphics option is now named “Reflections”; its label was checked in the
installed options screen. Short menu taps now stay pressed through a complete
input-polling frame, so they work at low frame rates. The click regression
covers 136 frame-rate/phase cases, repeat taps, cancellation and stalled frames;
ordinary touch navigation was checked on the Honor. Android Back from the
body now uses its normal Escape action, matching the working on-screen return
button, instead of clicking the generic measured return image.

The reported shadow through Ole's nursery cloth remains unconfirmed. The exact
cloth, alpha material, culling, vertex streams and both shadow modes were
inspected, including hardware D3D9/GLES facing comparisons. The precision fix
above has its own regression evidence; it is not a verified fix for this image.

Mali-G720 and a complete playthrough have not been verified. Full coverage of
the stock effect library does not establish coverage of every playable route.

## Historical Windows x86 bring-up

The sections below document the earlier Windows x86 stages and their validation
limits. They are retained as reproduction instructions; the Android build and
its current release are described above. Detailed experimental notes and the
running work log are kept locally in `research/` and `STATE.md`.

The original development order was to validate Windows x86 completely before
moving to ARM64/Android. The original Steam installation is an immutable input.

The tested game route uses recompiled Game, GameModule, Engine, FS, VFS and Sound,
manual loading and a translated CRT bootstrap. The main menu, settings, loading
the first 3D location, movement and camera were checked. Relaunching opens the
existing journal without an error. A static build of Video, RendererD3D and
NxCharacter was also prepared: nine modules and 66,729 dispatch addresses in total.
It was built and passed actual CRT, export, physics dependency and repeated DLL
loading tests without loading the original Windows game modules.
In an interactive Windows session, this build displayed the intro video,
main menu and Video Options. Audio testing found an incorrect settings-file
selection; the fix, new built-in settings and Debug passed validation.
After unlocking the session, the native Direct3D test created all four test
devices. At that stage, this was not yet a complete static recompilation of the
entire game or an Android port.

Config.exe settings were moved into a candidate `Graphics and audio` page:
display settings, HDR, antialiasing, filtering, texture/lightmap and audio quality,
the original automatic setup, and adapter modes. The pause-menu Debug item is
controlled by `Show debug menu` in the regular settings. Test configurations live
in `build/test-profile/CommonAppData/Ice-pick Lodge/Void`; the original installation
and user saves remain immutable inputs.

Run the candidate with `tools/run_x86.ps1 -NxCharacter`. Offline checks and the
observed game route are recorded separately in the local work log. Subsequent
runs use windowed mode without automatically taking focus. Select the game
window manually for input; the test tool does not change focus.

x87 state now preserves exact 64-bit integers across nested callbacks and thread
switches. The builder creates a verified private runtime copy; the external
`pcrecomp` checkout remains unmodified. FPREM1 and FPU condition propagation
across calls were fixed for the current double-based model and checked against
a native oracle; a complete x87 context has not been implemented. The local
`STATE.md` preserves the current audit conclusions and acceptance limits.
Detailed historical reports were removed by the requested source cleanup;
the underlying tests and original-script inputs remain.

## Rebuild and run the Windows stages

The development environment uses Python 3.13, Visual Studio with x86 C++ tools,
and the Windows SDK. Python library versions are listed in `requirements.txt`;
external recompiler revisions are pinned in `dependencies.json`.

```powershell
tools/fetch_dependencies.ps1
tools/build_x86.ps1 -Sound
tools/run_x86.ps1 -Sound
```

`build_x86.ps1` verifies original hashes, recovers the Steam launcher into a
separate file, lifts x86 code into C and, with `-Sound`, builds
`build/x86/void-x86-sound.exe`. An unresolved jump or unsupported instruction
stops the test with an address and trace.

`run_x86.ps1` runs the game with a test profile in
`build/test-profile/My Games/Void/`. Use this script for gameplay tests: it keeps
existing user save slots outside the test route. External DLLs and resources
are still loaded from the user's own Steam installation.

If the known Config dialogs appear, run this from a second terminal:

```powershell
tools/handle_startup_dialogs.ps1 -Sound
```

The helper verifies the process path, parent, window owner, title and exact text
of the known warning. It accepts the current settings values.

## Accuracy checks

```powershell
tools/test_probe.ps1
python tests/test_first_run.py
tools/test_registry.ps1
tools/handle_startup_dialogs.ps1 -SelfTest
tools/handle_startup_dialogs.ps1 -GameModule -SelfTest
```

The first test translates the actual Engine.dll function at `0x10029CB0`, runs
the original instructions on x86 and compares the C result against an independent
Unicorn oracle: 2,141 nonzero inputs, with registers, flags and touched stack
slots checked. `test_first_run.py` compares the exact generated predicate with
the original in 30 Win32-response scenarios. The actual registry oracle explains
the separate compatibility read for the existing user's `FirstRun` value.

An initial ARM64 leaf test is available through
`tools/test_probe.ps1 -Android -Serial <serial>`. During this historical stage,
further Android work was deferred until x86 was complete. The diagnostic APK
`org.thevoid.portprobe` tests input; it does not contain the game engine.

## GameModule with a translated bootstrap

The GameModule experiment builds separately without replacing the validated launcher:

```powershell
tools/build_x86.ps1 -GameModule
tools/run_x86.ps1 -GameModule
```

If Config appears during this stage, run
`tools/handle_startup_dialogs.ps1 -GameModule` from a second terminal. The helper
accepts dialogs only from the direct child Config process of the exact
`build/x86/void-x86-gamemodule.exe` executable.

The generator uses the tracked `config/GameModule.functions.json`. Local IDA
exports are not required to rebuild. The catalog content hash is checked
identically with LF and CRLF; repeat this check with
`python tests/test_gamemodule_catalog.py`.

This stage manually maps `GameModule.dll` at `0x10000000`; the original Windows
DLL bootstrap is not called. The complete PE entry, CRT constructors and process
attach/detach run as generated C. An independent audit of the live process
confirmed NX on all 817 image pages and the absence of the original GameModule
from the Windows module list. Engine and Renderer remained original executable
DLLs in that same check.

A headless test of complete CRT attach/detach, exports and module APIs passed
with exit code 0. After building, repeat it without calling Game ENTRY:

```powershell
& build/x86/void-x86-gamemodule.exe (Resolve-Path generated/input/Game.exe).Path 'C:\Program Files (x86)\Steam\steamapps\common\The Void\bin\win32' --self-test
```

Manual testing covered the menu, settings/Esc, loading the first Sister location,
camera, forward/sideways movement and normal shutdown with exit code 0 and one
lifted detach. Hashes of all 22 original user saves stayed unchanged.
Drawing, interaction and save/load routes had not yet been checked at this stage.
Lost published flags between guest threads were fixed with a project TLS overlay;
a deterministic check and a full rebuild with the gameplay route passed.
Bootstrap validation and this fix do not establish the complete callback/thread/ABI
contract. Current conclusions and limits are retained in `STATE.md`; the
historical bootstrap report was removed during source cleanup.
Check jump-table fixes with `python tests/test_lift_graph.py`.
`python tests/test_memmove.py` compares scalar memory copying with the original
x86 instructions in 7,200 scenarios; this check does not cover the SSE path.
`tools/test_native32_flags.ps1 -Project` checks flag restoration between two guest
threads. The original vendor configuration without `-Project` retains a
reproducible failure as the control for the fix.

## Engine and filesystems

Build and run the separate stage without static Sound as follows:

```powershell
tools/build_x86.ps1 -Filesystems
tools/run_x86.ps1 -Filesystems
```

`-Filesystems` includes Engine and GameModule. Use
`tools/handle_startup_dialogs.ps1 -Filesystems` for the known Config dialogs.
Engine is also available separately through `-Engine`; each stage has its own
executable.

Engine, FS and VFS use verified separate PE copies at `0x11000000`, `0x12000000`
and `0x13000000`; the original DLLs are not modified. The complete CRT runs during
actual LoadLibrary calls. FS/VFS support unloading and reloading: after detach
completes and the CRT counter reaches zero, the full image with bound imports is
restored, then PE entry runs again. This is needed for an ordinary attempt to
open a missing Cache.vfs. Two headless cycles of each DLL passed.

An independent process audit confirmed RW/NX on all 1,377 pages of the five images
and the absence of the original Game/GM/Engine/FS/VFS from the Windows module list.
C++ catch execution and cold continuations preserve the original owners of guest
frames. The optimized MSVC signed-predicate bug that created a read-only journal
was fixed in the project lifter without modifying the vendor dependency.

```powershell
python tests/test_eh_closure.py
python tools/test_engine_raise.py
python tests/test_logical_sign.py
python tools/test_engine_rebase.py
python tools/test_filesystem_inputs.py
```

Gameplay validation at this stage remained limited to the initial location.
Drawing, the map, save/load and the complete route through nine recompiled
modules still required verification.

## Sound and faster New Game loading

Use `-Sound` for this historical gameplay test: it includes the five preceding
modules and 1,889 Sound functions, for a total of 36,230 dispatch entries.
The original game's Vorbis read adapter ignores `nmemb`: a request for 8,500 bytes
reads one byte. The project helper reads `size * nmemb`, returns the number of
complete elements, and checks overflow, the byte count and stack cleanup.
The generator replaces only the verified function body; original DLLs and
resources are not modified.

The historical measurements were summarized in `STATE.md` before their local
reports were removed during source cleanup. No new performance gain is claimed.
Run the fix checks with:

```powershell
python tests/test_sound_bulk_read.py
python tests/test_sound_bulk_generator.py
python tests/test_vorbis_callback_pcm.py
python tests/test_thread_api_shims.py
```

`-Media` also includes Video. The earlier constructor crash was fixed:
overlapping REP MOVSD must read and write elements in order. All 36 comparisons
of the actual constructor with the original and 3,868 general REP scenarios
passed; video playback in that updated build had not yet been checked.
`-Renderer` adds RendererD3D, and `-NxCharacter` includes the complete chain of
nine modules. Use `-Sound` to repeat the already validated game route.

## Local research and source materials

Required local inputs remain excluded from Git:

- `research/vfs-index*.json`: language-specific container indices.
- `research/ida`: original/recovered images, catalogs and unique IDA analysis.
- `research/binary-manifest.json` and other retained JSON catalogs: source identities
  and generation inputs, including RendererD3D cataloging.
- `research/pgo`: retained profiles, their identities and authored QA fixtures.
- `research/publication-policy-0.1.py`: the former workspace's source-publication
  policy, retained as historical tooling rather than the current APK gate.

Current decisions and limits are in `STATE.md`. Old diagnostic reports, logs,
screenshots and generated test products were removed by explicit source cleanup.
Historical hashes identify results of their recorded builds, not available artifacts.

Original binaries, IDA databases, generated game C, builds and assets are excluded
from Git. The external `pcrecomp` dependency is used under MIT with its license
preserved in the checkout. Code from the NFS Android fork under a closed license
is used only as analysis material.

The port's own code and documentation are GPL-3.0-or-later; see [LICENSE](LICENSE).
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) preserves upstream licenses and
attribution. This license does not cover original game code or resources.
