"""API for ExperiaBox v10."""

from __future__ import annotations

from collections import namedtuple
import asyncio
from functools import partial
import logging
from json import JSONDecodeError
import time
from typing import Any
from aiohttp import ClientSession

from .discovery import Device, DeviceParser
from .parental import (
    ParentalSchedule,
    block_call,
    parse_schedules,
    schedule_exists,
    schedule_query,
    unblock_calls,
)

_LOGGER = logging.getLogger(__name__)

RouterInfo = namedtuple(
    "RouterInfo", ["model", "hardware_version", "software_version", "serial_number", "uptime"]
)
WanInfo = namedtuple("WanInfo", ["external_ip", "connected", "link_status"])
TrafficInfo = namedtuple(
    "TrafficInfo", ["bytes_sent", "bytes_received", "packets_sent", "packets_received"]
)


_AUTH_ERROR_CODES = {"196621", "196614"}
_AUTH_ERROR_TEXT_MARKERS = (
    "invalid session",
    "session expired",
    "session timeout",
    "not authenticated",
    "authentication",
)
_OPTIONAL_PERMISSION_DENIED_SERVICES = {
    "Devices.Device.guest",
    "DHCPv4.Server.Pool.default",
    "NeMo.Intf.eth0",
    "NMC.Wifi",
    "Scheduler",
}
_CONTEXT_REFRESH_INTERVAL = 25 * 60
_RESERVATION_CACHE_TTL = 5 * 60
_RESERVATION_TIMEOUT = 10
_DEVICE_ENDPOINT = "ws/NeMo/Intf/lan:getMIBs"
# (expression, required). Clients missing from the inactive query still read as
# not connected, so only the active query is needed for a complete view.
_DEVICE_QUERIES = (
    ("not interface and not self and not voice and .Active==false", False),
    ("not interface and not self and not voice and .Active==true", True),
)
# (network, required). The guest tree is optional on some firmware.
_TOPOLOGY_NETWORKS = (("lan", True), ("guest", False))


class ExperiaBoxV10ApiError(Exception):
    """Base exception for router API errors."""


class ExperiaBoxV10AuthenticationError(ExperiaBoxV10ApiError):
    """Raised when router authentication fails after retry."""


class ExperiaBoxV10PermissionDeniedError(ExperiaBoxV10ApiError):
    """Raised when the router denies access to a specific API endpoint."""


class ExperiaBoxV10Api:
    """API for ExperiaBox v10."""

    def __init__(
        self, session: ClientSession, host: str, username: str, password: str
    ) -> None:
        """Initialize."""
        self._session = session
        self._host = host
        self._username = username
        self._password = password
        self._context_id: str | None = None
        self._cookie: str | None = None
        self._context_created_at: float | None = None
        self._user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        self._login_lock = asyncio.Lock()
        self._reserved_macs: set[str] | None = None
        self._reservations_fetched_at: float | None = None

    def _clear_context(self, sent_with: str | None = None) -> None:
        """Clear cached router login context.

        A failed request passes the context id it was sent with, so a late
        failure cannot discard the context a concurrent call just renewed.
        """
        if sent_with is not None and sent_with != self._context_id:
            return
        self._context_id = None
        self._cookie = None
        self._context_created_at = None

    def reset_session(self) -> None:
        """Force a new login on the next request.

        Backstop for an expired session the router reports in a form that is
        not recognised as an authentication error.
        """
        self._clear_context()

    def _context_refresh_due(self) -> bool:
        """Return true when the cached context should be renewed proactively."""
        if self._context_created_at is None:
            return False
        return time.monotonic() - self._context_created_at >= _CONTEXT_REFRESH_INTERVAL

    def _extract_error_details(self, data: dict[str, Any]) -> tuple[str | None, str]:
        """Extract router error code and text from known response shapes."""
        details: list[Any] = [data]

        for key in ("status", "data"):
            value = data.get(key)
            if isinstance(value, dict):
                details.append(value)

        for detail in details:
            if not isinstance(detail, dict):
                continue

            error_code = detail.get("error")
            error_text_parts = [
                str(detail.get(key, ""))
                for key in ("description", "info", "message", "reason")
            ]

            errors = detail.get("errors")
            if isinstance(errors, list) and errors:
                first_error = errors[0]
                if isinstance(first_error, dict):
                    error_code = first_error.get("error", error_code)
                    error_text_parts.extend(
                        str(first_error.get(key, ""))
                        for key in ("description", "info", "message", "reason")
                    )

            if error_code is not None:
                return str(error_code), " ".join(error_text_parts).lower()

        return None, ""

    def _is_auth_error(self, error_code: str | None, error_text: str) -> bool:
        """Return true when a router error should trigger session renewal."""
        if error_code in _AUTH_ERROR_CODES:
            return True

        return bool(error_text) and any(
            marker in error_text for marker in _AUTH_ERROR_TEXT_MARKERS
        )

    def _should_retry_permission_denied(self, service: str) -> bool:
        """Return true when permission denied likely means the context expired."""
        return service not in _OPTIONAL_PERMISSION_DENIED_SERVICES

    async def _retry_after_auth_error(
        self,
        service: str,
        method: str,
        parameters: dict | None,
        endpoint: str,
        retry_on_auth_error: bool,
        context_id: str,
        error_message: str,
    ) -> dict[str, Any]:
        """Clear cached login data and retry once after an auth failure."""
        self._clear_context(context_id)
        if retry_on_auth_error:
            return await self._request(
                service,
                method,
                parameters,
                endpoint,
                retry_on_auth_error=False,
            )
        raise ExperiaBoxV10AuthenticationError(error_message)

    async def _get_context(self) -> tuple[str, str]:
        """Get context ID and cookie for the JSON API."""
        async with self._login_lock:
            if self._context_refresh_due():
                _LOGGER.debug("Refreshing router context before session timeout")
                self._clear_context()

            # Check if another task already got the context while we were waiting
            if self._context_id and self._cookie is not None:
                return self._context_id, self._cookie

            from aiohttp import ClientTimeout

            login_url = f"http://{self._host}/ws"
            login_payload = {
                "service": "sah.Device.Information",
                "method": "createContext",
                "parameters": {
                    "applicationName": "webui",
                    "username": self._username.lower(),
                    "password": self._password,
                },
            }
            headers = {
                "Content-Type": "application/x-sah-ws-4-call+json",
                "Authorization": "X-Sah-Login",
                "User-Agent": self._user_agent,
            }

            _LOGGER.debug("Attempting to get context from %s", login_url)
            timeout = ClientTimeout(total=5)
            try:
                async with self._session.post(
                    login_url, json=login_payload, headers=headers, timeout=timeout
                ) as resp:
                    response_headers = resp.headers
                    # If /ws fails, fallback to lan:getMIBs for older firmware
                    if resp.status != 200:
                        _LOGGER.debug("Login to /ws failed, trying fallback")
                        login_url = f"http://{self._host}/ws/NeMo/Intf/lan:getMIBs"
                        async with self._session.post(
                            login_url, json=login_payload, headers=headers, timeout=timeout
                        ) as resp_fb:
                            resp_fb.raise_for_status()
                            data = await resp_fb.json(content_type=None)
                            response_headers = resp_fb.headers
                    else:
                        data = await resp.json(content_type=None)

                try:
                    # The response could have "data" or "status" depending on firmware versions
                    if "data" in data and "contextID" in data["data"]:
                        self._context_id = data["data"]["contextID"]
                    elif "status" in data and isinstance(data["status"], dict) and "contextID" in data["status"]:
                        self._context_id = data["status"]["contextID"]
                    else:
                        _LOGGER.error("Failed to parse contextID. Raw response: %s", data)
                        raise KeyError("contextID not found in response")

                    cookie_header = response_headers.get("set-cookie", "")
                    self._cookie = cookie_header.split(";")[0] if cookie_header else ""
                    self._context_created_at = time.monotonic()
                    return self._context_id, self._cookie
                except KeyError as err:
                    _LOGGER.error("Context key error: %s, raw response: %s", err, data)
                    raise
            except Exception as err:
                _LOGGER.debug("Failed to get context: %s", err)
                raise

    async def _request(
        self,
        service: str,
        method: str,
        parameters: dict | None = None,
        endpoint: str = "ws/NeMo/Intf/lan:getMIBs",
        retry_on_auth_error: bool = True,
    ) -> dict[str, Any]:
        """Make a request to the router API."""
        # Keep the returned pair: the cached one can change while we await.
        context_id, cookie = await self._get_context()

        # Only override default if it's the standard gateway and we know these services need root /ws
        if endpoint == "ws/NeMo/Intf/lan:getMIBs" and service in ("sah.Device.Information", "DeviceInfo", "sah.Device.WiFi.Radio"):
            endpoint = "ws"

        url = f"http://{self._host}/{endpoint}"
        headers = {
            "Content-Type": "application/x-sah-ws-4-call+json",
            "Authorization": f"X-Sah {context_id}",
            "X-Context": context_id,
            "Cookie": cookie,
            "User-Agent": self._user_agent,
        }
        payload = {
            "service": service,
            "method": method,
            "parameters": parameters or {},
        }
        retry = partial(
            self._retry_after_auth_error,
            service,
            method,
            parameters,
            endpoint,
            retry_on_auth_error,
            context_id,
        )
        try:
            async with self._session.post(url, headers=headers, json=payload) as resp:
                if resp.status in (401, 403):
                    return await retry(
                        f"Router authentication failed with HTTP {resp.status}"
                    )

                resp.raise_for_status()
                try:
                    data = await resp.json(content_type=None)
                except JSONDecodeError as err:
                    try:
                        return await retry(
                            "Router returned a non-JSON response after authentication retry"
                        )
                    except ExperiaBoxV10AuthenticationError as auth_err:
                        raise auth_err from err

                # Check for application-level errors
                if isinstance(data, dict):
                    error_code, error_text = self._extract_error_details(data)

                    if error_code is not None:
                        if self._is_auth_error(error_code, error_text):
                            return await retry(
                                f"Router session expired after retry: {data}"
                            )
                        elif error_code == "196618" and service == "sah.Device.WiFi.Radio":
                            _LOGGER.debug("Ignoring 196618 error for WiFi Radio (disabled)")
                            return {}
                        elif error_code == "13":
                            if self._should_retry_permission_denied(service):
                                return await retry(
                                    f"Router permission denied after authentication retry: {data}"
                                )
                            raise ExperiaBoxV10PermissionDeniedError(
                                f"Router API returned permission denied for {service}: {data}"
                            )
                        else:
                            raise ExperiaBoxV10ApiError(
                                f"Router API returned error {error_code}: {data}"
                            )

                return data if isinstance(data, dict) else {}
        except ExperiaBoxV10ApiError:
            # A router application error says nothing about the session, and
            # auth failures already cleared the context before retrying.
            raise
        except Exception:
            self._clear_context(context_id)
            raise

    async def _refresh_reservations(self) -> None:
        """Cache reservations; an unavailable lookup must not stop discovery."""
        if (
            self._reservations_fetched_at is not None
            and time.monotonic() - self._reservations_fetched_at < _RESERVATION_CACHE_TTL
        ):
            return
        self._reserved_macs = None
        try:
            # Optional metadata must not hold up device discovery.
            async with asyncio.timeout(_RESERVATION_TIMEOUT):
                data = await self._request("DHCPv4.Server.Pool.default", "getStaticLeases")
            leases = data.get("status")
            if isinstance(leases, list):
                self._reserved_macs = {
                    str(lease["MACAddress"]).upper()
                    for lease in leases
                    if isinstance(lease, dict) and lease.get("MACAddress")
                }
        except Exception as err:
            _LOGGER.debug("IPv4 reservations unavailable: %s", err)
        # Also throttle failed lookups, without treating stale data as current.
        self._reservations_fetched_at = time.monotonic()

    async def _query_device_records(self, service: str, method: str, parameters: dict[str, str]) -> list[Any]:
        """Return the record list of a device query; empty on an unexpected shape."""
        data = await self._request(service, method, parameters, endpoint=_DEVICE_ENDPOINT)
        status = data.get("status")
        return status if isinstance(status, list) else []

    async def get_devices(self, track_wired_devices: bool = False) -> list[Device]:
        """Get known devices.

        Raises the last query error when no complete view of the connected
        clients could be built, so callers keep their previous list instead of
        treating a partial answer as everyone having left.
        """
        await self._refresh_reservations()
        parser = DeviceParser(self._reserved_macs)
        complete = True
        last_error: Exception | None = None

        # 1. Try generic Devices:get on privileged gateway (proven in trace)
        for expression, required in _DEVICE_QUERIES:
            try:
                records = await self._query_device_records(
                    "Devices", "get", {"expression": expression, "flags": "full_links"}
                )
            except Exception as err:
                last_error = err
                complete = complete and not required
                _LOGGER.debug("Failed to get devices via targeted query: %s", err)
                continue
            parser.add_records(records)

        # 2. Try topology traversal when the targeted view is incomplete or empty
        if not complete or not parser.devices:
            for network, required in _TOPOLOGY_NETWORKS:
                try:
                    nodes = await self._query_device_records(
                        f"Devices.Device.{network}", "topology",
                        {"expression": "not logical", "flags": "no_recurse|no_actions"},
                    )
                except Exception as err:
                    last_error = err
                    _LOGGER.debug("Failed to get %s topology: %s", network, err)
                    continue
                parser.add_topology(nodes)
                complete = complete or required

        if not complete and last_error:
            raise last_error
        if not parser.devices:
            _LOGGER.debug("No devices discovered on %s", self._host)

        # Filter after merging, so duplicate records cannot dodge the filter.
        return [
            device for device in parser.devices.values()
            if track_wired_devices or device.connection_type != "ethernet"
        ]

    async def get_router_info(self) -> RouterInfo:
        """Get router system information."""
        # Try DeviceInfo first
        data = await self._request("DeviceInfo", "get", endpoint="ws")
        status = data.get("status")
        if not isinstance(status, dict) or not status:
            # Fallback to Devices:get self
            data = await self._request("Devices", "get", {"expression": "self && wan && hgw"}, endpoint="ws/NeMo/Intf/lan:getMIBs")
            status = data.get("status")
            if isinstance(status, list) and status:
                status = status[0]

        if not isinstance(status, dict):
            status = {}

        uptime = int(status.get("UpTime", 0) or 0)

        # If uptime is still 0, try to get it from Time service (common in new firmware)
        if uptime == 0:
            try:
                await self._request("Time", "getTime")
                nmc_data = await self._request("NMC", "get")
                uptime = int(nmc_data.get("status", {}).get("UpTime", 0) or 0)
            except Exception:
                pass

        return RouterInfo(
            model=str(status.get("ModelName", status.get("ProductClass", "Experia Box V10"))),
            hardware_version=str(status.get("HardwareVersion", "")),
            software_version=str(status.get("SoftwareVersion", "")),
            serial_number=str(status.get("SerialNumber", "")),
            uptime=uptime,
        )

    def _parse_mib_result(self, data: dict, mib_names: list[str]) -> dict:
        """Extract MIB data from status dictionary or list."""
        status = data.get("status")
        if isinstance(status, list) and status:
            status = status[0]
        if not isinstance(status, dict):
            # Check if it's in 'data'
            status = data.get("data")
            if isinstance(status, list) and status:
                status = status[0]
            if not isinstance(status, dict):
                return {}

        for name in mib_names:
            mib_data = status.get(name)
            if isinstance(mib_data, list) and mib_data:
                mib_data = mib_data[0]
            if isinstance(mib_data, dict):
                return mib_data

        return status

    async def get_wan_info(self) -> WanInfo:
        """Get WAN connection information."""
        # Use the confirmed NMC:getWANStatus method
        data = await self._request("NMC", "getWANStatus")
        status = data.get("status", False)
        val = data.get("data", {})

        if status and isinstance(val, dict):
            return WanInfo(
                external_ip=str(val.get("IPAddress", "")),
                connected=str(val.get("LinkState", "")).lower() == "up",
                link_status=str(val.get("LinkState", "Down")),
            )

        return WanInfo("", False, "Down")

    async def get_traffic_info(self) -> TrafficInfo:
        """Get traffic information."""
        # Use the confirmed NeMo.Intf.eth0:getNetDevStats method
        # Stats require root /ws endpoint
        data = await self._request("NeMo.Intf.eth0", "getNetDevStats", endpoint="ws")
        status = data.get("status") or {}

        return TrafficInfo(
            bytes_sent=int(status.get("TxBytes", 0) or 0),
            bytes_received=int(status.get("RxBytes", 0) or 0),
            packets_sent=int(status.get("TxPackets", 0) or 0),
            packets_received=int(status.get("RxPackets", 0) or 0),
        )

    async def reboot(self) -> None:
        """Reboot the router."""
        await self._request("NMC", "reboot", {"reason": "WebUI reboot"}, endpoint="ws")

    async def get_guest_wifi_enabled(self) -> bool:
        """Get Guest Wi-Fi status."""
        try:
            data = await self._request("NMC.Guest", "get", endpoint="ws")
            status = data.get("status", {})
            if isinstance(status, dict):
                return bool(status.get("Enable", False))
        except ExperiaBoxV10ApiError as err:
            _LOGGER.debug("Failed to get Guest Wi-Fi via NMC.Guest: %s", err)

        return await self._get_guest_wifi_enabled_from_radio()

    async def _get_guest_wifi_enabled_from_radio(self) -> bool:
        """Get Guest Wi-Fi status from the Wi-Fi radio list."""
        data = await self._request("sah.Device.WiFi.Radio", "get", endpoint="ws")
        status = data.get("status")
        if not isinstance(status, list):
            return False

        for entry in status:
            if isinstance(entry, dict) and "Guest" in str(entry.get("SSID", "")):
                return entry.get("Enable", False)
        return False

    async def set_guest_wifi(self, enable: bool) -> None:
        """Enable or disable Guest Wi-Fi."""
        try:
            await self._request("NMC.Guest", "set", {"Enable": enable}, endpoint="ws")
            return
        except ExperiaBoxV10ApiError as err:
            _LOGGER.debug("Failed to set Guest Wi-Fi via NMC.Guest: %s", err)

        await self._set_guest_wifi_from_radio(enable)

    async def _set_guest_wifi_from_radio(self, enable: bool) -> None:
        """Enable or disable Guest Wi-Fi through the Wi-Fi radio list."""
        data = await self._request("sah.Device.WiFi.Radio", "get", endpoint="ws")
        status = data.get("status")
        if not isinstance(status, list):
            raise Exception("Guest Wi-Fi interface not found")

        for entry in status:
            if isinstance(entry, dict) and "Guest" in str(entry.get("SSID", "")):
                uid = entry.get("UID")
                if uid:
                    await self._request(
                        "sah.Device.WiFi.Radio", "set", {"uid": uid, "Enable": enable}, endpoint="ws"
                    )
                    return
        raise Exception("Guest Wi-Fi interface not found")

    async def get_wifi_enabled(self) -> bool:
        """Get Global Wi-Fi status."""
        data = await self._request("NMC.Wifi", "get", endpoint="ws")
        status = data.get("status", {})
        if not isinstance(status, dict):
            status = {}
        return not status.get("DisableLocalWiFi", False)

    async def set_wifi(self, enable: bool) -> None:
        """Enable or disable Global Wi-Fi."""
        disable_val = not enable
        await self._request("NMC.Wifi", "set", {"DisableLocalWiFi": disable_val}, endpoint="ws")
        await self._request("NeMo.Intf.rad2g0", "set", {"Enable": enable}, endpoint="ws")
        await self._request("NeMo.Intf.rad5g0", "set", {"Enable": enable}, endpoint="ws")
        if enable:
            await self._request("NeMo.Intf.vap2g0priv", "set", {"PersistentEnable": True}, endpoint="ws")
            await self._request("NeMo.Intf.vap5g0priv", "set", {"PersistentEnable": True}, endpoint="ws")

    async def get_parental_control_schedules(self) -> dict[str, ParentalSchedule]:
        """Fetch parental control (ToD) schedules from the router."""
        response = await self._request(
            service="Scheduler",
            method="getCompleteSchedules",
            parameters={"type": "ToD"},
            endpoint="ws/NeMo/Intf/lan:getMIBs",
        )
        return parse_schedules(response)

    async def _has_schedule(self, mac: str) -> bool:
        """Return true when the router reports a schedule for this MAC."""
        try:
            response = await self._request(
                service="Scheduler",
                method="getSchedule",
                parameters=schedule_query(mac),
                endpoint="ws",
            )
        except ExperiaBoxV10AuthenticationError:
            raise
        except ExperiaBoxV10ApiError as e:
            # The router answers with an error when no schedule is stored.
            # Transport failures propagate: guessing "no schedule" there could
            # replace a real schedule.
            _LOGGER.debug("getSchedule for %s returned error: %s", mac, e)
            return False
        return schedule_exists(response)

    async def set_parental_control(self, mac: str, block: bool) -> None:
        """Set parental control for a device: block or unblock internet access."""
        mac = mac.upper()
        if block:
            calls = (block_call(mac, await self._has_schedule(mac)),)
        else:
            calls = unblock_calls(mac)
        for method, parameters in calls:
            await self._request(
                service="Scheduler",
                method=method,
                parameters=parameters,
                endpoint="ws",
            )

    async def set_device_name(self, mac: str, name: str) -> None:
        """Set friendly name for a device on the router if changed."""
        mac = mac.upper()
        service = f"Devices.Device.{mac}"
        try:
            current_data = await self._request(
                service, "get", parameters={"flags": "full_links"}, endpoint="ws"
            )
            current_name = None
            if (
                isinstance(current_data, dict)
                and "status" in current_data
                and isinstance(current_data["status"], dict)
            ):
                current_name = current_data["status"].get("Name")

            if current_name != name:
                _LOGGER.debug("Setting router device name for %s to '%s'", mac, name)
                await self._request(service, "setName", parameters={"name": name}, endpoint="ws")
        except Exception as e:
            _LOGGER.warning("Failed to update device name on router for %s: %s", mac, e)
            raise
