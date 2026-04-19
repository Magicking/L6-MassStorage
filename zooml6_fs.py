#!python3
"""
Zoom L6 File Transfer Mode Controller

Sends MIDI SysEx commands over USB to activate or deactivate
file transfer (mass storage) mode on the Zoom LiveTrak L6.

Requires: mido, python-rtmidi
    pip install mido python-rtmidi
"""

import argparse
import sys
import time

import mido

# Zoom L6 SysEx constants
ZOOM_MANUFACTURER_ID = 0x52
ZOOM_DEVICE_ID = 0x00
ZOOM_MODEL_ID = 0x00

# SysEx messages (without F0/F7 framing — mido adds those)
IDENTITY_REQUEST = [0x7E, 0x00, 0x06, 0x01]
EDITOR_OPEN = [ZOOM_MANUFACTURER_ID, ZOOM_DEVICE_ID, ZOOM_MODEL_ID, 0x2B]
ACTIVATE_FS = [ZOOM_MANUFACTURER_ID, ZOOM_DEVICE_ID, ZOOM_MODEL_ID, 0x31, 0x09, 0x01]
DEACTIVATE_FS = [ZOOM_MANUFACTURER_ID, ZOOM_DEVICE_ID, ZOOM_MODEL_ID, 0x31, 0x09, 0x00]
HEARTBEAT = [ZOOM_MANUFACTURER_ID, ZOOM_DEVICE_ID, ZOOM_MODEL_ID, 0x31, 0x0B]


def find_zoom_port(direction="output"):
    """Find a Zoom L6 MIDI port by name, preferring the editor port."""
    ports = mido.get_output_names() if direction == "output" else mido.get_input_names()

    candidates = [p for p in ports if any(k in p.lower() for k in ("zoom", "l-6", "l6", "livetrak"))]
    if not candidates:
        return None

    # Prefer the dedicated editor port when available
    for p in candidates:
        if "editor" in p.lower():
            return p
    return candidates[0]


def send_sysex(port, data):
    """Send a SysEx message."""
    msg = mido.Message("sysex", data=data)
    port.send(msg)


def wait_for_sysex(port, timeout=2.0):
    """Wait for a SysEx response, return its data or None on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = port.poll()
        if msg is not None and msg.type == "sysex":
            return msg.data
        time.sleep(0.01)
    return None


def check_identity(in_port, out_port):
    """Send Identity Request and verify Zoom L6 responds."""
    send_sysex(out_port, IDENTITY_REQUEST)
    resp = wait_for_sysex(in_port, timeout=2.0)
    if resp is None:
        return False

    # Expected: 7E 00 06 02 52 72 00 0B 00 31 2E 31 30
    if len(resp) >= 5 and resp[0] == 0x7E and resp[2] == 0x06 and resp[3] == 0x02 and resp[4] == ZOOM_MANUFACTURER_ID:
        model = bytes(resp[5:9]) if len(resp) >= 9 else b""
        fw = bytes(resp[10:]) if len(resp) >= 11 else b""
        print(f"  Manufacturer: Zoom (0x{ZOOM_MANUFACTURER_ID:02X})")
        print(f"  Model bytes:  {model.hex(' ')}")
        print(f"  Firmware:     {fw.decode('ascii', errors='replace')}")
        return True
    return False


def initialize(in_port, out_port):
    """Run the editor initialization handshake."""
    print("[*] Sending Identity Request...")
    if not check_identity(in_port, out_port):
        print("[!] No valid Identity Reply from Zoom L6")
        return False

    print("[*] Sending Editor Open...")
    send_sysex(out_port, EDITOR_OPEN)
    resp = wait_for_sysex(in_port, timeout=2.0)
    if resp is not None:
        print(f"  Response: {bytes(resp).hex(' ')}")

    return True


def main():
    parser = argparse.ArgumentParser(
        description="Activate/deactivate file transfer mode on Zoom L6"
    )
    parser.add_argument(
        "action",
        nargs="?",
        choices=["activate", "deactivate", "status"],
        help="activate or deactivate file storage mode, or show status",
    )
    parser.add_argument(
        "--output-port", "-o",
        help="MIDI output port name (auto-detected if omitted)",
    )
    parser.add_argument(
        "--input-port", "-i",
        help="MIDI input port name (auto-detected if omitted)",
    )
    parser.add_argument(
        "--list-ports", "-l",
        action="store_true",
        help="List available MIDI ports and exit",
    )
    args = parser.parse_args()

    if args.list_ports:
        print("Output ports:")
        for p in mido.get_output_names():
            print(f"  {p}")
        print("Input ports:")
        for p in mido.get_input_names():
            print(f"  {p}")
        return

    if not args.action:
        parser.error("action is required (activate, deactivate, or status)")

    # Find ports
    out_name = args.output_port or find_zoom_port("output")
    in_name = args.input_port or find_zoom_port("input")

    if not out_name:
        print("[!] Could not find Zoom L6 MIDI output port.")
        print("    Available output ports:")
        for p in mido.get_output_names():
            print(f"      {p}")
        print("    Use --output-port to specify manually.")
        sys.exit(1)

    if not in_name:
        print("[!] Could not find Zoom L6 MIDI input port.")
        print("    Available input ports:")
        for p in mido.get_input_names():
            print(f"      {p}")
        print("    Use --input-port to specify manually.")
        sys.exit(1)

    print(f"[*] Using output: {out_name}")
    print(f"[*] Using input:  {in_name}")

    try:
        out_port = mido.open_output(out_name)
        in_port = mido.open_input(in_name)
    except Exception as e:
        print(f"[!] Failed to open MIDI ports: {e}")
        sys.exit(1)

    with out_port, in_port:
        if not initialize(in_port, out_port):
            sys.exit(1)

        if args.action == "status":
            print("[*] Device identified successfully (see above).")
            return

        if args.action == "activate":
            print("[*] Activating file transfer mode...")
            send_sysex(out_port, ACTIVATE_FS)
        else:
            print("[*] Deactivating file transfer mode...")
            send_sysex(out_port, DEACTIVATE_FS)

        # Wait briefly for ACK before the device disconnects
        resp = wait_for_sysex(in_port, timeout=1.0)
        if resp is not None and len(resp) >= 2 and resp[-1] == 0x09:
            print("[+] ACK received. Device will now re-enumerate on USB.")
        else:
            print("[?] No ACK received (device may have already disconnected).")

        if args.action == "activate":
            print("[+] Zoom L6 should now appear as a mass storage device.")
        else:
            print("[+] Zoom L6 should now return to audio-only mode.")


if __name__ == "__main__":
    main()
