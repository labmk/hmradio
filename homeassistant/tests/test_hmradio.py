"""The HMRadio integration against a real daemon: set up, state, commands, push, reauth."""
import asyncio

import pytest
from homeassistant import config_entries
from homeassistant.components.media_player import (
    ATTR_INPUT_SOURCE, ATTR_INPUT_SOURCE_LIST, ATTR_MEDIA_VOLUME_LEVEL, DOMAIN as MP)
from homeassistant.const import CONF_HOST, STATE_IDLE, STATE_PAUSED, STATE_PLAYING
from homeassistant.data_entry_flow import FlowResultType

from custom_components.hmradio.const import CONF_TOKEN, DOMAIN

pytestmark = pytest.mark.enable_socket  # the radio is a real daemon on 127.0.0.1

ENTITY = "media_player.kitchen_radio"


async def admin(hass, radio, method, path, body=None):
    """The radio's own page, signed in: a change made outside Home Assistant."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession
    async with async_get_clientsession(hass).request(
            method, f"http://{radio['host']}{path}", json=body,
            headers={"Cookie": f"hmradio_session={radio['cookie']}"}) as r:
        assert r.status == 200, await r.text()


async def flow(hass, host, token):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_HOST: host, CONF_TOKEN: token})


async def wait_for(hass, pred, timeout=5.0):
    for _ in range(int(timeout / 0.05)):
        await hass.async_block_till_done()
        if pred():
            return True
        await asyncio.sleep(0.05)
    return False


async def test_flow_errors(hass, radio):
    r = await flow(hass, radio["host"], "hmr_wrong")
    assert r["errors"] == {"base": "invalid_auth"}
    r = await flow(hass, "127.0.0.1:9", radio["token"])
    assert r["errors"] == {"base": "cannot_connect"}


async def test_player(hass, radio):
    r = await flow(hass, radio["host"], radio["token"])
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["title"] == "Kitchen radio"
    await hass.async_block_till_done()
    st = hass.states.get(ENTITY)
    assert st is not None, hass.states.async_entity_ids()
    assert st.state in (STATE_IDLE, STATE_PAUSED)
    assert st.attributes[ATTR_INPUT_SOURCE_LIST] == ["Test FM", "Jazz FM"]

    # a second set-up of the same radio is refused
    again = await flow(hass, radio["host"], radio["token"])
    assert again["type"] is FlowResultType.ABORT and again["reason"] == "already_configured"

    await hass.services.async_call(MP, "select_source", {"entity_id": ENTITY, ATTR_INPUT_SOURCE: "Jazz FM"}, blocking=True)
    assert await wait_for(hass, lambda: hass.states.get(ENTITY).state == STATE_PLAYING)
    assert hass.states.get(ENTITY).attributes[ATTR_INPUT_SOURCE] == "Jazz FM"

    await hass.services.async_call(MP, "volume_set", {"entity_id": ENTITY, ATTR_MEDIA_VOLUME_LEVEL: 0.3}, blocking=True)
    assert await wait_for(hass, lambda: hass.states.get(ENTITY).attributes.get(ATTR_MEDIA_VOLUME_LEVEL) == 0.3)

    await hass.services.async_call(MP, "media_pause", {"entity_id": ENTITY}, blocking=True)
    assert await wait_for(hass, lambda: hass.states.get(ENTITY).state == STATE_PAUSED)

    # a change made elsewhere (the radio's page) arrives over the event socket
    await admin(hass, radio, "POST", "/api/volume", {"level": 55})
    assert await wait_for(hass, lambda: hass.states.get(ENTITY).attributes.get(ATTR_MEDIA_VOLUME_LEVEL) == 0.55)

    # the media browser lists the stations and plays one
    entity = hass.data["entity_components"][MP].get_entity(ENTITY) if "entity_components" in hass.data else None
    if entity is None:
        from homeassistant.helpers.entity_component import DATA_INSTANCES
        entity = hass.data[DATA_INSTANCES][MP].get_entity(ENTITY)
    tree = await entity.async_browse_media()
    assert [c.title for c in tree.children] == ["Test FM", "Jazz FM"]
    await hass.services.async_call(MP, "play_media", {"entity_id": ENTITY, "media_content_type": "channel",
                                                      "media_content_id": tree.children[0].media_content_id}, blocking=True)
    assert await wait_for(hass, lambda: hass.states.get(ENTITY).attributes.get(ATTR_INPUT_SOURCE) == "Test FM")

    # a revoked token asks for a new one
    await admin(hass, radio, "DELETE", f"/api/tokens/{radio['token_id']}")
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    flows = [f for f in hass.config_entries.flow.async_progress() if f["context"]["source"] == "reauth"]
    assert flows, "no reauth flow started"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_alarm(hass, radio_alarm):
    """Every part of the alarm, set from Home Assistant and changed on the radio's page."""
    radio = radio_alarm
    r = await flow(hass, radio["host"], radio["token"])
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    s = lambda e: hass.states.get(e).state  # noqa: E731
    call = lambda d, a, e, **kw: hass.services.async_call(d, a, {"entity_id": e, **kw}, blocking=True)  # noqa: E731
    assert s("switch.kitchen_radio_alarm") == "off" and s("time.kitchen_radio_alarm_time") == "07:00:00"
    assert s("sensor.kitchen_radio_next_alarm") == "unknown"
    assert s("select.kitchen_radio_alarm_station") == "Last station played"

    await call("time", "set_value", "time.kitchen_radio_alarm_time", time="06:45:00")
    assert s("time.kitchen_radio_alarm_time") == "06:45:00" and s("switch.kitchen_radio_alarm") == "off"
    await call("switch", "turn_on", "switch.kitchen_radio_alarm")
    await call("switch", "turn_on", "switch.kitchen_radio_alarm_not_on_holidays")
    await call("switch", "turn_off", "switch.kitchen_radio_alarm_monday")
    await call("switch", "turn_on", "switch.kitchen_radio_alarm_sunday")
    await call("number", "set_value", "number.kitchen_radio_alarm_volume", value=20)
    await call("select", "select_option", "select.kitchen_radio_alarm_station", option="Jazz FM")
    a = await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.client.request("GET", "/alarm")
    assert (a["enabled"], a["hour"], a["minute"], a["days"], a["skip_holidays"], a["volume"]) == (
        True, 6, 45, [1, 2, 3, 4, 6], True, 20)
    assert s("select.kitchen_radio_alarm_station") == "Jazz FM"
    from homeassistant.util import dt as dt_util
    at = dt_util.parse_datetime(s("sensor.kitchen_radio_next_alarm")).astimezone(dt_util.get_default_time_zone())
    assert at.isoformat()[:19] == a["next"][:19]

    await admin(hass, radio, "PUT", "/api/alarm", {"enabled": False})
    assert await wait_for(hass, lambda: s("switch.kitchen_radio_alarm") == "off")
    assert s("sensor.kitchen_radio_next_alarm") == "unknown"
    assert await hass.config_entries.async_unload(hass.config_entries.async_entries(DOMAIN)[0].entry_id)
