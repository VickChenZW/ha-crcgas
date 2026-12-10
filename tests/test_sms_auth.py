"""Regression tests for SMS sign-in and rotating credentials."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.data_entry_flow import FlowManager, FlowResultType

from custom_components.crcgas import config_flow
from custom_components.crcgas.api import HuarunGasApi, SmsLoginError
from custom_components.crcgas.const import (
    API_DO_REFRESH_TOKEN,
    API_GET_BINDING_CONS,
    API_GET_BO_TOKEN,
    API_GET_LOGIN_SMS_CODE,
    BASE_URL,
    CONF_AREA,
    CONF_BO_TOKEN,
    CONF_CONS_NO,
    CONF_MOBILE,
    CONF_REFRESH_TOKEN,
    CONF_SERVICE_PASSWORD,
    CONF_WX_CODE,
)


def response(data=None, *, status="200", http_status=200):
    """Return an aiohttp-compatible mock response context."""
    context = MagicMock()
    context.__aenter__.return_value = SimpleNamespace(
        status=http_status,
        json=AsyncMock(return_value={"statusCode": status, "success": True, "dataResult": data}),
    )
    return context


class CrcgasFlowManager(FlowManager):
    """Load the integration without starting unrelated Home Assistant platforms."""

    async def async_create_flow(self, handler_key, *, context=None, data=None):
        flow = config_flow.ConfigFlow()
        flow.init_step = context["source"]
        return flow

    async def async_finish_flow(self, flow, result):
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "step_id", "token_option"),
    [
        ("user", "login_method", "tokens"),
        ("reconfigure", "reconfigure_method", "reconfigure_tokens"),
    ],
)
@pytest.mark.parametrize("choose_sms", [True, False])
async def test_login_menu_has_labels_without_translations(source, step_id, token_option, choose_sms):
    """Home Assistant can load, reopen and navigate each menu without translations."""
    entries = SimpleNamespace(async_get_known_entry=lambda _: SimpleNamespace(data={}))
    manager = CrcgasFlowManager(SimpleNamespace(config_entries=entries))
    menu = await manager.async_init("crcgas", context={"source": source, "entry_id": "test"})
    assert menu["step_id"] == step_id
    assert menu["menu_options"] == {"sms": "手机号短信登录", token_option: "手动填写令牌"}
    reopened = await manager.async_configure(menu["flow_id"])
    assert reopened["menu_options"] == menu["menu_options"]
    choice = "sms" if choose_sms else token_option
    form = await manager.async_configure(menu["flow_id"], {"next_step_id": choice})
    assert form["type"] == FlowResultType.FORM
    assert form["step_id"] == choice


@pytest.mark.asyncio
async def test_sms_exchange_and_no_redirects():
    """Send a single SMS and use the returned tokens for the account."""
    session = MagicMock()
    session.request.side_effect = [
        response("sent"),
        response({"refresh-token": "new-refresh", "bo-token": "new-access"}),
    ]
    api = HuarunGasApi("", "", "wechat-context", session=session)
    await api.async_send_login_sms("13800000000", "session-proof")
    assert await api.async_sms_login(
        "13800000000", "012345", "region", "session-proof"
    ) == ("new-refresh", "new-access")
    sms, login = session.request.call_args_list
    assert sms.args == ("GET", BASE_URL + API_GET_LOGIN_SMS_CODE)
    assert sms.kwargs["params"] == {
        "phone": "13800000000", "state": "", "servicePassword": "session-proof",
    }
    assert login.args == ("POST", BASE_URL + API_GET_BO_TOKEN)
    assert login.kwargs["json"] == {
        "phone": "13800000000", "code": "012345", "area": "region",
        "servicePassword": "session-proof", "phoneCode": "", "miniProgramCodeId": "",
    }
    assert all(not call.kwargs["allow_redirects"] for call in (sms, login))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "data", "translation"),
    [
        ("SESSION_TIMEOUT", "opaque", "sms_session_expired"),
        ("200", {"bo-token": "access-only"}, "sms_login_failed"),
        ("429", None, "sms_rate_limited"),
    ],
)
async def test_sms_rejects_invalid_sessions(status, data, translation):
    """Never accept a timeout or partial token response as a login."""
    session = MagicMock()
    session.request.return_value = response(data, status=status)
    api = HuarunGasApi("", "", "wechat-context", session=session)
    with pytest.raises(SmsLoginError, match=translation):
        await api.async_sms_login("13800000000", "012345", "region", "session-proof")


@pytest.mark.asyncio
async def test_concurrent_expired_reads_share_one_refresh():
    """Each expired read retries with the new token without rotating twice."""
    session = MagicMock()
    old_reads = 0
    release = asyncio.Event()
    persisted = AsyncMock()

    def request(method, url, **kwargs):
        nonlocal old_reads
        assert (method, url) == ("GET", BASE_URL + API_GET_BINDING_CONS)
        if kwargs["headers"]["bo-token"] == "old-access":
            old_reads += 1
            if old_reads == 2:
                release.set()
            context = response(status="SESSION_TIMEOUT")
            read_response = context.__aenter__.return_value

            async def timeout():
                await release.wait()
                return {"statusCode": "SESSION_TIMEOUT", "success": True}

            read_response.json = timeout
            return context
        assert kwargs["headers"]["bo-token"] == "new-access"
        return response([{"consNo": "test-account"}])

    session.request.side_effect = request
    session.get.return_value = response(
        {"refresh-token": "new-refresh", "bo-token": "new-access"}
    )
    api = HuarunGasApi("old-refresh", "old-access", "wechat-context", persisted, session)
    results = await asyncio.wait_for(
        asyncio.gather(api.async_get_binding_cons(), api.async_get_binding_cons()), 2
    )
    assert [result["dataResult"] for result in results] == [[{"consNo": "test-account"}]] * 2
    session.get.assert_called_once()
    assert session.get.call_args.args == (BASE_URL + API_DO_REFRESH_TOKEN,)
    persisted.assert_awaited_once_with("new-refresh", "new-access")


@pytest.mark.asyncio
async def test_flow_retries_binding_without_resending_sms(monkeypatch):
    """Retry a temporary lookup failure while retaining the verified session."""
    flow = config_flow.ConfigFlow()
    flow.hass = SimpleNamespace()
    api = SimpleNamespace(
        async_send_login_sms=AsyncMock(),
        async_sms_login=AsyncMock(return_value=("refresh", "access")),
    )
    monkeypatch.setattr(config_flow, "HuarunGasApi", lambda *args, **kwargs: api)
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(flow, "_async_current_entries", list)
    monkeypatch.setattr(flow, "async_create_entry", lambda **kwargs: kwargs)
    monkeypatch.setattr(
        flow,
        "_validate_and_get_cons",
        AsyncMock(side_effect=[
            {"success": False, "error": "network_error"},
            {"success": True, "cons_info": {"consNo": "test-account"}},
        ]),
    )
    form = await flow.async_step_sms({
        CONF_MOBILE: "13800000000",
        CONF_WX_CODE: "wechat-context",
        CONF_SERVICE_PASSWORD: "session-proof",
        CONF_AREA: "region",
    })
    assert form["step_id"] == "sms_code"
    invalid = await flow.async_step_sms_code({"code": "012"})
    assert invalid["errors"] == {"code": "invalid_sms_code"}
    retry = await flow.async_step_sms_code({"code": "012345"})
    assert retry["step_id"] == "sms_binding"
    result = await flow.async_step_sms_binding({})
    api.async_send_login_sms.assert_awaited_once()
    api.async_sms_login.assert_awaited_once()
    assert result["data"][CONF_CONS_NO] == "test-account"
    assert result["data"][CONF_REFRESH_TOKEN] == "refresh"
    assert result["data"][CONF_BO_TOKEN] == "access"
    assert CONF_SERVICE_PASSWORD not in result["data"]
    assert "code" not in result["data"]
