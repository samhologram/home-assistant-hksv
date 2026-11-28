"""Migrations of the Secure Video options."""

from homeassistant.components.camera import async_set_prebuffers
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_ENTITY_CONFIG,
    CONF_SECURE_VIDEO_PREBUFFER,
    SECURE_VIDEO_MIN_PREBUFFER,
)


async def async_migrate_secure_video_prebuffer(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Move the Secure Video prebuffer of cameras to the camera preferences.

    A prebuffer of at most the HomeKit minimum is the default and is dropped.
    """
    if entry.minor_version >= 2:
        return
    entity_config = entry.options.get(CONF_ENTITY_CONFIG, {})
    if prebuffers := {
        entity_id: config[CONF_SECURE_VIDEO_PREBUFFER]
        for entity_id, config in entity_config.items()
        if config.get(CONF_SECURE_VIDEO_PREBUFFER, 0) > SECURE_VIDEO_MIN_PREBUFFER
    }:
        await async_set_prebuffers(hass, prebuffers)
    options = dict(entry.options)
    if CONF_ENTITY_CONFIG in options:
        options[CONF_ENTITY_CONFIG] = {
            entity_id: {
                key: value
                for key, value in config.items()
                if key != CONF_SECURE_VIDEO_PREBUFFER
            }
            for entity_id, config in entity_config.items()
        }
    hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
