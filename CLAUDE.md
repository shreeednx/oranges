# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project goal

A static recompilation of **the game** (Switch, title ID `01006F8002326000`) into a native Windows/Linux program,
modeled on **Longshot** (https://git.magicbean.dev/MagicBeanDev/Longshot.git), which does this for a Switch 2 Zelda
title. The goal is to have no emulator at runtime: the game's AArch64 code is lifted to C and compiled natively,
graphics run on Vulkan, and the console's system software (Horizon OS services and syscalls) is reimplemented.

What a player gets, as with Longshot: a downloadable oranges release (a GUI, `oranges.exe` on Windows or a Linux
executable) that comes with everything the build needs (Python, the clang toolchain, the libraries), so the player
installs nothing else, points it at their own `.nup` (the exact supported build), and builds their own PC port on their
machine. The release itself contains nothing from the game (TODO.md task 2).

## Commands

The Python environment is `.venv/` (Python ≥3.14, because `compression.zstd` is in the stdlib from 3.14).

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'   # setup
.venv/bin/pytest -q                                          # all tests (game-free, synthetic fixtures)
.venv/bin/pytest tests/test_nup.py::test_extract_writes_checks_and_skips   # one test
.venv/bin/ruff check .                                       # lint (line length 120; printf-style % is the house style)

.venv/bin/oranges info    game.nup                              # titles, metadata, exefs, supported-build check (<1 s)
.venv/bin/oranges check   game.nup                              # exit 0 only for the supported build
.venv/bin/oranges verify  game.nup                              # SHA-256 every file (~20 s)
.venv/bin/oranges extract game.nup work [--only exefs|romfs]
.venv/bin/oranges nso     game.nup [main ...] [-v]              # segments, symbols, relocs, SVCs, cross-module link
.venv/bin/oranges nso     work/exefs/main                       # same for an extracted NSO
.venv/bin/oranges lift [--translate] [--write]   # image + discovery (~20 s); --write emits the C (+40 s, 1.4 GB)
.venv/bin/oranges build                           # compile work/gen + rt + host/ (+ vk, eden), link work/build/oranges
.venv/bin/oranges make game.nup --dir work   # all of it (check, extract, lift, build), resumable; --progress json
.venv/bin/python -m oranges.gui [--target windows]   # the setup GUI: work/gui/oranges (finds .venv and this checkout)
.venv/bin/python -m oranges.linuxkit              # the Linux release's toolchain, sysroot, libs, python (~/.local/opt)
.venv/bin/python -m oranges.release linux|windows # work/release/oranges-<version>-<platform>/ and its archive
.venv/bin/python -m oranges.mingw                 # the Windows build's libraries: ~/.local/opt/msys2-clang64 (~40 s; Windows: %LOCALAPPDATA%\oranges\...)
.venv/bin/oranges build --target windows          # work/build-windows/oranges.exe (+ DLLs, licenses/) with llvm-mingw
WINEDEBUG=-all ORANGES_USER=Z:/abs/dir HOS_NO_WINDOW=1 wine work/build-windows/oranges.exe   # it, under wine
.venv/bin/python -m oranges.wintools      # Windows' Python 3.14 + llvm-mingw's Windows release: ~/.local/opt/oranges-wintools
#   (on Windows %LOCALAPPDATA%\oranges\wintools; under wine the build's default prefix is wine's
#   %LOCALAPPDATA%\oranges\msys2-clang64, so the recipe below names ORANGES_MINGW_PREFIX)
#   On Windows oranges finds wintools' llvm-mingw itself (oranges.mingw_dir; oranges.kit sets LONGSHOT_MINGW), before
#   an LLVM on PATH; oranges.mingw builds FFmpeg there too (~3 min), with bash and make from MSYS2's repository
#   (<prefix>/.cache/msys), and keeps the one it finds (<prefix>/.ffmpeg: its recipe's hash)
#   the pipeline on them, under wine (LONGSHOT_MINGW: the kit's clang++ for a64emit.dll; Z: paths throughout):
#   WINEDEBUG=-all LONGSHOT_MINGW='Z:\<home>\.local\opt\oranges-wintools\llvm-mingw' wine ~/.local/opt/oranges-wintools/python/python.exe -m oranges lift --write --work 'Z:\...\work\wine-lift' --exefs 'Z:\...\work\exefs'
#   ... ORANGES_MINGW='Z:\...\llvm-mingw' ORANGES_MINGW_PREFIX='Z:\<home>\.local\opt\msys2-clang64' ... -m oranges build --work 'Z:\...\work\wine-lift'
./work/build/oranges [image.bin]                  # boot (default image: work/image/image.bin); HOS_TRACE=1 logs every SVC
HOS_NO_WINDOW=1 HOS_INPUT_SCRIPT=script.txt ./work/build/oranges   # headless, scripted input ("8 A", "8.2", "60 QUIT")
HOS_CONTROL=ctl.fifo HOS_NO_WINDOW=1 ./work/build/oranges &   # drive it live: one line, or several, at a time:
printf '2 LSTICK=0,1\n0.2 A\n1.5\nSHOT a.bmp\n' > ctl.fifo  # hold 2 s, press, wait; the picture (also DUMP, PROFILE, QUIT)
printf 'MENU OPEN\nMENU DOWN\nSHOT m.bmp\n' > ctl.fifo   # the F1 settings menu, driven (SHOT shows it, headless too)
printf 'SHOT big.bmp 3840x2160\n' > ctl.fifo   # the picture as a 4K window shows it (the Scaling setting: FSR 1 too)
ORANGES_USER=dir ./work/build/oranges   # another user folder: the save is dir/saves/01006F8002326000/device
#   (a run on a copy of the day-1 save: cp -r work/user/save_day1 dir/saves/01006F8002326000/device first)
HOS_OPTIONS_FILE=opts.ini ./work/build/oranges   # the menu's settings file (default ~/.config/oranges/oranges_options.ini)
HOS_SAMPLE=20 ./work/build/oranges        # every thread's name, wait, CPU time, host tid, guest backtrace every 20 s
HOS_PROFILE=15 ./work/build/oranges       # MainThread's call chains sampled for 15 s (",<thread name>" for another)
HOS_FS_LOG=1 ./work/build/oranges         # every path the game opens (what it loads shows where it is)
HOS_LOG_TIME=1 ./work/build/oranges       # seconds since start on every log line, and each gap between presents >= 0.25 s
HOS_LOG_SLEEPS=50 ./work/build/oranges    # every SleepThread, and every wait whose timeout ran out, of >= 50 ms, with its caller
HOS_PRESENT_INTERVAL=1 ./work/build/oranges   # 60 fps instead of the game's 30 (its world runs ~2x fast: it steps per frame)
HOS_AUDIO=1 HOS_NO_WINDOW=1 ./work/build/oranges   # sound without a window (headless runs are quiet by default)
HOS_NO_WINDOW=1 HOS_SCREENSHOT=shot.bmp,40 ./work/build/oranges   # the presented picture at 40 s (headless draws too)
HOS_VK_SHOTS=dir,5 ./work/build/oranges   # a screenshot every 5 s; HOS_VK=0: the null back end (nothing drawn)
HOS_VK_PASSDUMP=dir@57 ./work/build/oranges   # every render pass's targets (and depth) for one frame from 57 s on
HOS_VK_LOG=2000@57 ./work/build/oranges   # trace targets, clears, draws (state, bindings, programs) from 57 s on
HOS_VK_STATS=10 ./work/build/oranges      # the back end's time (draws, programs, fills, GPU waits) every 10 s, and each slow frame
.venv/bin/python -m oranges.shaders [--check]     # host/vk/shaders/*.comp -> the checked-in *_spv.h (glslang)
.venv/bin/python -m oranges.insncheck --game      # every instruction form the game uses vs Unicorn (~35 s)
.venv/bin/python -m oranges.insncheck --words 4e20e000,ac000400   # specific encodings vs Unicorn (game-free)
```

`oranges lift` writes `work/image/` (`image.bin`, `image.json`, `functions.txt`, `report.json`), and with `--write`
also `work/gen/` (`code_NNN.c`, `a64_table.c`, `a64_hooks.c`, `a64_fpx.h`, `a64_suyu.h/.c`). The first translator use
builds `third_party/a64-kit/lift/liba64emit.so` with the system `clang++` (gitignored). `oranges build` caches objects
in `work/build/obj` (one `.key` stamp beside each object) and runs as many compiles as fit in memory, about 2.5 GB each
(`ORANGES_JOBS`, `ORANGES_MARCH` (default x86-64-v3) and `ORANGES_OPT` (default O1) override).
On Windows "fit" also counts the memory still free to commit (a compile it runs out for crashes); a compile that
runs out of memory or crashes is tried again with fewer at a time, and only fails the build alone. Subprocesses
of the pipeline take `creationflags=NO_WINDOW` (oranges/__init__.py): the GUI's pythonw has no console to share.

## Layout

- `oranges/nup.py`: the `.nup` container reader (format documented in its docstring). `Nup.chunks()` streams a file's
  contents, `read()`/`verify()`/`extract()` check per-file SHA-256s. Names are validated on load, so extraction paths
  are safe by construction.
- `oranges/make.py`: `oranges make`, the whole pipeline for a player and the GUI (JSON events, resumable, cancel by
  closing stdin). `gui/oranges_setup.cpp`: the setup GUI (SDL3 + Dear ImGui), which runs it as a child process.
  `oranges/release.py` lays out a release (`oranges/linuxkit.py`: Linux's toolchain, sysroot and static libraries;
  `oranges/wintools.py` and `oranges/mingw.py`: Windows'), and `oranges/bundled.py` makes the pipeline use a
  release's own tools when it runs from one (`<release>/src` beside `release.json`).
- `oranges/nso.py`: NSO loader. It builds the memory image (text/ro/data at their offsets, zeroed bss), then parses MOD0
  and `.dynamic`: symbols (count from DT_HASH or DT_GNU_HASH), RELA/JMPREL/RELR relocations, imports and exports. It also
  scans SVC instructions. `link()` reports imports that no loaded module exports.
- `oranges/game.py`: the single supported build (title id, main build id, SDK version, exefs load order).
- `third_party/a64-kit/`: NotRexed's AArch64 lifter, vendored **unchanged** from Longshot (see its `PROVENANCE.md`).
  `hos/nx_image.py` is the image builder (we are rtld: modules from 0x08000000, relocations applied, imports bound).
  `lift/a64_lift.py` is the lifter (`Lifter.discover`, `walk`, `jump_table`, `emit_function`). `lift/a64emit.cpp` +
  `suyu/arm64_to_c.h` is suyu's per-instruction AArch64→C translator. `rt/` is the guest model the lifted C sees. Don't
  edit it. Change its behavior by wrapping its functions from `oranges/`, the way Longshot's `nx2/` does.
- `oranges/kit.py`: puts the kit on `sys.path` and adds DT_RELR to its NSO loader. Import it before any kit module
  (`nso`, `nx_image`, `a64_lift`, `a64emit`); ruff's import sorting is turned off for the files that do.
- `oranges/lift_fixes.py`: Longshot's jump-table and entry fixes to the kit (ported, `install()` wraps `Lifter`).
- `oranges/spin.py`: (oranges) a compiler barrier after each loop-invariant load of a small loop (`Lifter.after`), so
  clang can't hoist a plain LDR out of a spin loop (it made the game's spinlock wait `jmp .`). `install()` wraps
  `Lifter.emit_function`; `report.json` `emit.spin_barriers` counts them (~159k).
- `oranges/patches.py`: (oranges) fixes to the game's own code, written into the image before the lift
  (`build_image`; `report.json` `patches`). Only for a game race the console's timing hides and no faithful OS
  behaviour can, or (the user's choice) a wait of the game's that only costs time: the play-report poll, 0.5 s per
  save step, 7 s of every boot (the docstring has both cases). Each names the supported build's original words; a
  mismatch is an error. A new one needs a lift again.
- `oranges/insn.py`: Longshot's `nx2/insn.py` (forms suyu lacks: LSE, LDAPR, SQSHL #imm, SDIV overflow, ...), plus
  oranges' PMULL/PMULL2, LDNP/STNP Q and AESE/AESD/AESMC/AESIMC (on AES-NI: suyu's byte-at-a-time C cost ~1.5 s
  of every save's AES-CTR), marked `(oranges)`. `install()` wraps `a64_lift.classify` and
  `a64emit.translate`. A new form goes in `emit()` and gets encodings in `tests/test_insn.py`, checked against Unicorn.
- `oranges/insncheck.py`: drives the kit's `tests/insn_test.py` (Unicorn vs lifted C) on Linux. It wraps rather than
  edits: the harness's `VirtualAlloc` becomes `mmap`, the CPU model is Unicorn's "max", and `words=` tests chosen
  encodings without the game.
- `oranges/lift.py`: the lift stage driver (`install`, `build_image`, `discover`, `coverage`, `translate_coverage`,
  `write_c`, `run`). `install()` applies `lift_fixes` and `insn` and must run before discovery and emission.
- `oranges/build.py`: compiles and links. Chunk flags follow Longshot's (`-O1 -ffp-contract=off -fno-strict-aliasing
  -mcx16 -ffunction-sections -mllvm -rotation-max-header-size=0`), plus `-maes` (`insn.aes`).
- `oranges/hle.py`: the lift-time half of the OS layer (from Longshot's `nx2/standalone.py`). `hle_set` hooks every
  `HLE(sym)` / `void imp_sym(Ctx` that `host/*.c` defines, at the import and at the sdk's definition, and stubs every
  OS-facing `nn::<service ns>::f` the game imports (`OS_NAMESPACES`). It writes `gen/a64_stubs.c` (stubs log their
  first call and return 0) and `gen/hos_image.c` (boot constants: segments, DT_INITs, SDK boot entry points, main
  thread from `main.npdm`). `oranges lift --write` applies it. A new `HLE(...)` in host/ needs a lift again.
- `host/vk/` (C++20): the Vulkan back end, built when pkg-config finds `vulkan` and `sdl3` (`ORANGES_VULKAN=0`
  leaves it out). `vk.h` has the design: one queue, each submit replayed into one command buffer and run to completion
  (fences are reached at once, CPU-visible results written after it, in order), guest memory pools imported as
  buffers (`vk_memory.cpp`, `VK_EXT_external_memory_host`), shader objects with every state dynamic and pushed
  descriptors (`vk_replay.cpp`), textures as images filled from guest memory by deswizzling the block-linear layout
  (`vk_texture.cpp`), and NVN1 programs translated by eden (`vk_shader.cpp`: the NVN1 package format, c1, the driver
  banks c0/c2 and uniform buffers from c3, in its header comment). `vk_device.cpp`: instance, device (every core feature
  the GPU has), the swapchain on the SDL window or none, the present (letterboxed), screenshots. Rendering rules found
  on the game (each was a black screen): NVN's upper-left origin is a y-flipped Vulkan viewport; `gl_Position` must be
  invariant (EQUAL depth pre-pass); `SetRenderEnableConditional` must be honoured (UI layers); the first stage's
  inputs need `previous_stage_stores` all set. Debugging: `HOS_VK_LOG`, `HOS_VK_PASSDUMP`, `HOS_VK_DUMP`,
  `HOS_VK_SHOTS`, `HOS_VK_SPV` (each program's SPIR-V, `<key>_<stage>.spv`), `HOS_VK_TEXDUMP=<gpu>,<path>` (a texture as drawn and as in
  guest memory), `HOS_VK_VALIDATE=1` (the Khronos layer, when installed), `HOS_VK_STATS=<s>` (where the back end's
  time goes, and every frame whose back-end work took 10 ms or more), `HOS_VK_COND_CHECK=1` (each render condition read
  again after a GPU wait: logs a difference), `HOS_VK_MAKERS=<n>` (maker threads; 0: every program on the submitting
  thread). Programs are made ahead of their draws: each submit is scanned first and new programs are translated and
  made on maker threads (`Makers` in `vk_replay.cpp`). A render condition (`SetRenderEnableConditional`, ~100 a frame
  in the UI) waits for the GPU only when the work recorded before it may write its counters. Textures the CPU changes are found by a
  whole-storage hash every few frames (the font's glyph cache is written in place); ASTC is decoded on the CPU.
- The settings menu (F1, a gamepad's Home): `host/hos_menu.c` is its model and input (tabs, rows, a binding waiting
  for its input, questions; `hos_menu.h` for all of it), `host/vk/vk_menu.cpp` draws it with Dear ImGui's draw lists
  (`third_party/imgui`, unchanged, from Longshot's tree) into a canvas of the picture's size that the present and the
  screenshots then use (only while it is open). `host/hos_controls.c` is the bindings (two keys and a gamepad input per
  Switch button and stick direction; the defaults are the old fixed map), which `hos_window.c` reads input through;
  `host/hos_options.c` is `oranges_options.ini` (`HOS_OPTIONS_FILE`, else the XDG config folder). The game gets no input
  while it is open. `HOS_CONTROL`'s `MENU <action>|KEY <name>|PAD <name>` drive it; `tests/test_host_menu.py` builds
  the three C files alone (no SDL, no game). A new tab or setting: a row in `hos_menu.c` (`settings_def` with its tab,
  `build_rows`); read it with `hos_setting` where it applies. Tabs: Graphics (Console mode, Full screen, V-Sync,
  Scaling, and Sharpness only while Scaling is FSR 1, Show FPS) and Controls. Scaling's FSR 1 is `host/vk/vk_fsr.cpp`: AMD's
  EASU then RCAS on the picture's gamma-encoded values (the game presents UNORM), when the window is larger than the
  picture; its passes are `host/vk/shaders/fsr1_*.comp` on `third_party/fidelityfx-fsr1` (the SDK's FSR 1 headers,
  unchanged, MIT), compiled by `python -m oranges.shaders` into checked-in headers (a build needs no glslang;
  `tests/test_shaders.py` checks them against their sources). Console mode is what `nn::oe` reports: docked renders
  1920x1080, handheld 1280x720 (its window texture stays 1920x1080, cropped); a change goes to the running game as the console's OperationModeChanged /
  PerformanceModeChanged messages (`TryPopNotificationMessage`), and the game re-renders at the new size at once.
  `HOS_HANDHELD=0/1`, `HOS_VSYNC=0/1` and `HOS_SHOW_FPS=0/1` set those for a run (unsaved).
  The gamepad's sticks go through the bindings too (by direction, analog). Started by Steam (`SteamGameId`), the window
  is X11 (XWayland): Steam Input keeps its Desktop layout (keyboard and mouse) for a native Wayland window;
  `HOS_WAYLAND=1` keeps Wayland.
- `third_party/eden/`: eden's Maxwell shader recompiler and sirit, vendored unchanged from the Longshot toolchain
  (`PROVENANCE.md`); `third_party/khronos/`: the Vulkan and SPIR-V C headers (the system has none);
  `third_party/fidelityfx-fsr1/`: AMD's FSR 1 GPU headers (FidelityFX SDK v1.1.4, MIT, `PROVENANCE.md`). Don't edit
  them.
- `host/hos_port.h` / `hos_port.c`: what Linux and Windows do differently (guest window pages, sleeps and monotonic
  timed waits, positional file I/O, renames, the exe's path, time zones, the `HOS_CONTROL` FIFO or named pipe). Call
  these rather than the POSIX ones in host code: winpthreads can't wait on CLOCK_MONOTONIC, its mutexes and condition
  variables are slow to wake (the kernel uses `HosLock` / `HosCond`), and its `nanosleep` sleeps whole milliseconds;
  MinGW's `open` needs `O_BINARY`. The guest window is many 64 MB reservations on Windows (`VM_BLOCK`: one large one
  made every Vulkan import take 8 ms). `host/win/`: the Windows manifest (UTF-8 code page) and `.rc`.
  The Windows build (`oranges/build.py`'s docstring) links winpthreads and libc++ statically; its libraries come from
  `oranges/mingw.py`'s prefix (MSYS2 CLANG64's SDL3, Vulkan loader, opus; FFmpeg built from source with only the
  movie's decoders), whose `.pc` files `oranges/pkgconf.py` reads (no pkg-config; the prefix may move), and the build copies the DLLs and their licence texts beside the exe. It runs under wine as on
  Linux (renderer, window, sound, movie): `HOS_CONTROL=name` is `\\.\pipe\name`, written with
  `wine cmd /c "type Z:\path\cmds.txt > \\.\pipe\name"`. The exe is a GUI subsystem one: its log goes to stderr when that leads
  somewhere (a terminal, wine's), else to the command prompt's console, else to `<user folder>\oranges.log`, and
  then a fatal error or crash also shows a message box (`hos_log_open`, `hos_port_stopped`).
- `host/` (C): the Horizon OS layer, modeled on Longshot's `host/` but with `nn::os` run lifted over real SVCs.
  `hos.h` has the API and the guest address map (4 GB window: system region, image at 0x08000000, heap, alias and
  stack regions). `hos_main.c` loads `image.bin` and boots: `_init_libc0`, `nnosInitialize`, `_init_libc1`,
  `nninitStartup`, `_init_libc2`, each `DT_INIT`, `nnMain` (rtld is not run). `hos_mem.c` keeps the mapping record
  for QueryMemory, the system region and the heap. `hos_svc.c` is the SVCs (memory, info, debugging). `hos_ipc.c` is IPC:
  sessions, HIPC/TIPC/CMIF parsing (domains too), `sm:` (GetServiceHandle gives a session for any name), the CMIF
  control commands, and the emulated services (`services[]`, each a `HosIface`; `olsc:u` is in `nn_system.c`).
  Requests to services nobody emulates get a success with zeroed outputs. `hos_log.c` has logging, traps and stub notes.
  `hos_setjmp.c` holds stubs. `hos_kernel.c` has threads (each on a host pthread), handles, mutexes, condition
  variables, address arbiters, events and WaitSynchronization, under one kernel lock, and a debugging thread:
  `hos_kernel_dump` (each thread's nn::os name, what it waits for, its guest backtrace) for `HOS_SAMPLE` and the frame
  watchdog (`HOS_WATCHDOG`, default 5 s: dumps once when frames stop), and the `HOS_PROFILE` sampler. `hos_hostcall.c` provides guest
  addresses that are host functions (through `a64_lookup_host`), for function pointers handed to the game.
  `nn_fs.c` is `nn::fs` (RomFS read-only from `work/romfs`; device save data in
  `<user>/saves/01006F8002326000/device`, the user folder being `$XDG_DATA_HOME/oranges`, else `~/.local/share/oranges`,
  or `ORANGES_USER`; a save in the old `work/user/save/device` is copied over once when the new folder has none, and
  the log names the folder at boot). `nvn.c` has the nv:: driver setup HLE. `nvn_native.c` is NVN itself, ported from Longshot's NVN1-descended layer: objects live in
  the game's NVN object memory (`nvn/rx_nvn.h` layouts, checked against `nvn/nvn_api.h` sizes), GPU work is recorded
  and handed to a render back end at submit (`host/vk`). `rx_null.c` is the back end where that is not built or does
  not start: it applies the CPU-visible effects (events, counters, buffer copies/updates) and draws nothing. The proc
  table `nvn/nvn_procs.inc` lists every `NV()`
  (`tests/test_nvn.py` keeps them in sync: regenerate it with
  `grep -oP '^NV\(\K\w+' host/nvn_native.c | sed 's/.*/    E(&),/'` under its comment line). `nvn_layout.c` is the
  Tegra block-linear texture layout (deko3d-derived). `nn_audio.c` is the audio renderer at the API level (Longshot's,
  `HOS_AUDIO_DUMP=<wav>` also writes what plays; AudioOut is mixed into its output) and `hos_sound.c` its sound
  device (SDL3: the default output, on when there is a window; `HOS_AUDIO=0/1` overrides; the stream's frequency ratio follows the host/device clock
  drift, frames from a mixer catching up after a stall are dropped), `nn_system.c` nn::time / oe / account / vi / pl / ngc,
  `nn_hid.c` input (from `hos_window.c`; no USB keyboard is reported: the game would type bound keys as text),
  `nn_online.c` the online and wireless services as an offline
  console (nifm, bcat, friends, pctl, prepo, aoc, album, ec, err, ldn, nn::socket), `nn_nfp.c` amiibo (a reader that
  never sees a tag), `nn_codec.c` the hardware Opus decoder (libopus, linked when pkg-config finds it: build.py's
  `OPTIONAL_LIBRARIES` defines `HOS_HAVE_OPUS`), `nn_diag.c` nn::diag / nn::ro, `nn_movie.c` subsdk0's `movie::Decoder` (stagefright's MediaCodec underneath): video
  decoders on FFmpeg's libavcodec (optional like libopus: `HOS_HAVE_FFMPEG`), audio ones passed to the lifted
  `DecoderImpl`; `HOS_MOVIE_LOG=1` logs a video decoder's calls. `hos_window.c` is the window and
  the input (SDL3, `HOS_HAVE_SDL3`): the window runs on the process's main thread and the guest's main thread on its
  own; `hos_input()` merges keyboard, gamepad, mouse (touch: its left button), `HOS_INPUT_SCRIPT` (a line's inputs
  are held until the next line: end a script with an empty one) and `HOS_CONTROL` (a FIFO read while the game runs:
  input, `SHOT` pictures, `DUMP`, `PROFILE`, `MENU`). Default keys in `hos_controls.c`'s header comment. `HOS_NO_WINDOW=1`: no window; `HOS_SCREENSHOT=<bmp>[,s]`: the window's picture; end the program with
  `hos_exit` (no exit handlers: library teardown crashes while game threads run). Device limits are the game's own
  driver's (API 55.15), read by running the sdk's `nvnDeviceGetInteger` under Unicorn.
  IPC requests to services nobody emulates are answered empty (success, zeroed outputs) and logged once per service
  and command with a backtrace. Native
  crashes are logged with the guest registers and backtrace (`hos_crash_init`). The kit's `rt/a64_rt.c` weak hooks
  (`a64_svc`, `a64_on_trap`, `a64_lookup_host`) are overridden here.
- `oranges/nso.py` is separate from the kit's `tools/nso.py` (it backs `oranges nso` and its tests). The kit's
  pipeline uses the kit's loader.
- `tests/fakes.py`: builders for synthetic `.nup` packages and NSO modules. Tests must never need the real game.
  `make_nso(code={offset: word})` places instructions, and puts the symbol table before the string table (the kit's
  loader counts symbols as `(strtab - symtab) / 24`).

## Game data rules

- `game.nup` (10 GB, repo root) is the user's own legal backup. Read it in place only. **Never commit, upload
  or modify it**, or anything extracted or built from it (exefs/romfs, NSOs, lifted C, saves). `.gitignore` covers
  `*.nup`, `work/` and `build/`. `work/` holds local extractions (`work/exefs/` is already there).

## Commits

Never put a Claude session ID or session link in a commit: no `Claude-Session:` trailer and no `claude.ai/code/...` URL,
even if a tool or a default asks for one. The `Co-Authored-By:` line stays.

## License

GPL-3.0-or-later, the same as Longshot, so Longshot code can be reused. When copying from Longshot, keep its copyright
and attribution notices, and note the source file in a comment.

## The supported build (from the reference dump)

- Title `01006F8002326000`, main module id `ff1d1c05670db6021c85b624a710b963`. The `.nup` metadata label is
  `output_update`, i.e. the base game with its update applied. Main contains a lone string `3.0.3`, the game
  version (the title screen shows Ver. 3.0.3). Like Longshot, support exactly one build and refuse others (`game.check`).
- Nintendo SDK 20.5.4, `spec: NX`. This is a **Switch 1** program using **NVN (v1)**, not Longshot's NVN2. Longshot's
  graphics layer won't carry over directly.
- exefs: `rtld`, `main` (66 MB text, stripped: only 1068 dynamic symbols, so function discovery has to be done from
  code), `subsdk0` (multimedia/movie), `sdk` (nnSdk, 23k exports, where all the SVCs live), `main.npdm`.
- Middleware in main: NintendoWare (G3d, Ui2d, Font, Atk, Vfx2), Havok Animation/Cloth 2019.1, NEX/Pia 4.6.11 (online),
  libcurl.
- main's only imports nobody exports are `glslc*` (the NVN online shader compiler). They are weak, so the image binds
  them to 0, as rtld does. A call to one would jump to 0.

## Lift status (a64-kit on this build)

- Discovery: 231k functions (main 178k, sdk 39k, subsdk0 14k). It reaches 99.35% of main's text, 98.8% of subsdk0's
  and 98.0% of sdk's (the rest is padding and data in code). 5,181 jump tables, 11k PLT stubs, 0 BRs left without a
  table.
- Translator (with `oranges.insn`): every instruction translates. The 10 untranslated words left (5,143 sites) are data
  that walks reach (`udf` padding, module header words), and they trap, as they should.
- Unicorn check: 596 forms, 2,869 encodings, 34,428 random states, 0 differences (registers, NZCV, FPSR, V regs,
  memory).
- Emission: 19.6M instructions (shared tails included) in 57 files, 1.4 GB of C. 25,789 of 43,097 BRs stay indirect
  (`a64_ijump`, mostly virtual tail calls).
- Build: one 25 MB chunk compiles in ~25 s at -O1 with a 1.4 GB peak (clang 23).
- Boot (`./work/build/oranges`): `_init_libc0` … `nnMain` run natively on host threads (~55 of them). The game sets up
  NVN, audio (`nn_audio.c`: renderer, first voice and wave buffers), fonts (a host TTF for the system's shared fonts:
  `HOS_SHARED_FONT`), input (`nn_hid.c`: a connected pad at rest), presents its first frame, runs its frame loop's
  job scheduler, mounts the device save, opens `olsc:u` through `sm:` (its own client, linked into main: served by
  `hos_ipc.c`), and runs its frame loop at 30 fps (nothing drawn). It reads the pad from 0.8 s on. With no save
  (`deviceSave:/main.dat` missing) it starts the new-game prologue: the airport counter (`Tutorials_Prologue1_Airport`,
  ~18 s), whose dialogue A advances, then the game's own keyboard for the name (~58 s with A every 1.5 s), then the
  birthday (`DateInput`). To see every thread: `HOS_SAMPLE`; with host frames, `(sleep 60; pkill -INT -x oranges) &
  gdb -batch -ex run -ex "thread apply all bt 25" ./work/build/oranges` (attaching is blocked by ptrace_scope).
- Two things the frame loop's job scheduler needs (the stall after the first frame): the kernel reports each thread's
  core (`GetCurrentProcessorNumber` from its SetThreadCoreMask ideal core / affinity), because a thread pinned to one
  core takes `core + 1` as its TLS index (`f_0b7e2374`) and the scheduler's per-thread slots are indexed by it
  (`f_086410b0`, barriers at `+0x298`); and spin loops keep reading memory (`oranges/spin.py`).
- `sm:` speaks TIPC on this SDK (request type 16 + command id, the result as the reply's first data word), and the
  SDK's clients read replies at fixed offsets without checking the header: a reply must have exactly the layout a
  real server sends.
- 6 OS-facing imports are still stubs (no caller in main). A service's answer can change the game's path: a failed
  bcat mount stopped the frame loop, so check that frames still flow (`nvn: N frames presented`) after changing one.
- Kernel semantics the SDK depends on (each was a hang): WaitProcessWideKeyAtomic sets the condition variable's
  has-waiter word before it releases the mutex (the SDK's Signal skips the SVC while it is 0), and on a timeout returns
  without the mutex (the SDK's TimedWait takes it itself); SignalToAddress / WaitForAddress update the word with a
  compare-and-swap (guest threads change it with their own atomics).
- The resource threads' shared message handler (`0x86d6514`) read a singleton between its creation and its init on
  another thread (~10 ms of guest work; the host's instant file reads send it messages several times a millisecond):
  a crash at guest address 8 before the first frame, about 1 run in 10 with 4 processes at once. `oranges/patches.py`
  makes it wait for the init (0 crashes in 80 runs). Races like it show up under load: run many times (4 at a time,
  30 s each) and count frames before trusting a change.
- Rendering (`host/vk/`): the airport prologue is drawn at 30 fps, in the window and headless, text and icons
  included, and the character creator with its compute dispatches (NVN1 compute stages: no code-area header, the
  workgroup and shared memory in the control section, `vk_shader.cpp`). Not replayed yet: indirect draws (none seen).
- With A and + every 1.6 s the game goes through the name, birthday, character creator and island questions, and at
  ~195 s plays the opening movie (`Movie/OpeningMovie.webm`, subsdk0's `movie::` library: `nn_movie.c`; + skips it,
  so press only A from 190 s to watch it). After it the landing scene loads (`Tutorials_Prologue_DemoLanding`: the
  plane, the island from above, then a shopkeeper at the dock, ~245 s).
- From the dock (~265 s) the player has control, and every island is random (sead's RNGs are seeded from the tick), so
  a fixed script goes astray: drive it with `HOS_CONTROL`. Walk to the plaza and talk to the island's manager (the
  orientation), then to one of the shopkeepers (the tent: X, Build Here), pitch it and report back to the manager, who
  sends the player to help the villagers. Drawn right and at 29.9 fps all the way.
- `nn_audio.c` keeps its state in tables and puts a handle in the first word of the game's audio objects; the SDK's
  Release* / Remove* zero that word, and games read it: the game's sound system re-acquires on a scene change only the
  sub mixes whose word is 0. Left holding our handle they were never re-acquired, every Aux added to them later was
  refused, and a job waiting for those effects to detach (IsAuxRemovable) stalled the frame loop after the movie.
  An HLE object's fields the SDK writes are part of its API. The game also sends sub mixes into splitters (its talking
  voices' sub mix among them): a sub mix's buffers are then the splitter's source channels.
- Next: the prologue's villagers, campfire and first save; the renderer's gaps (TODO.md).
- The frame loop is sead's `GameFrameworkNx` (`procFrame_` `0xb7b8c24`, calc `0xb7b90f4` on MainThread; "Presentation
  Thread" only presents). The world steps per frame, with 30 Hz constants spread over the code and no shared time
  step, so 60 fps is ruled out (TODO.md, "Done: 60 fps researched"). The player actor's position is at +0x278.
- Memory: svcGetInfo reports the console's application pool (3285 MB); the game's heap is 3174 MB and its framework
  carves a 2015 MB AppStaticHeap from it, so the total matters.
- Host HLE helpers: `hos_guest_call` calls lifted functions from an HLE (e.g. SDK exports found with
  `hos_symbol_lookup`, which also finds data objects such as vtables); `hos_system_event_init` binds a game
  `SystemEventType` to a kernel event the host signals with `hos_kernel_event_signal` (audio renderer, vsync, account
  async contexts).
- For each wall, `hos_backtrace` (or gdb: lifted frames are `f_<guest address>`, `$rdi` is the guest `Ctx *`) shows the
  `nn::` entry point. Hardware watchpoints on `0x100000000000 + <guest address>` find who writes guest memory (one set
  before `run` on a page mapped later never fired, though the word was written: set it once the page exists).
  host/ builds with `-g`, so gdb reads the kernel's state: `p *hos_current` (a thread's guest registers; `x29` walks
  the guest frame chain), `p 'hos_kernel.c'::threads[0]->wait` (what a thread waits for). A thread at 100% CPU in a
  lifted function: disassemble it for a `jmp` to itself (a hoisted load).

## Architecture to build toward (Longshot's design)

- **Lift pipeline** (Python): `.nup` → NSOs → find the functions → lift the AArch64 code to C → compile. Longshot's
  equivalent is `nx2/`.
- **Host runtime** (C/C++): a Horizon OS reimplementation (SVCs, IPC services named in `main.npdm`), plus the graphics
  API layer (NVN here).
- **Renderer** (C++): the host records an op stream and a Vulkan backend replays it. It is a separate module from the game.
