"""Tests for the KCD parser and decoder."""

import struct

import pytest

from custom_components.kcd_can.kcd import KcdError, decode, extract, parse

from .node_can_reference import CASES

KCD = """<?xml version="1.0"?>
<NetworkDefinition xmlns="http://kayak.2codeornot2code.org/1.0">
  <Bus name="test">
    <Message id="0x109" name="Engine" length="8">
      <Signal name="Engine_RPM" offset="0" length="16" endianess="big">
        <Value slope="0.25" unit="rpm"/>
      </Signal>
    </Message>
    <Message id="0x2A1" name="Steering" length="8">
      <Signal name="Button" offset="0" length="8" endianess="big">
        <LabelSet>
          <Label value="48" name="Command"/>
          <Label value="97" name="Previous"/>
          <LabelGroup from="200" to="201" name="Range"/>
        </LabelSet>
      </Signal>
      <Signal name="Flag" offset="9" endianess="big"/>
    </Message>
    <Message id="0x18FEF100" name="Ext" format="extended">
      <Signal name="Temp" offset="8" length="16" endianess="little">
        <Value type="signed" slope="0.1" intercept="-40" unit="degC"/>
      </Signal>
      <Signal name="Ratio" offset="32" endianess="little">
        <Value type="single"/>
      </Signal>
    </Message>
    <Message id="0x300" name="Muxed">
      <Multiplex name="Page" offset="0" length="8">
        <MuxGroup count="1">
          <Signal name="A" offset="8" length="8"/>
        </MuxGroup>
        <MuxGroup count="2">
          <Signal name="B" offset="8" length="16"/>
        </MuxGroup>
      </Multiplex>
    </Message>
  </Bus>
</NetworkDefinition>
"""


@pytest.mark.parametrize(("data", "offset", "length", "little", "expected"), CASES)
def test_extract_matches_node_can(data, offset, length, little, expected) -> None:
    assert extract(bytes.fromhex(data), offset, length, little) == expected


def test_parse() -> None:
    bus = parse(KCD)["test"]
    engine = bus.messages["Engine"]
    assert engine.id == 0x109
    assert not engine.extended
    rpm = engine.signals["Engine_RPM"]
    assert (rpm.offset, rpm.length, rpm.little_endian, rpm.slope, rpm.unit) == (
        0,
        16,
        False,
        0.25,
        "rpm",
    )
    assert rpm.decimals == 2
    button = bus.messages["Steering"].signals["Button"]
    assert button.labels == {48: "Command", 97: "Previous", 200: "Range", 201: "Range"}
    flag = bus.messages["Steering"].signals["Flag"]
    assert flag.length == 1  # default
    assert flag.is_flag
    ext = bus.messages["Ext"]
    assert ext.extended
    assert ext.id == 0x18FEF100
    assert ext.signals["Ratio"].length == 32
    assert bus.message_by_id(0x18FEF100, True) is ext
    assert bus.message_by_id(0x18FEF100, False) is None
    assert "Steering.Button" in bus.signal_references()
    assert bus.signal("Engine.Engine_RPM")[1] is rpm
    with pytest.raises(KcdError):
        bus.signal("Engine.Nope")


def test_decode() -> None:
    bus = parse(KCD)["test"]
    values = decode(bus.messages["Engine"], bytes.fromhex("0fa0"))  # short frame
    assert values["Engine_RPM"].raw == 4000
    assert values["Engine_RPM"].value == 1000.0

    values = decode(bus.messages["Steering"], bytes([97, 0x40]))
    assert values["Button"].label == "Previous"
    assert values["Flag"].raw == 1

    temp = (-123).to_bytes(2, "little", signed=True)
    data = b"\x00" + temp + b"\x00" + struct.pack("<f", 0.5) + b""
    values = decode(bus.messages["Ext"], data)
    assert values["Temp"].value == pytest.approx(-123 * 0.1 - 40)
    assert values["Ratio"].value == 0.5


def test_decode_multiplexed() -> None:
    message = parse(KCD)["test"].messages["Muxed"]
    assert set(decode(message, bytes([1, 5, 6]))) == {"A"}
    values = decode(message, bytes([2, 5, 6]))
    assert set(values) == {"B"}
    assert values["B"].raw == 0x0605  # little endian default


def test_decode_selected_names() -> None:
    message = parse(KCD)["test"].messages["Steering"]
    assert set(decode(message, bytes(8), ["Flag", "missing"])) == {"Flag"}


@pytest.mark.parametrize(
    "text",
    [
        "<x/>",
        "not xml",
        "<NetworkDefinition/>",
        '<NetworkDefinition><Bus name="b"><Message name="m"/></Bus></NetworkDefinition>',
    ],
)
def test_invalid(text) -> None:
    with pytest.raises(KcdError):
        parse(text)
