"""Turn decoded signals into entity values (pure Python, no Home Assistant).

One handler per subentry:

* MessageHandler: latest values of selected signals of one message.
* EventHandler:   button presses (edge detection, optional condition,
                  optional short / long press).
* EncoderHandler: rotary knobs that send relative movement.
* GpsHandler:     position assembled from several signals/messages.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
import re

from .canbus import CanBusRuntime
from .kcd import Bus, Decoded, KcdError, Message, Signal

type Listener = Callable[[], None]
# schedule(delay, callback) -> cancel
type Scheduler = Callable[[float, Callable[[], None]], Callable[[], None]]

LONG_SUFFIX = "_long"


def _loop_scheduler(delay: float, callback: Callable[[], None]) -> Callable[[], None]:
    """Run ``callback`` after ``delay`` seconds on the running event loop."""
    return asyncio.get_running_loop().call_later(delay, callback).cancel


def slugify(name: str) -> str:
    """Event type from a button name."""
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_") or "button"


def parse_mapping(text: str) -> dict[int, str]:
    """Parse ``"48=Command, 97=Previous"`` (also ; or newlines)."""
    mapping: dict[int, str] = {}
    for part in re.split(r"[,;\n]+", text):
        if not part.strip():
            continue
        raw, sep, name = part.partition("=")
        if not sep or not name.strip():
            raise ValueError(f"invalid entry {part.strip()!r}")
        mapping[int(raw.strip(), 0)] = slugify(name)
    if not mapping:
        raise ValueError("empty mapping")
    return mapping


def format_mapping(labels: dict[int, str]) -> str:
    """Mapping text from KCD labels."""
    return ", ".join(f"{raw}={name}" for raw, name in sorted(labels.items()))


class _Handler:
    def __init__(self) -> None:
        self._listeners: list[Listener] = []

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call ``listener`` when values change."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()


class MessageHandler(_Handler):
    """Latest values of selected signals of one message."""

    def __init__(
        self, runtime: CanBusRuntime, message_name: str, signals: list[str]
    ) -> None:
        super().__init__()
        message = runtime.bus.messages.get(message_name)
        if message is None:
            raise KcdError(f"unknown message {message_name}")
        missing = [s for s in signals if s not in message.signals]
        if missing:
            raise KcdError(f"unknown signals {', '.join(missing)} in {message_name}")
        self.message = message
        self.signals = {name: message.signals[name] for name in signals}
        self.values: dict[str, Decoded] = {}
        self.last_seen: float | None = None
        runtime.subscribe(message, signals, self._on_frame)

    def _on_frame(
        self, message: Message, values: dict[str, Decoded], now: float
    ) -> None:
        changed = any(self.values.get(k) != v for k, v in values.items())
        self.values.update(values)
        self.last_seen = now
        if changed:
            self._notify()


class EventHandler(_Handler):
    """Fires a named event per button press.

    Without ``long_press`` the event fires when the button goes down (once per
    press, also when it is held). With ``long_press`` (seconds) the handler
    waits: releasing before that time fires ``<name>``, holding for that time
    fires ``<name>_long`` right away (nothing more on release).
    """

    def __init__(
        self,
        runtime: CanBusRuntime,
        signal_reference: str,
        mapping: dict[int, str],
        condition_signal: str | None = None,
        condition_value: int | None = None,
        *,
        long_press: float | None = None,
        schedule: Scheduler = _loop_scheduler,
    ) -> None:
        super().__init__()
        message, signal = runtime.bus.signal(signal_reference)
        if condition_signal and condition_signal not in message.signals:
            raise KcdError(f"unknown condition signal {condition_signal}")
        self.signal = signal
        self.mapping = mapping
        self._condition = condition_signal or None
        self._condition_value = condition_value
        self.long_press = long_press if long_press and long_press > 0 else None
        self._schedule = schedule
        self._last: tuple[int, bool] | None = None
        self._held: str | None = None  # button currently down (long press mode)
        self._long_fired = False
        self._cancel_timer: Callable[[], None] | None = None
        self.last_event: str | None = None
        names = [signal.name] + ([self._condition] if self._condition else [])
        runtime.subscribe(message, names, self._on_frame)

    @property
    def event_types(self) -> list[str]:
        """All button names (and ``<name>_long`` with long press)."""
        names = list(dict.fromkeys(self.mapping.values()))
        if self.long_press:
            names += [name + LONG_SUFFIX for name in names]
        return names

    def _fire(self, event: str) -> None:
        self.last_event = event
        self._notify()

    def _on_frame(
        self, message: Message, values: dict[str, Decoded], now: float
    ) -> None:
        trigger = values.get(self.signal.name)
        if trigger is None:
            return
        active = trigger.raw in self.mapping
        if self._condition:
            condition = values.get(self._condition)
            active = (
                active
                and condition is not None
                and condition.raw == self._condition_value
            )
        state = (trigger.raw, active)
        if state == self._last:
            return  # repeated frame while the button is held
        self._last = state
        if self.long_press is None:
            if active:
                self._fire(self.mapping[trigger.raw])
            return
        self._release()  # a new state ends the previous press
        if active:
            self._press(self.mapping[trigger.raw])

    def _press(self, name: str) -> None:
        self._held = name
        self._long_fired = False
        assert self.long_press is not None
        self._cancel_timer = self._schedule(self.long_press, self._on_long_press)

    def _on_long_press(self) -> None:
        self._cancel_timer = None
        if self._held is None or self._long_fired:
            return
        self._long_fired = True
        self._fire(self._held + LONG_SUFFIX)

    def _release(self) -> None:
        if self._held is None:
            return
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None
        name, short = self._held, not self._long_fired
        self._held = None
        self._long_fired = False
        if short:
            self._fire(name)

    def close(self) -> None:
        """Stop a pending long press timer (on unload)."""
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None
        self._held = None


class EncoderMode(StrEnum):
    """How a rotary knob encodes its movement."""

    # The value is the movement since the last frame, ``rest`` means none
    # (Ford front panel: 30 = no movement, 31 = one detent clockwise).
    OFFSET = "offset"
    # The value counts up/down with every detent and wraps around at the
    # end of the signal range; the movement is the difference to the last
    # frame.
    COUNTER = "counter"


INCREASE = "increase"
DECREASE = "decrease"


class EncoderHandler(_Handler):
    """Rotary knob: one event per frame with movement, with the step count.

    Every frame is evaluated (not only changes): two frames with "one step"
    in a row are two steps.
    """

    event_types = [INCREASE, DECREASE]

    def __init__(
        self,
        runtime: CanBusRuntime,
        signal_reference: str,
        mode: EncoderMode,
        *,
        rest: int = 0,
        invert: bool = False,
        only_changes: bool = False,
    ) -> None:
        super().__init__()
        message, signal = runtime.bus.signal(signal_reference)
        self.signal = signal
        self.mode = mode
        self.rest = rest
        self.invert = invert
        self.only_changes = only_changes
        self._previous: int | None = None
        self.last_steps = 0
        self.total = 0
        runtime.subscribe(message, [signal.name], self._on_frame)

    def movement(self, raw: int) -> int:
        """Steps of one frame (positive = increase) and update the state."""
        previous, self._previous = self._previous, raw
        if self.only_changes and previous == raw:
            return 0
        if self.mode is EncoderMode.OFFSET:
            delta = raw - self.rest
        else:
            if previous is None:
                return 0  # first frame: only the reference
            span = 1 << self.signal.length
            delta = (raw - previous) % span
            if delta >= span // 2:
                delta -= span
        return -delta if self.invert else delta

    def _on_frame(
        self, message: Message, values: dict[str, Decoded], now: float
    ) -> None:
        decoded = values.get(self.signal.name)
        if decoded is None:
            return
        steps = self.movement(decoded.raw)
        if steps == 0:
            return
        self.last_steps = steps
        self.total += steps
        self._notify()


@dataclass(frozen=True, slots=True)
class Coordinate:
    """How one coordinate is built from signals (degrees + minutes)."""

    degrees: str
    minutes: str | None = None
    fraction: str | None = None  # minutes fraction, added to minutes
    hemisphere: str | None = None
    negative_value: int | None = None  # hemisphere raw value for S / W


@dataclass(frozen=True, slots=True)
class Position:
    """A GPS fix."""

    latitude: float
    longitude: float
    accuracy: float | None


class GpsHandler(_Handler):
    """Collects GPS signals from several messages."""

    DOP_TO_METERS = 5.0

    def __init__(
        self,
        runtime: CanBusRuntime,
        *,
        latitude: Coordinate,
        longitude: Coordinate,
        extras: dict[str, str],
        accuracy: str | None = None,
        fault: str | None = None,
    ) -> None:
        super().__init__()
        self.latitude_config = latitude
        self.longitude_config = longitude
        self.extras = extras
        self._references = [
            r
            for r in (
                latitude.degrees,
                latitude.minutes,
                latitude.fraction,
                latitude.hemisphere,
                longitude.degrees,
                longitude.minutes,
                longitude.fraction,
                longitude.hemisphere,
                accuracy,
                fault,
                *extras.values(),
            )
            if r
        ]
        self._accuracy = accuracy
        self._fault = fault
        self.values: dict[str, Decoded] = {}
        self.signals: dict[str, Signal] = {}
        by_message: dict[str, list[str]] = {}
        for reference in self._references:
            message, signal = runtime.bus.signal(reference)
            self.signals[reference] = signal
            by_message.setdefault(message.name, []).append(signal.name)
        for message_name, names in by_message.items():
            runtime.subscribe(runtime.bus.messages[message_name], names, self._on_frame)

    def _on_frame(
        self, message: Message, values: dict[str, Decoded], now: float
    ) -> None:
        changed = False
        for name, value in values.items():
            reference = f"{message.name}.{name}"
            if self.values.get(reference) != value:
                self.values[reference] = value
                changed = True
        if changed:
            self._notify()

    def _value(self, reference: str | None) -> float | None:
        if reference is None:
            return 0.0
        decoded = self.values.get(reference)
        return float(decoded.value) if decoded is not None else None

    def _coordinate(self, config: Coordinate) -> float | None:
        degrees = self._value(config.degrees)
        minutes = self._value(config.minutes)
        fraction = self._value(config.fraction)
        if degrees is None or minutes is None or fraction is None:
            return None
        value = abs(degrees) + (minutes + fraction) / 60
        if config.hemisphere:
            hemisphere = self.values.get(config.hemisphere)
            if hemisphere is None:
                return None
            if hemisphere.raw == config.negative_value:
                value = -value
        elif degrees < 0:
            value = -value
        return value

    @property
    def position(self) -> Position | None:
        """Current position, None without (valid) fix."""
        if self._fault:
            fault = self.values.get(self._fault)
            if fault is None or fault.raw:
                return None
        latitude = self._coordinate(self.latitude_config)
        longitude = self._coordinate(self.longitude_config)
        if (
            latitude is None
            or longitude is None
            or abs(latitude) > 90
            or abs(longitude) > 180
        ):
            return None
        accuracy = None
        if self._accuracy and (dop := self._value(self._accuracy)) is not None:
            accuracy = round(dop * self.DOP_TO_METERS, 1)
        return Position(round(latitude, 7), round(longitude, 7), accuracy)

    def extra(self, key: str) -> Decoded | None:
        """Value of an extra signal (speed, altitude, ...)."""
        reference = self.extras.get(key)
        return self.values.get(reference) if reference else None


def find_bus_signal(bus: Bus, candidates: list[str]) -> str | None:
    """First existing ``Message.Signal`` reference by signal name."""
    for message in bus.messages.values():
        for name in candidates:
            if name in message.signals:
                return f"{message.name}.{name}"
    return None
