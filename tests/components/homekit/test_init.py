"""Test HomeKit initialization."""

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components.camera import DATA_CAMERA_PREFS, async_update_camera_prefs
from homeassistant.components.homekit import HomeKit
from homeassistant.components.homekit.const import (
    ATTR_DISPLAY_NAME,
    ATTR_VALUE,
    DOMAIN,
    EVENT_HOMEKIT_CHANGED,
)
from homeassistant.config_entries import SOURCE_ZEROCONF, ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SERVICE,
    CONF_NAME,
    CONF_PORT,
    EVENT_HOMEASSISTANT_STARTED,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .util import PATH_HOMEKIT

from tests.components.logbook.common import MockRow, mock_humanify


async def test_humanify_homekit_changed_event(hass: HomeAssistant, hk_driver) -> None:
    """Test humanifying HomeKit changed event."""
    hass.config.components.add("recorder")
    with patch("homeassistant.components.homekit.HomeKit") as mock_homekit:
        mock_homekit.return_value = homekit = Mock()
        type(homekit).async_start = AsyncMock()
        type(homekit).async_stop = AsyncMock()
        assert await async_setup_component(hass, DOMAIN, {"homekit": {}})
    assert await async_setup_component(hass, "logbook", {})
    await hass.async_block_till_done()

    event1, event2 = mock_humanify(
        hass,
        [
            MockRow(
                EVENT_HOMEKIT_CHANGED,
                {
                    ATTR_ENTITY_ID: "lock.front_door",
                    ATTR_DISPLAY_NAME: "Front Door",
                    ATTR_SERVICE: "lock",
                },
            ),
            MockRow(
                EVENT_HOMEKIT_CHANGED,
                {
                    ATTR_ENTITY_ID: "cover.window",
                    ATTR_DISPLAY_NAME: "Window",
                    ATTR_SERVICE: "set_cover_position",
                    ATTR_VALUE: 75,
                },
            ),
        ],
    )

    assert event1["name"] == "HomeKit"
    assert event1["domain"] == DOMAIN
    assert event1["message"] == "send command lock for Front Door"
    assert event1["entity_id"] == "lock.front_door"

    assert event2["name"] == "HomeKit"
    assert event2["domain"] == DOMAIN
    assert event2["message"] == "send command set_cover_position to 75 for Window"
    assert event2["entity_id"] == "cover.window"


@pytest.mark.usefixtures("mock_async_zeroconf")
async def test_bridge_with_triggers(
    hass: HomeAssistant,
    hk_driver,
    demo_cleanup,
    entity_registry: er.EntityRegistry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test we can setup a bridge with triggers and we ignore numeric states.

    Since numeric states are not supported by HomeKit as they require
    an above or below additional configuration which we have no way
    to input, we ignore them.
    """
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "demo", {"demo": {}})
    await hass.async_block_till_done()

    entry = entity_registry.async_get("cover.living_room_window")
    assert entry is not None
    device_id = entry.device_id

    entry = MockConfigEntry(
        domain=DOMAIN,
        source=SOURCE_ZEROCONF,
        data={
            "name": "HASS Bridge",
            "port": 12345,
        },
        options={
            "filter": {
                "exclude_domains": [],
                "exclude_entities": [],
                "include_domains": [],
                "include_entities": ["cover.living_room_window"],
            },
            "exclude_accessory_mode": True,
            "mode": "bridge",
            "devices": [device_id],
        },
    )
    entry.add_to_hass(hass)

    with (
        patch(
            "homeassistant.components.network.async_get_source_ip",
            return_value="1.2.3.4",
        ),
        patch(f"{PATH_HOMEKIT}.async_port_is_available", return_value=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

    assert (
        "requires additional inputs which are not supported by HomeKit" in caplog.text
    )


async def test_accessory_shutdown_awaits_async_cleanup() -> None:
    """Accessory cleanup completes before its identifiers are deallocated."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def stop() -> None:
        started.set()
        await release.wait()

    iid_manager = Mock()
    service = SimpleNamespace(characteristics=[object()])
    accessory = SimpleNamespace(
        stop=stop, async_stop=Mock(), iid_manager=iid_manager, services=[service]
    )
    homekit = object.__new__(HomeKit)
    homekit.driver = Mock()
    task = asyncio.create_task(homekit._async_shutdown_accessory(accessory))
    try:
        async with asyncio.timeout(1):
            await started.wait()
        iid_manager.remove_obj.assert_not_called()
        release.set()
        await task
        assert iid_manager.remove_obj.call_count == 2
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


def _old_entry(entity_config: dict[str, dict[str, Any]]) -> MockConfigEntry:
    """Create an entry from before the prebuffer moved to the camera prefs."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=1,
        minor_version=1,
        data={CONF_NAME: "HASS Bridge", CONF_PORT: 12345},
        options={
            "filter": {
                "exclude_domains": [],
                "exclude_entities": [],
                "include_domains": [],
                "include_entities": [],
            },
            "mode": "bridge",
            "entity_config": entity_config,
        },
    )


async def _setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the config entry and unload it again."""
    entry.add_to_hass(hass)
    with (
        patch(
            "homeassistant.components.network.async_get_source_ip",
            return_value="1.2.3.4",
        ),
        patch(f"{PATH_HOMEKIT}.async_port_is_available", return_value=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("hk_driver", "mock_async_zeroconf")
async def test_migrate_secure_video_prebuffer_to_camera_prefs(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """The prebuffer option moves to the camera prefs and leaves the options."""
    entry = _old_entry(
        {
            "camera.long": {"secure_video": True, "secure_video_prebuffer": 8},
            "camera.default": {"secure_video": True, "secure_video_prebuffer": 4},
            "camera.unset": {"secure_video": True},
            "light.kitchen": {"name": "Kitchen"},
        }
    )

    await _setup_entry(hass, entry)

    assert entry.minor_version == 2
    assert entry.options["entity_config"] == {
        "camera.long": {"secure_video": True},
        "camera.default": {"secure_video": True},
        "camera.unset": {"secure_video": True},
        "light.kitchen": {"name": "Kitchen"},
    }
    assert hass_storage["camera"]["data"] == {"camera.long": {"prebuffer": 8}}
    assert DATA_CAMERA_PREFS not in hass.data


@pytest.mark.usefixtures("hk_driver", "mock_async_zeroconf")
async def test_migrate_keeps_longer_camera_prebuffer(hass: HomeAssistant) -> None:
    """A camera prebuffer longer than the old option is not shortened."""
    assert await async_setup_component(hass, "camera", {})
    await async_update_camera_prefs(hass, "camera.long", prebuffer=20)

    await _setup_entry(hass, _old_entry({"camera.long": {"secure_video_prebuffer": 8}}))

    prefs = hass.data[DATA_CAMERA_PREFS]
    assert (await prefs.get_dynamic_stream_settings("camera.long")).prebuffer == 20


@pytest.mark.usefixtures("hk_driver", "mock_async_zeroconf")
async def test_migrate_entry_without_prebuffer_does_not_touch_cameras(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Entries without a prebuffer option only get the new version."""
    entry = _old_entry({"camera.front": {"secure_video": True}})

    await _setup_entry(hass, entry)

    assert entry.minor_version == 2
    assert entry.options["entity_config"] == {"camera.front": {"secure_video": True}}
    assert DATA_CAMERA_PREFS not in hass.data
    assert "camera" not in hass_storage
