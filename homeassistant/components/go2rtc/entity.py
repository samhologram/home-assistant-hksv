"""Base for entities that are a view of a camera preference."""

from collections.abc import Callable, Mapping
from typing import Any, override

from homeassistant.components.camera import (
    DOMAIN as CAMERA_DOMAIN,
    SIGNAL_PREFS_UPDATED,
    DynamicStreamSettings,
    get_dynamic_camera_stream_settings,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device import async_entity_id_to_device
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

type CameraPrefsEntityFactory = Callable[
    [er.RegistryEntry, DynamicStreamSettings, dr.AnyDeviceEntry | None],
    CameraPrefsEntity,
]


class CameraPrefsEntity(Entity):
    """An entity on the device of a camera, showing one of its preferences."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        camera_entry: er.RegistryEntry,
        settings: DynamicStreamSettings,
        device: dr.AnyDeviceEntry | None,
    ) -> None:
        """Initialize the entity."""
        self._camera_id = camera_entry.id
        self._camera_entity_id = camera_entry.entity_id
        self._settings = settings
        self._attr_unique_id = camera_entry.id
        self.device_entry = device
        if device is None:
            self._attr_translation_key = f"{self.entity_description.key}_camera"
            self._attr_translation_placeholders = {
                "camera": camera_entry.name
                or camera_entry.original_name
                or camera_entry.entity_id.partition(".")[2]
            }

    @override
    async def async_added_to_hass(self) -> None:
        """Follow changes of the camera preferences."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_PREFS_UPDATED, self._async_prefs_updated
            )
        )

    @callback
    def _async_prefs_updated(self, entity_id: str, changes: set[str]) -> None:
        """Update the state when the preferences of the camera changed."""
        if entity_id == self.camera_entity_id:
            self.async_write_ha_state()

    @property
    def camera_entity_id(self) -> str:
        """Return the current entity id of the camera, which can be renamed."""
        if entry := er.async_get(self.hass).entities.get_entry(self._camera_id):
            return entry.entity_id
        return self._camera_entity_id


@callback
def _is_enabled_camera(entry: er.RegistryEntry) -> bool:
    """Return if the registry entry is an enabled camera."""
    # Registry supported_features can be stale for cameras that stream.
    return entry.domain == CAMERA_DOMAIN and entry.disabled_by is None


@callback
def _was_enabled_camera(entry: er.RegistryEntry, changes: Mapping[str, Any]) -> bool:
    """Return if the camera qualified before the changes of an update."""
    return changes.get("disabled_by", entry.disabled_by) is None


@callback
def _is_camera_registry_event(data: er.EventEntityRegistryUpdatedData) -> bool:
    """Return if the registry event creates, removes or requalifies a camera."""
    if data["entity_id"].partition(".")[0] != CAMERA_DOMAIN:
        return False
    if data["action"] == "update":
        return "disabled_by" in data["changes"]
    return True


async def async_setup_camera_entities(
    hass: HomeAssistant,
    config_entry_id: str,
    domain: str,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: CameraPrefsEntityFactory,
    on_unload: Callable[[Callable[[], None]], None],
) -> None:
    """Add an entity for every camera, now and when cameras are created."""
    ent_reg = er.async_get(hass)

    async def _add_camera(camera_entry: er.RegistryEntry) -> None:
        async_add_entities(
            [
                factory(
                    camera_entry,
                    await get_dynamic_camera_stream_settings(
                        hass, camera_entry.entity_id
                    ),
                    async_entity_id_to_device(hass, camera_entry.entity_id),
                )
            ]
        )

    @callback
    def _remove_stale_entities() -> None:
        """Remove the entities of cameras that no longer exist."""
        for entity_entry in er.async_entries_for_config_entry(ent_reg, config_entry_id):
            if (
                entity_entry.domain == domain
                and entity_entry.unique_id
                and ent_reg.entities.get_entry(entity_entry.unique_id) is None
            ):
                ent_reg.async_remove(entity_entry.entity_id)

    @callback
    def _remove_camera_entities(camera_entry: er.RegistryEntry) -> None:
        """Remove the entities of a camera that no longer qualifies."""
        for entity_entry in er.async_entries_for_config_entry(ent_reg, config_entry_id):
            if entity_entry.domain == domain and entity_entry.unique_id == (
                camera_entry.id
            ):
                ent_reg.async_remove(entity_entry.entity_id)

    async def _registry_updated(
        event: Event[er.EventEntityRegistryUpdatedData],
    ) -> None:
        if event.data["action"] == "remove":
            _remove_stale_entities()
            return
        camera_entry = ent_reg.async_get(event.data["entity_id"])
        if camera_entry is None:
            return
        if not _is_enabled_camera(camera_entry):
            _remove_camera_entities(camera_entry)
        elif event.data["action"] == "create" or not _was_enabled_camera(
            camera_entry, event.data["changes"]
        ):
            await _add_camera(camera_entry)

    on_unload(
        hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            _registry_updated,
            event_filter=_is_camera_registry_event,
        )
    )

    _remove_stale_entities()
    for camera_entry in list(ent_reg.entities.values()):
        if _is_enabled_camera(camera_entry):
            await _add_camera(camera_entry)
