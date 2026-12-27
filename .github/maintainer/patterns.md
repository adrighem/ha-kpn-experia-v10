# Maintainer Patterns

## Router API support

- Real router responses can vary by firmware state. Preserve tests around API error handling and add fixtures for every newly observed router response shape.
- Firmware `V10.C.25.08.15` can deny optional `NeMo.Intf.eth0` traffic stats and `NMC.Wifi` status calls with application error `13`; avoid warning spam when core data still updates.
- Firmware `V10.C.25.08.15` can also deny `Devices.Device.guest` with application error `13`; after first data is available, preserve the last device list and avoid warning spam.
- Firmware `V10.C.25.08.15` also has a 30-minute router HTTP session timeout; stale-session handling should renew context from multiple auth response shapes, including core-service error `13`, and should include tests for each observed shape.
- Around session renewal, the router can briefly report placeholder zero values for uptime and traffic counters even though the session recovers. Preserve previous nonzero values for those fields to avoid history dips.
- Prefer proactive context renewal before the 30-minute timeout when possible; keep reactive retry handling as a fallback.
- Prefer `NMC.Guest` for guest Wi-Fi get/set, with `sah.Device.WiFi.Radio` as fallback.

- Device records are untrusted input: `ULinks` may carry a link `Type` of `default` with the VAP name only in `Key`, and one MAC can appear in several records (IPv4 and IPv6, LAN and guest). Merge first, classify and filter afterwards.
- A partial device answer must never be reported as a complete list. Raise instead, so the coordinator keeps the previous list.
- Optional lookups (DHCP reservations, guest tree) must be listed in `_OPTIONAL_PERMISSION_DENIED_SERVICES`, otherwise error `13` resets the shared login context.

## Release hygiene

- Release notes generated before `include-commit-authors` was enabled lack author credit. Check the first release after a config change by hand.

- After release-please merges a release PR, feature branches created before the release can carry stale `manifest.json` versions. Check branch manifests before merging follow-up fixes.
- Release-please PRs from `release-please--branches--master` show `Tests` and `HACS Validation` PR-event runs as `completed`/`action_required` with zero jobs. This is GitHub withholding secrets (including `GITHUB_TOKEN`) for PR events from branches it treats as fork-like, not a real CI failure. Verify the same commits passed push-event checks on master before merging; do not wait on the stuck PR-event runs.

- A merge commit repeats the pull request title in the release notes when that title is a `feat` or `fix`. Give such pull requests a `chore` title or squash-merge them, and check the release pull request before merging.
- `refs #N` in a commit body is rendered as "closes #N" in the release notes and closes the issue on release. Leave the reference out when an issue must stay open.

## Validation

- Minimum local verification for code changes: run the CI-style pytest command from `.github/workflows/tests.yml`.
- HACS and hassfest results should be checked through GitHub Actions before release.
