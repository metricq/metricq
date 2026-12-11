#!/usr/bin/env python3
"""Minimal fake Modbus/TCP server for the metricq-source-modbus smoke test (stdlib only).

Serves FC03 (read holding registers) and FC04 (read input registers) with the identical
register map, so it works regardless of which of the two function codes the source uses
(the current image: FC03, older versions: FC04).

Values are IEEE754 float32, big-endian, high word first, 2 registers per value -- exactly
what metricq-source-modbus decodes.

Register map (address = register number as configured in the source):
  100-101  constant      42.5
  102-103  constant     -17.25
  104-105  counter       1000 + seconds since server start (+1 per second)
  106-107  sawtooth      (uptime in seconds mod 60) / 4  (0.0 .. 14.75)
All other addresses are answered with Modbus exception 0x02 (illegal data address).

Only unit/slave id UNIT_ID (default 1) is answered; others get exception 0x0B.
"""

import asyncio
import os
import struct
import sys
import time

PORT = int(os.environ.get("MODBUS_PORT", "5020"))
UNIT_ID = int(os.environ.get("MODBUS_UNIT_ID", "1"))
START = time.monotonic()

BASE = 100


def float_regs(value: float) -> list[int]:
    return list(struct.unpack(">2H", struct.pack(">f", value)))


def register_map() -> dict[int, int]:
    up = int(time.monotonic() - START)
    regs: dict[int, int] = {}
    for offset, value in (
        (0, 42.5),
        (2, -17.25),
        (4, 1000.0 + up),
        (6, (up % 60) / 4.0),
    ):
        hi, lo = float_regs(value)
        regs[BASE + offset] = hi
        regs[BASE + offset + 1] = lo
    return regs


def exception(tid: int, unit: int, fc: int, code: int) -> bytes:
    pdu = struct.pack(">BB", fc | 0x80, code)
    return struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu


def handle(frame: bytes) -> bytes | None:
    tid, _proto, _length, unit = struct.unpack(">HHHB", frame[:7])
    pdu = frame[7:]
    fc = pdu[0]
    if unit != UNIT_ID:
        return exception(tid, unit, fc, 0x0B)  # gateway target failed to respond
    if fc not in (3, 4):
        return exception(tid, unit, fc, 0x01)  # illegal function
    addr, count = struct.unpack(">HH", pdu[1:5])
    if not 1 <= count <= 125:
        return exception(tid, unit, fc, 0x03)  # illegal data value
    regs = register_map()
    if any(a not in regs for a in range(addr, addr + count)):
        return exception(tid, unit, fc, 0x02)  # illegal data address
    data = struct.pack(f">{count}H", *(regs[a] for a in range(addr, addr + count)))
    body = struct.pack(">BB", fc, len(data)) + data
    return struct.pack(">HHHB", tid, 0, len(body) + 1, unit) + body


async def client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    peer = writer.get_extra_info("peername")
    print(f"connect {peer}", flush=True)
    try:
        while True:
            header = await reader.readexactly(7)
            length = struct.unpack(">H", header[4:6])[0]
            pdu = await reader.readexactly(length - 1)
            resp = handle(header + pdu)
            if resp:
                writer.write(resp)
                await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        print(f"disconnect {peer}", flush=True)
        writer.close()


async def main() -> None:
    server = await asyncio.start_server(client, "0.0.0.0", PORT)
    print(f"fake modbus listening on 0.0.0.0:{PORT} unit={UNIT_ID}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
