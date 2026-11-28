"""Go2rtc tests."""

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.helpers.device_registry import DeviceInfo


class MockCamera(Camera):
    """Mock Camera Entity."""

    _attr_supported_features: CameraEntityFeature = CameraEntityFeature.STREAM

    def __init__(self, unique_id: str | None, name: str = "Test") -> None:
        """Initialize the mock entity."""
        super().__init__()
        self._stream_source: str | None = "rtsp://stream"
        self._attr_unique_id = unique_id
        self._attr_name = name

    def set_stream_source(self, stream_source: str | None) -> None:
        """Set the stream source."""
        self._stream_source = stream_source

    async def stream_source(self) -> str | None:
        """Return the source of the stream.

        This is used by cameras with CameraEntityFeature.STREAM
        and StreamType.HLS.
        """
        return self._stream_source

    @property
    def use_stream_for_stills(self) -> bool:
        """Always use the RTSP stream to generate snapshots."""
        return True


class MockCameraWithDevice(MockCamera):
    """Mock camera that belongs to a device."""

    _attr_has_entity_name = True

    def __init__(self, unique_id: str | None, name: str = "Test") -> None:
        """Initialize the mock entity."""
        super().__init__(unique_id, name)
        self._attr_device_info = DeviceInfo(
            identifiers={("test", unique_id)}, name="Front door"
        )
