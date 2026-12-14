# Contributing to PulseBench

## Testing the beta

Use the [installer and setup guide](README.md#install-and-start-recording) for a normal desktop test. A successful test can be as simple as opening Timeline and confirming that a few readings appear. Changing fan settings, installing privileged services and running stress workloads are optional.

[Report a problem or suggest a feature](https://github.com/unexpear/PulseBench/issues/new/choose). Search existing issues first. Give the PulseBench version, Linux distribution, desktop session, installation method and steps to reproduce the problem. For hardware issues, include the relevant CPU, GPU or motherboard model only if needed.

## Keep personal data out of public reports

Use invented examples. Avoid posting the history database, raw logs, Steam files, controller configuration or HTML reports. They can contain game titles, session times, file paths, identifiers or access tokens. Check screenshots for desktop notifications, usernames, hostnames, account IDs and network details. Crop to the app window and remove metadata before sharing. If you find a security problem, avoid putting sensitive details in a public issue.

## Submitting changes

1. Fork the project, create a branch from `main` and follow [BUILD.md](BUILD.md) to set up Python 3.12.
2. Keep monitor-only as the default. Discovery should work without privileges. Show users what an optional change will do and ask for confirmation before making it. Test the decline and failure paths.
3. Add a regression test for a bug fix. Use temporary profiles and simulated services. Run the following from the project root.

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -B -m unittest discover
QT_QPA_PLATFORM=offscreen .venv/bin/python -B pulsebench.py --self-test
```

4. Add files needed in the installer source bundle to `sources.txt`. Keep generated binaries and private diagnostics out of Git. For screenshots, use fabricated data in an isolated profile and allow only the reviewed image names in `.gitignore`.
5. Review the staged diff and open a pull request describing the change, what you tested and any remaining limitations. Tell us which actions used simulated services and which ran on physical hardware.

The original application is licensed under [GPL-3.0-or-later](LICENSE). Preserve existing license notices and document any additional third-party dependencies.
