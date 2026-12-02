import asyncio
import argparse
import time
import serial
from bleak import BleakClient
import pynmea2
import requests
import datetime
import os
import sys
from pathlib import Path
from functools import partial

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from radar.gnss_config import load_gnss_config
from radar.ble_base import scan_base

async def run_blocking(function, *args, **kwargs):
    """Python 3.7-compatible executor bridge (asyncio.to_thread needs 3.9)."""
    return await asyncio.get_running_loop().run_in_executor(None, partial(function, *args, **kwargs))

GNSS_CONFIG = load_gnss_config()
PORT = GNSS_CONFIG["port"]
BAUD = GNSS_CONFIG["baud"]
GGA_INTERVAL_S = 1 / GNSS_CONFIG["gga_hz"]
SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
GPS_UTC_OFFSET = 18
API_URI = os.environ.get("RADAR_API_URI", "http://127.0.0.1:5000/api/gnss")

def post_to_api(nmea, imu=None, API_URI=API_URI, raw_nmea=None):
    """
    GNSS Data Format:
    {
        "timestamp": datetime.time(18, 43, 53),
        "lat": -19.4840833333,
        "lon": ,24.1751
        "gps_qual": 4,
        "num_"sats": 12,
        "hdop": .7,
        "alt": 100.0,
        "alt_units": "M",
        "geo_sep": -33.9,
        "geo_sep_units": "M",
        "data_age": 1.0,
        "ref_station_id": 0000,
    }
    """
    timestamp = nmea.timestamp
    if not isinstance(timestamp, datetime.time):
        # A checksum-valid startup/no-fix GGA can still have an empty time.
        # Reject this navigation sample without restarting the RTCM link.
        raise ValueError("GGA has missing/invalid UTC time; waiting for receiver data")
    latitude = float(nmea.latitude) if nmea.lat and nmea.lat_dir in ("N", "S") else None
    longitude = float(nmea.longitude) if nmea.lon and nmea.lon_dir in ("E", "W") else None
    quality = int(nmea.gps_qual or 0)
    if latitude is None or longitude is None:
        quality = 0
    nmea_data = {
        "timestamp": timestamp.isoformat(timespec="microseconds"),
        "raw_nmea": raw_nmea if raw_nmea is not None else str(nmea),
        "date_valid": False,
        "date_source": "GGA contains time of day only; host reception date retained separately",
        "source_received_monotonic_ns": time.monotonic_ns(),
        "source_received_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "lat": latitude,
        "lon": longitude,
        "gps_qual": quality,
        "num_sats": int(nmea.num_sats or 0),
        "hdop": float(nmea.horizontal_dil) if nmea.horizontal_dil else None,
        "alt": float(nmea.altitude) if nmea.altitude is not None and nmea.altitude != "" else None,
        "geo_sep": float(nmea.geo_sep) if nmea.geo_sep else None,
        "alt_units": str(nmea.altitude_units),
        "geo_sep_units": str(nmea.geo_sep_units),
        "data_age": float(nmea.age_gps_data) if nmea.age_gps_data else None,
        "ref_station_id": int(nmea.ref_station_id) if nmea.ref_station_id else None,
        "u": None,
        "v": None,
        "w": None,
        "attitude": None
    }
    try:
        response = requests.post(API_URI, json=nmea_data, timeout=1)
        response.raise_for_status()
    except requests.RequestException as error:
        print(f"GNSS API delivery failed: {error}", flush=True)
    
def bits(data, start, width):
    value = int.from_bytes(data, "big")
    return (value >> (len(data) * 8 - start - width)) & ((1 << width) - 1)

def crc24q(data):
    crc = 0
    for byte in data:
        crc ^= byte << 16
        for _ in range(8):
            crc <<= 1
            if crc & 0x1000000:
                crc ^= 0x1864CFB
    return crc

class RTCMChecker:
    def __init__(self):
        self.buffer = bytearray()
        self.good = 0
        self.bad = 0
        self.epochs = {}
        self.rover_utc = None
        self.rover_received = None

    def update_nmea(self, line):
        if not line.startswith(("$GNGGA,", "$GPGGA,")):
            return
        body, separator, checksum = line[1:].partition("*")
        if not separator:
            return
        actual = 0
        for byte in body.encode("ascii"):
            actual ^= byte
        try:
            if actual != int(checksum[:2], 16):
                return
            fields = body.split(",")
            value = fields[1]
            utc = int(value[:2]) * 3600 + int(value[2:4]) * 60 + float(value[4:])
            if fields[6] == "0":
                return
            self.rover_utc = utc
            self.rover_received = time.monotonic()
        except (ValueError, IndexError):
            return

    def decode_msm(self, payload, message):
        if len(payload) * 8 < 169:
            return "MSM header truncated"

        system = {
            107: "GPS",
            108: "GLONASS",
            109: "Galileo",
            112: "BeiDou",
        }[message // 10]

        epoch_raw = bits(payload, 24, 30)
        satellites = [
            i + 1 for i in range(64) if bits(payload, 73 + i, 1)
        ]
        signals = [
            i + 1 for i in range(32) if bits(payload, 137 + i, 1)
        ]
        count = len(satellites) * len(signals)
        if len(payload) * 8 < 169 + count:
            return "MSM cell mask truncated"

        cells = bits(payload, 169, count) if count else 0
        active_cells = bin(cells).count("1")
        more = bits(payload, 54, 1)

        if system == "GLONASS":
            day = epoch_raw >> 27
            epoch = (epoch_raw & ((1 << 27) - 1)) / 1000
            epoch_text = f"day={day}, epoch={epoch:.3f}s"
            current = day * 86400 + epoch
        else:
            current = epoch_raw / 1000
            epoch_text = f"epoch={current:.3f}s"

        previous = self.epochs.get(message)
        self.epochs[message] = current
        delta = ""
        if previous is not None:
            step = (current - previous + 302400) % 604800 - 302400
            delta = f", epoch_step={step:.3f}s"

        age_text = ""
        if (
            system == "GPS"
            and self.rover_utc is not None
            and time.monotonic() - self.rover_received < 3
        ):
            rover_now = self.rover_utc + time.monotonic() - self.rover_received
            base_utc = (current - GPS_UTC_OFFSET) % 86400
            age = (rover_now - base_utc + 43200) % 86400 - 43200
            age_text = f", approx_GPS_age={age:.1f}s"

        return (
            f"{system}, sats={len(satellites)}, signals={len(signals)}, "
            f"cells={active_cells}, sat_ids={satellites}, signal_ids={signals}, "
            f"{epoch_text}{delta}{age_text}, more={more}"
        )

    def feed(self, data):
        self.buffer.extend(data)
        while self.buffer:
            if self.buffer[0] != 0xD3:
                del self.buffer[0]
                continue
            if len(self.buffer) < 3:
                return
            if self.buffer[1] & 0xFC:
                del self.buffer[0]
                continue

            length = ((self.buffer[1] & 3) << 8) | self.buffer[2]
            size = length + 6
            if len(self.buffer) < size:
                return

            packet = self.buffer[:size]
            if crc24q(packet[:-3]) != int.from_bytes(packet[-3:], "big"):
                self.bad += 1
                print(f"RTCM CRC FAIL: good={self.good}, bad={self.bad}", flush=True)
                del self.buffer[0]
                continue

            del self.buffer[:size]
            self.good += 1
            payload = packet[3:-3]
            if length < 2:
                continue

            message = bits(payload, 0, 12)
            details = ""
            if length >= 3 and message in {
                1005, 1006, 1033, 1074, 1084, 1094, 1124, 1230
            }:
                details = f", station={bits(payload, 12, 12)}"

            if message in {1074, 1084, 1094, 1124}:
                details += f", {self.decode_msm(payload, message)}"
            print(f"RTCM {message}{details}, bytes={size}, CRC OK", flush=True)

async def monitor_nmea(rover, checker):
    print("[+] NMEA monitor started", flush=True)
    buffer = bytearray()
    last_invalid_report = None
    while True:
        data = rover.read(rover.in_waiting or 1)
        # if data:
        #     print("UART RX:", repr(data), flush=True)
        if data:
            buffer.extend(data)
            while b"\n" in buffer:
                line, _, remaining = buffer.partition(b"\n")
                buffer = bytearray(remaining)
                text = line.decode("ascii", errors="replace").strip()
                if text.split(",")[0].endswith("GGA"):
                    try:
                        checker.update_nmea(text)
                        nmea = pynmea2.parse(text, check=True)
                        await run_blocking(post_to_api, nmea, raw_nmea=text)
                    except (pynmea2.ParseError, ValueError, TypeError) as error:
                        now = time.monotonic()
                        if last_invalid_report is None or now - last_invalid_report >= 5:
                            print(f"Invalid GGA skipped (RTCM forwarding continues): {error}", flush=True)
                            last_invalid_report = now
            if len(buffer) > 16384:
                buffer.clear()
        await asyncio.sleep(0.01)

async def bridge(verbose=False):
    device = await scan_base(GNSS_CONFIG["base_address"])

    queue = asyncio.Queue(maxsize=2048)
    disconnected = asyncio.Event()
    overflow = asyncio.Event()
    checker = RTCMChecker()
    loop = asyncio.get_running_loop()

    def enqueue(data):
        try:
            queue.put_nowait((time.monotonic(), data))
        except asyncio.QueueFull:
            overflow.set()

    def receive(_, data):
        loop.call_soon_threadsafe(enqueue, bytes(data))
        if verbose:
            print(data.hex(" "), flush=True)
    print("[+] Opening rover serial...", flush=True)
    with serial.Serial(PORT, BAUD, timeout=0, write_timeout=1) as rover:
        for command in ("UNLOG", "CONFIG SBAS DISABLE", f"GPGGA {GGA_INTERVAL_S:g}"):
            await run_blocking(rover.write, (command + "\r\n").encode())
            await asyncio.sleep(0.1)

        nmea_task = asyncio.create_task(monitor_nmea(rover, checker))
        try:
            async with BleakClient(
                device,
                disconnected_callback=lambda _: loop.call_soon_threadsafe(disconnected.set),
            ) as client:
                print("[+] BLE connected; subscribing to RTCM notifications...", flush=True)
                await client.start_notify(TX_UUID, receive)
                print("[+] Connected. Forwarding RTCM.", flush=True)
                total = 0
                last_report = time.monotonic()

                while not disconnected.is_set():
                    if overflow.is_set():
                        raise RuntimeError("BLE receive queue overflow")
                    if nmea_task.done():
                        await nmea_task

                    try:
                        received_at, data = await asyncio.wait_for(queue.get(), timeout=1)
                    except asyncio.TimeoutError:
                        continue

                    if time.monotonic() - received_at > 2:
                        raise RuntimeError("UART is falling behind")

                    written = await run_blocking(rover.write, data)
                    if written != len(data):
                        raise RuntimeError("Incomplete UART write")

                    total += written
                    if verbose:
                        checker.feed(data)

                    if time.monotonic() - last_report >= 5:
                        if verbose: 
                            print(
                                f"Forwarded {total} bytes, CRC good={checker.good}, "
                                f"bad={checker.bad}, queued={queue.qsize()}",
                                flush=True,
                            )
                        last_report = time.monotonic()
        finally:
            nmea_task.cancel()
            await asyncio.gather(nmea_task, return_exceptions=True)

    raise RuntimeError("BLE disconnected")

async def main(verbose=False):
    while True:
        try:
            await bridge(verbose)
        except Exception as error:
            print(f"{error}. Retrying in 3 seconds.", flush=True)
            await asyncio.sleep(3)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="UM980 rover BLE correction bridge")
    parser.add_argument('--scan', action='store_true', help='Show a 15-second BLE scan without opening the rover or connecting')
    parser.add_argument('--verbose', action='store_true', help='Print RTCM transport and CRC diagnostics')
    args = parser.parse_args()
    try:
        if args.scan:
            asyncio.run(scan_base(GNSS_CONFIG["base_address"], timeout=15, diagnostic=True))
        else:
            asyncio.run(main(verbose=args.verbose))
    except KeyboardInterrupt:
        pass
    except Exception as error:
        parser.exit(1, f"{error}\n")
