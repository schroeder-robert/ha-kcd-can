"""SocketCAN reader (Python standard library only)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import errno
import logging
import os
import socket
import struct
import time
from typing import Protocol

from .kcd import Bus, Message, decode

_LOGGER = logging.getLogger(__name__)

CAN_FRAME = struct.Struct("=IB3x8s")  # struct can_frame, 16 bytes
CAN_FILTER = struct.Struct("=II")  # struct can_filter
CAN_EFF_FLAG = 0x80000000
CAN_RTR_FLAG = 0x40000000
CAN_ERR_FLAG = 0x20000000
CAN_SFF_MASK = 0x000007FF
CAN_EFF_MASK = 0x1FFFFFFF
ARPHRD_CAN = 280

# (message, decoded values, monotonic time)
type FrameListener = Callable[[Message, dict, float], None]


@dataclass(frozen=True, slots=True)
class Frame:
    """A received data frame."""

    can_id: int
    extended: bool
    data: bytes


def parse_frame(raw: bytes) -> Frame | None:
    """Parse a struct can_frame; error and remote frames return None."""
    if len(raw) < CAN_FRAME.size:
        return None
    can_id, dlc, data = CAN_FRAME.unpack(raw[: CAN_FRAME.size])
    if can_id & (CAN_ERR_FLAG | CAN_RTR_FLAG):
        return None
    extended = bool(can_id & CAN_EFF_FLAG)
    return Frame(
        can_id & (CAN_EFF_MASK if extended else CAN_SFF_MASK),
        extended,
        data[: min(dlc, 8)],
    )


def pack_filters(ids: set[tuple[int, bool]]) -> bytes:
    """Kernel receive filters for exactly these identifiers."""
    filters = []
    for can_id, extended in sorted(ids):
        if extended:
            filters.append(
                CAN_FILTER.pack(
                    can_id | CAN_EFF_FLAG, CAN_EFF_MASK | CAN_EFF_FLAG | CAN_RTR_FLAG
                )
            )
        else:
            filters.append(
                CAN_FILTER.pack(can_id, CAN_SFF_MASK | CAN_EFF_FLAG | CAN_RTR_FLAG)
            )
    return b"".join(filters)


def list_can_interfaces(sys_class_net: str = "/sys/class/net") -> list[str]:
    """Network interfaces of type CAN."""
    result = []
    try:
        names = sorted(os.listdir(sys_class_net))
    except OSError:
        return result
    for name in names:
        try:
            with open(
                os.path.join(sys_class_net, name, "type"), encoding="ascii"
            ) as file:
                if int(file.read().strip()) == ARPHRD_CAN:
                    result.append(name)
        except (OSError, ValueError):
            continue
    return result


class CanSocket(Protocol):
    """The subset of a socket that is used (lets tests use a fake)."""

    def close(self) -> None: ...


type SocketFactory = Callable[[str, bytes | None], socket.socket]


IFF_UP = 0x1


def interface_is_up(interface: str, sys_class_net: str = "/sys/class/net") -> bool:
    """The interface exists and is administratively up.

    A replugged USB adapter comes back *down*; binding would succeed but no
    frames arrive, so it must not count as connected.
    """
    try:
        with open(
            os.path.join(sys_class_net, interface, "flags"), encoding="ascii"
        ) as file:
            return bool(int(file.read().strip(), 16) & IFF_UP)
    except (OSError, ValueError):
        return False


def open_can_socket(interface: str, filters: bytes | None) -> socket.socket:
    """Open a non-blocking raw CAN socket; ``None`` = receive everything."""
    if not interface_is_up(interface):
        raise OSError(errno.ENETDOWN, f"{interface} is missing or down")
    sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
    try:
        if filters is not None:
            sock.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_FILTER, filters)
        sock.setblocking(False)
        sock.bind((interface,))
    except OSError:
        sock.close()
        raise
    return sock


@dataclass
class IdStats:
    """Receive statistics of one identifier (for diagnostics)."""

    count: int = 0
    last_data: bytes = b""
    last_seen: float = 0.0


@dataclass
class _Subscription:
    message: Message
    signals: list[str]
    listener: FrameListener


@dataclass
class CanBusRuntime:
    """Reads frames from one interface and dispatches decoded signals."""

    interface: str
    bus: Bus
    record_all: bool = False
    reconnect_delay: float = 5.0
    socket_factory: SocketFactory = open_can_socket
    connected: bool = False
    stats: dict[tuple[int, bool], IdStats] = field(default_factory=dict)
    _subscriptions: dict[tuple[int, bool], list[_Subscription]] = field(
        default_factory=dict
    )
    _status_listeners: list[Callable[[bool], None]] = field(default_factory=list)

    def subscribe(
        self, message: Message, signals: list[str], listener: FrameListener
    ) -> None:
        """Receive ``signals`` of ``message`` (register before ``run``)."""
        self._subscriptions.setdefault((message.id, message.extended), []).append(
            _Subscription(message, list(signals), listener)
        )

    def on_status(self, listener: Callable[[bool], None]) -> Callable[[], None]:
        """Get notified when the connection goes up or down."""
        self._status_listeners.append(listener)
        return lambda: self._status_listeners.remove(listener)

    def _set_connected(self, connected: bool) -> None:
        if connected != self.connected:
            self.connected = connected
            for listener in list(self._status_listeners):
                listener(connected)

    def handle_frame(self, frame: Frame, now: float | None = None) -> None:
        """Decode and dispatch one frame."""
        now = time.monotonic() if now is None else now
        key = (frame.can_id, frame.extended)
        stats = self.stats.get(key)
        if stats is None:
            stats = self.stats[key] = IdStats()
        stats.count += 1
        stats.last_data = frame.data
        stats.last_seen = now
        for subscription in self._subscriptions.get(key, ()):
            values = decode(subscription.message, frame.data, subscription.signals)
            if values:
                subscription.listener(subscription.message, values, now)

    async def run(self) -> None:
        """Read until cancelled; reopen the socket after errors."""
        loop = asyncio.get_running_loop()
        filters = None if self.record_all else pack_filters(set(self._subscriptions))
        logged = False
        while True:
            sock = None
            try:
                sock = self.socket_factory(self.interface, filters)
                self._set_connected(True)
                if logged:
                    _LOGGER.info("CAN interface %s is back", self.interface)
                logged = False
                while True:
                    raw = await loop.sock_recv(sock, CAN_FRAME.size)
                    if not raw:
                        raise OSError("socket closed")
                    if (frame := parse_frame(raw)) is not None:
                        self.handle_frame(frame)
            except OSError as err:
                if not logged:
                    _LOGGER.warning(
                        "CAN interface %s not available: %s", self.interface, err
                    )
                    logged = True
                self._set_connected(False)
            finally:
                if sock is not None:
                    sock.close()
            await asyncio.sleep(self.reconnect_delay)
