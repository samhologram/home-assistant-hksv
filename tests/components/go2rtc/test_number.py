"""Tests for the go2rtc prebuffer number."""

from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.components.camera import CameraEntityFeature, CameraPreferences
from homeassistant.components.go2rtc import DOMAIN
from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.const import ATTR_ENTITY_ID, CONF_URL, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from . import MockCamera, MockCameraWithDevice
from .conftest import _setup_test_integration

NUMBER_ID = "number.test_prebuffer"


@pytest.mark.usefixtures("rest_client", "go2rtc_entry")
async def test_number_per_camera_linked_to_device(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    integration_config_entry: MockConfigEntry,
) -> None:
    """A prebuffer number is created for each camera on the camera's device."""
    cameras = [
        MockCameraWithDevice("camera_unique_id"),
        MockCamera("camera_without_device", "No device"),
    ]
    await _setup_test_integration(hass, integration_config_entry, cameras)

    camera_entry = entity_registry.async_get("camera.front_door_test")
    assert camera_entry is not None
    number_entry = entity_registry.async_get("number.front_door_prebuffer")
    assert number_entry is not None
    assert number_entry.unique_id == camera_entry.id
    assert number_entry.platform == DOMAIN
    assert number_entry.device_id == camera_entry.device_id
    assert number_entry.entity_category is EntityCategory.CONFIG
    assert number_entry.translation_key == "prebuffer"
    state = hass.states.get(number_entry.entity_id)
    assert state is not None
    assert state.state == "0"
    assert state.attributes["max"] == 30
    assert state.attributes["unit_of_measurement"] == "s"
    assert state.attributes["friendly_name"] == "Front door Prebuffer"
    assert entity_registry.async_get("number.no_device_prebuffer") is not None


@pytest.mark.usefixtures("rest_client", "go2rtc_entry")
async def test_set_prebuffer(
    hass: HomeAssistant,
    init_test_integration: MockCamera,
    hass_storage: dict[str, Any],
) -> None:
    """Setting the number stores the camera preference and applies it."""
    stream = Mock(async_update_prebuffer=AsyncMock())
    init_test_integration.stream = stream
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: NUMBER_ID, ATTR_VALUE: 12},
        blocking=True,
    )

    assert hass.states.get(NUMBER_ID).state == "12"  # type: ignore[union-attr]
    stream.async_update_prebuffer.assert_awaited_once()
    assert hass_storage["camera"]["data"] == {"camera.test": {"prebuffer": 12}}
    prefs = CameraPreferences(hass)
    await prefs.async_load()
    assert (await prefs.get_dynamic_stream_settings("camera.test")).prebuffer == 12


@pytest.mark.usefixtures("rest_client", "go2rtc_entry")
async def test_set_prebuffer_starts_stream(
    hass: HomeAssistant, init_test_integration: MockCamera
) -> None:
    """A camera without a stream gets one when the prebuffer is enabled."""
    stream = Mock()
    with patch.object(
        init_test_integration, "async_create_stream", AsyncMock(return_value=stream)
    ) as create_stream:
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: NUMBER_ID, ATTR_VALUE: 5},
            blocking=True,
        )
    create_stream.assert_awaited_once()


@pytest.mark.usefixtures("rest_client", "go2rtc_entry", "init_test_integration")
async def test_camera_added_and_removed(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Cameras created later get a number and removed cameras lose it."""
    camera_entry = entity_registry.async_get_or_create(
        "camera",
        "test",
        "late_camera",
        suggested_object_id="late",
        supported_features=CameraEntityFeature.STREAM,
    )
    await hass.async_block_till_done()
    number_id = entity_registry.async_get_entity_id(
        NUMBER_DOMAIN, DOMAIN, camera_entry.id
    )
    assert number_id is not None
    assert hass.states.get(number_id) is not None

    entity_registry.async_remove(camera_entry.entity_id)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()
    assert entity_registry.async_get(number_id) is None
    assert hass.states.get(NUMBER_ID) is not None


@pytest.mark.usefixtures("rest_client", "init_test_integration")
@pytest.mark.parametrize("is_docker_env", [False])
@pytest.mark.usefixtures("mock_is_docker_env")
async def test_number_without_managed_server(hass: HomeAssistant) -> None:
    """The prebuffer does not depend on the managed go2rtc server."""
    assert await async_setup_component(
        hass, DOMAIN, {DOMAIN: {CONF_URL: "http://localhost:1984/"}}
    )
    await hass.async_block_till_done()

    assert hass.states.get(NUMBER_ID) is not None
