"""Turn raw router device records into Device snapshots.

Pure parsing: no requests, no caching and no Home Assistant imports.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

# A link key is an interface name, optionally behind the access point's MAC.
_PREFIXED_KEY = re.compile(
    r"^_?((?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2})_(.+)$", re.IGNORECASE
)
# Virtual access points are named vap<band>g<suffix>, such as vap5g0guest.
_VAP_NAME = re.compile(r"^vap(\d+)g\d+", re.IGNORECASE)
_WIFI_BANDS = {"2": "2.4GHz", "5": "5GHz", "6": "6GHz"}
_WIFI_LINK_TYPES = {"wifi", "wifiguest"}


@dataclass(frozen=True, slots=True)
class Device:
    """Snapshot of one client as reported by the router."""

    mac: str
    name: str
    ip: str
    active: bool
    ip_assignment: str = "unknown"
    connection_type: str = "unknown"
    wifi_band: str | None = None
    access_point_mac: str | None = None
    access_point: str | None = None
    signal_strength: int | None = None
    authentication_state: bool | None = None


@dataclass(frozen=True, slots=True)
class LinkInfo:
    """How a client is connected; the optional fields are only set for Wi-Fi.

    access_point_mac is the MAC in front of the VAP name in a link key: the
    base MAC of the access point serving the client. Clients on the router's
    own radios have a bare VAP name, so no access point MAC.
    """

    connection_type: str
    wifi_band: str | None = None
    access_point_mac: str | None = None


_NO_LINK = LinkInfo("unknown")


def _is_ipv4(ip: str) -> bool:
    """Return true for a non-empty IPv4 address string."""
    return bool(ip) and ":" not in ip


def _key_link(key: object) -> LinkInfo | None:
    """Return Wi-Fi evidence from a VAP name in a link key or interface name."""
    if not isinstance(key, str):
        return None
    prefixed = _PREFIXED_KEY.match(key)
    vap = _VAP_NAME.match(prefixed[2] if prefixed else key)
    if not vap:
        # The MAC prefix alone, as in _<mac>_ETH0, is not evidence of Wi-Fi.
        return None
    access_point_mac = prefixed[1].upper().replace("-", ":") if prefixed else None
    return LinkInfo("wifi", _WIFI_BANDS.get(vap[1]), access_point_mac)


def _ulink_link(link: dict[str, Any]) -> LinkInfo | None:
    """Read one uplink: an explicit type wins, else the VAP name in its key."""
    link_type = str(link.get("Type") or "").lower()
    if link_type == "ethernet":
        return LinkInfo("ethernet")
    vap = _key_link(link.get("Key"))
    if link_type in _WIFI_LINK_TYPES:
        return vap or LinkInfo("wifi")
    return vap


def _best_link(links: Iterable[LinkInfo | None]) -> LinkInfo | None:
    """Prefer Wi-Fi with a known band, then any Wi-Fi, then Ethernet."""
    return max(
        (link for link in links if link),
        key=lambda link: (
            link.connection_type == "wifi",
            link.wifi_band is not None,
            link.access_point_mac is not None,
        ),
        default=None,
    )


def _tags(record: dict[str, Any]) -> list[str]:
    """Return a record's tags, lower-cased, from a string or a list."""
    raw_tags = record.get("Tags") or ""
    if isinstance(raw_tags, list):
        return [str(tag).lower() for tag in raw_tags]
    return str(raw_tags).lower().split()


def _tag_link(record: dict[str, Any]) -> LinkInfo | None:
    """Fall back to the tags and the classic wl and eth interface names."""
    tags = _tags(record)
    interface = str(record.get("InterfaceName") or record.get("Layer2Interface") or "").lower()
    if "wifi" in tags or "wl" in interface:
        return LinkInfo("wifi")
    if "eth" in tags or "lan" in tags or "eth" in interface:
        return LinkInfo("ethernet")
    # ssw_sta alone also occurs on Ethernet clients, so is not evidence.
    return None


def _read_links(record: dict[str, Any], parent: LinkInfo) -> tuple[LinkInfo, LinkInfo]:
    """Return a record's link and the link its topology children inherit.

    Prefer the actual client link over tags and an extender's uplink. Only
    Wi-Fi is inherited, and a band or an access point only from a parent that
    is itself a VAP.
    """
    raw_links = record.get("ULinks")
    ulinks = [
        link for link in (raw_links if isinstance(raw_links, list) else [])
        if isinstance(link, dict)
    ]
    ulink = _best_link(map(_ulink_link, ulinks))
    # A node's own key names it; its interface fields name its uplink.
    node_vap = _key_link(record.get("Key"))
    uplink_vap = _best_link(
        _key_link(record.get(name)) for name in ("InterfaceName", "Layer2Interface")
    )
    own = ulink or node_vap or uplink_vap or _tag_link(record)
    if own is None:
        return parent, parent
    if own.connection_type != "wifi":
        return own, _NO_LINK
    # Children sit behind this node, so only a VAP node hands down its band:
    # an extender's uplink band says nothing about its own clients.
    inherited = node_vap or LinkInfo("wifi")
    if own.wifi_band is None:
        # A VAP with an unknown band number still blocks the parent's band,
        # and a typed link without a VAP key does not borrow the uplink's band.
        named = (
            _best_link(_key_link(link.get("Key")) for link in ulinks)
            or node_vap
            or (uplink_vap if ulink is None else None)
        )
        if named is None:
            own = replace(
                own,
                wifi_band=parent.wifi_band,
                access_point_mac=parent.access_point_mac,
            )
    return own, inherited


def _ip_assignment(
    mac: str, ip: str, source: str, reserved_macs: set[str] | None
) -> str:
    """Classify how a client got its IPv4 address; unknown without evidence."""
    reserved = reserved_macs is not None and mac in reserved_macs
    if _is_ipv4(ip):
        if source == "static":
            return "static"
        if reserved:
            return "reserved"
        if source == "dhcp" and reserved_macs is not None:
            return "dynamic"
        return "unknown"
    # An offline client may have no IPv4 address but still has a reservation.
    return "reserved" if reserved else "unknown"


def _signal_strength(record: dict[str, Any]) -> int | None:
    """Return the signal in dBm of a connected client, else None.

    Only a negative number counts: a disconnected client keeps its last
    value, and zero is what the router reports when it has no measurement.
    """
    value = record.get("SignalStrength")
    if not record.get("Active") or isinstance(value, bool):
        return None
    return value if isinstance(value, int) and value < 0 else None


def _authentication_state(record: dict[str, Any]) -> bool | None:
    """Return whether the client is authenticated, when the router says so."""
    value = record.get("AuthenticationState")
    return value if isinstance(value, bool) else None


def _merge_devices(previous: Device, current: Device) -> Device:
    """Merge two records for one MAC.

    The active record leads, or the newer one on a tie. The other record
    only fills gaps: an IPv4 address and a known connection type. Everything
    about the link (band, access point, signal, authentication) always comes
    from the same record as the connection type.
    """
    primary, secondary = (
        (previous, current)
        if previous.active and not current.active
        else (current, previous)
    )
    address = (
        secondary
        if _is_ipv4(secondary.ip) and not _is_ipv4(primary.ip)
        else primary
    )
    link = secondary if primary.connection_type == "unknown" else primary
    return replace(
        primary,
        ip=address.ip,
        ip_assignment=address.ip_assignment,
        connection_type=link.connection_type,
        wifi_band=link.wifi_band,
        access_point_mac=link.access_point_mac,
        signal_strength=link.signal_strength,
        authentication_state=link.authentication_state,
    )


class DeviceParser:
    """Collect one Device per MAC address from router records."""

    def __init__(self, reserved_macs: set[str] | None) -> None:
        """Initialize; reserved_macs is None when reservations are unknown."""
        self._reserved_macs = reserved_macs
        self.devices: dict[str, Device] = {}

    def _device_from_record(self, record: dict[str, Any], link: LinkInfo) -> Device:
        """Build one device snapshot from a single router record."""
        mac = str(record["PhysAddress"]).upper()
        ip = str(record.get("IPAddress") or "")
        source = str(record.get("IPAddressSource") or "").lower()
        wifi = link.connection_type == "wifi"
        return Device(
            mac,
            str(record.get("Name") or record.get("Key") or mac),
            ip,
            bool(record.get("Active", False)),
            _ip_assignment(mac, ip, source, self._reserved_macs),
            link.connection_type,
            link.wifi_band,
            # A client cannot be its own access point.
            link.access_point_mac if link.access_point_mac != mac else None,
            signal_strength=_signal_strength(record) if wifi else None,
            authentication_state=_authentication_state(record) if wifi else None,
        )

    def _store_device(self, record: dict[str, Any], link: LinkInfo) -> None:
        """Add a record to the results, merging duplicate MAC records."""
        device = self._device_from_record(record, link)
        previous = self.devices.get(device.mac)
        self.devices[device.mac] = _merge_devices(previous, device) if previous else device

    def named_devices(self) -> list[Device]:
        """Return the devices, each with the name of its access point.

        An access point is itself a device of the router, found by the MAC
        from the client's link key. Without that record the name is omitted.
        """
        return [
            replace(device, access_point=access_point.name)
            if (access_point := self.devices.get(device.access_point_mac or ""))
            else device
            for device in self.devices.values()
        ]

    def add_records(self, records: list[Any]) -> None:
        """Parse a flat list of device records."""
        for record in records:
            if isinstance(record, dict) and record.get("PhysAddress"):
                self._store_device(record, _read_links(record, _NO_LINK)[0])

    def add_topology(self, nodes: list[Any], parent: LinkInfo = _NO_LINK) -> None:
        """Recursively parse a topology tree."""
        for node in nodes:
            if not isinstance(node, dict):
                continue
            link, inherited = _read_links(node, parent)
            if node.get("PhysAddress"):
                self._store_device(node, link)
            children = node.get("Children")
            if isinstance(children, list):
                self.add_topology(children, inherited)
