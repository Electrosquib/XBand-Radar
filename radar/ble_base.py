"""BLE base discovery with explicit identity selection and scan diagnostics."""
import asyncio

SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"


def matches_base(device, advertisement, address=""):
    if address:
        return device.address.lower() == address.lower()
    return SERVICE_UUID in [uuid.lower() for uuid in (advertisement.service_uuids or [])]


async def scan_base(address="", timeout=30, diagnostic=False, scanner_class=None):
    if scanner_class is None:
        from bleak import BleakScanner
        scanner_class = BleakScanner
    seen, signatures = {}, set()
    found = []
    ready = asyncio.Event()

    def received(device, advertisement):
        uuids = tuple(uuid.lower() for uuid in (advertisement.service_uuids or []))
        name = advertisement.local_name or device.name or '(unnamed)'
        signature = (device.address, name, uuids)
        seen[device.address.lower()] = (device, advertisement)
        if diagnostic and signature not in signatures:
            signatures.add(signature)
            print(f"[SCAN] {device.address} {name}; RSSI={advertisement.rssi}; UUIDs={','.join(uuids) or '(none)'}", flush=True)
        if not found and matches_base(device, advertisement, address):
            found.append(device)
            ready.set()

    print(f"[+] Scanning for base {address or '(Nordic UART service)'} for {timeout:g}s...", flush=True)
    async with scanner_class(detection_callback=received, scanning_mode="active"):
        if diagnostic:
            await asyncio.sleep(timeout)
        else:
            try:
                await asyncio.wait_for(ready.wait(), timeout)
            except asyncio.TimeoutError:
                pass
    if found:
        print(f"[+] Base discovered: {found[0].address} {found[0].name or '(unnamed)'}", flush=True)
        return found[0]
    nus_count = sum(matches_base(device, adv) for device, adv in seen.values())
    raise RuntimeError(f"Base not found: saw {len(seen)} BLE devices, {nus_count} advertising Nordic UART; "
                       f"target={address or SERVICE_UUID}. Check base power/advertising and phone connections")
