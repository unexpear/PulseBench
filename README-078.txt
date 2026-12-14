PULSEBENCH 0.7.8 · Linux x86-64 beta

Quick start
  Extract the ZIP, quit any running PulseBench recorder, and open
  Install-PulseBench as your desktop user. Review Start recording at login.
  Choose Install and open. The app records locally and starts in monitor-only
  mode on a fresh installation. Upgrades preserve existing preferences.

  Use Quick Setup for the recording interval and optional traffic recording.
  Settings → Dependencies shows available integrations, missing prerequisites
  and revoke controls. Automatic Steam setup needs the installed desktop app.
  Exit Steam before editing launch commands. Linked configurations and custom
  commands are left untouched. Graphs can use recordings you already have.

  The full installer includes the optional network helper files. You can
  review the helper in Settings → Dependencies. Installation and verification
  are separate from granting permission to record app traffic. Declining the
  request leaves recording options unchanged. Use Revoke helper to stop its
  service and disable the per-user socket at boot.

  The full installer includes CPU benchmarks. Local desktop builds can omit
  them. See source/BUILD.md for build options and desktop dependencies.
  Linux hardware support varies. This beta targets modern desktop systems
  with Debian 13 era libraries. Earlier release notes below describe the
  features added at each stage. The current Setup and Dependencies screens
  take precedence over older installation directions.

New in 0.7.7

PulseBench checks local prerequisites quietly. If a requested graph needs
missing recording access, it offers a change for future readings. A decline
keeps current settings. Existing recordings cannot gain missing data.
Starting an optional app, installing a package or enabling network accounting
requires its own review. System changes use a Linux authorization agent.
PulseBench never asks for an administrator password. Package installation
uses configured repositories and can require a later reboot on atomic systems.
No third-party repository is added. Steam changes require Steam to be closed.
The optional network helper files are staged with the app. Only an explicitly
approved installation writes the system units and enables the accounting socket.

New in 0.7.6

Open Setup for a quick start. Choose one-second recording for games.
Login startup and per-app network recording are optional. Setup saves
your selected options locally. Steam changes have a separate confirmation.
The optional network helper requires administrator installation. Select UDP
setup for instructions. Use Next for sensor mapping and integrations.
Settings → General → Credits and licenses lists component notices.

Use Axes on Overview, Timeline and Gaming → Session graphs. Set a time
range and uncheck Auto to set a vertical range. Manual ranges are linear
and clip the drawing only. Overview remembers ranges by dashboard.
Scroll a session graph to zoom time. Ctrl + scroll changes that graph’s
vertical range. Full restores both axes. The offline HTML report has
editable axes too. Hover over graphs or sensor names for explanations.

New in 0.7.5

Open Gaming → Load graphs. Choose a session, optional comparison and traffic
source. Charts align by seconds since each launch. Move the pointer or press
the arrow keys. Red markers identify seconds with a peak of at least 33.3 ms
and at least three scaled median absolute deviations above the median.
Jump to a marker for a 30 second view and a summary of nearby readings.
Press Full for the entire run. FPS and frame time use logarithmic axes.
Customize saves named chart selections. Export HTML creates an offline report
with game names, timestamps and all report channels, including hidden ones.
Keep exports private. No data is sent to a server.
After two minutes without frames the app prepares the two latest Steam reports
in memory. Older reports rebuild from retained records when selected. No copy
of the raw history is saved. Data gaps and expired recordings limit analysis.
Traffic is aligned to the interval containing each peak. A Steam scope label
is used for Wine when available. Shared Wine UDP can include unrelated apps.
Menu, loading and bottleneck indications are hypotheses based on measurements.
No control settings change when reviewing a game. Monitor only is the default.

New in 0.7.4

Open Insights or Gaming → Hardware & cooling. The inventory reads Linux and
local PCI and AMD device databases. Names may identify a family of products.
The selected history supplies workload baselines for temperature, frequency
and fan speed. Check Equations for sample requirements and thresholds.
Use 1–5 second recording. Select a longer range to build more comparisons.
For a verified Higher PWM setup, compare neighboring case RPM ranges at
similar load and GPU power. Adjust the trial target to screen for quieter
curve points. This review filter starts at 80 °C. It never controls fans.
Confidence describes the evidence behind an estimate. It cannot establish
safe limits, noise or causal effects. Verify any draft with tagged trials.
No uploads, account or automatic fan changes. Monitor only remains default.

New in 0.7.3

Generated fan curves use monotone cubic interpolation sampled into editable
points. Smooth ramp does the same for a custom draft. CoolerControl receives
the displayed points. Its own rounding, filtering and protection still apply.
Adaptive estimates the 95th percentile of 20-second rises from matching
1–5 second records. Faster 5 °C bands with at least ten rises advance the
ramp locally. Replay estimates requested thermal duty at past temperatures.
It cannot predict noise or the resulting temperatures.
Insights flags sustained case duty shortfalls in recorded Higher PWM mixes.
If demand is unavailable and a Higher PWM binding exists, it also flags
case duty below 35% for 15 seconds or longer. Check which profile was active.
All analysis is local. No curve is applied automatically by PulseBench.

New in 0.7.2

Settings → General → Temperature switches between Celsius and Fahrenheit.
The preference saves immediately. Stored readings, raw sensor names,
CSV exports and controller values stay in Celsius. Whole-degree Celsius
thresholds have 1.8 °F steps. Changing units never applies a curve.

Insights and Gaming calculate statistics from the original measurements
whenever you open or refresh the page. Select All matching history to
include older observations for the current hardware and fan assignments.
Results use the same local database. There is no cloud analysis.

Measurements lists numeric sensor, frame, process, network and available
completed benchmark results. Filter by name or unit, click column headings
to sort and choose a reference for paired sensor correlations. Equations
describes each method. Only simultaneous readings count as sensor pairs.
A strong correlation does not establish cause. A frame peak is the slowest
recorded frame in one second. Raw per-frame percentiles cannot be recovered
from summaries. Opening and closing bursts are inferred from timing alone.

Overview   · Live sensor cards and saved dashboards
Timeline   · Raw history, peak-preserving long views, overlays and export
Insights   · Evidence from the current PC and fan assignments
Gaming     · Recorded sessions, frame spikes, app traffic and comparisons
Benchmarks · Short probes, CPU workloads and optional Phoronix catalog
Cooling    · Fan response, local profiles and controller integration
Settings   · Startup, recording interval, storage, hardware and privacy

Use Capture at the top from any page. Hiding the capture dialog keeps an
active capture running. Stop it there or from the tray. Older documentation
below may call this the Capture tab and call Overview the Dashboards tab.

Health opens hardware setup. Check the integration page for login startup,
Steam and MangoHud, network visibility and CoolerControl. Monitor only is
the default. PulseBench retries recorder failures and records local pause
and startup markers. A user exit stops recording until the next launch.
An autostart entry takes effect at desktop login. No system-wide recorder.

Native Steam configuration is optional. Close Steam, review the affected
games and confirm before applying. Existing custom entries are skipped.
Backups are private under ~/.config/pulsebench. Disable logging under
Hardware & Privacy or remove the launch option to detach a game. Existing
logs and history follow the storage and privacy policies below.

Long timelines use exact per-channel extrema from original samples. Zoom
to see individual observations. Raw sensor storage and exports are unchanged.
Insights uses thresholds, recorded intervals and sample counts. A loaded
logical CPU can differ between samples. Temperature and clock changes do
not prove throttling. Compare like workloads. Process CPU attribution needs
opt-in process history. The Gaming comparison defaults to all tracked
traffic. Choose an executable to narrow it. Partial network intervals are
excluded. The peak frame timestamp is compared with the covering traffic
interval. High traffic means at or above the paired session's 90th percentile.
Network throughput does not measure ping. Adaptive cooling uses up to 30 days.

Short tests run only on request. Memory copies 16 MiB buffers and times
dependent reads. Disk writes, syncs, reads and verifies one 16 MiB scratch
file per pass. Filesystem caching and compression can influence the result.
GPU draws paced offscreen OpenGL batches on the default renderer. Combined
adds one paced CPU worker. The speed score excludes deliberate rest time.
The 80 °C software stop checks exposed CPU and GPU readings. Short graphics
tests require GPU temperatures, and all tests require CPU temperatures.
The guard cannot see hidden sensors or brief peaks between checks.
Power estimates sum exposed GPU power channels. Overlapping channels can
double-count power. Scores are for comparing matching local workloads only.
Older records without matching hardware profiles remain in the timeline.

New in 0.7.0

Open Settings → Hardware & Privacy → Hardware setup & compatibility to
rescan this PC. Setup also opens the first time you show an unconfigured
PC. Review the local compatibility report, choose fan roles and save.
Closing setup leaves recording active. No calibration or fan writes run.

• Linux reports PCI, DRM, hwmon, battery, CPU, RAM and storage devices.
  GPU availability varies by driver. PulseBench checks AMD counters, Intel
  i915 and Xe clocks, and the native /usr/bin/nvidia-smi when available.
  NVIDIA fan speed percentage is separate from PWM. Missing values stay
  blank. Not all devices expose utilization, temperatures, RPM or duty.
• Roles label the CPU, GPU, case, radiator and pump channels. A label never
  grants control. Dashboards → Adaptive follows recent readings. Use Sensors
  to pin a custom page. Reordering a page also pins its selection.
• Monitor only is the default. Discovery reads local CoolerControl config
  when accessible. The controller dialog discovers channels via the local
  API only after enabling local reads. Protected endpoints need a token.
  The optional Higher PWM indicator requires a supported Max mix, two
  fresh pulsebench-duty inputs and confirmed channel and source matches.
  Other profiles can still show measured fan activity.
• Learning uses a local hash of Linux machine identity, board, CPU and GPU
  inventory, plus fan and source assignments. The machine ID itself is not
  saved. No account or cloud sync. Old unassigned readings stay visible
  on the timeline. New curve recommendations use matching profile periods
  only. After changing hardware, restart and check the setup wizard.

New in 0.6.6.1

Storage defaults to a 3 GiB target with age cleanup off. Uncheck both rules
for unlimited history. Existing explicit settings are preserved. Databases
already over 3 GiB with no saved size rule stay unlimited on upgrade.

New in 0.6.6

Numeric sensor history uses lossless delta encoding and bit packing in SQLite.
Timestamps stay searchable. Existing JSON history remains readable.
Small or unsupported readings stay in JSON to preserve their exact values.
Game frame records, process context and settings retain their existing formats.
Age and size cleanup rules still apply. To keep more days, change Settings ->
Storage. Back up your database before updating. Older versions cannot read
packed rows. Use a pre-update backup to roll back.

New in 0.6.5.6

Timeline -> Fan PWM
  This preset plots reported CPU, GPU and case fan duty from 0 to 100%.
  Choose Sensors to change the lines or add them to a Custom view. RPM and
  PWM can differ. Zero is a valid reading. A gap means no reading was saved.
  Playback of old samples cannot recover duty values that were never recorded.

  With a verified CoolerControl mix, the dashed line estimates
  thermal demand for the Higher PWM profile. The band above the chart shows
  the likely input. Hover or click and use the arrow keys to inspect a sample.
  CPU PWM and GPU PWM mean fan commands. CPU heat and GPU heat refer to
  the selected sources driving the protection curve. Minimum means 40% airflow.
  The highest request wins. Inputs within one percentage point are treated
  as a tie. Missing data, stale helper files or a difference of more than
  two percentage points from the expected output make attribution unclear.

  This is read-only inference from sampled values and the local CoolerControl
  configuration. Controller and recorder clocks may differ. No fan speeds,
  curve assignments or controller permissions change when viewing the graph.

Previously added

Combined CPU and GPU temperature curves
  In the fan curve worksheet, select a CPU temperature and choose a GPU
  under Also consider GPU. The higher temperature drives the curve.
  When sending a new graph, choose Hotter of CPU and GPU and confirm
  both CoolerControl sensor names and GPU model. Single temperature
  remains available. Choose sensors appropriate for the same temperature
  range. GPU edge and junction temperatures can differ significantly.

  Sending creates or reuses a maximum temperature sensor in CoolerControl
  and creates an unassigned graph. A separate assignment is needed to
  control a fan. If graph creation fails, the combined sensor may remain.
  Monitor only remains the default in PulseBench.

Previously added

Automatic Steam gameplay (opt-in, native Steam with MangoHud)
  Configured games start the local recorder if needed and request transparent
  MangoHud logging for Vulkan, including compatible Proton games. The game
  launch option is ~/.local/bin/pulsebench-game GAME_ID %command% using the
  full path and numeric Steam ID. The bundled installer does not edit Steam.
  Settings -> Hardware & Privacy controls logging on configured systems.
  Restart the game after switching this option. Existing MANGOHUD_CONFIG
  and DISABLE_MANGOHUD take priority. Games can block or ignore overlays.
  Remove the PulseBench launch option in Steam for incompatible titles.

  Timeline -> Gameplay + Wi-Fi shows per-second average FPS (1000 divided
  by mean frame time), minimum observed FPS and maximum frame time. Choose
  Game traffic to compare the game's process. Capture -> Gameplay diagnostics
  lists saved sessions. Two minutes of inactivity splits a session. When
  multiple games overlap the live graph favors the busiest stream. Opening
  a saved session selects one game. Go live to return to automatic selection.
  Frame timestamps use the latest log write and elapsed nanoseconds. They
  are estimates. Traffic is averaged over the measured recording interval.
  The first second, paused periods and unsupported games may have no data.

  Local history saves Steam IDs, counts, frame time totals and extrema with
  timestamps. Deleting underlying readings removes their frame summaries.
  Temporary MangoHud CSVs in ~/.cache/pulsebench/frames include hardware
  readings, can grow during play and are outside the database size limit.
  The recorder removes idle run CSVs after five minutes once the launch
  process exits. Personal CSV imports are separate and remain untouched.
  No account, remote upload, driver change or fan write is required.

Previously added

Game traffic
  Timeline -> Game traffic shows an app in the visible time range. Choose
  UDP, TCP or both, then received (RX), sent (TX) or both. The graph shows
  average rates over measured intervals. Unattributed intervals stay blank.
  The cursor shows the matching interval at a frame time or sensor sample.
  Import a MangoHud log in Capture, check its start time and overlay it
  to compare traffic with FPS and frame times. Throughput cannot measure
  network latency or prove a cause of stutter. The selection lasts for
  this session and is excluded from sensor presets and CSV exports.

Benchmarks
  Calibrate before a run to use the shared recording interval. Completed
  runs show sample counts and the longest gap, including the edges of the
  run. Traffic opens the picker for apps seen during the run. The Timeline
  includes surrounding context and highlights the run. Use the same
  recording interval when comparing scores.

Also available

Dashboards
  Open Dashboards and choose New page to copy the current layout. Pick
  Sensors to select charts. Drag them to reorder. Each page saves its sensor
  order and range locally. Select 5 minutes, 15 minutes or 1 hour. Charts
  fit the available time if less is recorded. Each tile shows low and high
  readings on its own scale. A dash means the newest sample lacks the sensor.

CPU and GPU
  Timeline → CPU clock shows Linux CPU frequency policy readings in MHz.
  Single-CPU policies are labeled by logical CPU. Shared policies retain the
  policy number. The average is across reported policies. These snapshots
  can differ from effective clocks. Logical CPU load uses elapsed CPU counters
  and needs two samples. Use Sensors for additional lines. Memory and swap
  includes free memory, cache, buffers and swap. Linux memory categories
  overlap. GPU clocks depend on Linux hwmon support.
  GPU names use local driver and PCI data. Cardwire integration reads only
  mode and list information. No GPU routing or overclock controls are exposed.
  Benchmark details distinguish default adapters from observed concurrent
  activity. Other apps can contribute and CPU tests may use no GPU at all.

Hardware integrations
  Open Settings → Hardware & Privacy → Hardware integrations. Rescan checks
  local app and service status. Plasma System Monitor and PulseBench read
  shared Linux telemetry independently. They do not need to run together.
  Monitor only blocks OpenRGB and CoolerControl requests. OpenRGB lighting
  always starts off. To opt in, start OpenRGB's SDK server on local port
  6742. In Controller permissions allow local reads, then list profiles.
  Pick a sensor and map five saved OpenRGB profiles. Suggested colors are
  green, yellow, red, blue and purple. The selected profiles define the actual
  colors. Confirm for this session. The near band starts 5 °C below the
  target with a 2 °C return margin. At-target warnings take priority over
  benchmark running and the 10-second completion indication. With stale or
  missing readings, temperature switching waits. The tray keeps the session
  running. Stop lighting or return to Monitor only to stop new requests.
  The last requested profile can remain active. No direct RGB bus access.

Cooling analysis
  In Cooling choose a Max pair to compare the hotter CPU or GPU reading to
  RPM. Stability uses recorded readings, skips missing samples and breaks at
  gaps. Adjust smoothing, hysteresis and response delay to preview sustained
  temperature moves. This does not change controller settings. Timing is an
  observed association. At low sampling rates fast changes may be missed.
  Fan profiles → Presets and recommendations offers a second GPU input for
  Adaptive and Lowest RPM. Both temperatures must be present. For Adaptive
  use a matching maximum sensor in CoolerControl. A tested curve keeps the
  original tagged source. Preview tuning is not sent with graph points.

The CPU and Fans presets prioritize channels with RPM activity in view.
On Gigabyte IT8696E SIV A0060507, fan1 is CPU_FAN and fan6 is SYS_FAN4_PUMP.
The Linux sensor driver must expose these channels. No driver is installed by PulseBench.
Shared headers may report only one tachometer. Header labels do not identify attached devices.

Named presets
  Choose Timeline → Sensors → Edit as Custom. Select readings and optionally
  measured points only. Enter a name and choose Save preset. Choose a saved
  name and Show selected to recall it. Save time in the Timeline time span
  dialog and in Capture keeps separate lists of ranges and durations.
  Removing a preset does not remove measurements.

Timeline → Sensors opens the checkboxes beside the graph. Each preset remembers
which lines you show or hide. Reset preset restores its original set. Choose
Custom sensors to combine any recorded readings, or Edit as Custom to copy a
preset. System usage includes CPU, RAM, GPU, VRAM and drive busy percentages.
CPU clock, Ethernet and battery readings depend on Linux support. Display
changes leave recording, captures and exports untouched.

Version 0.5.7 adds live RAM use in the header, Timeline → RAM usage, and installed
module details in Settings → Hardware & Privacy → Detected hardware when available from Linux.
Usage is usable minus available memory. The header follows the selected recording interval
while the app is open, even when recording is paused. Older samples keep their original fields.
PulseBench is free and uses local storage. No PulseBench account is required.
Version 0.5.6 remembers your timeline view, capture duration, custom minutes,
benchmark and pass count on this PC. Use Apply settings for the launch range,
retention, CPU line and spike markers. Hover over the legend for full sensor names.

On your Bazzite PC:
1. Extract the ZIP and open Install-PulseBench. If Dolphin won't run it,
   right-click Install-PulseBench → Properties → Permissions → Is executable.
2. Leave “Start recording when I log in” checked if you want background
   recording to start automatically. Click Install and open. No sudo or downloads
   are needed. No version needs to be installed first.
3. PulseBench opens and starts recording. Later, use the application menu or tray.

The installer upgrades the per-user app copy and keeps the existing
telemetry database and recordings.

Background timeline
  Defaults are 20 seconds between samples and a 3 GiB database target. Freeze view
  doesn't pause recording. By default, closing the window leaves recording
  on when a tray is available. Change this in Settings -> General. If no tray is available, closing quits.

Capture
  Name a session and pick a preset, custom duration, or Until I stop it.
  Each point is an actual recorded sample.
  The max for each visible line is shown in the legend and marked on
  the graph. Orange triangles are upward jumps between adjacent
  readings (5°C temperature, 300 RPM, 20 percentage points for CPU/GPU
  activity, 5 points for RAM used %, 0.5 GiB, 30 W or 25 MiB/s). High
  timescale hides triangles to avoid visual clutter. A spike between
  actual samples can be missed. No interpolation of missing data.
  Captures can be opened on the timeline or exported as CSV. Their
  actual readings are kept even after unmarked background history ages
  out at the selected age limit. An indefinite capture can grow beyond seven days.

Benchmarks
  Pick the official Smallpt short CPU render or C-Ray 1080p sustained
  CPU render, choose 1 or 3 passes, then click Run. No benchmark is run
  on login. The app shows the score and links to the highlighted time
  window; you can export the raw samples and open the local run log.
  Benchmark readings are kept with the result.
  These are CPU tests, not a GPU benchmark, a RAM stability test, or a
  Cinebench score. Results are not uploaded.

Monitor only is the default. A confirmed CoolerControl assignment can
change live fan behavior. PulseBench never writes BIOS or Steam settings.
Hardware readings depend on the drivers and permissions on each PC.

To stop login launch, uncheck Start at login. To uninstall, quit first
and remove ~/.local/share/pulsebench and its application launcher
(~/.local/share/applications/io.pulsebench.Recorder.desktop). Remove
~/.local/state/pulsebench only if you also want to delete the history.
Custom XDG directories can change these paths.

Settings in 0.6.5.6
  General controls login and tray behavior. Start at login saves immediately.
  Recording offers 1, 2, 5, 10 or 20 seconds between readings. Apply to save.
  Graphs controls the CPU reference, spike sensitivity and initial timeline range.
  Alerts are optional and initially off. Choose a temperature per group to get
  in-app and supported tray notices for new samples at or above your threshold.
  A group rearms after a reading below its threshold. Unreadable sensors cannot
  generate alerts. Changes between samples may be missed.
  Storage shows database size, drive space, cleanup and folder controls.
  Hardware & Privacy includes inventory, the fan worksheet and process context.

  Apply settings saves the recording interval, tray behavior, graphs, alerts and retention. Restore defaults
  loads those groups for review before Apply. Process context, login, selected
  sensors, fan drafts and data location are managed separately.

  Storage offers two independent cleanup rules. Delete history older than
  accepts 1–365 days (off by default). Checks run at launch and hourly. Limit
  database size defaults to 3 GiB. Choose 16–1,048,576 MiB.
  3,072 MiB equals 3 GiB. Either rule can remove the oldest
  background samples. Turning both off allows unlimited history growth.
  Enabling or tightening either rule asks for confirmation before cleanup.
  Clear background history has its own confirmation.

  Size checks run at launch and with each saved reading. Cleanup leaves a
  small margin for new samples. Captures and benchmark traces are protected.
  Size cleanup keeps the latest live reading on write. If protected data
  fills the budget, the database may exceed the target and new background
  history may not accumulate. Check Settings -> Storage for usage.

  The target covers active SQLite pages including process context and indexes.
  It excludes unused pages, temporary SQLite journal files, downloaded tests,
  logs, backups and exports. New databases return freed pages automatically.
  Older databases can reuse space. When unused pages exist, pause recording
  and choose Reclaim unused space to rebuild an older database in place.
  Allow extra disk space and wait for the operation to finish.

  Set the CPU reference line (or hide it), change spike sensitivity
  (or hide markers), and choose the initial chart range. Go to date
  jumps to older readings without loading all of them at once. The
  reference line is visual only and never changes cooling.

Save folder
  In Settings -> Storage, choose a folder on a local drive. PulseBench creates a
  "PulseBench Data" subfolder inside it the next time you quit (not
  just close the window) and reopen PulseBench. Recordings, settings
  and benchmark results are copied and the original data is left intact.
  CSV export dialogs also start in the new location. Choose a location
  without an existing "PulseBench Data" subfolder. Keep removable
  drives connected while recording; reconnect a missing drive before
  opening PulseBench. Network, synced and shared folders are not
  recommended for the live database.

Phoronix catalog and public comparisons
  Benchmarks -> Phoronix catalog browses official pts/ and system/
  tests and suites. Refresh optionally downloads their public indexes.
  Running a selected item can download and execute its profile scripts
  and workload assets after confirmation. PulseBench will not install
  system packages or upload local results. Some workloads need Linux
  development tools, graphics support, or vendor assets that are not
  bundled. If they are missing, check the local run log.
  Use Compare on a saved run to open another Phoronix composite.xml,
  or paste a public OpenBenchmarking.org result link or ID. Only
  exact profile/preset/units/direction matches appear. Public fetch sends
  the chosen result ID; all comparison of scores happens locally.
  Bundled Smallpt and C-Ray remain usable with no internet.

Compatibility and removal
  In the Phoronix catalog, use Check compatibility before running a
  selected test or suite. This reads official profile metadata only,
  checks supported OS/CPU and declared local dependencies against
  advisory distro mappings, and estimates workload size. Known
  missing requirements block Run. Items marked "Not verified" are
  explicitly not guaranteed; the check never runs support scripts,
  installs packages/drivers or downloads benchmark workloads.
  Benchmarks -> Manage downloaded tests removes a single installed
  test's files after confirmation. It does not remove drivers, shared
  caches, telemetry, saved scores, logs, or the bundled offline copies.
  Smallpt and C-Ray can be restored by running them from the offline
  controls again. No automatic test removal.

0.4.3 release gauntlet
  Fixed Phoronix launch and install-script paths containing spaces, which
  could produce a misleading missing PHP warning. Metadata-declared
  administrator requirements and required display sessions are checked
  before benchmark downloads.

0.4.3 benchmark comparison
  Compare can display another completed PulseBench run directly. It shows
  available raw passes and ranges, not a confidence estimate. New runs record
  OS image, kernel and desktop session when available. Missing older context
  is marked unknown, and changed environments are flagged without guessing what
  caused the score difference. Cancelled and failed runs cannot be chosen.

MangoHud game logs
  Capture -> MangoHud logs opens a local MangoHud frame-metrics CSV. Use
  the recording CSV, not the summary. FPS and frame time are charted
  from logged observations. The p99 is for logged sample frame times; it
  is not a per-frame 1% low. To match a PulseBench capture, verify the
  local log start time and enable Align with hardware history. This does
  not enable MangoHud or change Steam. The original CSV is left alone.

Cooling
  Monitor only is the default. The Cooling tab displays RPM and temperature
  pairs from the same recorded samples over 15 minutes or one hour. Use the
  dropdowns to compare available readings. Zero is a measured value. Missing
  readings are skipped. The chosen pair does not establish a control relation.

  Detect fans reads Linux monitoring channels. Explicit device types and labels
  can identify GPU, CPU, case and pump channels. Unknown wiring stays unclassified.
  A PWM channel alone cannot establish which header or fan it controls.

  Fan profiles opens the local worksheet. Choose a profile or New profile, name
  the channel and source, and edit 2–64 points. Clear both cells to omit a point.
  The graph previews those points. Saving under another name creates a copy.
  For several fans sharing a header, enter the count. A single tachometer reading
  cannot verify all members. The last saved profile is selected for manual tags.
  Earlier worksheets are preserved as Default. Saving and copying never apply
  settings. Confirm the externally applied profile before tagging a run.
  Completed tags are snapshots, independent of later edits.

Presets and recommendations
  Open Cooling → Fan profiles → Presets and recommendations. Choose Quiet,
  Balanced, Performance or a blank Custom draft. Set the temperature target
  and a minimum duty you have verified for your fans. Preview, use in the
  worksheet, check the actual header and temperature source, then save under
  a unique name. The worksheet saves the points, target, floor and margin.
  None of these settings changes the controller automatically.

  Adaptive uses the latest 3,600 samples for one selected temperature sensor.
  It requires 10 warming windows of about 20 seconds with at least 1 °C rise.
  The Quiet template reaches full duty before the target by the larger of
  3 °C and the rounded-up 95th percentile observed rise. This is an estimate.
  The data cannot prove the new curve will hold the temperature target.

  Lowest RPM compares two tagged captures or two matching benchmarks.
  Test different curves with comparable workloads, environment and durations.
  Tag each run with the curve you actually used. Record at least 60 seconds,
  12 paired readings and 90% coverage per run. Use matching intervals, ideally
  1–5 seconds. For benchmarks use three stable passes of the same test.
  Select the temperature and RPM channels for that group and confirm the match.
  Preview compares mean RPM among runs whose observed peaks were below the
  target with the selected margin. A target of 80 °C with 2 °C headroom permits
  peaks up to 78 °C. Scores over 3% behind the better result are excluded.
  This ranks the two tested curves. RPM is a proxy for noise, and readings
  can miss brief spikes. Repeat tests before relying on a result.

CoolerControl permissions
  In Monitor only, PulseBench sends no controller requests. Switch to local
  reads to check CoolerControl on 127.0.0.1 port 11987 when opening its dialog.
  The local read preference persists. No service or driver is installed.
  A read-only token can be entered for this dialog if needed. Close or return
  to Monitor only to clear it. A request already in flight may finish.
  Find channels lists speed channels, including GPU devices. Read current curve
  shows the selected device settings. List graphs loads existing graph profiles.
  Import draft copies supported points into the worksheet. Assign the correct
  channel and role yourself. No offsets, mix logic or controller functions are
  copied. Import rejects unsupported data instead of rounding or dropping points.
  Supported local points span 0–110 °C and 1–100% with rising temperature and
  nondecreasing duty. Firmware curves cannot be inferred from RPM.

  Send to CoolerControl from Fan profiles opens a preview of the current
  worksheet. Enable local reads, provide a read token if needed, choose Find
  temperatures and select the equivalent source. Send new graph requires
  a unique name, confirmation and a separate write token. PulseBench creates
  one unassigned graph with the default function and checks its saved points.
  If verification fails, inspect CoolerControl before trying again. Existing
  graphs stay intact. No assignment is made by the graph upload.

  Assign existing profile is a separate live operation, available only with
  local reads enabled. It uses an existing controller graph, never a local
  worksheet. Verify hardware identity, source, controller functions and minimum
  fan duty in CoolerControl first. Each assignment requires a confirmation and
  a one-use control token prompt. PulseBench checks the channel, daemon status
  and graph again before issuing a single profile assignment. No automatic retry.
  Check CoolerControl for actual response or an uncertain assignment. Pumps,
  read-only channels, missing limits and fan-stop curves are excluded.
  Assignments may persist after closing PulseBench. Monitor only stops requests
  and does not revert prior assignments. Use CoolerControl to change them.

Average and peak temperature
  Select a completed Capture or Benchmark, then Temperature summary.
  It displays each sensor's arithmetic average, highest recorded value,
  peak timestamp and sample count, using only readings inside that window.
  Missing or invalid readings are skipped. The highest recorded value may
  miss a brief spike between snapshots. Existing saved windows work too.
  The selected recording interval applies to captures and benchmarks too.

Detected hardware
  Settings -> Hardware & Privacy -> Detected hardware shows CPU model strings, board information,
  usable memory, graphics by observed PCI/DRM device IDs and bound driver, block
  devices and hwmon channels reported by Linux. No model, fan header or
  capability is inferred from a benchmark profile. No drivers are installed.
  Graphics adapters are logged separately where Linux exposes readings.
  Sensor tracks use the reported device path and channel as well as the label.
  Devices with missing telemetry are not reported as having zero readings.
  Suspended GPU telemetry is skipped. This is not a complete PC parts list:
  driver-only metrics, DIMM model/capacity and physical fan wiring may not
  be exposed. No device serial numbers are collected by this inventory.
  Older recordings stay unchanged. Old (generic) and new (device-qualified)
  series are separate because old rows cannot be attributed retroactively.

First run
  A fresh install starts recording as soon as PulseBench opens, with no
  setup wizard or other required downloads. The recorder indicates when
  data has been saved. Start at login is preselected on a fresh install;
  updating keeps your last choice. In Benchmarks, Smallpt and C-Ray are
  already bundled and only run when started. More profiles in the Phoronix
  catalog are optional and can need internet, development tools or other
  dependencies; they are not installed automatically.

Suggest-only case-fan comparison
  Run pairs must have the same recording interval throughout, comparable observed
  timings, the same shared fan count and at least 80% temperature sample coverage.
  Runs with a gap over twice the interval are rejected.
  Compare two locally recorded benchmark runs in Benchmarks -> Suggest a
  case-fan curve. Manually apply each case-fan curve and use the fan tag
  to record its points. Use the same workload/preset and three passes per
  run. Keep the verified header, temperature source, other settings and
  room conditions comparable. Pick one temperature channel observed in
  both runs. The tool can favor the cooler of the two tested curves when
  the score stays comparable, or show that there is no clear winner.
  Five actual samples per run are required for the selected temperature
  channel. The recommendation rules are conservative heuristics, not
  a safety certification or proof of causation. RPM is not measured noise.
  No new curve points are generated, and nothing is applied automatically.

Sensor calibration
  Open Settings -> Recording, Capture or Benchmarks and select calibration.
  Select 30 seconds, 1 minute (default) or 5 minutes. A longer run can help
  with slower sensors. Calibration checks the selected group every 0.5 s.
  Choose all sensors, network, CPU/GPU/memory, fans, temperatures, or
  storage and power. Network includes interface counters. With process
  monitoring enabled and the optional helper, session rates are represented
  by attributed UDP and TCP bytes per poll. Idle devices may not change.
  Calibrate before a benchmark, ideally while the game or app is active.
  The default checkbox saves the result immediately for the whole recorder.
  Uncheck it to preview only. Stop, failed and inconclusive tests make no change.
  Changes are observations. A steady value cannot establish the true refresh rate.

  The fastest median gap among qualifying channels selects the largest available
  interval no longer than that gap, with a 1-second minimum. A qualifying sensor
  needs at least four observed changes, three measured gaps and 90% coverage.
  The test requires at least 80% of scheduled polls and a mean gap up to 0.75 s.
  Raw calibration samples stay out of history. No fan settings change.
  One-second recording produces up to 86,400 samples per day, 20 times the
  default rate. Watch disk space and CPU usage. Settings -> Recording lets
  you choose a slower interval. Existing readings retain their original timestamps.

Interface
  PulseBench shares the same high-contrast desktop theme, status colors,
  table styles and primary action treatment throughout its windows and
  installer. KDE still supplies native window decorations and file pickers.
  Installing registers the PulseBench icon in your application menu.

Timeline presets and selectable chart lines
  The default CPU + cooling view keeps temperatures and a small fan panel
  aligned on time; other presets cover CPU/RAM, graphics, fans, storage,
  board/DIMM temperatures and reported power. Each starts with a manageable
  number of tracks. Click Sensors to turn any recorded channel on or off.
  Edit as Custom → Show selected overlays the chosen lines on the same time axis in Custom
  sensors. The last custom combination is remembered; choosing another
  preset does not change it. Selection changes the display, not what is
  recorded or how often. Channels not readable in the window remain blank.
  With mixed units, values have independent scales: up to two printed axes
  and all scale ranges in the scrollable legend. A crossing does not mean the
  values are equal. Dots are real readings. Turn off connecting lines in
  Edit as Custom if you prefer points only. Focus the plot and press Left/Right
  to inspect samples, or Home/End to jump to the first/last one shown.

Timeline clock and time spans
  Axis labels are aligned to the PC's local clock and use AM/PM. Zooming in
  or out automatically chooses readable major time marks, and the wheel
  keeps the time under the pointer anchored when within history. Choose
  Set time span from the range menu for an exact window in seconds, minutes,
  hours or days (5 seconds to 7 days). Quick presets remain.
  Timestamp labels do not create readings or make hardware poll faster.
  A narrow window can contain zero or one observation at the selected
  background cadence. No extra system or network clock polling is needed.
  Calibration shows actual mean spacing between poll attempts and a median
  observed change gap when a sensor changed enough. These are not exact
  hardware refresh rates. The selected checkbox controls automatic application.
  On-screen times use AM/PM; CSV exports keep unambiguous UTC timestamps.

Optional process context
  Network only saves app names and traffic while recording. With the
  optional Linux helper, Timeline -> Processes shows TCP and UDP byte counts
  and rates. Traffic in view totals complete measured intervals. Up to 128
  app/protocol pairs are saved per interval. Counts include IP headers and
  local connections. Game launchers, relays and Wine may appear separately.
  Without the helper, Network only saves the top 12 direction/app rates
  for established TCP sockets visible at both samples. UDP and connections
  that close between samples are missed. Other process modes use systemd
  counters or this TCP fallback when the helper is unavailable.
  No content, addresses, ports, socket IDs or PIDs are saved in the database.

  Optional helper for Bazzite x86-64 (systemd, cgroup v2 and libbpf.so.1)
  Use Settings → Dependencies → Enable helper and review the changes.
  Keep the app unprivileged. This enables a private Unix
  socket at boot. The root service counts traffic for your user manager
  cgroup on demand and exits after 65 seconds without requests. Open the
  game after monitoring starts for best results. Existing sockets, shared
  sockets, accepted server connections, processes outside the desktop
  session and very busy intervals may be missed. The maps retain up to
  16,384 socket entries. A restart starts a fresh baseline. Use recording
  intervals below 65 seconds. To disable the helper, use Revoke helper
  in Settings → Dependencies.

  In Settings -> Hardware & Privacy -> Process context, turn on process context for captures and
  benchmarks only, or whenever the Timeline is recording. Off is the default.
  PulseBench reads bounded Linux counters under your own account only. It
  stores recognized running app names and process counts, and up to five
  process groups by CPU use between consecutive readings. It also saves
  the largest RSS groups, visible DRM graphics and compute engine time by
  app and adapter, and rates for systemd app units with existing IP
  accounting. Shared pages can inflate summed RSS. Unit network figures
  can include helper processes. Permission limits, brief jobs and engines
  without usage counters leave gaps. PulseBench does not enable accounting.
  An integrated GPU notice flags activity for review. It cannot establish
  intent or prove which GPU rendered the foreground game. One core equals
  100%, so a multicore group can exceed 100%. The sample interval, permissions
  and available names limit what can be detected. Process counts are not tab
  counts and do not identify the foreground window or prove cause.
  In Timeline click a point and choose Processes, or use Show CPU peak in
  view. The tool only shows context saved with that exact reading. It cannot
  reconstruct earlier activity, disk use by process, or GPU activity that was not sampled.
  Names and counts stay in your local history; no commands, window titles,
  browser URLs or tab data are read, and process context isn't in CSV exports.
  Turning off stops new entries. Use Clear saved process context to remove
  older entries from the active history, preserving other recordings.

Wi-Fi and gameplay diagnostics
  The Wi-Fi preset shows detected interfaces' link status and, where the
  kernel exposes them, signal and RX/TX rates. It sends no monitoring
  packets and does not collect SSIDs or network addresses. Missing signal
  is not zero, and throughput is not ping, packet loss, or internet health.
  Capture -> Gameplay diagnostics opens a MangoHud log you already have.
  Confirm the local start time and align it with PulseBench history. You
  can toggle FPS, frame time, and the Wi-Fi tracks. This shows nearby
  observations, not the cause of a crash or disconnection.
  Show in Timeline adds FPS and frame-time tracks for this app session.
  It preserves the actual timestamp of the lowest logged FPS and highest
  logged frame time per second. These are sample extrema, not per-frame
  1% lows. In Sensors you can turn either track and individual Wi-Fi
  sensors on or off. Nothing is automatically installed or enabled in
  Steam, and the CSV file is not changed. Remove Timeline overlay clears
  the active in-memory import; it also goes away when PulseBench closes.

Settings → Dependencies shows optional tools, missing settings and admin actions.
Revoke helper stops the privileged network service for your account and disables
its socket at boot. Stop recording apps separately to disable TCP logging too.
Revoke access restores monitor only and stops future automatic lighting changes.
It leaves applied curves and colors alone. Disconnect games requires Steam to
be closed and removes only exact PulseBench launch commands after a backup.
History and shared packages stay installed. PulseBench stores no admin password.
