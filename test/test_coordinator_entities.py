"""Test the ExperiaBox v10 Coordinator and Entities."""
import logging
from unittest.mock import MagicMock, AsyncMock, patch
import pytest
from datetime import timedelta

from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.experiaboxv10.const import DOMAIN
from custom_components.experiaboxv10.coordinator import (
    _TOLERATED_FAILED_POLLS,
    ExperiaBoxV10Coordinator,
    ExperiaBoxV10Data,
)
from custom_components.experiaboxv10.device_tracker import (
    ExperiaBoxV10DeviceScannerEntity,
    async_setup_entry as tracker_setup_entry,
)
from custom_components.experiaboxv10.api import (
    ExperiaBoxV10ApiError,
    ExperiaBoxV10PermissionDeniedError,
    Device,
    ParentalSchedule,
    RouterInfo,
    WanInfo,
    TrafficInfo,
)

@pytest.fixture
def hass():
    return MagicMock()

@pytest.fixture
def entry():
    mock_entry = MagicMock()
    mock_entry.data = {"host": "1.2.3.4", "username": "u", "password": "p"}
    mock_entry.options = {}
    return mock_entry

@pytest.fixture
def coordinator(hass, entry):
    with patch("custom_components.experiaboxv10.coordinator.async_get_clientsession"):
        coord = ExperiaBoxV10Coordinator(hass, entry)
        coord.api.get_parental_control_schedules = AsyncMock(return_value={})
        return coord

def test_coordinator_init(coordinator):
    """Test coordinator initialization."""
    assert coordinator.name == "experiaboxv10"
    assert coordinator.update_interval == timedelta(seconds=30)

@pytest.mark.asyncio
async def test_coordinator_update_data(coordinator):
    """Test coordinator data update."""
    mock_devices = [Device("MAC1", "Name1", "1.1.1.1", True)]
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.26.04", "SN1", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    mock_traffic_info = TrafficInfo(1000, 2000, 10, 20)
    mock_parental = {"MAC1": ParentalSchedule(scheduled=False, blocked=False)}

    coordinator.api.get_devices = AsyncMock(return_value=mock_devices)
    coordinator.api.get_router_info = AsyncMock(return_value=mock_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=mock_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=mock_traffic_info)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=True)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)
    coordinator.api.get_parental_control_schedules = AsyncMock(return_value=mock_parental)

    data = await coordinator._async_update_data()
    assert data.devices == mock_devices
    assert data.router_info == mock_router_info
    assert data.wan_info == mock_wan_info
    assert data.traffic_info == mock_traffic_info
    assert data.guest_wifi_enabled is True
    assert data.wifi_enabled is True
    assert data.parental_schedules == mock_parental

@pytest.mark.asyncio
async def test_coordinator_preserves_devices_on_update_failure(coordinator):
    """Test device list is preserved when device discovery fails after first data."""
    old_devices = [Device("MAC1", "Name1", "1.1.1.1", True, "reserved", "wifi")]
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.26.04", "SN1", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    mock_traffic_info = TrafficInfo(1000, 2000, 10, 20)
    coordinator.data = ExperiaBoxV10Data(
        old_devices,
        mock_router_info,
        mock_wan_info,
        mock_traffic_info,
        True,
        False,
    )
    new_router_info = mock_router_info._replace(uptime=130)
    new_wan_info = WanInfo("192.0.2.20", True, "Up")
    new_traffic_info = TrafficInfo(5000, 6000, 50, 60)
    new_parental = {"MAC1": ParentalSchedule(scheduled=True, blocked=True)}

    coordinator.api.get_devices = AsyncMock(side_effect=Exception("device failure"))
    coordinator.api.get_router_info = AsyncMock(return_value=new_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=new_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=new_traffic_info)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)
    coordinator.api.get_parental_control_schedules = AsyncMock(return_value=new_parental)

    data = await coordinator._async_update_data()

    assert data.devices == old_devices
    assert data.router_info == new_router_info
    assert data.wan_info == new_wan_info
    assert data.traffic_info == new_traffic_info
    assert data.guest_wifi_enabled is False
    assert data.wifi_enabled is True
    assert data.parental_schedules == new_parental
    assert coordinator._failed_polls == 0
    coordinator.data = data
    entity = ExperiaBoxV10DeviceScannerEntity(coordinator, "MAC1")
    assert entity.extra_state_attributes == {
        "ip": "1.1.1.1", "ip_assignment": "reserved", "connection_type": "wifi",
    }

@pytest.mark.asyncio
async def test_coordinator_logs_device_permission_denied_at_debug(coordinator, caplog):
    """Test device permission errors do not create warning spam after first data."""
    old_devices = [Device("MAC1", "Name1", "1.1.1.1", True)]
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.25.08.15", "SN1", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    mock_traffic_info = TrafficInfo(1000, 2000, 10, 20)
    coordinator.data = ExperiaBoxV10Data(
        old_devices,
        mock_router_info,
        mock_wan_info,
        mock_traffic_info,
        False,
        True,
    )

    coordinator.api.get_devices = AsyncMock(
        side_effect=ExperiaBoxV10PermissionDeniedError(
            "Router API returned permission denied for Devices.Device.guest"
        )
    )
    coordinator.api.get_router_info = AsyncMock(return_value=mock_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=mock_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=mock_traffic_info)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)

    with caplog.at_level(logging.DEBUG, logger="custom_components.experiaboxv10.coordinator"):
        data = await coordinator._async_update_data()

    assert data.devices == old_devices
    assert "Partial update failure" not in caplog.text
    assert "Optional update unavailable for devices" in caplog.text

@pytest.mark.asyncio
async def test_coordinator_logs_optional_permission_denied_at_debug(coordinator, caplog):
    """Test optional permission errors do not create warning spam."""
    mock_devices = [Device("MAC1", "Name1", "1.1.1.1", True)]
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.25.08.15", "SN1", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")

    coordinator.api.get_devices = AsyncMock(return_value=mock_devices)
    coordinator.api.get_router_info = AsyncMock(return_value=mock_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=mock_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(
        side_effect=ExperiaBoxV10PermissionDeniedError(
            "Router API returned permission denied for NeMo.Intf.eth0"
        )
    )
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(
        side_effect=ExperiaBoxV10PermissionDeniedError(
            "Router API returned permission denied for NMC.Wifi"
        )
    )

    with caplog.at_level(logging.DEBUG, logger="custom_components.experiaboxv10.coordinator"):
        data = await coordinator._async_update_data()

    assert data.devices == mock_devices
    assert data.traffic_info == TrafficInfo(0, 0, 0, 0)
    assert data.wifi_enabled is False
    assert "Partial update failure" not in caplog.text
    assert "Optional update unavailable for traffic counters" in caplog.text
    assert "Optional update unavailable for Wi-Fi status" in caplog.text

@pytest.mark.asyncio
async def test_coordinator_preserves_transient_zero_uptime(coordinator, caplog):
    """Test transient zero uptime does not create a sensor history dip."""
    mock_devices = [Device("MAC1", "Name1", "1.1.1.1", True)]
    previous_router_info = RouterInfo("H369A", "V1.0", "V10.C.25.08.15", "SN1", 3600)
    current_router_info = RouterInfo("H369A", "V1.0", "V10.C.25.08.15", "SN1", 0)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    mock_traffic_info = TrafficInfo(1000, 2000, 10, 20)
    coordinator.data = ExperiaBoxV10Data(
        mock_devices,
        previous_router_info,
        mock_wan_info,
        mock_traffic_info,
        False,
        True,
    )

    coordinator.api.get_devices = AsyncMock(return_value=mock_devices)
    coordinator.api.get_router_info = AsyncMock(return_value=current_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=mock_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=mock_traffic_info)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)

    with caplog.at_level(logging.DEBUG, logger="custom_components.experiaboxv10.coordinator"):
        data = await coordinator._async_update_data()

    assert data.router_info == current_router_info._replace(uptime=3600)
    assert "Ignoring transient zero router uptime during update" in caplog.text

@pytest.mark.asyncio
async def test_coordinator_preserves_transient_zero_traffic_counters(coordinator, caplog):
    """Test transient zero traffic counters do not reset sensors or throughput baseline."""
    mock_devices = [Device("MAC1", "Name1", "1.1.1.1", True)]
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.25.08.15", "SN1", 3600)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    previous_traffic_info = TrafficInfo(1000, 2000, 10, 20)
    zero_traffic_info = TrafficInfo(0, 0, 0, 0)
    coordinator.data = ExperiaBoxV10Data(
        mock_devices,
        mock_router_info,
        mock_wan_info,
        previous_traffic_info,
        False,
        True,
        throughput_down=12.0,
        throughput_up=6.0,
    )
    coordinator._last_traffic_info = previous_traffic_info
    coordinator._last_traffic_time = 100.0

    coordinator.api.get_devices = AsyncMock(return_value=mock_devices)
    coordinator.api.get_router_info = AsyncMock(return_value=mock_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=mock_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=zero_traffic_info)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)

    with (
        caplog.at_level(logging.DEBUG, logger="custom_components.experiaboxv10.coordinator"),
        patch("time.monotonic", return_value=130.0),
    ):
        data = await coordinator._async_update_data()

    assert data.traffic_info == previous_traffic_info
    assert data.throughput_down == 12.0
    assert data.throughput_up == 6.0
    assert coordinator._last_traffic_info == previous_traffic_info
    assert coordinator._last_traffic_time == 100.0
    assert "Ignoring transient zero traffic counters during update" in caplog.text

@pytest.mark.asyncio
async def test_coordinator_accepts_zero_traffic_counters_after_reboot(coordinator):
    """Test zero traffic counters are accepted when uptime confirms a reboot."""
    mock_devices = [Device("MAC1", "Name1", "1.1.1.1", True)]
    previous_router_info = RouterInfo("H369A", "V1.0", "V10.C.25.08.15", "SN1", 3600)
    current_router_info = RouterInfo("H369A", "V1.0", "V10.C.25.08.15", "SN1", 30)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    previous_traffic_info = TrafficInfo(1000, 2000, 10, 20)
    zero_traffic_info = TrafficInfo(0, 0, 0, 0)
    coordinator.data = ExperiaBoxV10Data(
        mock_devices,
        previous_router_info,
        mock_wan_info,
        previous_traffic_info,
        False,
        True,
        throughput_down=12.0,
        throughput_up=6.0,
    )
    coordinator._last_traffic_info = previous_traffic_info
    coordinator._last_traffic_time = 100.0

    coordinator.api.get_devices = AsyncMock(return_value=mock_devices)
    coordinator.api.get_router_info = AsyncMock(return_value=current_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=mock_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=zero_traffic_info)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)

    with patch("time.monotonic", return_value=130.0):
        data = await coordinator._async_update_data()

    assert data.router_info == current_router_info
    assert data.traffic_info == zero_traffic_info
    assert data.throughput_down == 0.0
    assert data.throughput_up == 0.0
    assert coordinator._last_traffic_info == zero_traffic_info
    assert coordinator._last_traffic_time == 130.0

@pytest.mark.asyncio
async def test_coordinator_throughput(coordinator):
    """Test throughput calculation in coordinator."""
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.26.04", "SN1", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")

    # First update
    mock_traffic_1 = TrafficInfo(1000, 2000, 10, 20)
    coordinator.api.get_devices = AsyncMock(return_value=[])
    coordinator.api.get_router_info = AsyncMock(return_value=mock_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=mock_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=mock_traffic_1)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)

    with patch("time.monotonic", return_value=100.0):
        data1 = await coordinator._async_update_data()
        assert data1.throughput_down == 0
        assert data1.throughput_up == 0

    # Second update after 10 seconds
    mock_traffic_2 = TrafficInfo(2000, 4000, 20, 40) # +1000 sent, +2000 received
    coordinator.api.get_traffic_info = AsyncMock(return_value=mock_traffic_2)

    with patch("time.monotonic", return_value=110.0):
        data2 = await coordinator._async_update_data()
        # (4000 - 2000) / 10 = 200 bytes/s
        assert data2.throughput_down == 200.0
        # (2000 - 1000) / 10 = 100 bytes/s
        assert data2.throughput_up == 100.0

@pytest.mark.asyncio
async def test_new_device_detection(coordinator):
    """Test new device detection logic."""
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.26.04", "SN1", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    mock_traffic = TrafficInfo(1000, 2000, 10, 20)

    # 1. First poll: known devices populated
    coordinator.api.get_devices = AsyncMock(return_value=[Device("MAC1", "Device1", "1.1.1.1", True)])
    coordinator.api.get_router_info = AsyncMock(return_value=mock_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=mock_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=mock_traffic)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)

    with patch("time.monotonic", return_value=100.0):
        data1 = await coordinator._async_update_data()
        assert data1.new_device_detected is False
        assert data1.last_new_device is None

    # 2. Second poll: new device joins
    coordinator.api.get_devices = AsyncMock(return_value=[
        Device("MAC1", "Device1", "1.1.1.1", True),
        Device("MAC2", "NewDevice", "1.1.1.2", True)
    ])

    with patch("time.monotonic", return_value=200.0):
        data2 = await coordinator._async_update_data()
        assert data2.new_device_detected is True
        assert data2.last_new_device == "NewDevice (MAC2)"

    # 3. Third poll: after 6 minutes (360s), alert should be OFF
    with patch("time.monotonic", return_value=600.0):
        data3 = await coordinator._async_update_data()
        assert data3.new_device_detected is False
        assert data3.last_new_device == "NewDevice (MAC2)" # Details remain

def test_entity_properties(coordinator):
    """Test device tracker entity properties."""
    mac = "00:11:22:33:44:55"
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.26.04", "SN1", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    mock_traffic_info = TrafficInfo(1000, 2000, 10, 20)
    coordinator.data = ExperiaBoxV10Data(
        [Device(mac, "Test Device", "192.168.1.10", True)],
        mock_router_info,
        mock_wan_info,
        mock_traffic_info,
        True
    )

    entity = ExperiaBoxV10DeviceScannerEntity(coordinator, mac)

    assert entity.unique_id == f"SN1_{mac}"
    assert entity.mac_address == mac
    assert entity.name == "Test Device"
    assert entity.is_connected is True
    assert entity.source_type == "router"
    assert entity.extra_state_attributes == {
        "ip": "192.168.1.10", "ip_assignment": "unknown", "connection_type": "unknown",
    }

def test_entity_unique_id_falls_back_to_entry_id(coordinator):
    """Test entity unique IDs stay stable when the router omits serial."""
    mac = "00:11:22:33:44:55"
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.26.04", "", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    mock_traffic_info = TrafficInfo(1000, 2000, 10, 20)
    coordinator.entry_id = "entry-123"
    coordinator.data = ExperiaBoxV10Data(
        [Device(mac, "Test Device", "192.168.1.10", True)],
        mock_router_info,
        mock_wan_info,
        mock_traffic_info,
        True
    )

    entity = ExperiaBoxV10DeviceScannerEntity(coordinator, mac)

    assert entity.unique_id == f"entry-123_{mac}"

def test_entity_disconnected(coordinator):
    """Test entity behavior when device is disconnected."""
    mac = "00:11:22:33:44:55"
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.26.04", "SN1", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    mock_traffic_info = TrafficInfo(1000, 2000, 10, 20)
    coordinator.data = ExperiaBoxV10Data([], mock_router_info, mock_wan_info, mock_traffic_info, True) # No devices

    entity = ExperiaBoxV10DeviceScannerEntity(coordinator, mac)

    assert entity.is_connected is False
    assert entity.name == mac # Fallback to MAC if not in data
    assert entity.extra_state_attributes == {}

@pytest.mark.asyncio
async def test_coordinator_logs_parental_permission_denied_at_debug(coordinator, caplog):
    """Test parental control permission errors do not create warning spam."""
    mock_devices = [Device("MAC1", "Name1", "1.1.1.1", True)]
    mock_router_info = RouterInfo("H369A", "V1.0", "V10.C.25.08.15", "SN1", 100)
    mock_wan_info = WanInfo("8.8.8.8", True, "Up")
    mock_traffic_info = TrafficInfo(1000, 2000, 10, 20)

    coordinator.api.get_devices = AsyncMock(return_value=mock_devices)
    coordinator.api.get_router_info = AsyncMock(return_value=mock_router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=mock_wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=mock_traffic_info)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)
    coordinator.api.get_parental_control_schedules = AsyncMock(
        side_effect=ExperiaBoxV10PermissionDeniedError(
            "Router API returned permission denied for Scheduler"
        )
    )

    with caplog.at_level(logging.DEBUG, logger="custom_components.experiaboxv10.coordinator"):
        data = await coordinator._async_update_data()

    assert data.parental_schedules is None
    assert "Optional update unavailable for parental control schedules" in caplog.text
    assert "Partial update failure" not in caplog.text

@pytest.mark.asyncio
async def test_device_tracker_disabled_tracking(hass, entry, coordinator):
    """Test device tracker setup does not add entities when device tracking is disabled."""
    from custom_components.experiaboxv10.device_tracker import async_setup_entry as dt_async_setup_entry

    coordinator.track_devices = False
    coordinator.data = ExperiaBoxV10Data(
        [Device("00:11:22:33:44:55", "Phone", "1.1.1.1", True)],
        RouterInfo("H369A", "V1.0", "V10.C.26.04", "SN1", 100),
        WanInfo("8.8.8.8", True, "Up"),
        TrafficInfo(1000, 2000, 10, 20),
        True,
    )

    added_entities = []

    def mock_add_entities(entities):
        added_entities.extend(entities)

    hass.data = {DOMAIN: {entry.entry_id: coordinator}}
    await dt_async_setup_entry(hass, entry, mock_add_entities)
    coordinator.async_update_listeners()
    assert len(added_entities) == 0


def _seed(coordinator, devices):
    router_info = RouterInfo("H369A", "V1.0", "V10.C.26.04", "SN1", 100)
    wan_info = WanInfo("8.8.8.8", True, "Up")
    traffic_info = TrafficInfo(1000, 2000, 10, 20)
    coordinator.api.get_devices = AsyncMock(return_value=devices)
    coordinator.api.get_router_info = AsyncMock(return_value=router_info)
    coordinator.api.get_wan_info = AsyncMock(return_value=wan_info)
    coordinator.api.get_traffic_info = AsyncMock(return_value=traffic_info)
    coordinator.api.get_guest_wifi_enabled = AsyncMock(return_value=False)
    coordinator.api.get_wifi_enabled = AsyncMock(return_value=True)


def _fail_all(coordinator: ExperiaBoxV10Coordinator) -> None:
    for name in ("get_devices", "get_router_info", "get_wan_info", "get_traffic_info",
                 "get_guest_wifi_enabled", "get_wifi_enabled",
                 "get_parental_control_schedules"):
        setattr(coordinator.api, name, AsyncMock(side_effect=OSError("router down")))


@pytest.mark.asyncio
async def test_coordinator_fails_update_when_router_is_unreachable(coordinator):
    """Cached data must not mask a total outage after the first poll."""
    _seed(coordinator, [Device("MAC1", "Name1", "1.1.1.1", True)])
    coordinator.data = await coordinator._async_update_data()

    cached = coordinator.data
    _fail_all(coordinator)

    # Up to the tolerated number of fully failed polls is served from the cache.
    for _ in range(_TOLERATED_FAILED_POLLS):
        assert (await coordinator._async_update_data()).devices == cached.devices
    with pytest.raises(
        UpdateFailed, match="Error communicating with ExperiaBox: router down"
    ) as excinfo:
        await coordinator._async_update_data()
    assert isinstance(excinfo.value.__cause__, OSError)

    # A successful poll resets the tolerance.
    _seed(coordinator, [])
    coordinator.api.get_parental_control_schedules = AsyncMock(return_value={})
    coordinator.data = await coordinator._async_update_data()
    assert coordinator._failed_polls == 0
    _fail_all(coordinator)
    for _ in range(_TOLERATED_FAILED_POLLS):
        await coordinator._async_update_data()
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failing", ["get_devices", "get_router_info", "get_wan_info"]
)
async def test_coordinator_first_poll_raises_on_core_failure(
    coordinator: ExperiaBoxV10Coordinator, failing: str
) -> None:
    """Without cached data a single failing core fetch fails the update."""
    _seed(coordinator, [])
    setattr(coordinator.api, failing, AsyncMock(side_effect=OSError("router down")))

    with pytest.raises(UpdateFailed, match="router down") as excinfo:
        await coordinator._async_update_data()
    assert isinstance(excinfo.value.__cause__, OSError)


@pytest.mark.asyncio
async def test_new_device_alert_survives_empty_device_list(coordinator):
    """An empty poll neither ends an active alert nor becomes the baseline."""
    _seed(coordinator, [])
    with patch("time.monotonic", return_value=100.0):
        coordinator.data = await coordinator._async_update_data()
    assert coordinator._known_macs is None

    coordinator.api.get_devices = AsyncMock(return_value=[Device("MAC1", "Device1", "1.1.1.1", True)])
    with patch("time.monotonic", return_value=130.0):
        coordinator.data = await coordinator._async_update_data()
    assert coordinator.data.new_device_detected is False

    coordinator.api.get_devices = AsyncMock(return_value=[
        Device("MAC1", "Device1", "1.1.1.1", True),
        Device("MAC2", "NewDevice", "1.1.1.2", True),
    ])
    with patch("time.monotonic", return_value=160.0):
        coordinator.data = await coordinator._async_update_data()
    assert coordinator.data.new_device_detected is True

    coordinator.api.get_devices = AsyncMock(return_value=[])
    with patch("time.monotonic", return_value=190.0):
        data = await coordinator._async_update_data()
    assert data.devices == []
    assert data.new_device_detected is True
    assert data.last_new_device == "NewDevice (MAC2)"
    assert coordinator._known_macs == {"MAC1", "MAC2"}


MAC_1 = "02:00:00:00:00:01"
MAC_2 = "02:00:00:00:00:02"


def _data(devices: list[Device]) -> ExperiaBoxV10Data:
    return ExperiaBoxV10Data(
        devices,
        RouterInfo("H369A", "V1.0", "V10.C.26.04", "SN1", 100),
        WanInfo("192.0.2.254", True, "Up"),
        TrafficInfo(1000, 2000, 10, 20),
    )


@pytest.mark.asyncio
async def test_device_tracker_setup_adds_each_device_once(
    hass: MagicMock, entry: MagicMock, coordinator: ExperiaBoxV10Coordinator
) -> None:
    """Setup adds known devices, and the listener adds later ones exactly once."""
    first = Device(MAC_1, "Phone", "192.0.2.1", True)
    second = Device(MAC_2, "Laptop", "192.0.2.2", True)
    coordinator.data = _data([first])
    hass.data = {DOMAIN: {entry.entry_id: coordinator}}
    batches: list[list[str]] = []

    await tracker_setup_entry(
        hass, entry, lambda new: batches.append([e.mac_address for e in new])
    )
    assert batches == [[MAC_1]]

    coordinator.async_update_listeners()
    assert batches == [[MAC_1]]

    coordinator.data = _data([first, second])
    coordinator.async_update_listeners()
    coordinator.async_update_listeners()
    assert batches == [[MAC_1], [MAC_2]]

    # A device that leaves and returns keeps its original entity.
    coordinator.data = _data([second])
    coordinator.async_update_listeners()
    coordinator.data = _data([first, second])
    coordinator.async_update_listeners()
    assert batches == [[MAC_1], [MAC_2]]

    # The unsubscribe callable is handed to the config entry.
    entry.async_on_unload.assert_called_once()
    entry.async_on_unload.call_args.args[0]()
    coordinator.data = _data([Device("02:00:00:00:00:03", "TV", "192.0.2.3", True)])
    coordinator.async_update_listeners()
    assert batches == [[MAC_1], [MAC_2]]


def test_tracker_inactive_device_is_disconnected_with_attributes(
    coordinator: ExperiaBoxV10Coordinator,
) -> None:
    """A listed but inactive device is not connected and keeps its attributes."""
    coordinator.data = _data(
        [Device(MAC_1, "Phone", "192.0.2.1", False, "dhcp", "wifi")]
    )

    entity = ExperiaBoxV10DeviceScannerEntity(coordinator, MAC_1)

    assert entity.is_connected is False
    assert entity.name == "Phone"
    attributes = entity.extra_state_attributes
    assert attributes["ip"] == "192.0.2.1"
    assert attributes["ip_assignment"] == "dhcp"
    assert attributes["connection_type"] == "wifi"


def test_tracker_device_disappearing_from_data(
    coordinator: ExperiaBoxV10Coordinator,
) -> None:
    """An existing entity falls back cleanly when its device is no longer listed."""
    coordinator.data = _data([Device(MAC_1, "Phone", "192.0.2.1", True)])
    entity = ExperiaBoxV10DeviceScannerEntity(coordinator, MAC_1)
    assert entity.is_connected is True
    assert entity.name == "Phone"

    coordinator.data = _data([])

    assert entity.is_connected is False
    assert entity.name == MAC_1
    assert entity.extra_state_attributes == {}


def test_data_indexes_devices_by_mac() -> None:
    """The lookup table holds every listed device and leaves the list intact."""
    devices = [
        Device(MAC_1, "Phone", "192.0.2.1", True),
        Device(MAC_2, "Laptop", "192.0.2.2", True),
    ]

    data = _data(devices)

    assert data.devices == devices
    assert data.devices_by_mac == {MAC_1: devices[0], MAC_2: devices[1]}
    assert data.parental_schedules is None


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", ["get_devices", "get_router_info", "get_wan_info"])
@pytest.mark.parametrize("error,login_kept", [
    (ExperiaBoxV10ApiError("Router API returned error 42"), False),
    (OSError("router down"), False),
    (ExperiaBoxV10PermissionDeniedError("denied"), True),
])
async def test_core_failure_forces_new_login_for_next_poll(coordinator, failing, error, login_kept):
    """An unrecognised core failure may be an expired session; a denied endpoint is not."""
    _seed(coordinator, [Device("MAC1", "Name1", "1.1.1.1", True)])
    coordinator.data = await coordinator._async_update_data()
    coordinator.api._context_id = "current"

    setattr(coordinator.api, failing, AsyncMock(side_effect=error))
    await coordinator._async_update_data()

    assert (coordinator.api._context_id == "current") is login_kept


@pytest.mark.asyncio
async def test_optional_failure_keeps_login(coordinator):
    """A failing optional fetch never costs the shared login."""
    _seed(coordinator, [Device("MAC1", "Name1", "1.1.1.1", True)])
    coordinator.data = await coordinator._async_update_data()
    coordinator.api._context_id = "current"

    coordinator.api.get_traffic_info = AsyncMock(side_effect=ExperiaBoxV10ApiError("error 42"))
    await coordinator._async_update_data()

    assert coordinator.api._context_id == "current"
