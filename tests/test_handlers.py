"""Tests for message, event and GPS handlers."""

import pytest

from custom_components.kcd_can.canbus import CanBusRuntime, Frame
from custom_components.kcd_can.handlers import (
    Coordinate,
    EncoderHandler,
    EncoderMode,
    EventHandler,
    GpsHandler,
    MessageHandler,
    find_bus_signal,
    format_mapping,
    parse_mapping,
    slugify,
)
from custom_components.kcd_can.kcd import KcdError, parse

GPS_KCD = """<NetworkDefinition xmlns="http://kayak.2codeornot2code.org/1.0"><Bus name="ford">
  <Message id="0x465" name="GPS_Data_Nav_1_HS" length="8">
    <Signal name="GpsHsphLattSth_D_Actl" offset="30" length="2" endianess="big"/>
    <Signal name="GpsHsphLongEast_D_Actl" offset="14" length="2" endianess="big"/>
    <Signal name="GPS_Longitude_Minutes" offset="41" length="6" endianess="big"/>
    <Signal name="GPS_Longitude_Min_dec" offset="48" length="14" endianess="big"><Value slope="0.0001"/></Signal>
    <Signal name="GPS_Longitude_Degrees" offset="32" length="9" endianess="big"><Value intercept="-179"/></Signal>
    <Signal name="GPS_Latitude_Minutes" offset="8" length="6" endianess="big"/>
    <Signal name="GPS_Latitude_Min_dec" offset="16" length="14" endianess="big"><Value slope="0.0001"/></Signal>
    <Signal name="GPS_Latitude_Degrees" offset="0" length="8" endianess="big"><Value intercept="-89"/></Signal>
  </Message>
  <Message id="0x466" name="GPS_Data_Nav_2_HS" length="8">
    <Signal name="Gps_B_Falt" offset="5" endianess="big"/>
    <Signal name="GPS_Pdop" offset="24" length="5" endianess="big"><Value slope="0.2"/></Signal>
  </Message>
  <Message id="0x467" name="GPS_Data_Nav_3_HS" length="8">
    <Signal name="GPS_Speed" offset="40" length="8" endianess="big"><Value unit="MPH"/></Signal>
  </Message>
  <Message id="0x2A0" name="Media_Front_Panel" length="8">
    <Signal name="Button" offset="0" length="8" endianess="big"/>
    <Signal name="Action" offset="32" length="8" endianess="big"/>
    <Signal name="Direction" offset="48" length="8" endianess="big"/>
  </Message>
  <Message id="0x300" name="Knob" length="8">
    <Signal name="Counter" offset="0" length="8" endianess="big"/>
  </Message>
  <Message id="0x2A1" name="Media_Steering_Wheel" length="8">
    <Signal name="Button" offset="0" length="8" endianess="big"/>
  </Message>
</Bus></NetworkDefinition>"""

# 52 deg 31.2345' N, 13 deg 24.6789' E (built with node-can bit numbering)
NAV1 = bytes.fromhex("8d7d24a660306a14")


@pytest.fixture
def runtime() -> CanBusRuntime:
    return CanBusRuntime("can0", parse(GPS_KCD)["ford"])


def send(runtime, can_id, data):
    runtime.handle_frame(Frame(can_id, False, data), now=1.0)


def test_mapping_helpers() -> None:
    assert parse_mapping("48=Command, 97 = Previous;\n0xFD=Volume Up") == {
        48: "command",
        97: "previous",
        253: "volume_up",
    }
    assert format_mapping({97: "Previous", 48: "Command"}) == "48=Command, 97=Previous"
    assert slugify(" Seek Next! ") == "seek_next"
    for bad in ("", "48", "x=1", "48="):
        with pytest.raises(ValueError):
            parse_mapping(bad)


def test_message_handler(runtime) -> None:
    handler = MessageHandler(runtime, "GPS_Data_Nav_3_HS", ["GPS_Speed"])
    calls = []
    handler.add_listener(lambda: calls.append(1))
    send(runtime, 0x467, bytes([0, 0, 0, 0, 0, 55, 0, 0]))
    send(runtime, 0x467, bytes([0, 0, 0, 0, 0, 55, 0, 0]))  # unchanged -> no notify
    assert handler.values["GPS_Speed"].value == 55
    assert calls == [1]
    with pytest.raises(KcdError):
        MessageHandler(runtime, "Nope", [])
    with pytest.raises(KcdError):
        MessageHandler(runtime, "GPS_Data_Nav_3_HS", ["Nope"])


def test_steering_wheel_events(runtime) -> None:
    handler = EventHandler(
        runtime,
        "Media_Steering_Wheel.Button",
        parse_mapping("48=Command, 253=Volume Up"),
    )
    events = []
    handler.add_listener(lambda: events.append(handler.last_event))
    for value in (255, 253, 253, 253, 255, 253, 48, 7):  # held = repeated frames
        send(runtime, 0x2A1, bytes([value]))
    assert events == ["volume_up", "volume_up", "command"]
    assert handler.event_types == ["command", "volume_up"]


def test_front_panel_condition(runtime) -> None:
    handler = EventHandler(
        runtime,
        "Media_Front_Panel.Button",
        parse_mapping("68=Mute, 80=Display"),
        condition_signal="Action",
        condition_value=16,
    )
    events = []
    handler.add_listener(lambda: events.append(handler.last_event))

    def panel(button, action):
        send(runtime, 0x2A0, bytes([button, 0, 0, 0, action, 0, 0, 0]))

    panel(68, 0)  # button reported, not pressed
    panel(68, 16)  # pressed
    panel(68, 16)  # held
    panel(68, 0)  # released
    panel(80, 16)
    assert events == ["mute", "display"]


def test_gps(runtime) -> None:
    handler = GpsHandler(
        runtime,
        latitude=Coordinate(
            "GPS_Data_Nav_1_HS.GPS_Latitude_Degrees",
            "GPS_Data_Nav_1_HS.GPS_Latitude_Minutes",
            "GPS_Data_Nav_1_HS.GPS_Latitude_Min_dec",
            "GPS_Data_Nav_1_HS.GpsHsphLattSth_D_Actl",
            negative_value=1,
        ),
        longitude=Coordinate(
            "GPS_Data_Nav_1_HS.GPS_Longitude_Degrees",
            "GPS_Data_Nav_1_HS.GPS_Longitude_Minutes",
            "GPS_Data_Nav_1_HS.GPS_Longitude_Min_dec",
            "GPS_Data_Nav_1_HS.GpsHsphLongEast_D_Actl",
            negative_value=2,
        ),
        extras={"speed": "GPS_Data_Nav_3_HS.GPS_Speed"},
        accuracy="GPS_Data_Nav_2_HS.GPS_Pdop",
        fault="GPS_Data_Nav_2_HS.Gps_B_Falt",
    )
    assert handler.position is None
    send(runtime, 0x465, NAV1)
    assert handler.position is None  # fault signal not received yet
    pdop_raw = 6  # 1.2 * 5 m
    send(runtime, 0x466, bytes([0, 0, 0, pdop_raw << 3, 0, 0, 0, 0]))
    position = handler.position
    assert position.latitude == pytest.approx(52 + 31.2345 / 60)
    assert position.longitude == pytest.approx(13 + 24.6789 / 60)
    assert position.accuracy == 6.0
    send(runtime, 0x467, bytes([0, 0, 0, 0, 0, 30, 0, 0]))
    assert handler.extra("speed").value == 30
    send(runtime, 0x466, bytes([0b100, 0, 0, 0, 0, 0, 0, 0]))  # fault bit set
    assert handler.position is None


def test_find_bus_signal(runtime) -> None:
    assert find_bus_signal(runtime.bus, ["GPS_Pdop"]) == "GPS_Data_Nav_2_HS.GPS_Pdop"
    assert find_bus_signal(runtime.bus, ["nope"]) is None


def panel(direction: int, button: int = 0xFF, action: int = 0) -> bytes:
    return bytes([button, 0, 0, 0, action, 0, direction, 0])


def collect(handler: EncoderHandler) -> list[int]:
    steps: list[int] = []
    handler.add_listener(lambda: steps.append(handler.last_steps))
    return steps


def test_encoder_offset_counts_every_frame(runtime) -> None:
    knob = EncoderHandler(
        runtime, "Media_Front_Panel.Direction", EncoderMode.OFFSET, rest=30
    )
    steps = collect(knob)
    for value in (30, 31, 31, 30, 29, 35, 23, 30):
        send(runtime, 0x2A0, panel(value))
    # two frames with +1 in a row are two steps
    assert steps == [1, 1, -1, 5, -7]
    assert knob.total == -1


def test_encoder_offset_only_changes_and_invert(runtime) -> None:
    knob = EncoderHandler(
        runtime,
        "Media_Front_Panel.Direction",
        EncoderMode.OFFSET,
        rest=30,
        invert=True,
        only_changes=True,
    )
    steps = collect(knob)
    for value in (31, 31, 30, 33):
        send(runtime, 0x2A0, panel(value))
    assert steps == [-1, -3]


def test_encoder_ignores_button_frames(runtime) -> None:
    knob = EncoderHandler(
        runtime, "Media_Front_Panel.Direction", EncoderMode.OFFSET, rest=30
    )
    steps = collect(knob)
    send(runtime, 0x2A0, panel(30, button=68, action=16))
    send(runtime, 0x2A0, panel(30, button=68, action=0))
    assert steps == []


def test_encoder_counter_wraps(runtime) -> None:
    knob = EncoderHandler(runtime, "Knob.Counter", EncoderMode.COUNTER)
    steps = collect(knob)
    for value in (250, 252, 252, 255, 1, 0, 200):
        send(runtime, 0x300, bytes([value, 0, 0, 0, 0, 0, 0, 0]))
    # first frame is the reference; 255 -> 1 is +2; 0 -> 200 is -56
    assert steps == [2, 3, 2, -1, -56]
