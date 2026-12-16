# PulseBench 0.7.9 · Public beta

[**Download the Linux x86-64 installer**](https://github.com/unexpear/PulseBench/releases/download/v0.7.9/PulseBench-0.7.9-Linux-x86_64.zip) · [Release notes](https://github.com/unexpear/PulseBench/releases/tag/v0.7.9) · [SHA-256](https://github.com/unexpear/PulseBench/releases/download/v0.7.9/PulseBench-0.7.9-Linux-x86_64.zip.sha256)

PulseBench records Linux PC performance locally. When a game stutters, line up the slow frame with CPU and GPU clocks, memory use, temperatures, fan speeds and network traffic.

**No account required. Monitor only by default.** Setup leaves your fan curves alone. Sending a curve to CoolerControl requires a separate review and confirmation.

[Install PulseBench](#install-and-start-recording) · [Steam launcher setup](#steam-launcher-setup) · [Record a game](#record-a-game) · [Optional features](#optional-features) · [Report a bug](https://github.com/unexpear/PulseBench/issues/new/choose)

## Keeping a game session

Open **Gaming** and select a game to check its protection. A protected session keeps its frames, sensor readings and linked traffic through automatic cleanup and **Clear background history**. You can release protection for an individual game after reviewing the warning. Under **Settings → Storage**, choose whether new sessions receive protection automatically.

Protection starts enabled on fresh installations. On the first upgrade, PulseBench protects retained games and future sessions unless you already chose an age-based expiration rule. Protected data can exceed the size target. Back up your history before upgrading. Older versions do not understand protection.

**New in 0.7.9** · Alerts check readings saved between screen updates. Game reports use aligned traffic intervals and consistent slow-frame thresholds. **Hardware & cooling** shows how much comparable high-load data is available. Some AMD systems can now report package power through a readable zenergy counter. Firmware-controlled fans with a fixed startup setting show their measured RPM separately.

## Screenshots

[![PulseBench Overview with 12 charts for temperature, utilization, memory, clock speeds, power and fan RPM](docs/screenshots/overview.png)](docs/screenshots/overview.png)

*The screenshots show the actual PulseBench 0.7.8 interface with simulated readings and fictional game sessions. Click any image to see it at full size.*

| Compare two gaming sessions | Inspect a moment on the timeline |
| --- | --- |
| [![Two sessions showing frame times, FPS, GPU load and UDP traffic at the same elapsed second](docs/screenshots/game.png)](docs/screenshots/game.png) | [![CPU temperature and fan RPM on a shared five-minute time axis with a selected reading](docs/screenshots/timeline.png)](docs/screenshots/timeline.png) |
| Use the shared cursor to compare a slow frame with GPU load and network traffic. Matching spikes are clues, not proof of a cause. | Select a moment to see temperatures and fan speeds together. Choose sensors and adjust the axes to investigate a shorter interval. |
| **Explore fan response** | **Draft a fan curve** |
| [![Cooling plot of 900 paired CPU temperature and case fan RPM readings](docs/screenshots/cooling.png)](docs/screenshots/cooling.png) | [![Fan curve worksheet with six editable temperature and duty points and a saved example profile](docs/screenshots/fan-worksheet.png)](docs/screenshots/fan-worksheet.png) |
| Each dot pairs a temperature with a measured fan speed. Look for the range where RPM starts climbing. | Save and compare drafts before deciding whether to send one to CoolerControl. The example settings are illustrative. |

## Install and start recording

Use a **64-bit Intel or AMD Linux desktop**. We tested on Bazzite KDE and in an isolated environment with Debian 13 libraries. Other Linux desktops and sensor chips need more testing. See [desktop dependencies](BUILD.md#prerequisites) if the app won't open.

1. Download `PulseBench-0.7.9-Linux-x86_64.zip` using the link above. GitHub's **Code → Download ZIP** contains the source code only.
2. Extract the ZIP. If upgrading, quit the existing recorder from its tray menu.
3. Open **Install-PulseBench** as your regular desktop user. If your file manager asks, mark the file executable under **Properties → Permissions**. In a terminal opened in the extracted folder, you can also run `chmod +x Install-PulseBench` followed by `./Install-PulseBench`.
4. Review **Start recording when I log in**, then click **Install and open**. The basic installation needs no administrator password.
5. In **Quick Setup**, choose a recording interval and select **Save quick setup and close**. The default is 20 seconds. Choose one second for gaming. Leave app traffic unchecked unless you want to record application names and traffic totals.
6. Check **Timeline** after a couple of intervals. Look for new readings and the recording indicator. Missing fan or temperature sensors can reflect Linux driver support. The default storage target is 3 GiB.

To stop recording, use **Pause recording** on the Timeline or **Quit PulseBench** in the tray. Closing the window can leave recording active.

<details>
<summary>Optional download check</summary>

Save the ZIP and its linked SHA-256 file in the same directory. Run the following in that directory before extracting.

```sh
sha256sum -c PulseBench-0.7.9-Linux-x86_64.zip.sha256
```

Expect `PulseBench-0.7.9-Linux-x86_64.zip: OK`. If verification fails, do not run the installer.

</details>

## Steam launcher setup

Want automatic FPS and frame times? Install PulseBench first, then open **Settings → Dependencies → Steam and MangoHud**.

1. Sign in to native Steam once using a single account. Finish downloads and exit Steam completely using **Steam → Exit**.
2. If MangoHud is missing, review **Install MangoHud**. Installing it may require an administrator password.
3. Choose **Configure games**. Review the games to change and the ones PulseBench will skip. Only confirm if the list looks right. PulseBench backs up Steam’s `localconfig.vdf` before editing launch options, skips custom commands and enables local logging. The launcher setup itself needs no administrator password.
4. Restart Steam and launch a configured game. Run **Configure games** again after installing more games.

To check an entry, open **Steam → Library → game properties → General → Launch Options**. A configured game has the absolute path to `pulsebench-game`, its numeric Steam app ID and `%command%`. Let PulseBench fill this in. Keep any custom options you already use.

**To undo**, exit Steam and choose **Disconnect games** in the same Dependencies section. Review the list before confirming. This removes unchanged PulseBench launch entries, stops future automatic logging and keeps existing recordings. Use manual MangoHud import if automatic setup is unavailable.

## Record a game

With recording running, play a configured game. In **Gaming**, select the recorded session and click **Load graphs**. For traffic comparisons, enable app traffic before starting the game. CPU and GPU monitoring work without game or network setup.

## Run from source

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

[Open a beta issue](https://github.com/unexpear/PulseBench/issues/new/choose) and include your distro, desktop session, PulseBench version, installation method, steps and expected result. Redact usernames, paths, account IDs and device identifiers. Keep raw history, Steam files, controller configuration and private logs off public issues. HTML reports include game titles, times, readings and findings.

See [usage notes](USAGE.txt) for graph controls, recording privacy and troubleshooting. Read the [contribution guide](CONTRIBUTING.md) before submitting a patch or a screenshot.

## License

Original PulseBench code is licensed under the [GNU General Public License](LICENSE), version 3 or any later version (SPDX `GPL-3.0-or-later`). It comes without warranty. The separately built network helper carries its own GPL-2.0 notices. Third-party code, libraries and data retain their original licenses. See [credits and notices](LICENSES.txt).
