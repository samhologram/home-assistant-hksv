"""Switch platform for go2rtc."""

from typing import Any, override

from homeassistant.components.camera import async_update_camera_prefs
from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Go2RtcConfigEntry
from .entity import CameraPrefsEntity, async_setup_camera_entities

PARALLEL_UPDATES = 0

SHARED_CONNECTION_DESCRIPTION = SwitchEntityDescription(
    key="shared_connection",
    translation_key="shared_connection",
    entity_category=EntityCategory.CONFIG,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Go2RtcConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up a shared connection switch for each camera."""
    await async_setup_camera_entities(
        hass,
        entry.entry_id,
        "switch",
        async_add_entities,
        SharedConnectionSwitch,
        entry.async_on_unload,
    )


class SharedConnectionSwitch(CameraPrefsEntity, SwitchEntity):
    """Switch to share the go2rtc connection of a camera."""

    entity_description = SHARED_CONNECTION_DESCRIPTION

    @property
    @override
    def is_on(self) -> bool:
        """Return if the camera shares the go2rtc connection."""
        return self._settings.shared_connection

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Share the go2rtc connection."""
        await async_update_camera_prefs(
            self.hass, self.camera_entity_id, shared_connection=True
        )

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop sharing the go2rtc connection."""
        await async_update_camera_prefs(
            self.hass, self.camera_entity_id, shared_connection=False
        )
