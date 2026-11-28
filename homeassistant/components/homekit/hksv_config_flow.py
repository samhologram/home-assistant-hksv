"""Secure Video steps and fields for the HomeKit options flow."""

from typing import TYPE_CHECKING, Any

import probatio

from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.helpers import selector

from .const import (
    CONF_ENTITY_CONFIG,
    CONF_LINKED_MOTION_SENSOR,
    CONF_MAX_FPS,
    CONF_MAX_HEIGHT,
    CONF_MAX_WIDTH,
    CONF_SECURE_VIDEO,
    CONF_SECURE_VIDEO_NATIVE,
    CONF_SECURE_VIDEO_QUALITY,
    CONF_SECURE_VIDEO_RECEIVE_TIMESTAMPS,
    CONF_STREAM_SOURCE,
    DEFAULT_MAX_FPS,
    DEFAULT_MAX_HEIGHT,
    DEFAULT_MAX_WIDTH,
    DEFAULT_SECURE_VIDEO_RECEIVE_TIMESTAMPS,
    SECURE_VIDEO_QUALITY_COMPATIBLE,
    SECURE_VIDEO_QUALITY_OPTIONS,
)

CONF_CAMERA_SECURE_VIDEO = "camera_secure_video"


if TYPE_CHECKING:

    class _OptionsFlowBase(OptionsFlow):
        """Options flow surface the mixin relies on."""

        hk_options: dict[str, Any]
        included_cameras: list[str]
        _hksv_pending: list[str]
else:
    _OptionsFlowBase = object


class HKSVOptionsFlowMixin(_OptionsFlowBase):
    """Secure Video camera selection and per-camera settings."""

    def _hksv_camera_errors(self, user_input: dict[str, Any] | None) -> dict[str, str]:
        """Validate the selected Secure Video cameras."""
        if user_input is None:
            return {}
        entity_configs = self.hk_options.get(CONF_ENTITY_CONFIG, {})
        selected = user_input.get(CONF_CAMERA_SECURE_VIDEO, [])
        if any(
            entity_configs.get(entity_id, {}).get(CONF_STREAM_SOURCE)
            for entity_id in selected
        ):
            return {CONF_CAMERA_SECURE_VIDEO: "secure_video_custom_source"}
        if any(
            config.get(CONF_MAX_WIDTH, DEFAULT_MAX_WIDTH) < 1920
            or config.get(CONF_MAX_HEIGHT, DEFAULT_MAX_HEIGHT) < 1080
            or config.get(CONF_MAX_FPS, DEFAULT_MAX_FPS) < 30
            for entity_id in selected
            for config in (entity_configs.get(entity_id, {}),)
        ):
            return {CONF_CAMERA_SECURE_VIDEO: "secure_video_camera_limits"}
        return {}

    def _hksv_store_camera(
        self,
        entity_id: str,
        entity_config: dict[str, Any],
        user_input: dict[str, Any],
    ) -> None:
        """Store whether Secure Video is enabled for a camera."""
        if entity_id in user_input.get(CONF_CAMERA_SECURE_VIDEO, []):
            entity_config[CONF_SECURE_VIDEO] = True
        else:
            entity_config.pop(CONF_SECURE_VIDEO, None)

    def _hksv_camera_field(
        self, all_entity_config: dict[str, dict[str, Any]]
    ) -> dict[Any, Any]:
        """Return the Secure Video camera selector for the cameras step."""
        cameras_with_secure_video = [
            entity
            for entity in self.included_cameras
            if all_entity_config.get(entity, {}).get(CONF_SECURE_VIDEO)
        ]
        return {
            probatio.Optional(
                CONF_CAMERA_SECURE_VIDEO, default=cameras_with_secure_video
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    multiple=True, include_entities=self.included_cameras
                )
            )
        }

    async def async_step_secure_video(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure the motion sensor for each secure-video camera."""
        if user_input is not None:
            entity_id = self._hksv_pending.pop(0)
            self.hk_options[CONF_ENTITY_CONFIG][entity_id][
                CONF_LINKED_MOTION_SENSOR
            ] = user_input[CONF_LINKED_MOTION_SENSOR]
            if user_input.get(CONF_SECURE_VIDEO_NATIVE, True):
                self.hk_options[CONF_ENTITY_CONFIG][entity_id].pop(
                    CONF_SECURE_VIDEO_NATIVE, None
                )
            else:
                self.hk_options[CONF_ENTITY_CONFIG][entity_id][
                    CONF_SECURE_VIDEO_NATIVE
                ] = False
            if user_input.get(
                CONF_SECURE_VIDEO_RECEIVE_TIMESTAMPS,
                DEFAULT_SECURE_VIDEO_RECEIVE_TIMESTAMPS,
            ):
                self.hk_options[CONF_ENTITY_CONFIG][entity_id].pop(
                    CONF_SECURE_VIDEO_RECEIVE_TIMESTAMPS, None
                )
            else:
                self.hk_options[CONF_ENTITY_CONFIG][entity_id][
                    CONF_SECURE_VIDEO_RECEIVE_TIMESTAMPS
                ] = False
            quality = user_input[CONF_SECURE_VIDEO_QUALITY]
            if quality == SECURE_VIDEO_QUALITY_COMPATIBLE:
                self.hk_options[CONF_ENTITY_CONFIG][entity_id].pop(
                    CONF_SECURE_VIDEO_QUALITY, None
                )
            else:
                self.hk_options[CONF_ENTITY_CONFIG][entity_id][
                    CONF_SECURE_VIDEO_QUALITY
                ] = quality
        if not self._hksv_pending:
            return await self.async_step_climate()  # type: ignore[attr-defined,no-any-return]
        entity_id = self._hksv_pending[0]
        config = self.hk_options[CONF_ENTITY_CONFIG][entity_id]
        default = config.get(CONF_LINKED_MOTION_SENSOR, probatio.UNDEFINED)
        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_LINKED_MOTION_SENSOR, default=default
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["binary_sensor", "event"])
                ),
                probatio.Required(
                    CONF_SECURE_VIDEO_NATIVE,
                    default=config.get(CONF_SECURE_VIDEO_NATIVE, True),
                ): bool,
                probatio.Optional(
                    CONF_SECURE_VIDEO_RECEIVE_TIMESTAMPS,
                    default=config.get(
                        CONF_SECURE_VIDEO_RECEIVE_TIMESTAMPS,
                        DEFAULT_SECURE_VIDEO_RECEIVE_TIMESTAMPS,
                    ),
                ): bool,
                probatio.Required(
                    CONF_SECURE_VIDEO_QUALITY,
                    default=config.get(
                        CONF_SECURE_VIDEO_QUALITY, SECURE_VIDEO_QUALITY_COMPATIBLE
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(SECURE_VIDEO_QUALITY_OPTIONS),
                        translation_key="secure_video_quality",
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="secure_video",
            data_schema=schema,
            description_placeholders={"camera": entity_id},
        )
