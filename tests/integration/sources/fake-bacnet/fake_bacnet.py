"""Minimal fake BACnet/IP device for the metricq-source-bacpypes smoke test.

Runs with the library that is already in the source image (bacpypes3):

    python /fake/fake_bacnet.py

Environment:
    BACNET_ADDRESS  local bind address, default "0.0.0.0:47808" (UDP, unicast is enough)
    DEVICE_ID       BACnet device instance, default 599

Objects (all answer ReadProperty / ReadPropertyMultiple for presentValue):
    analogInput:1  "static-temperature"  constant 21.5 (degreesCelsius)
    analogInput:2  "counter"             +1 every second
    analogInput:3  "wave"                sine, period 60 s, 0..100 (watts)
    analogValue:1  "value-ramp"          +0.5 every second

The source sends its requests unicast and does not need Who-Is/I-Am (broadcast does not
cross Docker bridge networks anyway).
"""

import asyncio
import math
import os
import time

from bacpypes3.ipv4.app import NormalApplication
from bacpypes3.local.analog import AnalogInputObject, AnalogValueObject
from bacpypes3.local.device import DeviceObject
from bacpypes3.pdu import IPv4Address


async def main() -> None:
    address = os.environ.get("BACNET_ADDRESS", "0.0.0.0:47808")
    device_id = int(os.environ.get("DEVICE_ID", "599"))

    device = DeviceObject(
        objectIdentifier=("device", device_id),
        objectName="FakeBacnetDevice",
        description="fake BACnet device of the integration test",
        vendorIdentifier=999,
        maxApduLengthAccepted=1024,
        segmentationSupported="noSegmentation",
    )
    app = NormalApplication(device, IPv4Address(address))

    static = AnalogInputObject(
        objectIdentifier=("analogInput", 1),
        objectName="static-temperature",
        description="constant temperature",
        presentValue=21.5,
        statusFlags=[0, 0, 0, 0],
        units="degreesCelsius",
    )
    counter = AnalogInputObject(
        objectIdentifier=("analogInput", 2),
        objectName="counter",
        description="counter, +1 per second",
        presentValue=0.0,
        statusFlags=[0, 0, 0, 0],
        units="noUnits",
    )
    wave = AnalogInputObject(
        objectIdentifier=("analogInput", 3),
        objectName="wave",
        description="sine wave, period 60 s",
        presentValue=50.0,
        statusFlags=[0, 0, 0, 0],
        units="watts",
    )
    ramp = AnalogValueObject(
        objectIdentifier=("analogValue", 1),
        objectName="value-ramp",
        description="ramp, +0.5 per second",
        presentValue=0.0,
        statusFlags=[0, 0, 0, 0],
        units="noUnits",
    )
    for obj in (static, counter, wave, ramp):
        app.add_object(obj)

    print(f"fake BACnet device {device_id} listening on {address} (UDP)", flush=True)

    start = time.monotonic()
    while True:
        t = time.monotonic() - start
        counter.presentValue = float(int(t))
        wave.presentValue = 50.0 + 50.0 * math.sin(2 * math.pi * t / 60.0)
        ramp.presentValue = 0.5 * int(t)
        await asyncio.sleep(1.0)


if __name__ == "__main__":
    asyncio.run(main())
