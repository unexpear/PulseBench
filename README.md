# PulseBench 0.7.8 · Linux beta

PulseBench records PC performance locally. Use the timeline to see whether a slow frame coincided with changes in CPU or GPU clocks, memory use, fan speed, temperature, or game traffic. Compare two sessions or inspect the readings behind a suggestion. A coincidence on a graph does not establish a cause.

**Monitor only is the default.** No account is needed. The recorder does not change fan curves during setup. Control transfers require enabling the integration and reviewing each transfer. Existing controllers can still apply their own profiles.

## Getting started

Target platform is Linux x86-64. The beta targets Bazzite KDE and systems with Debian 13 era desktop libraries. Hardware support depends on Linux drivers and permissions. The [build guide](BUILD.md) lists dependencies and the steps for creating an installer.

With the full ZIP, extract it, review the login checkbox, then open `Install-PulseBench` as your desktop user. Quit the previous recorder from its tray menu before upgrading. The app starts recording when it opens. The initial interval is 20 seconds. For games, select one-second recording in Quick Setup. The default storage target is 3 GiB.

To run the recorder from a checkout, use Python 3.12 with Qt desktop libraries installed.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python pulsebench.py
```

To build a local desktop installer, run `bash build_desktop.sh` after preparing the environment and build tools. Open `release-local/Install-PulseBench`. The basic build includes the quick probes. The optional full build also bundles the network helper and Phoronix tests. See [BUILD.md](BUILD.md) for both paths.

## Optional features

Open **Settings → Dependencies** to check status, review changes or revoke access. Closing a confirmation leaves the proposed change unapplied. Requests for administrator authorization use the system prompt. Never paste passwords or access tokens into bug reports.

| Feature | Requirements and limits |
| --- | --- |
| Hardware and fans | Linux sensors and readable counters. Assign fan headers manually. A daisy chain can report one RPM. |
| Game frames | Automatic setup requires installed PulseBench, native Steam with one signed-in account, and MangoHud. Close Steam for launch edits. Existing custom commands are skipped. Manual MangoHud import works separately. |
| App traffic | Opt in to recording. Established TCP uses iproute2. UDP and short connections require the optional privileged service, supported Linux kernel, systemd, cgroup v2 and libbpf. Wine processes may share attribution. Traffic volume cannot measure ping. |
| Controller access | CoolerControl is optional. Revocation stops future PulseBench transfers. Existing curves and lighting remain in effect. |
| Benchmarks | Quick hardware probes require a local build or installer. The optional Phoronix catalog and CPU renders require the separate bundle. Downloading external profiles or reference data uses the network. |

## Testing and bug reports

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -B -m unittest discover
QT_QPA_PLATFORM=offscreen .venv/bin/python -B pulsebench.py --self-test
```

The helper and catalog tests skip when the optional assets are absent. For release testing, run the packaged GUI smoke test in a disposable home. Check first recording, upgrade with login disabled, and monitor-only behavior on a machine without optional sensors.

Report your distro, desktop session, PulseBench version, installation method, steps and expected result. Redact usernames, paths, account IDs and device identifiers. Keep raw history, Steam files, controller configuration and private logs off public issues. HTML reports include game titles, times, readings and findings.

See [usage notes](README-078.txt) for graph controls, recording privacy and troubleshooting.

## License

Original PulseBench code is licensed under the [GNU General Public License](LICENSE), version 3 or any later version (SPDX `GPL-3.0-or-later`). It comes without warranty. The separately built network helper carries its own GPL-2.0 notices. Third-party code, libraries and data retain their original licenses. See [credits and notices](LICENSES.txt).
