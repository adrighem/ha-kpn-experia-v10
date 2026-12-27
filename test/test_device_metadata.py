"""Synthetic router records for device metadata; no household captures."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.experiaboxv10.api import Device, ExperiaBoxV10Api
from custom_components.experiaboxv10.device_tracker import (
    ExperiaBoxV10DeviceScannerEntity,
)
from custom_components.experiaboxv10.discovery import DeviceParser

MAC = "02:00:00:00:00:01"


@pytest.fixture
def api():
    return ExperiaBoxV10Api(MagicMock(), "router.invalid", "test", "test")


def record(**values):
    return {"PhysAddress": MAC.lower(), "Name": "Synthetic client",
            "IPAddress": "192.0.2.10", "IPAddressSource": "DHCP",
            "Active": True, **values}


async def discover(api, records, leases=None, topology=False):
    async def request(service, method, *args, **kwargs):
        if method == "getStaticLeases":
            if isinstance(leases, Exception):
                raise leases
            return {"status": leases or []}
        if method == "topology":
            return {"status": records if service.endswith("lan") else []}
        return {"status": [] if topology else records}
    api._request = AsyncMock(side_effect=request)
    return await api.get_devices(track_wired_devices=True)


def test_device_defaults():
    device = Device(MAC, "client", "192.0.2.10", True)
    assert device.ip_assignment == device.connection_type == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize("ip", ["", "2001:db8::1"])
async def test_reserved_offline_client_without_ipv4(api, ip):
    devices = await discover(api, [record(IPAddress=ip, Active=False)], [{"MACAddress": MAC}])
    assert devices[0].ip_assignment == "reserved"


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("source,leases,expected", [
    ("DHCP", [], "dynamic"),
    ("DHCP", [{"MACAddress": MAC.lower()}], "reserved"),
    ("Static", [{"MACAddress": MAC}], "static"),
    ("DHCP", RuntimeError("unavailable"), "unknown"),
    ("Other", [], "unknown"),
])
async def test_assignment(api, topology, source, leases, expected):
    devices = await discover(api, [record(IPAddressSource=source)], leases, topology)
    assert len(devices) == 1
    assert devices[0].ip_assignment == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
async def test_ipv4_survives_duplicate_ipv6(api, topology, reverse):
    records = [record(ULinks=[{"Type": "ethernet"}]),
               record(IPAddress="2001:db8::1", IPAddressSource="Static")]
    devices = await discover(api, records[::-1] if reverse else records, topology=topology)
    assert devices[0].ip == "192.0.2.10"
    assert devices[0].ip_assignment == "dynamic"
    assert devices[0].connection_type == "ethernet"


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("fields,expected", [
    ({"ULinks": [{"Type": "wifi"}], "InterfaceName": "eth0"}, "wifi"),
    ({"ULinks": [{"Type": "wifiguest"}]}, "wifi"),
    ({"ULinks": [{"Type": "ethernet"}], "Tags": "ssw_sta"}, "ethernet"),
    ({"Tags": "ssw_sta", "InterfaceName": "eth0"}, "ethernet"),
    ({"Tags": "ssw_sta"}, "unknown"),
    ({"InterfaceName": "wl0"}, "wifi"),
    ({}, "unknown"),
])
async def test_connection_type(api, topology, fields, expected):
    devices = await discover(api, [record(**fields)], topology=topology)
    assert devices[0].connection_type == expected


@pytest.mark.asyncio
async def test_disconnected_metadata(api):
    devices = await discover(api, [record(Active=False, ULinks=[{"Type": "wifi"}])])
    assert not devices[0].active
    assert (devices[0].ip_assignment, devices[0].connection_type) == ("dynamic", "wifi")


@pytest.mark.asyncio
async def test_cache_expires_and_failure_recovers(api):
    with patch("custom_components.experiaboxv10.api.time.monotonic", return_value=0) as clock:
        await discover(api, [record()], [{"MACAddress": MAC}])
        request = api._request
        clock.return_value = 299
        assert (await api.get_devices(True))[0].ip_assignment == "reserved"
        assert sum(c.args[1] == "getStaticLeases" for c in request.call_args_list) == 1
        clock.return_value = 300
        devices = await discover(api, [record()], RuntimeError("failed refresh"))
        assert devices[0].ip_assignment == "unknown"
        clock.return_value = 600
        assert (await discover(api, [record()]))[0].ip_assignment == "dynamic"


@pytest.mark.asyncio
async def test_wired_filter_keeps_extender_wifi(api):
    await discover(api, [record(ULinks=[{"Type": "wifi"}], InterfaceName="eth0")])
    assert len(await api.get_devices(False)) == 1
    await discover(api, [record(ULinks=[{"Type": "ethernet"}], Tags="ssw_sta")])
    assert await api.get_devices(False) == []


def test_topology_parent_does_not_override_client_link():
    parser = DeviceParser(None)
    parser.add_topology([{"Tags": "wifi", "Children": [
        record(ULinks=[{"Type": "ethernet"}])]}])
    assert parser.devices[MAC].connection_type == "ethernet"


OTHER_MAC = "02:00:00:00:00:02"


def route(api, *, inactive=(), active=(), lan=(), guest=()):
    """Mock each discovery query; an Exception value makes that query fail."""
    async def request(service, method, parameters=None, **kwargs):
        if method == "getStaticLeases":
            return {"status": []}
        if method == "topology":
            answer = lan if service.endswith("lan") else guest
        else:
            answer = active if "Active==true" in parameters["expression"] else inactive
        if isinstance(answer, Exception):
            raise answer
        return {"status": list(answer)}
    api._request = AsyncMock(side_effect=request)
    return api._request


def methods(request):
    return [call.args[1] for call in request.call_args_list]


@pytest.mark.asyncio
async def test_failed_active_query_is_not_reported_as_everyone_away(api):
    route(api, inactive=[record(Active=False)], active=TimeoutError("active"),
          lan=RuntimeError("lan"), guest=RuntimeError("guest"))
    with pytest.raises(RuntimeError):
        await api.get_devices(True)


@pytest.mark.asyncio
async def test_failed_active_query_recovers_through_lan_topology(api):
    route(api, active=TimeoutError("active"), guest=RuntimeError("denied"),
          lan=[{"Tags": "wifi", "Children": [record(PhysAddress=OTHER_MAC)]}],
          inactive=[record(Active=False, ULinks=[{"Type": "ethernet"}])])
    devices = {device.mac: device for device in await api.get_devices(True)}
    assert devices[OTHER_MAC].active and devices[OTHER_MAC].connection_type == "wifi"
    assert not devices[MAC].active


@pytest.mark.asyncio
async def test_failed_inactive_query_keeps_connected_clients(api):
    request = route(api, inactive=RuntimeError("inactive"), active=[record()])
    devices = await api.get_devices(True)
    assert [device.mac for device in devices] == [MAC]
    assert "topology" not in methods(request)


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse", [False, True])
async def test_wired_filter_applies_after_merging_duplicates(api, reverse):
    records = [record(ULinks=[{"Type": "ethernet"}]),
               record(IPAddress="2001:db8::1")]
    request = route(api, active=records[::-1] if reverse else records)
    assert await api.get_devices(False) == []
    # A fully filtered list is not an empty answer: no topology fallback.
    assert "topology" not in methods(request)


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse", [False, True])
async def test_active_record_leads_duplicate_merge(api, reverse):
    records = [record(Active=False, ULinks=[{"Type": "wifi"}], Name="Stale"),
               record(IPAddress="", ULinks=[{"Type": "ethernet"}], Name="Live")]
    route(api, active=records[::-1] if reverse else records)
    device, = await api.get_devices(True)
    assert (device.active, device.name, device.connection_type) == (True, "Live", "ethernet")
    assert device.ip == "192.0.2.10"  # the gap is filled from the other record


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
async def test_malformed_record_does_not_drop_later_records(api, topology):
    records = [record(ULinks=5, Tags=["edev", "wifi"], Name=None, Key="client-key"),
               "not a record", {"Name": "no address"},
               record(PhysAddress=OTHER_MAC, ULinks=["text"], Tags=None, Name=None)]
    route(api, **{"lan" if topology else "active": records})
    devices = {device.mac: device for device in await api.get_devices(True)}
    assert devices[MAC].name == "client-key"
    assert devices[MAC].connection_type == "wifi"
    assert devices[OTHER_MAC].name == OTHER_MAC
    assert devices[OTHER_MAC].connection_type == "unknown"


def test_lease_lookup_permission_denied_keeps_login_context(api):
    assert not api._should_retry_permission_denied("DHCPv4.Server.Pool.default")


@pytest.mark.asyncio
async def test_hanging_lease_lookup_does_not_block_discovery(api):
    async def request(service, method, *args, **kwargs):
        if method == "getStaticLeases":
            await asyncio.Event().wait()
        return {"status": [record()]}
    api._request = AsyncMock(side_effect=request)
    with patch("custom_components.experiaboxv10.api._RESERVATION_TIMEOUT", 0.01):
        device, = await api.get_devices(True)
    assert device.ip_assignment == "unknown"


AP_MAC = "02:00:00:00:00:AA"


def uplink(interface, link_type="default", prefix=f"_{AP_MAC}_"):
    return {"Key": prefix + interface, "Type": link_type}


def extender_record(*links, **values):
    """A client behind an extra access point, as reported in issue #21."""
    return record(Layer2Interface="ETH1", InterfaceName="ETH1",
                  ULinks=list(links), SSWSta={"AssociationMACAddress": MAC},
                  **values)


async def link_of(api, topology, **fields):
    """Discover one synthetic client with wired tracking on and off."""
    device, = await discover(api, [record(**fields)], topology=topology)
    # A Wi-Fi band never appears on anything but Wi-Fi.
    assert device.wifi_band is None or device.connection_type == "wifi"
    wireless = await api.get_devices(track_wired_devices=False)
    assert wireless == ([] if device.connection_type == "ethernet" else [device])
    return device.connection_type, device.wifi_band


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
async def test_client_behind_access_point_is_wifi(api, topology):
    fields = extender_record(uplink("vap2g0priv"))
    assert await link_of(api, topology, **fields) == ("wifi", "2.4GHz")


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("link,expected", [
    (uplink("vap5g0priv"), ("wifi", "5GHz")),
    (uplink("vap6g0priv"), ("wifi", "6GHz")),
    (uplink("vap2g0guest"), ("wifi", "2.4GHz")),
    (uplink("VAP5G1future"), ("wifi", "5GHz")),
    (uplink("vap60g0priv"), ("wifi", None)),
    (uplink("vap5g0priv", prefix=""), ("wifi", "5GHz")),
    (uplink("vap5g0priv", prefix=AP_MAC.replace(":", "-") + "_"), ("wifi", "5GHz")),
    (uplink("vap5g0priv", "wifi"), ("wifi", "5GHz")),
    (uplink("vap5g0guest", "wifiguest"), ("wifi", "5GHz")),
    (uplink("ETH0", "wifi"), ("wifi", None)),
    ({"Key": "_" + AP_MAC + "_vap5g0priv"}, ("wifi", "5GHz")),
    (uplink("vap5g0priv", "ethernet"), ("ethernet", None)),
    # The MAC prefix alone says nothing about Wi-Fi.
    (uplink("ETH0"), ("unknown", None)),
])
async def test_uplink_key(api, topology, link, expected):
    assert await link_of(api, topology, ULinks=[link]) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
async def test_access_point_mac_alone_is_not_wifi(api, topology):
    fields = extender_record(uplink("ETH0"))
    assert await link_of(api, topology, **fields) == ("ethernet", None)


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
async def test_wifi_uplink_beats_ethernet_uplink(api, topology, reverse):
    links = [uplink("ETH0", "ethernet"), uplink("ETH0", "wifi"), uplink("vap5g0priv")]
    fields = {"ULinks": links[::-1] if reverse else links}
    assert await link_of(api, topology, **fields) == ("wifi", "5GHz")


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("fields,expected", [
    ({"ULinks": [{"Type": "ethernet"}], "Tags": "ssw_sta"}, ("ethernet", None)),
    ({"ULinks": [{"Type": "ethernet"}], "InterfaceName": "vap5g0priv"}, ("ethernet", None)),
    ({"InterfaceName": "vap5g0priv"}, ("wifi", "5GHz")),
    ({"InterfaceName": "ETH1", "Layer2Interface": "vap2g0guest"}, ("wifi", "2.4GHz")),
    # A typed link without a VAP key does not borrow the uplink interface's band.
    ({"ULinks": [{"Type": "wifi"}], "InterfaceName": "vap5g0priv"}, ("wifi", None)),
    ({"ULinks": [uplink("vap60g0priv")], "InterfaceName": "vap5g0priv"}, ("wifi", None)),
])
async def test_interface_name(api, topology, fields, expected):
    assert await link_of(api, topology, **fields) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("ancestors,child,expected", [
    ({"Key": "vap2g0priv", "Tags": "wifi"}, {"Tags": "edev wifi"}, ("wifi", "2.4GHz")),
    ({"Key": "vap2g0priv"}, {}, ("wifi", "2.4GHz")),
    # An interface field names the parent's uplink, not the parent itself.
    ({"InterfaceName": "vap6g0priv"}, {}, ("wifi", None)),
    ({"Key": "vap2g0priv"}, {"ULinks": [{"Type": "wifi"}]}, ("wifi", "2.4GHz")),
    # The child's own evidence beats the parent's.
    ({"Key": "vap2g0priv"}, {"ULinks": [uplink("vap5g0priv")]}, ("wifi", "5GHz")),
    ({"Key": "vap2g0priv"}, {"ULinks": [uplink("vap60g0priv")]}, ("wifi", None)),
    ({"Key": "vap2g0priv"}, {"ULinks": [{"Type": "ethernet"}]}, ("ethernet", None)),
    ({"Key": "vap2g0priv"}, {"InterfaceName": "eth0"}, ("ethernet", None)),
    # Grouping nodes pass the band on; only Wi-Fi is inherited.
    ([{"Key": "vap5g0priv"}, {"Key": "group"}], {}, ("wifi", "5GHz")),
    ({"ULinks": [{"Type": "ethernet"}]}, {}, ("unknown", None)),
    # An access point's own uplink band says nothing about its clients.
    ({"ULinks": [uplink("vap5g0priv")]}, {}, ("wifi", None)),
])
async def test_topology_inheritance(api, ancestors, child, expected):
    node = record(**child)
    for ancestor in reversed(ancestors if isinstance(ancestors, list) else [ancestors]):
        node = {**ancestor, "Children": [node]}
    route(api, lan=[node])
    device, = await api.get_devices(True)
    assert (device.connection_type, device.wifi_band) == expected
    wireless = await api.get_devices(False)
    assert wireless == ([] if expected[0] == "ethernet" else [device])


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("first,second,expected", [
    ({"ULinks": [uplink("vap5g0priv")]}, {}, ("wifi", "5GHz")),
    ({"ULinks": [uplink("vap5g0priv")]}, {"Active": False, "ULinks": [{"Type": "ethernet"}]},
     ("wifi", "5GHz")),
    ({"ULinks": [{"Type": "ethernet"}]}, {"Active": False, "ULinks": [uplink("vap5g0priv")]},
     ("ethernet", None)),
    ({"ULinks": [{"Type": "wifi"}]}, {"Active": False, "ULinks": [uplink("vap5g0priv")]},
     ("wifi", None)),
])
async def test_merge_keeps_type_and_band_together(api, topology, reverse, first, second,
                                                  expected):
    records = [record(**first), record(**second)]
    devices = await discover(api, records[::-1] if reverse else records, topology=topology)
    assert (devices[0].connection_type, devices[0].wifi_band) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("fields", [
    {"ULinks": "vap5g0priv"},
    {"ULinks": {"Key": "vap5g0priv"}},
    {"ULinks": [None, 5, "vap5g0priv", []]},
    {"ULinks": [{"Key": 5, "Type": 7}, {"Key": None, "Type": None}, {"Key": ["vap5g0priv"]}]},
    {"Tags": None, "InterfaceName": 5, "Layer2Interface": ["vap5g0priv"]},
    {"Tags": []},
])
async def test_malformed_link_data(api, topology, fields):
    records = [record(**fields),
               record(PhysAddress=OTHER_MAC, ULinks=[uplink("vap5g0priv")])]
    devices = await discover(api, records, topology=topology)
    assert [(d.mac, d.connection_type, d.wifi_band) for d in devices] == [
        (MAC, "unknown", None), (OTHER_MAC, "wifi", "5GHz")]


def tracker_attributes(*devices):
    """Read the scanner entity's attributes from a minimal stub coordinator."""
    data = SimpleNamespace(devices_by_mac={device.mac: device for device in devices})
    coordinator = SimpleNamespace(router_unique_id="router", data=data)
    return ExperiaBoxV10DeviceScannerEntity(coordinator, MAC).extra_state_attributes


def test_tracker_attributes():
    base = {"ip": "192.0.2.10", "ip_assignment": "unknown", "connection_type": "unknown"}
    assert tracker_attributes(Device(MAC, "client", "192.0.2.10", True)) == base
    device = Device(MAC, "client", "192.0.2.10", True, "dynamic", "wifi", "5GHz")
    assert tracker_attributes(device) == {
        "ip": "192.0.2.10", "ip_assignment": "dynamic",
        "connection_type": "wifi", "wifi_band": "5GHz"}
    assert tracker_attributes() == {}


# Shapes observed on a router whose own Wi-Fi is off: every client arrives
# through one wired port, behind access points the router cannot see into.
WIRED_PORT = {"InterfaceName": "ETH0", "Layer2Interface": "ETH0",
              "ULinks": [{"Key": "ETH0", "Type": "ethernet"}]}


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("tags", [
    "lan edev mac physical security ipv4 ipv6 ssw_sta eth",
    "lan edev mac physical security ipv4 ipv6 mdns ssw_sta eth wan-blocked",
    "lan edev mac physical eth security ipv4 ipv6",
    "lan edev mac physical eth security ipv4 ipv6 upnp mdns",
])
async def test_client_on_wired_port_is_ethernet_with_or_without_station_tag(api, topology, tags):
    """The router's link type wins: tracking these needs the wired option."""
    devices = await discover(api, [record(Tags=tags, **WIRED_PORT)], topology=topology)
    assert [(d.connection_type, d.wifi_band) for d in devices] == [("ethernet", None)]
    assert await api.get_devices(False) == []


# Shapes reported for KPN SuperWifi access points cabled to the router: the
# client's link key carries the access point's own MAC, and the access point
# is a device of the router itself.
AP_RECORD = {"PhysAddress": AP_MAC.lower(), "Key": AP_MAC, "Name": "Synthetic AP",
             "Tags": "lan mac physical ssw eth ssw_sta", "Layer2Interface": "ETH2",
             "InterfaceName": "ETH2", "ULinks": [{"Key": "ETH2", "Type": "ethernet"}]}
ROUTER_RADIO = {"Layer2Interface": "wl1", "InterfaceName": "vap2g0priv",
                "ULinks": [{"Key": "vap2g0priv", "Type": "wifi"}]}


def link_details(device):
    return (device.access_point_mac, device.access_point,
            device.signal_strength, device.authentication_state)


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("track_wired", [False, True])
async def test_client_names_its_access_point(api, topology, track_wired):
    client = record(**extender_record(uplink("vap2g0priv")))
    await discover(api, [client, record(**AP_RECORD)], topology=topology)
    devices = {d.mac: d for d in await api.get_devices(track_wired)}
    # The access point is a wired device, but names its clients either way.
    assert (AP_MAC in devices) is track_wired
    assert link_details(devices[MAC]) == (AP_MAC, "Synthetic AP", None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("link,expected", [
    # Without the access point's own record there is a MAC but no name.
    (uplink("vap5g0priv"), AP_MAC),
    (uplink("vap5g0priv", "wifi", AP_MAC.lower().replace(":", "-") + "_"), AP_MAC),
    (uplink("vap5g0priv", prefix=""), None),
    (uplink("ETH0"), None),
    (uplink("ETH0", "wifi"), None),
    (uplink("vap5g0priv", "ethernet"), None),
    # A client is never its own access point.
    (uplink("vap5g0priv", prefix=f"_{MAC}_"), None),
])
async def test_access_point_mac_from_link_key(api, topology, link, expected):
    device, = await discover(api, [record(ULinks=[link])], topology=topology)
    assert link_details(device) == (expected, None, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("fields,expected", [
    ({"SignalStrength": -60, "AuthenticationState": True}, (-60, True)),
    ({"SignalStrength": -60, "AuthenticationState": False}, (-60, False)),
    ({"SignalStrength": 0, "AuthenticationState": "true"}, (None, None)),
    ({"SignalStrength": "-60", "AuthenticationState": 1}, (None, None)),
    ({"SignalStrength": True}, (None, None)),
    ({"SignalStrength": 20}, (None, None)),
    # A disconnected client keeps its last measurement, which is stale.
    ({"SignalStrength": -60, "AuthenticationState": False, "Active": False},
     (None, False)),
    ({}, (None, None)),
])
async def test_signal_and_authentication_on_router_radio(api, topology, fields, expected):
    device, = await discover(api, [record(**ROUTER_RADIO, **fields)], topology=topology)
    # The router's own radios have no access point MAC in the link key.
    assert link_details(device) == (None, None, *expected)


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
async def test_wired_client_has_no_wifi_details(api, topology):
    fields = {"SignalStrength": -60, "AuthenticationState": True, **WIRED_PORT}
    device, = await discover(api, [record(**fields)], topology=topology)
    assert link_details(device) == (None, None, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("parent,expected", [
    # Only a parent that is itself a VAP names the access point of its clients.
    ({"Key": f"_{AP_MAC}_vap5g0priv"}, ("5GHz", AP_MAC)),
    ({"Key": "vap5g0priv"}, ("5GHz", None)),
    ({"Key": "extender", "ULinks": [uplink("vap5g0priv")]}, (None, None)),
])
async def test_access_point_from_topology_parent(api, parent, expected):
    child = record(ULinks=[{"Key": "", "Type": "wifi"}])
    route(api, lan=[{**parent, "Children": [child]}])
    device, = await api.get_devices(True)
    assert (device.wifi_band, device.access_point_mac) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("topology", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
async def test_merge_keeps_link_details_with_the_connection_type(api, topology, reverse):
    records = [record(ULinks=[{"Type": "ethernet"}]),
               record(Active=False, ULinks=[uplink("vap5g0priv")],
                      AuthenticationState=False),
               record(**AP_RECORD)]
    devices = await discover(api, records[::-1] if reverse else records, topology=topology)
    device, = (d for d in devices if d.mac == MAC)
    assert device.connection_type == "ethernet"
    assert link_details(device) == (None, None, None, None)


def test_tracker_link_attributes():
    device = Device(MAC, "client", "192.0.2.10", True, "dynamic", "wifi", "5GHz",
                    AP_MAC, "Synthetic AP", -60, False)
    attributes = tracker_attributes(device)
    assert attributes["access_point_mac"] == AP_MAC
    assert attributes["access_point"] == "Synthetic AP"
    assert attributes["signal_strength"] == -60
    # False is a value, not a missing one.
    assert attributes["authentication_state"] is False
