# Maintainer Backlog

Updated 2026-12-27. Everything marked done shipped in `v3.6.0` (`PR:22`, released 2026-12-26). Verified by unit tests (283 on Python 3.12 and 3.13) and by a live run on a real Home Assistant (Core 2026.12.3, Python 3.14) on 2026-12-27.

Live run confirmed: the integration loads, polls succeed with one login, the 10 device trackers and their parental switches came back under their existing entity IDs (they had been unavailable since `v3.5.0`), no warnings or errors. Not confirmed live: `wifi_band` (this network has no VAP data), the 25 minute login cadence over a longer run, failure paths.

Done: A1, A2, A3, A4, B1, B2, B3, B6, B7, B8.
Implemented, not released: A5, A6, A7 (`ISSUE:24`) on local branch `feat/access-point-attributes`, from router data the reporter posted on `ISSUE:21` on 2026-12-27. See `decisions.md`.
Open: B4, B5 (need a live Home Assistant to verify).

Open questions found during implementation:

- If only the device query keeps failing while router info succeeds, the previous device list is served indefinitely. Failing the whole update would take every sensor down on firmware that denies the device query, so this needs an owner decision (for example: mark only trackers unavailable after the tolerated number of failed device polls).
- A malformed parental schedule answer parses to an empty result and counts as fetched. It is unknown whether the router omits `scheduleInfo` when no schedules exist, so this was left alone.
- `parental.py`: any truthy `status` counts as an existing schedule, and `value="Disable"` with `override="Enable"` reads as blocked. Preserved as found; needs router data.
- `api.py` is about 650 lines, still above the 500 line guideline. The next candidates are the Wi-Fi and guest Wi-Fi switches and the login context handling.

## Track A - `ISSUE:21`: connection details and access point identification

Status: about 30% covered by `v3.5.0` (`connection_type` exists, attribute plumbing exists). The reporter's own record is misclassified: `ULinks[].Type` is `default` and the VAP name sits only in `ULinks[].Key`, so the client reads as `ethernet` and is dropped when wired tracking is off.

Evidence precedence for `connection_type`:

1. Per link: an explicit `wifi`, `wifiguest` or `ethernet` type. Otherwise a VAP name in the link `Key`. Across links, Wi-Fi beats Ethernet (as today).
2. A VAP name in `InterfaceName` or `Layer2Interface`.
3. The existing tag and `wl`/`eth` interface rules. `ssw_sta` alone stays non-evidence.
4. The parent link in a topology tree, else `unknown`.

Parsing rules (no fixed VAP list):

- Link key: `^_?((?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2})_(.+)$`, case-insensitive. The MAC prefix alone does not imply Wi-Fi.
- VAP name: `^vap(\d+)g\d+`, case-insensitive. Band 2 is `2.4GHz`, 5 is `5GHz`, 6 is `6GHz`. Any other number means Wi-Fi with the band omitted.

Steps, one commit each:

| Step | Change | Tests | Blocked on |
| --- | --- | --- | --- |
| A1 | New pure module `discovery.py`: move `Device`, record parsing, topology parsing and merge out of `api.py`. No behaviour change. New file, needs owner approval. | Existing suite stays green. | Approval |
| A2 | `Device` becomes a frozen dataclass. New optional fields default to `None`. | Positional construction with 4 and 6 arguments still works. | A1 |
| A3 | Frozen `LinkInfo(connection_type, wifi_band, access_point_mac)` parsed once per record; the wired filter and the attributes both consume it. Fixes the misclassification. Ship as a patch release. | The issue record with a synthetic MAC, wired tracking on and off, both parse paths; 2.4, 5 and 6 GHz; guest VAP; unknown band; `_<MAC>_ETH0`; typed Ethernet plus `ssw_sta`. | A2 |
| A4 | Expose `wifi_band` on the tracker, omitted when unknown. Update README. | Attributes for Wi-Fi, wired and unknown clients; values preserved on a failed poll; merge keeps band and type together. | A3 |
| A5 | Expose `access_point_mac`. | Upper-cased; never taken from `SSWSta.AssociationMACAddress`. | Reporter confirms the key prefix is the serving BSSID |
| A6 | `access_point` name: map radio BSSIDs to the physical node. | Several BSSIDs resolve to one node. | Router data: the access point's own record and its BSSID list |
| A7 | `signal_strength`, `authentication_state`. | Numeric signal never carries the string `unknown`; `False` and `0` survive. | Router data: a full client record plus the station objects |

Information to request from the reporter (draft for owner approval, not posted): firmware version; a sanitized `Devices get` record with `full_links` for one affected client, online and offline; the record of the access point itself; a sanitized `Devices.Device.lan` topology answer.

Conventions: existing attributes keep the string `unknown`. New optional attributes are omitted when the router gives no data.

## Track B - Generic improvements

| Step | Change | Why | Size |
| --- | --- | --- | --- |
| B1 | `devices_by_mac` on `ExperiaBoxV10Data`; shared `ExperiaBoxV10ClientEntity` base holding `_mac` and `_device` for tracker and parental switch. | Removes two duplicated linear scans; a new attribute becomes one field plus one name. | Small |
| B2 | Narrow the broad `except Exception` in `_request`: do not reset the login context on errors that are not authentication related. | One failing optional call currently costs every caller a new login. | Small, needs care |
| B3 | Parental switch: report unknown rather than "allowed" when schedules were never fetched. | Wrong state on firmware that denies `Scheduler`. Visible behaviour change. | Small |
| B4 | Restore tracker entities from the entity registry at startup; remove entities when wired or device tracking is switched off. | A client the router no longer lists shows `unavailable` rather than `not_home` after a restart. | Medium |
| B5 | Tracker `device_info` and `ip_address`: follow current Home Assistant `ScannerEntity` conventions. | Trackers hang off the router device without their own MAC connection. Affects naming, so its own release note. | Medium, verify against a live Home Assistant |
| B6 | Extract parental control from `api.py` into its own module. | `api.py` is about 800 lines against a 500 line guideline. New file, needs owner approval. | Medium |
| B7 | Test harness: give the `conftest.py` mocks `available`, `device_info` and a real `UpdateFailed` class; add tracker setup tests (added once, late arrivals, no duplicates). | Several defects found in review were invisible to the suite. | Medium |
| B8 | Issue template asking for router model, firmware, Home Assistant version and sanitized debug logs. | Every recent report needed that follow-up. New file, needs owner approval. | Small |

Suggested order: commit and release the robustness branch, then A1 to A4 as one feature release, B1 alongside A4, then B7, B2, B3, and the rest as time allows.

## Housekeeping

- The `v3.5.0` GitHub release notes lack author credit for `PR:18`. `CHANGELOG.md` is corrected; editing the published release is a public action and needs approval.
- The `approved` label on `ISSUE:21` did not produce an investigator comment or branch. Check that automation.
