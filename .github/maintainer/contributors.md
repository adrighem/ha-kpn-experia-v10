# Maintainer Contributors

## rason92

- Reported `ISSUE:4`, repeated `sah.Device.WiFi.Radio` errors / log spam.
- Reported `ISSUE:8`, repeated optional endpoint permission-denied warnings on firmware `V10.C.25.08.15`.
- Followed up on `ISSUE:8` after `v3.2.2` with a new `Devices.Device.guest` permission-denied warning.
- Signal quality: useful real-device bug report.

## gschot

- Reported `ISSUE:11`, stale router session after the router's 30-minute timeout on firmware `V10.C.25.08.15`.
- Confirmed `v3.2.4` keeps the router connection active, then reported a follow-up uptime graph dip to `0` around reconnect.
- Signal quality: actionable real-device report, but exact expired-session payload/logs are still unknown.

## Rob801801

- Proposed `ISSUE:16` and delivered `PR:18` (device tracker `ip_assignment` and `connection_type`), released in `v3.5.0`.
- Signal quality: thorough proposal, live-router validation, synthetic test fixtures, honest about untested paths.

## Paul9471

- Reported `ISSUE:21`, clients behind an extra access point shown as wired, plus a request for band, access point, signal and authentication attributes.
- Signal quality: real-device observation with an anonymized record. Firmware version and a full record are still missing.

## adrighem

- Repository owner and primary maintainer.
