"""Test the ExperiaBox v10 API."""
import asyncio
from json import JSONDecodeError
from unittest.mock import MagicMock, AsyncMock, patch
from aiohttp import ClientConnectionError, ClientResponseError
import pytest
from custom_components.experiaboxv10.api import (
    ExperiaBoxV10Api,
    ExperiaBoxV10ApiError,
    ExperiaBoxV10AuthenticationError,
    ExperiaBoxV10PermissionDeniedError,
)

@pytest.fixture
def mock_session():
    return MagicMock()

@pytest.fixture
def api(mock_session):
    return ExperiaBoxV10Api(mock_session, "192.168.2.254", "admin", "password")

def create_mock_response(status=200, json_data=None, headers=None):
    """Create a mock response object."""
    mock_resp = MagicMock()
    mock_resp.status = status
    mock_resp.headers = headers or {}
    mock_resp.json = AsyncMock(return_value=json_data or {})
    mock_resp.raise_for_status = MagicMock()
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=None)
    return mock_resp

@pytest.mark.asyncio
async def test_get_devices(api, mock_session):
    """Test get_devices using the new topology method."""
    mock_login_resp = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_topology_resp = create_mock_response(
        status=200,
        json_data={
            "status": [
                {
                    "Key": "lan",
                    "Children": [
                        {
                            "Key": "ETH0",
                            "Tags": "lan eth",
                            "Children": [
                                {
                                    "PhysAddress": "11:22:33:44:55:66",
                                    "Name": "PC",
                                    "Active": True,
                                    "Tags": "edev lan eth"
                                }
                            ]
                        },
                        {
                            "Key": "vap2g0priv",
                            "Tags": "wifi",
                            "Children": [
                                {
                                    "PhysAddress": "AA:BB:CC:DD:EE:FF",
                                    "Name": "Phone",
                                    "Active": True,
                                    "Tags": "edev wifi"
                                }
                            ]
                        }
                    ]
                }
            ]
        }
    )
    # Mocking guest topology as empty
    mock_empty_resp = create_mock_response(status=200, json_data={"status": []})

    def mock_post(url, **kwargs):
        print("MOCK POST CALLED:", url)
        if "login" in url or "ws" in url and "ssw" in str(kwargs.get("json")):
            return mock_login_resp
        if "topology" in str(kwargs.get("json")) and "lan" in str(kwargs.get("json")):
            return mock_topology_resp
        return mock_empty_resp

    mock_session.post.side_effect = mock_post
    devices = await api.get_devices(track_wired_devices=True)

    print("DEVICES FOUND:", devices)
    assert len(devices) == 2
    assert any(d.name == "Phone" for d in devices)
    assert any(d.name == "PC" for d in devices)

@pytest.mark.asyncio
async def test_get_router_info_universal(api, mock_session):
    """Test get_router_info with universal approach."""
    mock_login_resp = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_data_resp = create_mock_response(
        status=200,
        json_data={
            "status": {
                "ModelName": "H369A",
                "UpTime": 12345
            }
        }
    )
    mock_session.post.side_effect = [mock_login_resp, mock_data_resp]
    info = await api.get_router_info()
    assert info.model == "H369A"
    assert info.uptime == 12345

@pytest.mark.asyncio
async def test_get_wan_info_nmc(api, mock_session):
    """Test get_wan_info using the new NMC:getWANStatus method."""
    mock_login_resp = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_info_resp = create_mock_response(
        status=200,
        json_data={
            "status": True,
            "data": {
                "IPAddress": "1.2.3.4",
                "LinkState": "up"
            }
        }
    )
    mock_session.post.side_effect = [mock_login_resp, mock_info_resp]
    info = await api.get_wan_info()
    assert info.external_ip == "1.2.3.4"
    assert info.connected is True

@pytest.mark.asyncio
async def test_get_traffic_info(api, mock_session):
    """Test get_traffic_info using the new NeMo.Intf.eth0 method."""
    mock_login_resp = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_data_resp = create_mock_response(
        status=200,
        json_data={
            "status": {
                "TxBytes": 1000,
                "RxBytes": 2000,
                "TxPackets": 100,
                "RxPackets": 200
            }
        }
    )
    mock_session.post.side_effect = [mock_login_resp, mock_data_resp]
    info = await api.get_traffic_info()
    assert info.bytes_sent == 1000
    assert info.bytes_received == 2000

@pytest.mark.asyncio
async def test_get_guest_wifi_enabled_uses_nmc_guest(api, mock_session):
    """Test get_guest_wifi_enabled uses NMC.Guest as the primary endpoint."""
    mock_login_resp = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_data_resp = create_mock_response(
        status=200,
        json_data={"status": {"Enable": True}},
    )
    mock_session.post.side_effect = [mock_login_resp, mock_data_resp]

    enabled = await api.get_guest_wifi_enabled()

    assert enabled is True
    request_payload = mock_session.post.call_args_list[1].kwargs["json"]
    assert request_payload["service"] == "NMC.Guest"
    assert request_payload["method"] == "get"

@pytest.mark.asyncio
async def test_get_guest_wifi_enabled_falls_back_to_radio(api, mock_session):
    """Test Guest Wi-Fi status falls back to the Wi-Fi radio list."""
    mock_login_resp_1 = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_guest_error_resp = create_mock_response(
        status=200,
        json_data={"errors": [{"error": "196618"}]},
    )
    mock_radio_resp = create_mock_response(
        status=200,
        json_data={
            "status": [
                {"SSID": "KPN", "Enable": True},
                {"SSID": "KPN Guest", "Enable": False},
            ]
        },
    )
    mock_session.post.side_effect = [
        mock_login_resp_1,
        mock_guest_error_resp,
        mock_radio_resp,
    ]

    enabled = await api.get_guest_wifi_enabled()

    assert enabled is False
    request_payload = mock_session.post.call_args_list[2].kwargs["json"]
    assert request_payload["service"] == "sah.Device.WiFi.Radio"
    assert request_payload["method"] == "get"

@pytest.mark.asyncio
async def test_get_guest_wifi_enabled_radio_fallback_handles_196618(api, mock_session):
    """Test the radio fallback safely catches the 196618 disabled error."""
    mock_login_resp_1 = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_guest_error_resp = create_mock_response(
        status=200,
        json_data={"errors": [{"error": "196618"}]},
    )
    mock_data_resp = create_mock_response(
        status=200,
        json_data={
            "error": "196618",
            "errors": [
                {"error": "196618"}
            ]
        }
    )
    mock_session.post.side_effect = [
        mock_login_resp_1,
        mock_guest_error_resp,
        mock_data_resp,
    ]

    enabled = await api.get_guest_wifi_enabled()

    assert enabled is False

@pytest.mark.asyncio
async def test_set_guest_wifi_uses_nmc_guest(api, mock_session):
    """Test set_guest_wifi uses NMC.Guest as the primary endpoint."""
    mock_login_resp = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_data_resp = create_mock_response(status=200, json_data={"status": True})
    mock_session.post.side_effect = [mock_login_resp, mock_data_resp]

    await api.set_guest_wifi(False)

    request_payload = mock_session.post.call_args_list[1].kwargs["json"]
    assert request_payload == {
        "service": "NMC.Guest",
        "method": "set",
        "parameters": {"Enable": False},
    }

@pytest.mark.asyncio
async def test_set_guest_wifi_falls_back_to_radio(api, mock_session):
    """Test set_guest_wifi falls back to the Wi-Fi radio UID flow."""
    mock_login_resp_1 = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_guest_error_resp = create_mock_response(
        status=200,
        json_data={"errors": [{"error": "196618"}]},
    )
    mock_radio_get_resp = create_mock_response(
        status=200,
        json_data={
            "status": [
                {"SSID": "KPN", "UID": "private", "Enable": True},
                {"SSID": "KPN Guest", "UID": "guest", "Enable": False},
            ]
        },
    )
    mock_radio_set_resp = create_mock_response(status=200, json_data={"status": True})
    mock_session.post.side_effect = [
        mock_login_resp_1,
        mock_guest_error_resp,
        mock_radio_get_resp,
        mock_radio_set_resp,
    ]

    await api.set_guest_wifi(True)

    radio_get_payload = mock_session.post.call_args_list[2].kwargs["json"]
    radio_set_payload = mock_session.post.call_args_list[3].kwargs["json"]
    assert radio_get_payload["service"] == "sah.Device.WiFi.Radio"
    assert radio_get_payload["method"] == "get"
    assert radio_set_payload == {
        "service": "sah.Device.WiFi.Radio",
        "method": "set",
        "parameters": {"uid": "guest", "Enable": True},
    }

@pytest.mark.asyncio
async def test_request_retries_auth_once(api, mock_session):
    """Test that authentication errors retry once and then fail."""
    mock_login_resp_1 = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_unauthorized_resp_1 = create_mock_response(status=401)
    mock_login_resp_2 = create_mock_response(status=200, json_data={"data": {"contextID": "def"}})
    mock_unauthorized_resp_2 = create_mock_response(status=401)
    mock_session.post.side_effect = [
        mock_login_resp_1,
        mock_unauthorized_resp_1,
        mock_login_resp_2,
        mock_unauthorized_resp_2,
    ]

    with pytest.raises(ExperiaBoxV10AuthenticationError):
        await api._request("NMC", "get", endpoint="ws")

    assert mock_session.post.call_count == 4

@pytest.mark.asyncio
async def test_request_does_not_retry_invalid_arguments(api, mock_session):
    """Test that invalid arguments do not cause recursive auth retries."""
    mock_login_resp = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_error_resp = create_mock_response(
        status=200,
        json_data={"errors": [{"error": "9003"}]},
    )
    mock_session.post.side_effect = [mock_login_resp, mock_error_resp]

    with pytest.raises(ExperiaBoxV10ApiError):
        await api._request("NMC", "badMethod", endpoint="ws")

    assert mock_session.post.call_count == 2

@pytest.mark.asyncio
async def test_request_retries_nested_status_auth_error(api, mock_session):
    """Test nested router auth errors trigger one relogin and retry."""
    mock_login_resp_1 = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_expired_resp = create_mock_response(
        status=200,
        json_data={
            "status": {
                "errors": [
                    {
                        "error": "196614",
                        "description": "Invalid session",
                    }
                ]
            }
        },
    )
    mock_login_resp_2 = create_mock_response(status=200, json_data={"data": {"contextID": "def"}})
    mock_data_resp = create_mock_response(status=200, json_data={"status": {"UpTime": 123}})
    mock_session.post.side_effect = [
        mock_login_resp_1,
        mock_expired_resp,
        mock_login_resp_2,
        mock_data_resp,
    ]

    data = await api._request("NMC", "get", endpoint="ws")

    assert data == {"status": {"UpTime": 123}}
    assert api._context_id == "def"
    assert mock_session.post.call_count == 4

@pytest.mark.asyncio
async def test_request_retries_non_json_session_timeout_response(api, mock_session):
    """Test a login-page-style non-JSON timeout response triggers one relogin."""
    mock_login_resp_1 = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_timeout_resp = create_mock_response(status=200)
    mock_timeout_resp.json = AsyncMock(
        side_effect=JSONDecodeError("Expecting value", "<html>Login</html>", 0)
    )
    mock_login_resp_2 = create_mock_response(status=200, json_data={"data": {"contextID": "def"}})
    mock_data_resp = create_mock_response(status=200, json_data={"status": {"UpTime": 456}})
    mock_session.post.side_effect = [
        mock_login_resp_1,
        mock_timeout_resp,
        mock_login_resp_2,
        mock_data_resp,
    ]

    data = await api._request("NMC", "get", endpoint="ws")

    assert data == {"status": {"UpTime": 456}}
    assert api._context_id == "def"
    assert mock_session.post.call_count == 4

@pytest.mark.asyncio
async def test_request_retries_core_permission_denied(api, mock_session):
    """Test core permission-denied responses are treated as expired context."""
    mock_login_resp_1 = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_expired_resp = create_mock_response(
        status=200,
        json_data={
            "status": None,
            "errors": [
                {
                    "error": 13,
                    "description": "Permission denied",
                    "info": "Devices",
                }
            ],
        },
    )
    mock_login_resp_2 = create_mock_response(status=200, json_data={"data": {"contextID": "def"}})
    mock_data_resp = create_mock_response(status=200, json_data={"status": []})
    mock_session.post.side_effect = [
        mock_login_resp_1,
        mock_expired_resp,
        mock_login_resp_2,
        mock_data_resp,
    ]

    data = await api._request("Devices", "get")

    assert data == {"status": []}
    assert api._context_id == "def"
    assert mock_session.post.call_count == 4

@pytest.mark.asyncio
async def test_request_raises_permission_denied_without_clearing_context(api, mock_session):
    """Test that permission denied API errors are classified without forcing relogin."""
    mock_login_resp = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_error_resp = create_mock_response(
        status=200,
        json_data={
            "status": None,
            "errors": [
                {
                    "error": 13,
                    "description": "Permission denied",
                    "info": "NeMo.Intf.eth0",
                }
            ],
        },
    )
    mock_session.post.side_effect = [mock_login_resp, mock_error_resp]

    with pytest.raises(ExperiaBoxV10PermissionDeniedError):
        await api._request("NeMo.Intf.eth0", "getNetDevStats", endpoint="ws")

    assert api._context_id == "abc"
    assert mock_session.post.call_count == 2

@pytest.mark.asyncio
async def test_optional_permission_denied_does_not_clear_context(api, mock_session):
    """Test optional permission-denied responses are not treated as expired context."""
    mock_login_resp = create_mock_response(status=200, json_data={"data": {"contextID": "abc"}})
    mock_error_resp = create_mock_response(
        status=200,
        json_data={
            "status": None,
            "errors": [
                {
                    "error": 13,
                    "description": "Permission denied",
                    "info": "NMC.Wifi",
                }
            ],
        },
    )
    mock_session.post.side_effect = [mock_login_resp, mock_error_resp]

    with pytest.raises(ExperiaBoxV10PermissionDeniedError):
        await api._request("NMC.Wifi", "get", endpoint="ws")

    assert api._context_id == "abc"
    assert mock_session.post.call_count == 2

@pytest.mark.asyncio
async def test_fallback_login_uses_fallback_cookie(api, mock_session):
    """Test fallback login stores the fallback response cookie."""
    mock_login_resp = create_mock_response(
        status=404,
        json_data={},
        headers={"set-cookie": "wrong=1; Path=/"},
    )
    mock_fallback_login_resp = create_mock_response(
        status=200,
        json_data={"data": {"contextID": "abc"}},
        headers={"set-cookie": "fallback=1; Path=/"},
    )
    mock_data_resp = create_mock_response(status=200, json_data={"status": {}})
    mock_session.post.side_effect = [
        mock_login_resp,
        mock_fallback_login_resp,
        mock_data_resp,
    ]

    await api._request("NMC", "get", endpoint="ws")

    request_headers = mock_session.post.call_args_list[2].kwargs["headers"]
    assert request_headers["Cookie"] == "fallback=1"

@pytest.mark.asyncio
async def test_get_context_reuses_context_with_empty_cookie(api, mock_session):
    """Test login lock waiters reuse a context even when no cookie was set."""
    mock_login_resp = create_mock_response(
        status=200,
        json_data={"data": {"contextID": "abc"}},
    )
    mock_session.post.return_value = mock_login_resp

    first_context = await api._get_context()
    second_context = await api._get_context()

    assert first_context == ("abc", "")
    assert second_context == ("abc", "")
    assert mock_session.post.call_count == 1

@pytest.mark.asyncio
async def test_get_context_records_creation_time(api, mock_session):
    """Test successful login records when the context was created."""
    mock_login_resp = create_mock_response(
        status=200,
        json_data={"data": {"contextID": "abc"}},
    )
    mock_session.post.return_value = mock_login_resp

    with patch("custom_components.experiaboxv10.api.time.monotonic", return_value=123.0):
        await api._get_context()

    assert api._context_created_at == 123.0

@pytest.mark.asyncio
async def test_request_reuses_context_before_proactive_refresh_interval(api, mock_session):
    """Test requests keep using a recent cached context."""
    api._context_id = "abc"
    api._cookie = "sid=abc"
    api._context_created_at = 100.0
    mock_data_resp = create_mock_response(status=200, json_data={"status": {"UpTime": 123}})
    mock_session.post.return_value = mock_data_resp

    with patch("custom_components.experiaboxv10.api.time.monotonic", return_value=1000.0):
        data = await api._request("NMC", "get", endpoint="ws")

    request_headers = mock_session.post.call_args.kwargs["headers"]
    assert data == {"status": {"UpTime": 123}}
    assert request_headers["X-Context"] == "abc"
    assert request_headers["Cookie"] == "sid=abc"
    assert mock_session.post.call_count == 1

@pytest.mark.asyncio
async def test_request_refreshes_context_before_timeout(api, mock_session):
    """Test old cached contexts are renewed before the router timeout."""
    api._context_id = "abc"
    api._cookie = "sid=abc"
    api._context_created_at = 100.0
    mock_login_resp = create_mock_response(
        status=200,
        json_data={"data": {"contextID": "def"}},
        headers={"set-cookie": "sid=def; Path=/"},
    )
    mock_data_resp = create_mock_response(status=200, json_data={"status": {"UpTime": 456}})
    mock_session.post.side_effect = [mock_login_resp, mock_data_resp]

    with patch("custom_components.experiaboxv10.api.time.monotonic", return_value=1601.0):
        data = await api._request("NMC", "get", endpoint="ws")

    login_payload = mock_session.post.call_args_list[0].kwargs["json"]
    request_headers = mock_session.post.call_args_list[1].kwargs["headers"]
    assert login_payload["method"] == "createContext"
    assert data == {"status": {"UpTime": 456}}
    assert api._context_id == "def"
    assert api._cookie == "sid=def"
    assert api._context_created_at == 1601.0
    assert request_headers["X-Context"] == "def"
    assert request_headers["Cookie"] == "sid=def"
    assert mock_session.post.call_count == 2

@pytest.mark.asyncio
async def test_get_devices_raises_when_all_endpoints_fail(api):
    """Test device discovery raises if every endpoint fails."""
    api._request = AsyncMock(side_effect=ExperiaBoxV10AuthenticationError("auth failed"))

    with pytest.raises(ExperiaBoxV10AuthenticationError):
        await api.get_devices()

@pytest.mark.asyncio
async def test_get_parental_control_schedules(api):
    """Test fetching and parsing parental control schedules."""
    api._request = AsyncMock(
        return_value={
            "status": True,
            "data": {
                "scheduleInfo": [
                    {
                        "ID": "AA:BB:CC:DD:EE:01",
                        "enable": True,
                        "override": "Disable",
                        "value": "Disable",
                        "schedule": [{"day": "Mon"}],
                    },
                    {
                        "ID": "AA:BB:CC:DD:EE:02",
                        "enable": False,
                        "override": "",
                        "value": "Enable",
                        "schedule": [],
                    },
                ]
            },
        }
    )

    schedules = await api.get_parental_control_schedules()
    assert "AA:BB:CC:DD:EE:01" in schedules
    assert schedules["AA:BB:CC:DD:EE:01"].scheduled is True
    assert schedules["AA:BB:CC:DD:EE:01"].blocked is True
    assert schedules["AA:BB:CC:DD:EE:01"].override == "Disable"
    assert schedules["AA:BB:CC:DD:EE:01"].rules == [{"day": "Mon"}]

    assert "AA:BB:CC:DD:EE:02" in schedules
    assert schedules["AA:BB:CC:DD:EE:02"].scheduled is False
    assert schedules["AA:BB:CC:DD:EE:02"].blocked is False

@pytest.mark.asyncio
async def test_get_parental_control_schedules_empty_or_invalid(api):
    """Test fetching parental control schedules with empty or invalid responses."""
    api._request = AsyncMock(return_value=None)
    assert await api.get_parental_control_schedules() == {}

    api._request = AsyncMock(return_value={})
    assert await api.get_parental_control_schedules() == {}

    api._request = AsyncMock(return_value={"data": "invalid"})
    assert await api.get_parental_control_schedules() == {}

    api._request = AsyncMock(return_value={"data": {"scheduleInfo": "not-a-list"}})
    assert await api.get_parental_control_schedules() == {}

    api._request = AsyncMock(
        return_value={
            "data": {
                "scheduleInfo": [
                    None,
                    {"no_id": True},
                    {"ID": ""},
                ]
            }
        }
    )
    assert await api.get_parental_control_schedules() == {}

@pytest.mark.asyncio
async def test_set_parental_control_block_existing_schedule(api):
    """Test blocking internet when schedule already exists."""
    api._request = AsyncMock()
    # First getSchedule returns existing schedule
    api._request.side_effect = [
        {"status": True, "data": {"ID": "AA:BB:CC:DD:EE:01"}},
        {"status": True},
    ]

    await api.set_parental_control("AA:BB:CC:DD:EE:01", block=True)

    assert api._request.call_count == 2
    api._request.assert_any_call(
        service="Scheduler",
        method="getSchedule",
        parameters={"type": "ToD", "ID": "AA:BB:CC:DD:EE:01"},
        endpoint="ws",
    )
    api._request.assert_any_call(
        service="Scheduler",
        method="overrideSchedule",
        parameters={"type": "ToD", "ID": "AA:BB:CC:DD:EE:01", "override": "Disable"},
        endpoint="ws",
    )

@pytest.mark.asyncio
async def test_set_parental_control_block_new_schedule(api):
    """Test blocking internet when no prior schedule exists."""
    api._request = AsyncMock()
    api._request.side_effect = [
        {"status": False},
        {"status": True},
    ]

    await api.set_parental_control("AA:BB:CC:DD:EE:01", block=True)

    assert api._request.call_count == 2
    api._request.assert_any_call(
        service="Scheduler",
        method="addSchedule",
        parameters={
            "type": "ToD",
            "info": {
                "base": "Weekly",
                "def": "Enable",
                "ID": "AA:BB:CC:DD:EE:01",
                "schedule": [],
                "enable": True,
                "override": "Disable",
            },
        },
        endpoint="ws",
    )

@pytest.mark.asyncio
async def test_set_parental_control_unblock(api):
    """Test unblocking internet removes schedules and enables override."""
    api._request = AsyncMock(return_value={"status": True})

    await api.set_parental_control("aa:bb:cc:dd:ee:01", block=False)

    assert api._request.call_count == 2
    api._request.assert_any_call(
        service="Scheduler",
        method="overrideSchedule",
        parameters={"type": "ToD", "ID": "AA:BB:CC:DD:EE:01", "override": "Enable"},
        endpoint="ws",
    )
    api._request.assert_any_call(
        service="Scheduler",
        method="removeSchedules",
        parameters={"type": "ToD", "ID": ["AA:BB:CC:DD:EE:01"]},
        endpoint="ws",
    )

@pytest.mark.asyncio
async def test_set_device_name(api):
    """Test setting device name only sends update if changed."""
    api._request = AsyncMock()
    api._request.side_effect = [
        {"status": {"Name": "Old Name"}},
        {"status": True},
    ]

    await api.set_device_name("AA:BB:CC:DD:EE:01", "New Name")
    assert api._request.call_count == 2
    api._request.assert_any_call(
        "Devices.Device.AA:BB:CC:DD:EE:01",
        "get",
        parameters={"flags": "full_links"},
        endpoint="ws",
    )
    api._request.assert_any_call(
        "Devices.Device.AA:BB:CC:DD:EE:01",
        "setName",
        parameters={"name": "New Name"},
        endpoint="ws",
    )

    # When name is already identical, it should not call setName
    api._request.reset_mock()
    api._request.side_effect = None
    api._request.return_value = {"status": {"Name": "New Name"}}
    await api.set_device_name("AA:BB:CC:DD:EE:01", "New Name")
    assert api._request.call_count == 1


def login_response(context_id: str) -> MagicMock:
    """Create a login response issuing the given context and a matching cookie."""
    return create_mock_response(
        json_data={"data": {"contextID": context_id}},
        headers={"set-cookie": f"sid={context_id}; Path=/"},
    )

def error_response(error: str) -> MagicMock:
    """Create a response carrying a router application error."""
    return create_mock_response(json_data={"errors": [{"error": error}]})

def login_count(mock_session: MagicMock) -> int:
    """Count the createContext requests sent through the session."""
    return sum(
        call.kwargs["json"]["method"] == "createContext"
        for call in mock_session.post.call_args_list
    )

@pytest.mark.asyncio
async def test_application_error_keeps_shared_context(api, mock_session):
    """Test a plain router error does not force the next call to log in again."""
    mock_session.post.side_effect = [
        login_response("abc"),
        error_response("9003"),
        create_mock_response(json_data={"status": True}),
    ]

    with pytest.raises(ExperiaBoxV10ApiError):
        await api._request("NMC.Guest", "get", endpoint="ws")

    assert (api._context_id, api._cookie) == ("abc", "sid=abc")
    await api._request("NMC", "get", endpoint="ws")
    assert login_count(mock_session) == 1

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "service",
    [
        "Devices.Device.guest",
        "DHCPv4.Server.Pool.default",
        "NeMo.Intf.eth0",
        "NMC.Wifi",
        "Scheduler",
    ],
)
async def test_optional_services_keep_context_on_permission_denied(
    api, mock_session, service
):
    """Test error 13 on every optional service leaves the login untouched."""
    mock_session.post.side_effect = [login_response("abc"), error_response("13")]

    with pytest.raises(ExperiaBoxV10PermissionDeniedError):
        await api._request(service, "get", endpoint="ws")

    assert (api._context_id, api._cookie) == ("abc", "sid=abc")
    assert login_count(mock_session) == 1

@pytest.mark.asyncio
async def test_auth_error_clears_context_and_retries_once(api, mock_session):
    """Test an auth error causes exactly one new login and one retry."""
    mock_session.post.side_effect = [
        login_response("abc"),
        error_response("196614"),
        login_response("def"),
        error_response("196614"),
    ]

    with pytest.raises(ExperiaBoxV10AuthenticationError):
        await api._request("NMC", "get", endpoint="ws")

    assert (api._context_id, api._cookie) == (None, None)
    assert login_count(mock_session) == 2
    assert mock_session.post.call_count == 4

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        ClientConnectionError("unreachable"),
        ClientResponseError(MagicMock(), (), status=500),
        TimeoutError(),
        OSError("network down"),
        RuntimeError("unexpected"),
    ],
)
async def test_transport_error_clears_context(api, mock_session, failure):
    """Test transport failures drop the context, so the next call logs in."""
    mock_session.post.side_effect = [
        login_response("abc"),
        failure,
        login_response("def"),
        create_mock_response(json_data={"status": True}),
    ]

    with pytest.raises(type(failure)):
        await api._request("NMC", "get", endpoint="ws")

    assert (api._context_id, api._cookie) == (None, None)
    await api._request("NMC", "get", endpoint="ws")
    assert api._context_id == "def"
    assert login_count(mock_session) == 2

def held_back(outcome: MagicMock | Exception) -> tuple[MagicMock, asyncio.Event, asyncio.Event]:
    """Create a response that answers, or fails, only once it is released."""
    sent, release = asyncio.Event(), asyncio.Event()
    response = create_mock_response()

    async def enter(*_args: object) -> MagicMock:
        sent.set()
        await release.wait()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    response.__aenter__ = AsyncMock(side_effect=enter)
    return response, sent, release

@pytest.mark.asyncio
async def test_late_auth_failure_keeps_renewed_context(api, mock_session):
    """Test a stale request cannot discard the context another call renewed."""
    late, sent, release = held_back(create_mock_response(status=401))
    mock_session.post.side_effect = [
        login_response("abc"),
        late,
        create_mock_response(status=401),
        login_response("def"),
        create_mock_response(json_data={"status": "first"}),
        create_mock_response(json_data={"status": "late"}),
    ]

    late_call = asyncio.create_task(api._request("NMC", "get", endpoint="ws"))
    await sent.wait()
    assert await api._request("NMC", "get", endpoint="ws") == {"status": "first"}
    release.set()

    assert await late_call == {"status": "late"}
    assert api._context_id == "def"
    assert mock_session.post.call_args.kwargs["headers"]["X-Context"] == "def"
    assert login_count(mock_session) == 2

@pytest.mark.asyncio
async def test_late_transport_failure_keeps_renewed_context(api, mock_session):
    """Test a stale connection error leaves the renewed context in place."""
    late, sent, release = held_back(ClientConnectionError("reset"))
    mock_session.post.side_effect = [
        login_response("abc"),
        late,
        create_mock_response(status=401),
        login_response("def"),
        create_mock_response(json_data={"status": True}),
    ]

    late_call = asyncio.create_task(api._request("NMC", "get", endpoint="ws"))
    await sent.wait()
    await api._request("NMC", "get", endpoint="ws")
    release.set()

    with pytest.raises(ClientConnectionError):
        await late_call
    assert (api._context_id, api._cookie) == ("def", "sid=def")

@pytest.mark.asyncio
async def test_request_sends_the_context_it_logged_in_with(api, mock_session):
    """Test a clear while the login response closes cannot blank the headers."""
    login = login_response("abc")

    async def clear_while_closing(*_args: object) -> None:
        api._clear_context()

    login.__aexit__ = AsyncMock(side_effect=clear_while_closing)
    mock_session.post.side_effect = [
        login,
        create_mock_response(json_data={"status": True}),
    ]

    await api._request("NMC", "get", endpoint="ws")

    headers = mock_session.post.call_args.kwargs["headers"]
    assert (headers["X-Context"], headers["Cookie"]) == ("abc", "sid=abc")


@pytest.mark.asyncio
async def test_block_does_not_guess_schedule_state_on_transport_error(api):
    """A failed schedule lookup must not lead to overwriting a real schedule."""
    api._request = AsyncMock(side_effect=OSError("router unreachable"))

    with pytest.raises(OSError):
        await api.set_parental_control("02:00:00:00:00:01", block=True)

    assert [call.kwargs["method"] for call in api._request.call_args_list] == ["getSchedule"]
