"""KCD (Kayak CAN definition) parser and signal decoder, pure Python.

Bit numbering is compatible with node-can (``socketcan`` on npm), which most
KCD files in the wild were written for:

* little endian: the 8 data bytes are read as a little endian 64 bit word,
  ``offset`` is the bit position of the least significant bit.
* big endian: the 8 data bytes are read as a big endian 64 bit word and
  ``offset`` counts from the most significant bit of the first byte, i.e. the
  value is ``(word >> (64 - offset - length)) & mask``.

Frames shorter than 8 bytes are padded with zeros. The physical value is
``raw * slope + intercept``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import struct
import xml.etree.ElementTree as ET


class KcdError(Exception):
    """The KCD file cannot be used."""


@dataclass(frozen=True, slots=True)
class Signal:
    """A signal of a message."""

    name: str
    offset: int
    length: int
    little_endian: bool
    slope: float = 1.0
    intercept: float = 0.0
    unit: str = ""
    type: str = "unsigned"  # unsigned, signed, single, double
    labels: dict[int, str] = field(default_factory=dict)
    minimum: float | None = None
    maximum: float | None = None
    mux_value: int | None = None  # set for signals inside a MuxGroup

    @property
    def is_flag(self) -> bool:
        """A single bit without labels (on/off)."""
        return (
            self.length == 1
            and not self.labels
            and self.slope == 1
            and self.intercept == 0
        )

    @property
    def decimals(self) -> int:
        """Sensible display precision derived from the slope."""
        if self.type in ("single", "double"):
            return 3
        slope = abs(self.slope) or 1.0
        if float(slope).is_integer():
            return 0
        return min(6, len(f"{slope:.10f}".rstrip("0").split(".")[1]))


@dataclass(frozen=True, slots=True)
class Multiplexor:
    """Multiplexor signal of a message."""

    name: str
    offset: int
    length: int
    little_endian: bool


@dataclass(frozen=True, slots=True)
class Message:
    """A CAN message."""

    id: int
    name: str
    extended: bool
    length: int
    signals: dict[str, Signal]
    mux: Multiplexor | None = None

    @property
    def label(self) -> str:
        """Display label."""
        return f"{self.name} (0x{self.id:X})"


@dataclass(frozen=True)
class Bus:
    """A bus of the network definition."""

    name: str
    messages: dict[str, Message]
    by_id: dict[tuple[int, bool], Message] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Index the messages by identifier."""
        object.__setattr__(
            self, "by_id", {(m.id, m.extended): m for m in self.messages.values()}
        )

    def message_by_id(self, can_id: int, extended: bool) -> Message | None:
        """Message with this identifier."""
        return self.by_id.get((can_id, extended))

    def signal_references(self) -> list[str]:
        """All signals as ``"Message.Signal"``, sorted."""
        return sorted(
            f"{m.name}.{s}" for m in self.messages.values() for s in m.signals
        )

    def signal(self, reference: str) -> tuple[Message, Signal]:
        """Resolve ``"Message.Signal"``."""
        message_name, _, signal_name = reference.partition(".")
        message = self.messages.get(message_name)
        if message is None or signal_name not in message.signals:
            raise KcdError(f"unknown signal {reference}")
        return message, message.signals[signal_name]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if _local(child.tag) == name]


def _float(value: str | None, default: float | None) -> float | None:
    return float(value) if value not in (None, "") else default


def _int(value: str) -> int:
    return int(value, 0) if value.lower().startswith("0x") else int(value)


def _parse_signal(element: ET.Element, mux_value: int | None = None) -> Signal:
    attrs = element.attrib
    labels: dict[int, str] = {}
    slope, intercept, unit, kind, minimum, maximum = (
        1.0,
        0.0,
        "",
        "unsigned",
        None,
        None,
    )
    for value in _children(element, "Value"):
        slope = _float(value.get("slope"), 1.0)
        intercept = _float(value.get("intercept"), 0.0)
        unit = value.get("unit", "")
        kind = value.get("type", "unsigned")
        minimum = _float(value.get("min"), None)
        maximum = _float(value.get("max"), None)
    for label_set in _children(element, "LabelSet"):
        for label in _children(label_set, "Label"):
            labels[_int(label.get("value", "0"))] = label.get("name", "")
        for group in _children(label_set, "LabelGroup"):
            for raw in range(
                _int(group.get("from", "0")), _int(group.get("to", "0")) + 1
            ):
                labels[raw] = group.get("name", "")
    length = int(attrs.get("length", "1"))
    if kind == "single":
        length = 32
    elif kind == "double":
        length = 64
    return Signal(
        name=attrs["name"],
        offset=int(attrs["offset"]),
        length=length,
        little_endian=attrs.get("endianess", "little") == "little",
        slope=slope,
        intercept=intercept,
        unit=unit,
        type=kind,
        labels=labels,
        minimum=minimum,
        maximum=maximum,
        mux_value=mux_value,
    )


def _parse_message(element: ET.Element) -> Message:
    attrs = element.attrib
    signals: dict[str, Signal] = {}
    for signal_element in _children(element, "Signal"):
        signal = _parse_signal(signal_element)
        signals[signal.name] = signal
    mux = None
    for mux_element in _children(element, "Multiplex"):
        mux = Multiplexor(
            name=mux_element.get("name", "mux"),
            offset=int(mux_element.get("offset", "0")),
            length=int(mux_element.get("length", "1")),
            # node-can always decodes the multiplexor as little endian
            little_endian=mux_element.get("endianess", "little") == "little",
        )
        for group in _children(mux_element, "MuxGroup"):
            count = _int(group.get("count", "0"))
            for signal_element in _children(group, "Signal"):
                signal = _parse_signal(signal_element, mux_value=count)
                # Same name in several groups: keep them apart.
                key = (
                    signal.name
                    if signal.name not in signals
                    else f"{signal.name}_{count}"
                )
                signals[key] = signal
    return Message(
        id=_int(attrs["id"]),
        name=attrs["name"],
        extended=attrs.get("format", "standard") == "extended",
        length=int(attrs.get("length", "8") or 8),
        signals=signals,
        mux=mux,
    )


def parse(text: str) -> dict[str, Bus]:
    """Parse a KCD document; returns the buses by name."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as err:
        raise KcdError(f"invalid XML: {err}") from err
    if _local(root.tag) != "NetworkDefinition":
        raise KcdError("not a KCD file (NetworkDefinition missing)")
    buses: dict[str, Bus] = {}
    for bus_element in _children(root, "Bus"):
        messages: dict[str, Message] = {}
        for message_element in _children(bus_element, "Message"):
            try:
                message = _parse_message(message_element)
            except (KeyError, ValueError) as err:
                raise KcdError(
                    f"invalid message {message_element.get('name')}: {err}"
                ) from err
            messages[message.name] = message
        buses[bus_element.get("name", "bus")] = Bus(
            bus_element.get("name", "bus"), messages
        )
    if not buses:
        raise KcdError("no Bus defined")
    return buses


def load(path: str) -> dict[str, Bus]:
    """Read and parse a KCD file."""
    try:
        with open(path, encoding="utf-8") as file:
            return parse(file.read())
    except OSError as err:
        raise KcdError(f"cannot read {path}: {err}") from err


# -- decoding ------------------------------------------------------------


def extract(data: bytes, offset: int, length: int, little_endian: bool) -> int:
    """Raw bits of a signal (node-can ``_getvalue``)."""
    padded = bytes(data[:8]).ljust(8, b"\0")
    mask = (1 << length) - 1
    if little_endian:
        return (int.from_bytes(padded, "little") >> offset) & mask
    shift = 64 - offset - length
    if shift < 0:
        raise ValueError("signal exceeds 64 bits")
    return (int.from_bytes(padded, "big") >> shift) & mask


def raw_to_value(signal: Signal, raw: int) -> float | int:
    """Apply type, slope and intercept."""
    value: float | int
    if signal.type == "single":
        value = struct.unpack("<f", struct.pack("<I", raw & 0xFFFFFFFF))[0]
    elif signal.type == "double":
        value = struct.unpack("<d", struct.pack("<Q", raw))[0]
    elif signal.type == "signed" and raw & (1 << (signal.length - 1)):
        value = raw - (1 << signal.length)
    else:
        value = raw
    if signal.slope and signal.slope != 1:
        value *= signal.slope
    if signal.intercept:
        value += signal.intercept
    return value


@dataclass(frozen=True, slots=True)
class Decoded:
    """A decoded signal value."""

    raw: int
    value: float | int
    label: str | None


def decode(
    message: Message, data: bytes, names: list[str] | None = None
) -> dict[str, Decoded]:
    """Decode the signals ``names`` (default: all) of one frame."""
    mux_value = None
    if message.mux is not None:
        mux = message.mux
        mux_value = extract(data, mux.offset, mux.length, mux.little_endian)
    result: dict[str, Decoded] = {}
    for name in names if names is not None else message.signals:
        signal = message.signals.get(name)
        if signal is None:
            continue
        if signal.mux_value is not None and signal.mux_value != mux_value:
            continue
        try:
            raw = extract(data, signal.offset, signal.length, signal.little_endian)
        except ValueError:
            continue
        result[name] = Decoded(raw, raw_to_value(signal, raw), signal.labels.get(raw))
    return result
