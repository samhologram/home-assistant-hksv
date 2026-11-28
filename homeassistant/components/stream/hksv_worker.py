"""Fork-owned worker helpers: AAC transcoding, wall-clock input and DTS repair."""

from collections.abc import Iterable, Mapping
from fractions import Fraction
from typing import TYPE_CHECKING, Any, cast

import av
import av.audio
import av.container
import av.stream

from .const import AUDIO_CODECS
from .exceptions import StreamWorkerError


class AudioTimestampNormalizer:
    """Keep decoded audio frames on a monotonic source-sample clock."""

    def __init__(self) -> None:
        """Initialize the clock for one source generation."""
        self._sample_rate: int | None = None
        self._next_pts: int | None = None

    def normalize(self, frame: av.AudioFrame) -> None:
        """Preserve forward gaps but clamp timestamps that overlap prior samples."""
        sample_rate = frame.sample_rate
        if not sample_rate or (
            self._sample_rate is not None and sample_rate != self._sample_rate
        ):
            raise StreamWorkerError("Audio sample rate changed or is unavailable")
        self._sample_rate = sample_rate
        if frame.pts is not None and frame.time_base is not None:
            pts = round(frame.pts * frame.time_base * sample_rate)
        elif self._next_pts is not None:
            pts = self._next_pts
        else:
            raise StreamWorkerError("Audio timestamp unavailable")
        if self._next_pts is not None:
            pts = max(pts, self._next_pts)
        frame.pts = pts
        frame.time_base = Fraction(1, sample_rate)
        self._next_pts = pts + frame.samples


class AacTranscoder:
    """Transcode an unsupported source audio track to mono AAC for a muxer."""

    def __init__(self) -> None:
        """Initialize the timestamp clock and resampler."""
        self._timestamps = AudioTimestampNormalizer()
        self._resampler = av.audio.resampler.AudioResampler(  # pylint: disable=c-extension-no-member
            format="fltp", layout="mono", rate=24000
        )

    @staticmethod
    def add_stream(container: av.container.OutputContainer) -> av.audio.AudioStream:
        """Add the AAC output stream to a new container."""
        output_astream = container.add_stream("aac", rate=24000)
        output_astream.layout = "mono"
        output_astream.bit_rate = 32000
        return output_astream

    def mux(
        self,
        packet: av.Packet,
        output_stream: av.audio.AudioStream,
        av_output: av.container.OutputContainer,
    ) -> None:
        """Decode, resample and encode one source packet into the output."""
        for frame in packet.decode():
            audio_frame = cast(av.AudioFrame, frame)
            self._timestamps.normalize(audio_frame)
            for converted in self._resampler.resample(audio_frame):
                for audio_packet in output_stream.encode(converted):
                    av_output.mux(audio_packet)

    @staticmethod
    def flush(
        output_stream: av.audio.AudioStream, av_output: av.container.OutputContainer
    ) -> None:
        """Flush the encoder before the output closes."""
        for audio_packet in output_stream.encode(None):
            av_output.mux(audio_packet)


class VideoDtsAdjuster:
    """Accept equal source video DTS by moving the output DTS forward."""

    def __init__(self) -> None:
        """Initialize the last output DTS per stream."""
        self._last_output_dts: dict[av.stream.Stream, int] = {}

    def accept(self, packet: av.Packet, prev_dts: float, max_dts_gap: int) -> bool:
        """Return False for stale packets; adjust equal video DTS in place."""
        if TYPE_CHECKING:
            assert packet.dts is not None
        if packet.dts < prev_dts or (
            packet.dts == prev_dts and packet.stream.type != "video"
        ):
            return False
        if packet.stream.type == "video":
            # Equal source timestamps may carry distinct reference pictures.
            last_output_dts = self._last_output_dts.get(packet.stream)
            if last_output_dts is not None and packet.dts <= last_output_dts:
                adjusted_dts = last_output_dts + 1
                if adjusted_dts - packet.dts > max_dts_gap:
                    raise StreamWorkerError("Video timestamp adjustment exceeded limit")
                if packet.pts is not None:
                    packet.pts += adjusted_dts - packet.dts
                packet.dts = adjusted_dts
            self._last_output_dts[packet.stream] = packet.dts
        return True


def worker_pyav_options(
    pyav_options: Mapping[str, str], outputs: Iterable[Any]
) -> dict[str, str]:
    """Copy the source options, requesting wall-clock timestamps if an output needs them."""
    options = dict(pyav_options)
    if any(
        getattr(output, "requires_wallclock_timestamps", False) is True
        for output in outputs
    ):
        options["use_wallclock_as_timestamps"] = "1"
    return options


def should_transcode_audio(
    audio_stream: av.audio.AudioStream | None, outputs: Iterable[Any]
) -> bool:
    """Return whether an unsupported audio track must be transcoded to AAC."""
    return bool(
        audio_stream
        and audio_stream.name not in AUDIO_CODECS
        and any(getattr(output, "requires_aac_audio", False) for output in outputs)
    )
