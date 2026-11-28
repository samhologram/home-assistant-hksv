"""Number platform for go2rtc."""

from typing import override

from homeassistant.components.camera import MAX_PREBUFFER, async_update_camera_prefs
from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Go2RtcConfigEntry
from .entity import CameraPrefsEntity, async_setup_camera_entities

PARALLEL_UPDATES = 0

PREBUFFER_DESCRIPTION = NumberEntityDescription(
    key="prebuffer",
    translation_key="prebuffer",
    device_class=NumberDeviceClass.DURATION,
    entity_category=EntityCategory.CONFIG,
    native_min_value=0,
    native_max_value=MAX_PREBUFFER,
    native_step=1,
    native_unit_of_measurement=UnitOfTime.SECONDS,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Go2RtcConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up a prebuffer number for each camera."""
    await async_setup_camera_entities(
        hass,
        entry.entry_id,
        "number",
        async_add_entities,
        PrebufferNumber,
        entry.async_on_unload,
    )


class PrebufferNumber(CameraPrefsEntity, NumberEntity):
    """Number to set how many seconds of the camera stream are kept."""

    entity_description = PREBUFFER_DESCRIPTION

    @property
    @override
    def native_value(self) -> float:
        """Return the prebuffer in seconds."""
        return self._settings.prebuffer

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Set the prebuffer in seconds."""
        await async_update_camera_prefs(
            self.hass, self.camera_entity_id, prebuffer=int(value)
        )
