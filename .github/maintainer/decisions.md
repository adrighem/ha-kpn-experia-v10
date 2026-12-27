# Maintainer Decisions

## 2026-12-27 - Access point, signal and authentication attributes (`ISSUE:24`)

- Data from the reporter of `ISSUE:21` (Experia Box V10A, two SuperWifi 2 `WE620242s` on firmware `SW2.C.26.15.00`, cabled to the router): the MAC in a client's link key (`_<mac>_vap2g0priv`) equals the access point's own `PhysAddress`, not a per-radio BSSID. So `access_point_mac` is read from the link key and `access_point` is the `Name` of the device record with that MAC. No BSSID mapping is needed.
- The name is resolved before the wired filter, because the access point itself is a wired device.
- `SignalStrength` and `AuthenticationState` were only seen on a client of the router's own radio (`Layer2Interface: wl1`, link `vap2g0priv` typed `wifi`). The full record of a client behind a SuperWifi has neither field. They are read from the client's own record, for Wi-Fi clients only.
- `signal_strength` is only exposed for a connected client and only when negative. Assumption, not confirmed by router data: a disconnected client keeps a stale value and `0` means no measurement.
- Clients on the router's own Wi-Fi get no `access_point` (the key has no MAC). Open owner choice: report the router itself there.
- An access point is inherited in a topology tree only from a parent that is itself a VAP node, same rule as the band.
- Not verified: access points with a wireless uplink, other access point models, the meaning of the access point's `Alternative` MAC list. Not live-tested: the owner's network has no KPN access point.

## 2026-12-27 - A typed Ethernet link reads `ethernet`, also with the `ssw_sta` tag

- Live test on a network where the router's Wi-Fi is off and all clients sit behind third-party access points on one wired port: every client has a typed `ethernet` uplink and no VAP name. Since `v3.5.0` all 10 device trackers were unavailable, because `PR:18` stopped treating the `ssw_sta` tag as Wi-Fi and wired tracking was off. The 10 trackers were exactly the 10 clients tagged `ssw_sta`.
- Considered and rejected by the owner: reporting such clients as `unknown` so they are tracked with wired tracking off. It was implemented, verified live, and reverted the same day.
- Decision: keep the `PR:18` behaviour. The router's link type wins, the client reads `ethernet`, and it is filtered when wired tracking is off. Networks with access points of another brand enable "track wired devices". The README says so; the next release notes should repeat it for people who lost trackers on `v3.5.0`.
- On this router `SSWSta` holds only empty placeholders (no association MAC, no band support), so it gives no band or access point information here.

## 2026-12-27 - Classify Wi-Fi from the virtual access point name (`ISSUE:21`)

- Link evidence is parsed once per record into `LinkInfo(connection_type, wifi_band)` in the pure module `discovery.py`. Precedence: typed uplink, then a VAP name in the uplink key, then a VAP name in the node key or interface fields, then the older tag and interface rules, then the topology parent.
- The band is read from the VAP name (`vap<band>g<n>`), with no fixed list of names. An unknown band number means Wi-Fi with the band omitted.
- A band is inherited only from a parent that is itself a VAP node, never from a node's uplink interface: an extender's backhaul band says nothing about its clients. A typed Wi-Fi link without a VAP key does not borrow the interface band either. A wrong band is worse than an omitted one.
- Connection type and band always come from the same record when duplicate MAC records are merged.
- `wifi_band` is exposed only when known. `access_point_mac`, the access point name, signal strength and authentication state wait for router data from the reporter. `SSWSta.AssociationMACAddress` is never used: in the reported record it is the client's own MAC.

## 2026-12-27 - Keep the login context on application errors

- A router application error that is not about authentication no longer resets the shared login context; transport and unexpected errors still do. Before, one failing optional call forced a new login for all concurrent calls.
- A failed request clears the context only if it is still the one the request was sent with, so a late failure cannot discard a context a concurrent call just renewed.
- Accepted risk: an expired session reported in a form not recognised as authentication keeps the dead context. Backstop: when any core fetch (devices, router info, WAN info) fails for a reason other than a denied endpoint, the coordinator calls `reset_session()` after the poll, so the next poll logs in again. Cost: one login per poll, only while a core fetch is failing.
- Parental control: the per-device switch reports unknown until schedules were fetched once. A failed `getSchedule` lookup only counts as "no schedule" for router application errors; transport and authentication failures propagate, so a real schedule is not replaced on a guess.

## 2026-12-26 - Harden device discovery before extending it for `ISSUE:21`

- A code review prompted by `ISSUE:21` found robustness defects in the device path that are independent of the feature request. Decided to fix those first on `fix/device-discovery-robustness` and to plan the feature separately in `work/backlog.md`.
- Only the `Active==true` device query is required for a complete view. A client missing from the inactive query still reads as not connected, so a failed inactive query is tolerated. A failed active query needs the LAN topology to succeed, otherwise `get_devices` raises and the coordinator keeps the previous list. The guest topology stays optional.
- The wired filter runs once, after duplicate MAC records are merged. Filtering per record let a duplicate untyped record bypass the filter.
- Duplicate MAC records merge with the active record leading (the newer one on a tie). The other record only fills gaps: an IPv4 address and a known connection type.
- The DHCP reservation lookup is optional metadata: permission denied no longer resets the shared login context, and the lookup is bounded to 10 seconds.
- After the first poll, a failure of all three core fetches (devices, router info, WAN info) on more than three consecutive polls raises `UpdateFailed` so entities become unavailable. Three fully failed polls are tolerated (owner decision), because session renewal on firmware `V10.C.25.08.15` can fail one whole poll (`ISSUE:11`). Partial failures keep using cached values as before.
- Not changed, by decision: `ssw_sta` alone stays non-evidence of Wi-Fi (`PR:18`), and the existing `ip_assignment` and `connection_type` attributes keep the string `unknown` because templates depend on it. New optional attributes will be omitted when the router gives no data.

## 2026-12-04 - Merge release PR despite stuck PR-event CI

- `PR:19` (release 3.5.0) sat open with `Tests` and `HACS Validation` PR-event runs stuck at `completed`/`action_required` with zero jobs and zero check-runs; `mergeStateStatus` was `UNSTABLE`.
- Diagnosis: release-please opens its PR from the `release-please--branches--master` branch, which GitHub treats as fork-like for PR events, so secrets (including `GITHUB_TOKEN` as needed by `release-please-action` and the validation steps) are withheld and the workflows never start jobs. Same pattern seen on `PR:17` (release 3.4.0) in November.
- Decided to merge `PR:19` with owner approval without waiting for the PR-event checks, because the identical commits already passed all push-event checks on master (`Tests` 3.12/3.13, `HACS Validation`, `release-please` all green) and the diff was the standard 3-file release-please bump.
- After merge, push-event CI on master ran green and release-please published tag `v3.5.0`.
- Follow-up candidate (not done this run): make release-please push tags directly to master (`release-please` extra-files mode without PR) or document the `action_required` PR runs as expected noise, so future release PRs do not look blocked.

## 2026-07-05 - Proactively renew context before router session timeout

- Follow-up question asked whether the integration can prevent reconnect symptoms instead of only handling the first expired-session response.
- No separate router refresh-token endpoint was found. The practical renewal mechanism is to create a new context with `sah.Device.Information:createContext`.
- Decided to track context creation time and renew the cached context after 25 minutes, before the reported 30-minute router timeout.
- Decided to keep reactive stale-session retries as a backstop for routers that invalidate contexts earlier or return unexpected auth failures.
- This supersedes the earlier same-day decision not to schedule proactive relogins; the implementation is small and stays inside the existing login lock.

## 2026-07-05 - Preserve transient zero values around session renewal

- `ISSUE:11` reporter confirmed `v3.2.4` keeps the router session active after timeout, but reported a brief uptime graph dip to `0` near reconnect.
- Initial decision was not to schedule proactive reloads/relogins because the existing renewal path worked and proactive refresh added timing complexity. This was superseded later the same day by the 25-minute proactive context renewal decision.
- Decided to preserve previous uptime when a successful poll briefly returns uptime `0` after previous nonzero data. A real reboot should still be visible on the next nonzero lower uptime value.
- Decided to preserve all-zero traffic counters after previous nonzero counters and not advance the throughput baseline while those preserved counters are reused.
- Decided to accept all-zero traffic counters when a lower nonzero uptime confirms a real router reboot.

## 2026-07-05 - Prefer NMC.Guest for guest Wi-Fi

- The Domoticz Experia v10 plugin uses `NMC.Guest` for guest Wi-Fi get/set after moving away from scanning `sah.Device.WiFi.Radio`.
- Decided the Home Assistant integration should use `NMC.Guest` as the primary guest Wi-Fi endpoint because `sah.Device.WiFi.Radio` has been fragile on firmware `V10.C.25.08.15`.
- Kept the existing `sah.Device.WiFi.Radio` UID flow as fallback for older firmware or routers that do not expose `NMC.Guest`.

## 2026-07-05 - Broaden stale-session renewal handling

- `ISSUE:11` reports that firmware `V10.C.25.08.15` stops updating after the router's 30-minute HTTP session timeout.
- No exact expired-session payload was provided, so the fix targets likely router-auth response shapes while preserving single-retry behavior.
- Decided to extract auth errors from root, `status`, and `data` objects and to retry once on non-JSON router responses, which likely represent a login page after timeout.
- Decided to reuse cached contexts with empty cookies inside the login lock, because request handling already treats an empty cookie as valid.
- Compared the Domoticz plugin and found it retries router error `13` after clearing context, which likely explains why it recovers from the timeout.
- Decided to retry error `13` for core services, but keep known optional endpoints (`Devices.Device.guest`, `NeMo.Intf.eth0`, `NMC.Wifi`) as permission-denied partial failures so the `ISSUE:8` behavior remains intact.

## 2026-06-28 - Suppress recurring device permission-denied warnings after initial load

- `ISSUE:8` received a post-release follow-up after `v3.2.2`: firmware `V10.C.25.08.15` can also deny `Devices.Device.guest` with router error `13`.
- Decided device permission-denied failures should stay fatal during initial setup/first refresh, because setup validates router access through device discovery.
- Decided recurring coordinator refreshes should preserve the previous device list and debug-log device permission denials, matching the non-fatal behavior users expect once core data is already available.

## 2026-06-27 - Handle optional endpoint permission denials

- `ISSUE:8` reports repeated warning logs on firmware `V10.C.25.08.15` when optional endpoints `NeMo.Intf.eth0` and `NMC.Wifi` return router error `13`, `Permission denied`.
- Decided to classify router error `13` as a distinct permission-denied API error.
- Decided optional permission-denied failures should be debug-level coordinator logs, not warnings, because core data can still update and warning spam repeats every polling interval.
- Kept unexpected partial failures at warning level and critical first-run failures as hard update failures.

## 2026-06-11 - Establish maintainer baseline

- Captured GitHub backlog manually because the skill's triage script is unavailable locally.
- Confirmed there are no open issues and no open pull requests.
- Recorded `ISSUE:4` as recently resolved by `PR:5`.
- Updated the current branch manifest version from `3.1.1` to `3.2.0` to avoid regressing the already-published release version if this branch is merged later.
