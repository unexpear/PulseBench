# Building PulseBench on Linux

Use a clean x86-64 Linux checkout and a regular desktop account. The desktop build includes the recorder, Setup, login integration, Steam launcher and quick probes. Adding the offline CPU benchmarks and privileged traffic helper is optional. Building does not install packages on the system, change Steam or start a service.

## Prerequisites

Use Python 3.12 with venv and pip, Bash, GCC, Linux C development headers, GNU binutils including `readelf`, GNU tar, gzip, coreutils, and the shared libraries `libEGL.so.1` and `libGL.so.1`. The installer uses `/usr/bin/tar`, `/usr/bin/sha256sum` and `/usr/bin/rm`. Use an executable filesystem for the checkout and the installer cache.

Qt needs host desktop libraries even when installed from PyPI. The following table lists common runtime packages. The desktop environment usually provides many of them already.

| Component | Debian 13 | Fedora |
| --- | --- | --- |
| Graphics and fonts | libgl1, libegl1, libfontconfig1, libfreetype6, libglib2.0-0t64, libdbus-1-3 | libglvnd-glx, libglvnd-egl, fontconfig, freetype, glib2, dbus-libs |
| X11 and XWayland | libx11-6, libx11-xcb1, libxext6, libxkbcommon-x11-0, libxcb1, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-xkb1 | libX11, libX11-xcb, libXext, libxkbcommon-x11, libxcb, xcb-util, xcb-util-cursor, xcb-util-image, xcb-util-keysyms, xcb-util-renderutil, xcb-util-wm |
| Native Wayland | libwayland-client0, libwayland-cursor0, libwayland-egl1, libxkbcommon0 | libwayland-client, libwayland-cursor, libwayland-egl, libxkbcommon |

For display errors see [Qt for Linux requirements](https://doc.qt.io/qt-6/linux-requirements.html). Run with `QT_DEBUG_PLUGINS=1` to identify missing platform libraries. The installer leaves platform libraries to the host. A successful offscreen test alone cannot verify a real display session or hardware access.

## Desktop installer

From the checkout root, run these commands.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
QT_QPA_PLATFORM=offscreen .venv/bin/python -B -m unittest discover
bash build_desktop.sh
QT_QPA_PLATFORM=offscreen release-local/Install-PulseBench --self-test
```

Use `release-local/Install-PulseBench` in your desktop session to review and install the app. The unpacked build is in `dist-local/PulseBench/`. Rebuilding replaces both local outputs. Running directly from Python also works for monitoring. For quick probes in Python mode run `bash build_probes.sh .build/probes`. Steam setup and login integration require the installed app.

The test suite automatically skips the large catalog and helper hash tests until those optional components are available. The desktop installer continues to support TCP accounting without the helper. The extra helper provides UDP and short connection accounting. Recording app activity requires a separate opt-in.

## Optional traffic helper

Use GCC, Linux UAPI headers including `linux/bpf.h`, libbpf 1, and either Clang with the BPF backend or Zig. One tested alternative uses the Zig wheel in your existing virtual environment.

```sh
.venv/bin/python -m pip install ziglang==0.14.1
BPF_CC=zig bash net-accounting/build.sh
.venv/bin/python -B -m unittest test_setup_actions.Actions.test_packaged_hashes
bash build_desktop.sh --with-helper
```

For Clang, run `BPF_CC=clang bash net-accounting/build.sh` instead of the first two commands. The helper build only compiles two files. The app verifies both files and the systemd unit definitions using release SHA-256 values in `setup_actions.py`. Different compiler versions and headers can change the hashes. If verification fails, omit `--with-helper` until a maintainer has reviewed the source, build environment and artifacts. The build never rewrites trusted hashes. Actual activation also needs systemd, libbpf 1, a compatible Linux kernel and cgroup hierarchy, and administrator authorization via the desktop.

## Optional Phoronix suite

Use Git, curl, GNU ar, g++ with OpenMP and the development tools listed above. To build the full installer including the verified helper, complete the helper build first.

```sh
.venv/bin/python -B pack_benchmark.py --fetch
.venv/bin/python -B pack_benchmark.py
.venv/bin/python -B pack_benchmark.py --check
bash build_desktop.sh --with-benchmarks --with-helper
QT_QPA_PLATFORM=offscreen release-local/Install-PulseBench --self-test
```

Omit `--with-helper` for a benchmark build without network accounting support for UDP. Only `--fetch` contacts source and package hosts. It caches the following inputs under `phoronix-prep/`.

- [Phoronix Test Suite](https://github.com/phoronix-test-suite/phoronix-test-suite/tree/4ec0f4a83b702a6f38f4f660fcb2a53597f8ad2a) at the pinned commit, C-Ray 2.0 and Smallpt archives, each checked against its SHA-256.
- [OpenBenchmarking](https://openbenchmarking.org/) metadata for both pinned test versions and the current pts and system catalog indexes. Profile inputs have pinned hashes. Catalog contents change over time.
- Debian amd64 PHP 8.4 and dependency packages from [the package manifest](licenses/debian/matches.tsv). If a mirror rotates a version out, place the exact archive from [Debian Snapshot](https://snapshot.debian.org/) in `phoronix-prep/` under its original filename, then repeat `--fetch`. Package and extracted file hashes must match.

The offline build applies both patches in `patches/`, compiles C-Ray and Smallpt, extracts only the listed runtime files without installing Debian packages, and stages `bundle-benchmark/`. It does not execute downloaded profile scripts or run workloads. Move an existing bundle aside first. Preserve the input cache to reproduce the same catalog snapshot.

## Maintaining the build

Add new public source files to `sources.txt` as checkout-relative paths. That manifest controls what the installer includes under `source/`. Keep private data, personal configuration, virtual environments and generated binaries out of it. Review the generated `licenses/INVENTORY.txt` and [third-party notices](LICENSES.txt) before distributing a build.

Build on the oldest Linux runtime you intend to support. The script reports the highest glibc symbol requirement in the unpacked app. For example, `.venv/bin/python portable_runtime.py dist-local/PulseBench --check-only --max-glibc 2.41` rejects a requirement above 2.41. This checks one part of compatibility. Build host versions, the benchmark catalog and compiler output can vary, so compare functionality and test the intended target before releasing binaries.

## Maintainer release

After both optional bundles have been prepared, the maintainer build uses `bash pack_release_078.sh` with zip and unzip. This produces a ZIP and SHA-256 file. The release check uses the reference binary inventory for the published build environment. A different runtime build may need its own reviewed hashes. Never replace the reference hashes just to make a failed check pass. Local builds use `build_desktop.sh` and retain the inventory for review.

Use an isolated desktop account for installer testing. Run `release-v078/Install-PulseBench --self-test` to check the packaged UI. The separate `--install-ui-test` clicks the actual install button, writes application files and can enable login startup in that account. Use it only in an empty test home. Verify upgrade behavior with login disabled before publishing.
