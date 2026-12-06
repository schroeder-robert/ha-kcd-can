"""Tests for the SocketCAN layer with a socketpair instead of a CAN socket."""

import asyncio
import socket

import pytest

from custom_components.kcd_can import canbus
from custom_components.kcd_can.canbus import (
    CAN_EFF_FLAG,
    CAN_ERR_FLAG,
    CAN_FILTER,
    CAN_FRAME,
    CAN_RTR_FLAG,
    CanBusRuntime,
    list_can_interfaces,
    pack_filters,
    parse_frame,
)
from custom_components.kcd_can.kcd import parse

from .test_kcd import KCD


def frame(can_id: int, data: bytes, extended: bool = False) -> bytes:
    return CAN_FRAME.pack(
        can_id | (CAN_EFF_FLAG if extended else 0), len(data), data.ljust(8, b"\0")
    )


def test_parse_frame() -> None:
    parsed = parse_frame(frame(0x2A1, b"\x61\x40"))
    assert (parsed.can_id, parsed.extended, parsed.data) == (0x2A1, False, b"\x61\x40")
    parsed = parse_frame(frame(0x18FEF100, b"\x01", extended=True))
    assert (parsed.can_id, parsed.extended) == (0x18FEF100, True)
    assert parse_frame(CAN_FRAME.pack(0x1 | CAN_ERR_FLAG, 8, bytes(8))) is None
    assert parse_frame(CAN_FRAME.pack(0x1 | CAN_RTR_FLAG, 0, bytes(8))) is None
    assert parse_frame(b"short") is None


def test_pack_filters() -> None:
    packed = pack_filters({(0x109, False), (0x18FEF100, True)})
    filters = [
        CAN_FILTER.unpack_from(packed, i)
        for i in range(0, len(packed), CAN_FILTER.size)
    ]
    assert filters == [
        (0x109, 0x7FF | CAN_EFF_FLAG | CAN_RTR_FLAG),
        (0x18FEF100 | CAN_EFF_FLAG, 0x1FFFFFFF | CAN_EFF_FLAG | CAN_RTR_FLAG),
    ]


def test_list_can_interfaces(tmp_path) -> None:
    for name, kind in (
        ("can0", "280"),
        ("can1", "280"),
        ("eth0", "1"),
        ("broken", "x"),
    ):
        (tmp_path / name).mkdir()
        (tmp_path / name / "type").write_text(kind + "\n")
    assert list_can_interfaces(str(tmp_path)) == ["can0", "can1"]


async def test_runtime_dispatch_and_reconnect() -> None:
    bus = parse(KCD)["test"]
    sockets = []
    opened = []

    def factory(interface, filters):
        opened.append((interface, filters))
        if len(opened) == 2:
            raise OSError(19, "No such device")
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        ours.setblocking(False)
        sockets.append(theirs)
        return ours

    runtime = CanBusRuntime("can0", bus, reconnect_delay=0.01, socket_factory=factory)
    received = []
    runtime.subscribe(
        bus.messages["Engine"],
        ["Engine_RPM"],
        lambda m, v, t: received.append(v["Engine_RPM"].value),
    )
    states = []
    runtime.on_status(states.append)
    task = asyncio.create_task(runtime.run())
    await asyncio.sleep(0.01)
    assert runtime.connected
    assert opened[0] == ("can0", pack_filters({(0x109, False)}))
    sockets[0].send(frame(0x109, (4000).to_bytes(2, "big")))
    sockets[0].send(frame(0x2A1, b"\x30"))  # not subscribed, only counted
    await asyncio.sleep(0.01)
    assert received == [1000.0]
    assert runtime.stats[(0x2A1, False)].count == 1
    sockets[0].close()  # interface gone
    await asyncio.sleep(0.05)
    assert len(opened) >= 3
    assert runtime.connected
    assert states[:3] == [True, False, True]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_interface_is_up(tmp_path) -> None:
    (tmp_path / "can0").mkdir()
    (tmp_path / "can0" / "flags").write_text("0x40\n")  # down (IFF_NOARP only)
    (tmp_path / "can1").mkdir()
    (tmp_path / "can1" / "flags").write_text("0xc1\n")  # up
    assert not canbus.interface_is_up("can0", str(tmp_path))
    assert canbus.interface_is_up("can1", str(tmp_path))
    assert not canbus.interface_is_up("missing", str(tmp_path))


def test_open_down_interface(monkeypatch) -> None:
    monkeypatch.setattr(canbus, "interface_is_up", lambda name: False)
    with pytest.raises(OSError, match="missing or down"):
        canbus.open_can_socket("can0", None)


def test_open_can_socket_unsupported(monkeypatch) -> None:
    monkeypatch.setattr(canbus, "interface_is_up", lambda name: True)

    class Boom:
        def __init__(self, *args):
            raise OSError(97, "Address family not supported")

    monkeypatch.setattr(canbus.socket, "socket", Boom)
    with pytest.raises(OSError):
        canbus.open_can_socket("can0", None)
