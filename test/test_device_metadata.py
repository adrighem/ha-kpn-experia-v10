"""Synthetic router records for device metadata; no household captures."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.experiaboxv10.api import Device, ExperiaBoxV10Api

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


def test_topology_parent_does_not_override_client_link(api):
    results = {}
    api._parse_topology([{"Tags": "wifi", "Children": [
        record(ULinks=[{"Type": "ethernet"}])]}], True, results)
    assert results[MAC].connection_type == "ethernet"
