"""The tests for the stream prebuffer."""

import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

from homeassistant.components.camera import DynamicStreamSettings
from homeassistant.components.stream import create_stream
from homeassistant.components.stream.const import (
    DOMAIN,
    PREBUFFER_PROVIDER,
    RECORDER_PROVIDER,
)
from homeassistant.components.stream.core import (
    STREAM_SETTINGS_NON_LL_HLS,
    IdleTimer,
    Part,
)
from homeassistant.components.stream.prebuffer import (
    MAX_PREBUFFER_BYTES,
    PrebufferOutput,
    async_prepend_prebuffer,
)
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .common import DefaultSegment as Segment, dynamic_stream_settings

SEGMENT_SECONDS = 2.0


def _output(
    hass: HomeAssistant, prebuffer: int, **attributes: float
) -> PrebufferOutput:
    """Create a prebuffer output for the given camera preference."""
    output = PrebufferOutput(
        hass,
        Mock(spec=IdleTimer),
        STREAM_SETTINGS_NON_LL_HLS,
        DynamicStreamSettings(prebuffer=prebuffer),
    )
    for name, value in attributes.items():
        setattr(output, name, value)
    return output


async def _put(
    hass: HomeAssistant, output: PrebufferOutput, sequence: int, size: int = 10
) -> None:
    """Add a complete keyframe segment of two seconds."""
    segment = Segment(sequence=sequence, init=b"", _stream_outputs=[output])
    segment.async_add_part(Part(SEGMENT_SECONDS, True, b"x" * size), SEGMENT_SECONDS)
    await hass.async_block_till_done()


def _sequences(output: PrebufferOutput) -> list[int]:
    return output.sequences


async def test_window_keeps_at_least_the_configured_seconds(
    hass: HomeAssistant,
) -> None:
    """Eviction never leaves less than the configured seconds of media."""
    output = _output(hass, 5)
    for sequence in range(10):
        await _put(hass, output, sequence)
        retained = sum(s.duration for s in output.get_segments())
        assert retained >= min(5, (sequence + 1) * SEGMENT_SECONDS)
    # 5 seconds need three 2-second segments, not two
    assert _sequences(output) == [7, 8, 9]


async def test_window_is_bounded_above(hass: HomeAssistant) -> None:
    """The window is at most the configured seconds plus one segment."""
    output = _output(hass, 6)
    for sequence in range(20):
        await _put(hass, output, sequence)
    assert sum(s.duration for s in output.get_segments()) <= 6 + SEGMENT_SECONDS


async def test_window_follows_preference_and_consumer_minimums(
    hass: HomeAssistant,
) -> None:
    """The window grows with the largest of the preference and consumer needs."""
    output = _output(hass, 2)
    for sequence in range(10):
        await _put(hass, output, sequence)
    assert _sequences(output) == [9]

    output.min_seconds = 4
    output.min_segments = 4
    for sequence in range(10, 20):
        await _put(hass, output, sequence)
    assert _sequences(output) == [16, 17, 18, 19]

    output.dynamic_stream_settings.prebuffer = 12
    await _put(hass, output, 20)
    assert _sequences(output) == [16, 17, 18, 19, 20]


async def test_window_starts_at_a_keyframe_segment(hass: HomeAssistant) -> None:
    """The window is made of complete segments that begin with a keyframe."""
    output = _output(hass, 4)
    for sequence in range(6):
        await _put(hass, output, sequence)
    # An incomplete segment is neither counted nor returned
    Segment(sequence=6, init=b"", _stream_outputs=[output])
    await hass.async_block_till_done()
    for segment in output.window(4):
        assert segment.complete
        assert segment.parts[0].has_keyframe
    assert [s.sequence for s in output.window(4)] == [4, 5]
    assert [s.sequence for s in output.window(3)] == [4, 5]
    assert [s.sequence for s in output.window(2)] == [5]


async def test_window_is_bound_by_bytes(hass: HomeAssistant) -> None:
    """The byte cap takes precedence over the configured seconds."""
    output = _output(hass, 30)
    size = MAX_PREBUFFER_BYTES // 3
    for sequence in range(8):
        await _put(hass, output, sequence, size)
    assert _sequences(output) == [5, 6, 7]
    assert sum(s.data_size_with_init for s in output.get_segments()) <= (
        MAX_PREBUFFER_BYTES
    )


async def test_prebuffer_follows_camera_preference(hass: HomeAssistant) -> None:
    """The prebuffer provider is added and removed with the preference."""
    await async_setup_component(hass, DOMAIN, {DOMAIN: {}})
    settings = dynamic_stream_settings()
    stream = create_stream(hass, "rtsp://stream", {}, settings)
    with patch.object(stream, "start", AsyncMock()):
        await stream.async_update_prebuffer()
        assert PREBUFFER_PROVIDER not in stream.outputs()

        settings.prebuffer = 10
        await stream.async_update_prebuffer()
        output = stream.outputs()[PREBUFFER_PROVIDER]
        assert isinstance(output, PrebufferOutput)
        assert settings.keep_alive

        settings.prebuffer = 0
        await stream.async_update_prebuffer()
        assert PREBUFFER_PROVIDER not in stream.outputs()


async def test_byte_cap_truncation_is_logged_once(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A window shortened by the byte cap is reported once per camera."""
    output = _output(hass, 30)
    output.label = "camera.front"
    size = MAX_PREBUFFER_BYTES // 3
    for sequence in range(8):
        await _put(hass, output, sequence, size)
    assert caplog.text.count("The prebuffer of camera.front is limited to 40 MiB") == 1


async def test_window_fits_30_seconds_of_8_mbps(hass: HomeAssistant) -> None:
    """The byte cap does not truncate the longest window at a high bitrate."""
    output = _output(hass, 30)
    # 2-second segments of 8 Mbps video
    for sequence in range(20):
        await _put(hass, output, sequence, 2_000_000)
    assert sum(s.duration for s in output.get_segments()) >= 30


async def test_record_lookback_waits_for_the_segment_in_progress(
    hass: HomeAssistant,
) -> None:
    """The segment in progress when recording starts is part of the lookback."""
    await async_setup_component(hass, DOMAIN, {DOMAIN: {}})
    settings = dynamic_stream_settings()
    settings.prebuffer = 6
    stream = create_stream(hass, "rtsp://stream", {}, settings)
    prebuffer = stream.add_provider(PREBUFFER_PROVIDER)
    for sequence in range(10):
        await _put(hass, prebuffer, sequence)
    # The worker passes the outputs it has when it creates a segment
    in_progress = Segment(sequence=10, init=b"", _stream_outputs=[prebuffer])
    recorder = stream.add_provider(RECORDER_PROVIDER)

    task = hass.async_create_task(
        async_prepend_prebuffer(stream.outputs(), recorder, 4)
    )
    await asyncio.sleep(0)
    assert not task.done()
    in_progress.async_add_part(Part(SEGMENT_SECONDS, True, b"x"), SEGMENT_SECONDS)
    Segment(sequence=11, init=b"", _stream_outputs=list(stream.outputs().values()))
    await hass.async_block_till_done()

    assert await task
    assert recorder.sequences == [9, 10, 11]


async def test_record_lookback_is_capped_at_the_prebuffer(hass: HomeAssistant) -> None:
    """Recording takes at most the prebuffer, and none without one."""
    await async_setup_component(hass, DOMAIN, {DOMAIN: {}})
    settings = dynamic_stream_settings()
    settings.prebuffer = 6
    stream = create_stream(hass, "rtsp://stream", {}, settings)
    prebuffer = stream.add_provider(PREBUFFER_PROVIDER)
    for sequence in range(10):
        await _put(hass, prebuffer, sequence)
    recorder = stream.add_provider(RECORDER_PROVIDER)

    task = hass.async_create_task(
        async_prepend_prebuffer(stream.outputs(), recorder, 20)
    )
    await asyncio.sleep(0)
    Segment(sequence=10, init=b"", _stream_outputs=[prebuffer])
    await hass.async_block_till_done()

    assert await task
    assert recorder.sequences == [7, 8, 9]
    assert not await async_prepend_prebuffer({}, recorder, 20)
