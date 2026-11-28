"""Tests for the go2rtc shared connection switch."""

from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.components.camera import (
    Camera,
    CameraEntityFeature,
    CameraPreferences,
    async_update_camera_prefs,
)
from homeassistant.components.go2rtc import DOMAIN, PLATFORMS, WebRTCProvider
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    EntityCategory,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    icon as icon_helper,
)
from homeassistant.util import dt as dt_util

from . import MockCamera, MockCameraWithDevice

SWITCH_ID = "switch.test_shared_connection"
SHARED_SOURCE = "rtsp://127.0.0.1:18554/test_camera_unique_id"
CAMERA_SOURCE = "rtsp://stream"


def _provider(hass: HomeAssistant) -> WebRTCProvider:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED
    return entry.runtime_data


@pytest.mark.usefixtures("rest_client", "go2rtc_entry")
async def test_switch_per_camera_linked_to_device(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    integration_config_entry: MockConfigEntry,
) -> None:
    """A switch is created for each camera on the camera's device."""
    from .conftest import _setup_test_integration  # noqa: PLC0415

    cameras = [
        MockCameraWithDevice("camera_unique_id"),
        MockCamera("camera_without_device", "No device"),
    ]
    await _setup_test_integration(hass, integration_config_entry, cameras)
    await hass.async_block_till_done()

    camera_entry = entity_registry.async_get("camera.front_door_test")
    assert camera_entry is not None
    assert camera_entry.device_id is not None

    switch_entry = entity_registry.async_get("switch.front_door_shared_connection")
    assert switch_entry is not None
    assert switch_entry.unique_id == camera_entry.id
    assert switch_entry.platform == DOMAIN
    assert switch_entry.device_id == camera_entry.device_id
    assert switch_entry.entity_category is EntityCategory.CONFIG
    assert switch_entry.translation_key == "shared_connection"
    assert hass.states.get(switch_entry.entity_id).state == STATE_ON  # type: ignore[union-attr]
    assert hass.states.get(switch_entry.entity_id).attributes["friendly_name"] == (  # type: ignore[union-attr]
        "Front door Shared connection"
    )

    # The switch is attached to the camera's device, not to a new one
    device = device_registry.async_get(camera_entry.device_id)
    assert device is not None
    assert device.config_entry_id == integration_config_entry.entry_id
    assert len(er.async_entries_for_device(entity_registry, device.id)) == 3

    # A camera without a device still gets a standalone switch
    no_device_camera = entity_registry.async_get("camera.no_device")
    assert no_device_camera is not None
    assert no_device_camera.device_id is None
    standalone = entity_registry.async_get_entity_id(
        SWITCH_DOMAIN, DOMAIN, no_device_camera.id
    )
    assert standalone == "switch.no_device_shared_connection"
    assert (
        hass.states.get(standalone).attributes["friendly_name"]  # type: ignore[union-attr]
        == "No device shared connection"
    )
    assert entity_registry.async_get(standalone).device_id is None  # type: ignore[union-attr]


async def test_switch_icons(hass: HomeAssistant) -> None:
    """The switch has icons for both states."""
    icons = await icon_helper.async_get_icons(hass, "entity", [DOMAIN])
    assert icons[DOMAIN]["switch"]["shared_connection"]["default"]
    assert icons[DOMAIN]["switch"]["shared_connection"]["state"]["off"]


@pytest.mark.usefixtures("rest_client", "go2rtc_entry", "init_test_integration")
async def test_default_on_and_toggle(
    hass: HomeAssistant,
    init_test_integration: MockCamera,
    rest_client: AsyncMock,
) -> None:
    """Sharing is on by default, off returns no shared source, on restores it."""
    camera: Camera = init_test_integration
    provider = _provider(hass)
    assert hass.states.get(SWITCH_ID).state == STATE_ON  # type: ignore[union-attr]
    assert await provider.async_get_stream_source(camera) == SHARED_SOURCE

    with patch.object(camera, "async_refresh_stream_source") as refresh:
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: SWITCH_ID},
            blocking=True,
        )
        refresh.assert_awaited_once()
    assert hass.states.get(SWITCH_ID).state == STATE_OFF  # type: ignore[union-attr]
    assert await provider.async_get_stream_source(camera) is None

    with patch.object(camera, "async_refresh_stream_source") as refresh:
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: SWITCH_ID},
            blocking=True,
        )
        refresh.assert_awaited_once()
    assert hass.states.get(SWITCH_ID).state == STATE_ON  # type: ignore[union-attr]
    assert await provider.async_get_stream_source(camera) == SHARED_SOURCE


@pytest.mark.usefixtures("rest_client", "go2rtc_entry")
async def test_toggle_moves_existing_stream_source(
    hass: HomeAssistant, init_test_integration: MockCamera
) -> None:
    """Toggling moves the running stream between the restream and the camera."""
    camera = init_test_integration
    stream = Mock(source=None)
    stream.update_source.side_effect = lambda source: setattr(stream, "source", source)
    with patch(
        "homeassistant.components.camera.entity.create_stream",
        side_effect=lambda hass, source, *args, **kwargs: (
            setattr(stream, "source", source) or stream
        ),
    ):
        assert await camera.async_create_stream() is stream
    assert stream.source == SHARED_SOURCE

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: SWITCH_ID}, blocking=True
    )
    assert camera.stream is stream
    assert stream.source == CAMERA_SOURCE

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: SWITCH_ID}, blocking=True
    )
    assert camera.stream is stream
    assert stream.source == SHARED_SOURCE


@pytest.mark.usefixtures("rest_client", "go2rtc_entry")
async def test_state_stored_in_camera_prefs(
    hass: HomeAssistant,
    init_test_integration: MockCamera,
    hass_storage: dict[str, Any],
) -> None:
    """The preference lives in the camera prefs and survives a restart."""
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: SWITCH_ID}, blocking=True
    )
    assert hass_storage["camera"]["data"] == {
        "camera.test": {"shared_connection": False}
    }

    prefs = CameraPreferences(hass)
    await prefs.async_load()
    assert not (
        await prefs.get_dynamic_stream_settings("camera.test")
    ).shared_connection


@pytest.mark.usefixtures("rest_client", "go2rtc_entry")
async def test_switch_follows_camera_prefs(
    hass: HomeAssistant, init_test_integration: MockCamera
) -> None:
    """Changing the camera prefs, e.g. over websocket, updates the switch."""
    await async_update_camera_prefs(hass, "camera.test", shared_connection=False)
    assert hass.states.get(SWITCH_ID).state == STATE_OFF  # type: ignore[union-attr]
    await async_update_camera_prefs(hass, "camera.test", shared_connection=True)
    assert hass.states.get(SWITCH_ID).state == STATE_ON  # type: ignore[union-attr]


@pytest.mark.usefixtures("rest_client", "go2rtc_entry", "init_test_integration")
async def test_camera_added_and_removed(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    hass_storage: dict[str, Any],
) -> None:
    """Cameras created later get a switch and removed cameras lose it."""
    camera_entry = entity_registry.async_get_or_create(
        "camera",
        "test",
        "late_camera",
        suggested_object_id="late",
        supported_features=CameraEntityFeature.STREAM,
    )
    await hass.async_block_till_done()
    switch_id = entity_registry.async_get_entity_id(
        SWITCH_DOMAIN, DOMAIN, camera_entry.id
    )
    assert switch_id is not None
    assert hass.states.get(switch_id).state == STATE_ON  # type: ignore[union-attr]

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: switch_id}, blocking=True
    )
    assert hass_storage["camera"]["data"] == {
        "camera.late": {"shared_connection": False}
    }

    entity_registry.async_remove(camera_entry.entity_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get(switch_id) is None
    assert hass.states.get(switch_id) is None
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()
    assert "camera.late" not in hass_storage["camera"]["data"]
    # Other cameras keep their switch
    assert hass.states.get(SWITCH_ID) is not None


@pytest.mark.usefixtures("rest_client", "init_test_integration")
@pytest.mark.parametrize("is_docker_env", [False])
async def test_no_switch_when_not_managed(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_is_docker_env: Mock,
    init_test_integration: MockCamera,
) -> None:
    """No switch is created when go2rtc is not the built-in server."""
    from homeassistant.const import CONF_URL  # noqa: PLC0415
    from homeassistant.setup import async_setup_component  # noqa: PLC0415

    assert await async_setup_component(
        hass, DOMAIN, {DOMAIN: {CONF_URL: "http://localhost:1984/"}}
    )
    await hass.async_block_till_done()

    assert _provider(hass) is not None
    assert not hass.states.async_entity_ids(SWITCH_DOMAIN)
    assert not [
        entry
        for entry in entity_registry.entities.values()
        if entry.platform == DOMAIN and entry.domain == SWITCH_DOMAIN
    ]
    assert await _provider(hass).async_get_stream_source(init_test_integration) is None


@pytest.mark.usefixtures("rest_client", "init_test_integration")
@pytest.mark.parametrize("is_docker_env", [False])
async def test_unload_only_forwarded_platforms_when_not_managed(
    hass: HomeAssistant, mock_is_docker_env: Mock
) -> None:
    """Unloading an unmanaged entry does not unload the managed platforms."""
    from homeassistant.const import CONF_URL  # noqa: PLC0415
    from homeassistant.setup import async_setup_component  # noqa: PLC0415

    assert await async_setup_component(
        hass, DOMAIN, {DOMAIN: {CONF_URL: "http://localhost:1984/"}}
    )
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    with patch.object(
        hass.config_entries,
        "async_unload_platforms_or_raise",
        wraps=hass.config_entries.async_unload_platforms_or_raise,
    ) as unload_platforms:
        assert await hass.config_entries.async_unload(entry.entry_id)

    assert unload_platforms.call_args.args[1] == PLATFORMS


@pytest.mark.usefixtures("rest_client", "go2rtc_entry", "init_test_integration")
@pytest.mark.parametrize(
    ("features", "disabled_by", "has_switch"),
    [
        pytest.param(
            CameraEntityFeature.STREAM, er.RegistryEntryDisabler.USER, False, id="off"
        ),
        pytest.param(CameraEntityFeature.ON_OFF, None, True, id="stale_features"),
    ],
)
async def test_switch_only_for_enabled_camera(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    features: CameraEntityFeature,
    disabled_by: er.RegistryEntryDisabler | None,
    has_switch: bool,
) -> None:
    """Enabled cameras get a switch even when registry features omit STREAM."""
    camera_entry = entity_registry.async_get_or_create(
        "camera",
        "test",
        "other_camera",
        suggested_object_id="other",
        supported_features=features,
        disabled_by=disabled_by,
    )
    await hass.async_block_till_done()

    assert (
        entity_registry.async_get_entity_id(SWITCH_DOMAIN, DOMAIN, camera_entry.id)
        is not None
    ) is has_switch


@pytest.mark.usefixtures("rest_client", "go2rtc_entry", "init_test_integration")
async def test_switch_follows_camera_enabled(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """A switch appears when a camera qualifies and goes when it stops."""
    camera_entry = entity_registry.async_get_or_create(
        "camera",
        "test",
        "toggled_camera",
        suggested_object_id="toggled",
        supported_features=CameraEntityFeature.STREAM,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    await hass.async_block_till_done()
    assert (
        entity_registry.async_get_entity_id(SWITCH_DOMAIN, DOMAIN, camera_entry.id)
        is None
    )

    entity_registry.async_update_entity(camera_entry.entity_id, disabled_by=None)
    await hass.async_block_till_done()
    switch_id = entity_registry.async_get_entity_id(
        SWITCH_DOMAIN, DOMAIN, camera_entry.id
    )
    assert switch_id is not None

    entity_registry.async_update_entity(
        camera_entry.entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert entity_registry.async_get(switch_id) is None

    entity_registry.async_update_entity(camera_entry.entity_id, disabled_by=None)
    await hass.async_block_till_done()
    assert (
        entity_registry.async_get_entity_id(SWITCH_DOMAIN, DOMAIN, camera_entry.id)
        is not None
    )


@pytest.mark.usefixtures("rest_client", "init_test_integration")
async def test_reload_keeps_entities_and_tracking(
    hass: HomeAssistant,
    go2rtc_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Reloading go2rtc sets its platforms up again and tracks new cameras."""
    assert await hass.config_entries.async_reload(go2rtc_entry.entry_id)
    await hass.async_block_till_done()
    assert go2rtc_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(SWITCH_ID).state == STATE_ON  # type: ignore[union-attr]

    camera_entry = entity_registry.async_get_or_create(
        "camera",
        "test",
        "late_camera",
        suggested_object_id="late",
        supported_features=CameraEntityFeature.STREAM,
    )
    await hass.async_block_till_done()
    assert hass.states.get(
        entity_registry.async_get_entity_id(SWITCH_DOMAIN, DOMAIN, camera_entry.id)
    )

    assert await hass.config_entries.async_unload(go2rtc_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH_ID).state == STATE_UNAVAILABLE  # type: ignore[union-attr]
