"""Apply changed camera preferences."""

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DATA_CAMERA_PREFS, DATA_COMPONENT, PREF_PREBUFFER
from .prefs import STORAGE_KEY, STORAGE_VERSION
from .webrtc import async_call_webrtc_provider

_LOGGER = logging.getLogger(__name__)


async def async_update_camera_prefs(
    hass: HomeAssistant, entity_id: str, **changes: Any
) -> dict[str, Any]:
    """Update the camera preferences and apply them to the camera.

    Raises HomeAssistantError if the preferences could not be stored. Failing to
    apply them to a running camera is logged.
    """
    entity_prefs: dict[str, Any] = await hass.data[DATA_CAMERA_PREFS].async_update(
        entity_id, **changes
    )
    if camera := hass.data[DATA_COMPONENT].get_entity(entity_id):
        if PREF_PREBUFFER in changes:
            try:
                if camera.stream:
                    await camera.stream.async_update_prebuffer()
                elif changes[PREF_PREBUFFER]:
                    await camera.async_create_stream()
            except HomeAssistantError, TimeoutError:
                _LOGGER.warning("Unable to apply the prebuffer of %s", entity_id)
        if provider := camera.webrtc_provider:
            await async_call_webrtc_provider(
                provider.async_on_camera_prefs_update(camera),
                "notifying WebRTC provider of preferences update for",
                entity_id,
            )
            await camera.async_refresh_stream_source()
    return entity_prefs


async def async_set_prebuffers(hass: HomeAssistant, prebuffers: dict[str, int]) -> None:
    """Raise the prebuffer of cameras, without applying it to a camera stream.

    Works before the camera integration is set up. A camera keeps its own
    prebuffer when it is already longer.
    """
    if prefs := hass.data.get(DATA_CAMERA_PREFS):
        for entity_id, seconds in prebuffers.items():
            if seconds > (await prefs.get_dynamic_stream_settings(entity_id)).prebuffer:
                await prefs.async_update(entity_id, prebuffer=seconds)
        return
    store = Store[dict[str, dict[str, Any]]](hass, STORAGE_VERSION, STORAGE_KEY)
    stored = await store.async_load() or {}
    for entity_id, seconds in prebuffers.items():
        entity = stored.setdefault(entity_id, {})
        entity[PREF_PREBUFFER] = max(seconds, entity.get(PREF_PREBUFFER, 0))
    await store.async_save(stored)
    if prefs := hass.data.get(DATA_CAMERA_PREFS):
        for entity_id, seconds in prebuffers.items():
            if seconds > (await prefs.get_dynamic_stream_settings(entity_id)).prebuffer:
                await prefs.async_update(entity_id, prebuffer=seconds)
