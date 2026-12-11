#!/usr/bin/env python3
"""Prints `main_sdr_add` lines (Full Sensor Records, type 0x01) for ipmi_sim.

Usage: python3 gen_sdr.py   (the output is what fake-ipmi.emu contains; not needed at runtime)
Reading conversion: value = (M * raw + B * 10^Bexp) * 10^Rexp
"""

SENSORS = [
    # name,          num, entity, sensor type, unit, M,   Rexp
    ("CPU Temp",     1,   0x03,   0x01,        1,    1,   0),  # temperature, degrees C
    ("Fan1",         2,   0x1D,   0x04,        18,   100, 0),  # fan, RPM
    ("System Power", 3,   0x07,   0x08,        6,    4,   0),  # power supply, Watts
]


def full_sensor_record(name, num, entity, stype, unit, m, rexp):
    nameb = name.encode("ascii")
    body = bytearray()
    body += bytes([0x20, 0x00])             # owner id (BMC), owner LUN/channel
    body += bytes([num])                    # sensor number
    body += bytes([entity, 0x01])           # entity id / instance
    body += bytes([0x7F])                   # sensor initialization
    body += bytes([0x68])                   # capabilities: hyst readable, thresholds readable
    body += bytes([stype, 0x01])            # sensor type, reading type = threshold
    body += bytes([0x00, 0x00])             # assertion event mask / lower threshold mask
    body += bytes([0x00, 0x00])             # deassertion mask / upper threshold mask
    body += bytes([0x00, 0x00])             # discrete mask / settable+readable threshold mask
    body += bytes([0x00])                   # units 1: unsigned, no rate, no modifier, not percentage
    body += bytes([unit])                   # units 2: base unit
    body += bytes([0x00])                   # units 3: modifier unit
    body += bytes([0x00])                   # linearization: linear
    body += bytes([m & 0xFF, ((m >> 8) & 0x3) << 6])   # M, tolerance
    body += bytes([0x00, 0x00])             # B, accuracy
    body += bytes([0x00])                   # accuracy MS, exp, direction
    body += bytes([((rexp & 0xF) << 4) | 0x0])  # R exp (4 bits signed), B exp
    body += bytes([0x00])                   # analog characteristic flags
    body += bytes([0, 0, 0])                # nominal, normal max, normal min
    body += bytes([0xFF, 0x00])             # sensor max / min reading
    body += bytes([0xFF, 0xFF, 0xFF])       # upper nr / crit / nc
    body += bytes([0x00, 0x00, 0x00])       # lower nr / crit / nc
    body += bytes([0x00, 0x00])             # hysteresis pos / neg
    body += bytes([0x00, 0x00])             # reserved
    body += bytes([0x00])                   # OEM
    body += bytes([0xC0 | len(nameb)]) + nameb  # id string (8-bit ASCII)
    return bytearray([0x00, 0x00, 0x51, 0x01, len(body)]) + body


if __name__ == "__main__":
    for sensor in SENSORS:
        record = full_sensor_record(*sensor)
        print("main_sdr_add 0x20 " + " ".join("0x%02x" % b for b in record))
