"""Preference management for camera component."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Final, cast

from homeassistant.components.stream import Orientation
from homeassistant.core import Event, HomeAssistant, callback, split_entity_id
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import UNDEFINED, UndefinedType

from .const import (
    DATA_CAMERA_PREFS,
    DOMAIN,
    PREF_ORIENTATION,
    PREF_PREBUFFER,
    PREF_PRELOAD_STREAM,
    PREF_SHARED_CONNECTION,
    SIGNAL_PREFS_UPDATED,
)

STORAGE_KEY: Final = DOMAIN
STORAGE_VERSION: Final = 1


@dataclass
class DynamicStreamSettings:
    """Stream settings which are managed and updated by the camera entity."""

    preload_stream: bool = False
    orientation: Orientation = Orientation.NO_TRANSFORM
    shared_connection: bool = True
    prebuffer: int = 0

    @property
    def keep_alive(self) -> bool:
        """Return if the stream is kept running without viewers."""
        return self.preload_stream or self.prebuffer > 0


class CameraPreferences:
    """Handle camera preferences."""

    _preload_prefs: dict[str, dict[str, bool | int | Orientation]]

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize camera prefs."""
        self._hass = hass
        # The orientation prefs are stored in in the entity registry options
        # The preload_stream, shared_connection and prebuffer prefs are stored in this Store
        self._store = Store[dict[str, dict[str, bool | int | Orientation]]](
            hass, STORAGE_VERSION, STORAGE_KEY
        )
        self._dynamic_stream_settings_by_entity_id: dict[
            str, DynamicStreamSettings
        ] = {}

    async def async_load(self) -> None:
        """Initialize the camera preferences."""
        self._preload_prefs = await self._store.async_load() or {}
        self._hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            self._async_entity_registry_updated,
            event_filter=self._async_entity_registry_filter,
        )

    @callback
    def _async_entity_registry_filter(
        self, event_data: er.EventEntityRegistryUpdatedData
    ) -> bool:
        """Filter entity registry events for removed or renamed cameras."""
        return (
            event_data["action"] == "remove"
            or (event_data["action"] == "update" and "old_entity_id" in event_data)
        ) and split_entity_id(event_data["entity_id"])[0] == DOMAIN

    @callback
    def _async_entity_registry_updated(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Drop or move the preferences of a removed or renamed camera."""
        data = event.data
        if data["action"] == "remove":
            self._dynamic_stream_settings_by_entity_id.pop(data["entity_id"], None)
            if self._preload_prefs.pop(data["entity_id"], None) is not None:
                self._store.async_delay_save(lambda: self._preload_prefs, 0)
            return

        assert data["action"] == "update"
        old_entity_id = data["old_entity_id"]
        new_entity_id = data["entity_id"]

        # Keep the same object, a running Stream holds a reference to it
        if settings := self._dynamic_stream_settings_by_entity_id.pop(
            old_entity_id, None
        ):
            self._dynamic_stream_settings_by_entity_id[new_entity_id] = settings
        else:
            self._dynamic_stream_settings_by_entity_id.pop(new_entity_id, None)

        old_prefs = self._preload_prefs.pop(old_entity_id, None)
        new_prefs = self._preload_prefs.pop(new_entity_id, None)
        if old_prefs is not None:
            self._preload_prefs[new_entity_id] = old_prefs
        if old_prefs is not None or new_prefs is not None:
            self._store.async_delay_save(lambda: self._preload_prefs, 0)

    async def async_update(
        self,
        entity_id: str,
        *,
        preload_stream: bool | UndefinedType = UNDEFINED,
        orientation: Orientation | UndefinedType = UNDEFINED,
        shared_connection: bool | UndefinedType = UNDEFINED,
        prebuffer: int | UndefinedType = UNDEFINED,
    ) -> dict[str, bool | int | Orientation]:
        """Update camera preferences.

        Also update the DynamicStreamSettings if they exist.
        preload_stream, shared_connection and prebuffer are stored in a Store
        orientation is stored in the Entity Registry

        Returns a dict with the preferences on success.
        Raises HomeAssistantError on failure.
        """
        dynamic_stream_settings = self._dynamic_stream_settings_by_entity_id.get(
            entity_id
        )
        stored: dict[str, bool | int] = {
            key: value
            for key, value in (
                (PREF_PRELOAD_STREAM, preload_stream),
                (PREF_SHARED_CONNECTION, shared_connection),
                (PREF_PREBUFFER, prebuffer),
            )
            if value is not UNDEFINED
        }
        if stored:
            for key, value in stored.items():
                if dynamic_stream_settings:
                    setattr(dynamic_stream_settings, key, value)
            self._preload_prefs.setdefault(entity_id, {}).update(stored)
            await self._store.async_save(self._preload_prefs)

        if orientation is not UNDEFINED:
            if (registry := er.async_get(self._hass)).async_get(entity_id):
                registry.async_update_entity_options(
                    entity_id, DOMAIN, {PREF_ORIENTATION: orientation}
                )
            else:
                raise HomeAssistantError(
                    "Orientation is only supported on entities set up through config"
                    " flows"
                )
            if dynamic_stream_settings:
                dynamic_stream_settings.orientation = orientation
        async_dispatcher_send(
            self._hass,
            SIGNAL_PREFS_UPDATED,
            entity_id,
            set(stored)
            | ({PREF_ORIENTATION} if orientation is not UNDEFINED else set()),
        )
        return asdict(await self.get_dynamic_stream_settings(entity_id))

    async def get_dynamic_stream_settings(
        self, entity_id: str
    ) -> DynamicStreamSettings:
        """Get the DynamicStreamSettings for the entity."""
        if settings := self._dynamic_stream_settings_by_entity_id.get(entity_id):
            return settings
        # Get preload stream setting from prefs
        # Get orientation setting from entity registry
        reg_entry = er.async_get(self._hass).async_get(entity_id)
        er_prefs: Mapping = reg_entry.options.get(DOMAIN, {}) if reg_entry else {}
        stored = self._preload_prefs.get(entity_id, {})
        settings = DynamicStreamSettings(
            preload_stream=cast(bool, stored.get(PREF_PRELOAD_STREAM, False)),
            shared_connection=cast(bool, stored.get(PREF_SHARED_CONNECTION, True)),
            prebuffer=stored.get(PREF_PREBUFFER, 0),
            # Stored in the entity registry, where it is loaded as a plain int
            orientation=Orientation(
                er_prefs.get(PREF_ORIENTATION, Orientation.NO_TRANSFORM)
            ),
        )
        self._dynamic_stream_settings_by_entity_id[entity_id] = settings
        return settings


async def get_dynamic_camera_stream_settings(
    hass: HomeAssistant, entity_id: str
) -> DynamicStreamSettings:
    """Get dynamic stream settings for a camera entity."""
    if DATA_CAMERA_PREFS not in hass.data:
        raise HomeAssistantError("Camera integration not set up")
    return await hass.data[DATA_CAMERA_PREFS].get_dynamic_stream_settings(entity_id)
