"""Rolling window of the most recent stream segments.

The prebuffer keeps complete, keyframe-aligned segments so that consumers such as
recordings can start from the moments before they were requested. The window is
sized by the camera's ``prebuffer`` preference and by what consumers require.
"""

from collections.abc import Mapping
import logging
from typing import TYPE_CHECKING, override

from homeassistant.core import HomeAssistant, callback

from .const import PREBUFFER_PROVIDER
from .core import PROVIDERS, IdleTimer, Segment, StreamOutput, StreamSettings

if TYPE_CHECKING:
    from homeassistant.components.camera import DynamicStreamSettings

    from .recorder import RecorderOutput as Recorder

_LOGGER = logging.getLogger(__name__)

# Hard cap on the retained media. It takes precedence over the seconds, so a very
# high bitrate can leave the window shorter than requested. Fits 30 seconds plus
# one in-progress segment of up to 4 seconds of 8 Mbps video (about 34 MB).
MAX_PREBUFFER_BYTES = 40 * 1024 * 1024


@PROVIDERS.register(PREBUFFER_PROVIDER)
class PrebufferOutput(StreamOutput):
    """Keep at least the requested seconds of complete segments.

    A segment is only evicted when the complete segments that remain still cover
    the window, so the retained media is never shorter than the window except
    when the byte cap is hit. The oldest retained segment starts with a keyframe.
    """

    requires_aac_audio = False
    max_bytes = MAX_PREBUFFER_BYTES

    def __init__(
        self,
        hass: HomeAssistant,
        idle_timer: IdleTimer,
        stream_settings: StreamSettings,
        dynamic_stream_settings: DynamicStreamSettings,
    ) -> None:
        """Initialize the prebuffer."""
        super().__init__(hass, idle_timer, stream_settings, dynamic_stream_settings)
        # Consumers needing a larger window than the camera preference
        self.min_seconds = 0.0
        self.min_segments = 0
        self.label: str | None = None
        self._truncation_logged = False

    @property
    @override
    def name(self) -> str:
        """Return the provider name."""
        return PREBUFFER_PROVIDER

    @property
    def seconds(self) -> float:
        """Return the length of the window in seconds."""
        return max(float(self.dynamic_stream_settings.prebuffer), self.min_seconds)

    @callback
    @override
    def _async_put(self, segment: Segment) -> None:
        super()._async_put(segment)
        self.trim()

    @callback
    @override
    def part_put(self) -> None:
        """Enforce the byte cap as parts arrive."""
        self.trim()
        super().part_put()

    @callback
    @override
    def cleanup(self) -> None:
        """Release the segments and wake waiting consumers."""
        super().cleanup()
        self._segments.clear()

    @callback
    def trim(self) -> None:
        """Evict segments that are no longer needed for the window."""
        segments = self._segments
        seconds = self.seconds
        covered = sum(s.duration for s in segments) - (
            segments[0].duration if segments else 0
        )
        while (
            len(segments) > max(self.min_segments, 1)
            and covered >= seconds
            and segments[0].complete
        ):
            covered -= segments[1].duration
            segments.popleft()
        while (
            len(segments) > 1
            and sum(s.data_size_with_init for s in segments) > self.max_bytes
        ):
            segments.popleft()
            if not self._truncation_logged and covered < seconds:
                self._truncation_logged = True
                _LOGGER.warning(
                    "The prebuffer of %s is limited to %d MiB and holds less than"
                    " the requested %d seconds",
                    self.label,
                    self.max_bytes // (1024 * 1024),
                    seconds,
                )

    @callback
    def window(self, seconds: float) -> list[Segment]:
        """Return complete segments covering at least the last seconds.

        The result is as short as possible, oldest first, and may be shorter when
        less media is retained.
        """
        result: list[Segment] = []
        covered = 0.0
        for segment in reversed(self._segments):
            if not segment.complete:
                continue
            result.insert(0, segment)
            covered += segment.duration
            if covered >= seconds:
                break
        return result


async def async_prepend_prebuffer(
    outputs: Mapping[str, StreamOutput],
    recorder: Recorder,
    lookback: int,
) -> bool:
    """Prepend the lookback of the prebuffer to a recording.

    Return False when the camera has no prebuffer, so the caller falls back to HLS.
    """
    prebuffer = outputs.get(PREBUFFER_PROVIDER)
    if not isinstance(prebuffer, PrebufferOutput):
        return False
    if (prebuffer.dynamic_stream_settings.prebuffer) <= 0:
        return False
    # Like the HLS lookback, wait for the next segment: the one in progress
    # has been delivered to the recorder, which was added before it started.
    await prebuffer.recv()
    recorder.prepend(
        prebuffer.window(min(lookback, prebuffer.dynamic_stream_settings.prebuffer))
    )
    return True
