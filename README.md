# KPN Experia Box v10 Integration

<p align="center">
  <img src="custom_components/experiaboxv10/brand/icon.png" width="150" alt="KPN Experia Box v10 Logo">
</p>

*Because your ISP-provided router doesn't have to be a black box.*

This integration wrangles your ZTE H369A (Experia Box v10) into Home Assistant. It speaks both the old language and the shiny new "KPN Software" (V10.C.26.02.06+) dialect, giving you full visibility and control over your home network.

**Note:** This is a modernized and significantly expanded fork of the original [experia-v10-device-tracker](https://github.com/kadima-tech/experia-v10-device-tracker).

## 🚀 What it does

*   **Who's home?** Tracks all connected devices (wired and wireless) using robust network topology traversal. Optionally disable device tracking if you only want router metrics and controls.
*   **Parental Control:** Monitors device internet access schedules and lets you block or unblock internet access for individual connected devices with dedicated switches. A switch shows an unknown state until the schedules have been read from the router at least once (some firmware denies access to them).
*   **Speed & Greed:** Monitors real-time download/upload speeds and total data consumption.
*   **Vitals:** Keeps an eye on your External IP, WAN link status, active client count, and router uptime.
*   **Intruder Alert:** Triggers a diagnostic sensor when a wild new device appears on your network.
*   **The Big Buttons:** Reboot the router, toggle Global Wi-Fi, or toggle Guest Wi-Fi directly from your dashboard.

## 📦 Installation

Grab it via the **Marketplace** (Home Assistant 2026.11 or newer, where it replaces HACS):

1. **Settings** > **Marketplace**.
2. Select **Add from link** (upper right), enter `adrighem/ha-kpn-experia-v10` and select **Add**.
3. Choose **Integration** under **Type** if asked, then select the repository and **Install**.
4. Restart Home Assistant if a repair asks for it.

On Home Assistant older than 2026.11, use [HACS](https://hacs.xyz/) instead:

1. HACS > Integrations > 3 dots (top right) > Custom repositories.
2. Add `https://github.com/adrighem/ha-kpn-experia-v10` as an **Integration**.
3. Download "ExperiaBox v10".
4. Restart Home Assistant.

## ⚙️ Configuration

Forget YAML. This is the future.

1. Go to **Settings** -> **Devices & Services**.
2. Click **Add Integration** and search for **ExperiaBox v10**.
3. Punch in your router's IP, username (usually `admin`), and password.
4. Enjoy the data.

## 🏷️ Device tracker attributes

Each scanner entity exposes `ip` (preferring IPv4), `ip_assignment`
(`dynamic`, `reserved`, `static`, or `unknown`) and `connection_type`
(`ethernet`, `wifi`, or `unknown`). Guest Wi-Fi is reported as `wifi`.
The router only knows its own link to a client. A Wi-Fi client behind an
access point of another brand, connected to the router by cable, is therefore
reported as `ethernet`; enable the option to track wired devices to track it.
Wi-Fi clients behind an extra access point or mesh node are recognised through
the name of the virtual access point (such as `vap5g0priv`) in their link.
Wi-Fi clients can also have `wifi_band` (`2.4GHz`, `5GHz`, or `6GHz`); the
attribute is omitted when the router does not report the band or the client is
not on Wi-Fi.
A Wi-Fi client behind a KPN access point (such as the SuperWifi) also has
`access_point_mac`, the MAC address of that access point, and `access_point`,
its name on the router. Both are omitted for clients on the router's own Wi-Fi.
Clients on the router's own Wi-Fi can have `signal_strength` (in dBm, only
while connected) and `authentication_state` (`true` or `false`); the router
does not report these for clients behind an access point.
All of these are omitted rather than guessed when the router gives no data.
DHCP reservations are cached for five minutes. If their lookup fails, DHCP
assignment is `unknown` until the next successful refresh; device discovery
continues. Disconnected clients retain the metadata reported by the router,
which describes their last known connection rather than a current link.

If the router answers only part of a device query, the previous device list
is kept rather than marking connected clients as away. If the router cannot be
reached for more than three polls in a row, the entities become unavailable
until it responds again.
