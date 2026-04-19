#!python3
"""
Zoom L6 Device Info — parameter query and display

Performs the full initialization handshake observed in USB captures, then
queries all parameter groups and prints the results.

Requires: mido, python-rtmidi
    pip install mido python-rtmidi
"""

import argparse
import sys
import time

import mido

# ── Zoom SysEx constants ──────────────────────────────────────────────────────
MFR   = 0x52   # Zoom manufacturer ID
DEV   = 0x00   # device ID (broadcast)
MODEL = 0x00   # model ID (L6)

# Universal MIDI
IDENTITY_REQUEST  = [0x7E, 0x00, 0x06, 0x01]

# Zoom commands  (without F0/F7 — mido adds those)
EDITOR_OPEN  = [MFR, DEV, MODEL, 0x2B]
GET_PARAM    = [MFR, DEV, MODEL, 0x46]   # + [group, index]
SET_PARAM    = [MFR, DEV, MODEL, 0x45]   # + [group, index, ...values]
CAPABILITIES = [MFR, DEV, MODEL, 0x45, 0x05, 0x02,
                0x00, 0x00, 0x00, 0x00, 0x00, 0x27, 0x00]
GET_SCENE    = [MFR, DEV, MODEL, 0x67, 0x01]
HEARTBEAT    = [MFR, DEV, MODEL, 0x31, 0x0B]

# ── Parameter groups observed in captures ────────────────────────────────────
#   group 0x00 → 4 params, 2-byte values  (device-level settings)
#   group 0x02 → 4 params, 4-byte values  (channel fader / level data)
PARAM_GROUPS = [
    (0x00, list(range(4))),
    (0x02, list(range(4))),
]


# ── Helpers ───────────────────────────────────────────────────────────────────

def send_sysex(port, data):
    port.send(mido.Message("sysex", data=data))


def wait_for_sysex(port, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = port.poll()
        if msg is not None and msg.type == "sysex":
            return list(msg.data)
        time.sleep(0.005)
    return None


def zoom_cmd(data):
    """Return True if this SysEx response starts with the Zoom header."""
    return len(data) >= 4 and data[:3] == [MFR, DEV, MODEL]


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


# ── Display helpers ───────────────────────────────────────────────────────────

def hexstr(data):
    return " ".join(f"{b:02X}" for b in data)


def print_section(title):
    print(f"\n{'─' * 60}")
    print(f"  {title}")
    print(f"{'─' * 60}")


# ── Protocol steps ────────────────────────────────────────────────────────────

def step_identity(in_port, out_port):
    print_section("1. Identity Request / Reply")
    send_sysex(out_port, IDENTITY_REQUEST)
    resp = wait_for_sysex(in_port, timeout=2.0)
    if resp is None:
        print("  [!] No response — is the Zoom L6 connected?")
        return False

    # Universal Identity Reply: 7E xx 06 02 MFR ...
    if len(resp) >= 5 and resp[0] == 0x7E and resp[2] == 0x06 and resp[3] == 0x02:
        mfr = resp[4]
        family  = resp[5:7] if len(resp) > 6 else []
        member  = resp[7:9] if len(resp) > 8 else []
        fw_raw  = resp[9:]  if len(resp) > 9 else []
        fw = bytes(fw_raw).decode("ascii", errors="replace").rstrip("\x00")
        print(f"  Manufacturer ID : 0x{mfr:02X}"
              f"{' (Zoom)' if mfr == MFR else ' (unexpected)'}")
        print(f"  Family / Member : {hexstr(family)} / {hexstr(member)}")
        print(f"  Firmware        : {fw!r}")
        return mfr == MFR
    else:
        print(f"  [!] Unexpected reply: {hexstr(resp)}")
        return False


def step_editor_open(in_port, out_port):
    print_section("2. Editor Open / Capabilities Blob (0x2B → 0x2A)")
    send_sysex(out_port, EDITOR_OPEN)
    resp = wait_for_sysex(in_port, timeout=2.0)
    if resp is None:
        print("  [!] No response to Editor Open")
        return False

    if zoom_cmd(resp) and resp[3] == 0x2A:
        payload = resp[4:]           # everything after the 0x2A opcode
        subtype = payload[0] if payload else None
        flags   = payload[1:10] if len(payload) >= 10 else []
        sup_ids = []
        # The capabilities blob contains a list of supported parameter IDs
        # starting after the first 10 flag bytes; IDs end before a run of zeros
        i = 10
        while i < len(payload):
            if payload[i] == 0x00 and i + 1 < len(payload) and payload[i + 1] == 0x00:
                break
            sup_ids.append(payload[i])
            i += 1

        print(f"  Subtype  : 0x{subtype:02X}")
        print(f"  Flags    : {hexstr(flags)}")
        print(f"  Supported parameter IDs ({len(sup_ids)}): "
              f"{hexstr(sup_ids)}")
        # Tail (numeric limits / ranges)
        tail = payload[i:]
        if tail:
            print(f"  Tail     : {hexstr(tail)}")
    else:
        print(f"  Raw response: {hexstr(resp)}")

    return True


def step_capabilities_set(in_port, out_port):
    print_section("3. Capability Set (0x45 type=05)")
    send_sysex(out_port, CAPABILITIES)
    resp = wait_for_sysex(in_port, timeout=2.0)
    if resp is None:
        print("  [!] No ACK")
        return
    if zoom_cmd(resp) and resp[3] == 0x00:
        ack_code = resp[4] if len(resp) > 4 else None
        print(f"  ACK code : 0x{ack_code:02X}" if ack_code is not None
              else "  ACK received (no code)")
    else:
        print(f"  Response : {hexstr(resp)}")


def step_get_scene(in_port, out_port):
    print_section("4. Scene / Track Info (0x67)")
    send_sysex(out_port, GET_SCENE)
    resp = wait_for_sysex(in_port, timeout=2.0)
    if resp is None:
        print("  [!] No response")
        return
    if zoom_cmd(resp) and resp[3] == 0x67:
        subtype = resp[4] if len(resp) > 4 else None
        data    = resp[5:] if len(resp) > 5 else []
        print(f"  Subtype  : 0x{subtype:02X}")
        print(f"  Data     : {hexstr(data)}")
        # Try to extract ASCII names (null-terminated or fixed-width)
        raw = bytes(data)
        names = [s for s in raw.split(b"\x00") if s]
        if names and all(b < 128 for s in names for b in s):
            print(f"  Strings  : {[n.decode() for n in names]}")
    else:
        print(f"  Response : {hexstr(resp)}")


def step_get_params(in_port, out_port):
    print_section("5. Parameter Queries (0x46 → 0x45)")
    print(f"  {'Group':>5}  {'Param':>5}  {'Value bytes'}")
    print(f"  {'─'*5}  {'─'*5}  {'─'*30}")

    for group, params in PARAM_GROUPS:
        for param in params:
            cmd = GET_PARAM[3:] + [group, param]  # strip F0 52 00 00
            send_sysex(out_port, [MFR, DEV, MODEL, 0x46, group, param])
            resp = wait_for_sysex(in_port, timeout=1.0)

            if resp is None:
                vals = "(timeout)"
            elif zoom_cmd(resp) and resp[3] == 0x45:
                # Response: 52 00 00 45 GROUP PARAM <values...>
                r_group = resp[4] if len(resp) > 4 else None
                r_param = resp[5] if len(resp) > 5 else None
                raw_vals = resp[6:] if len(resp) > 6 else []
                vals = hexstr(raw_vals)
                if r_group != group or r_param != param:
                    vals += f"  [mismatch: group={r_group:#04x} param={r_param:#04x}]"
            else:
                vals = f"unexpected: {hexstr(resp)}"

            print(f"  0x{group:02X}     0x{param:02X}     {vals}")


def step_heartbeats(in_port, out_port, count=3):
    print_section(f"6. Heartbeat (0x31 0x0B) × {count}")
    ok = 0
    for i in range(count):
        send_sysex(out_port, HEARTBEAT)
        resp = wait_for_sysex(in_port, timeout=0.5)
        if resp and zoom_cmd(resp) and resp[3] == 0x00 and len(resp) > 4 and resp[4] == 0x0B:
            ok += 1
        else:
            ack = hexstr(resp) if resp else "(timeout)"
            print(f"  [{i}] unexpected: {ack}")
        time.sleep(0.1)
    if ok == count:
        print(f"  All {count} heartbeats acknowledged.")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Query and display Zoom L6 parameters via SysEx"
    )
    parser.add_argument("--output-port", "-o")
    parser.add_argument("--input-port",  "-i")
    parser.add_argument("--list-ports",  "-l", action="store_true")
    parser.add_argument(
        "--skip-heartbeat", action="store_true",
        help="Skip the heartbeat step",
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

    out_name = args.output_port or find_zoom_port("output")
    in_name  = args.input_port  or find_zoom_port("input")

    if not out_name:
        print("[!] No Zoom L6 MIDI output port found.")
        print("    Use --output-port to specify one, or --list-ports to see all.")
        sys.exit(1)
    if not in_name:
        print("[!] No Zoom L6 MIDI input port found.")
        print("    Use --input-port to specify one.")
        sys.exit(1)

    print(f"Output port : {out_name}")
    print(f"Input port  : {in_name}")

    try:
        out_port = mido.open_output(out_name)
        in_port  = mido.open_input(in_name)
    except Exception as e:
        print(f"[!] Failed to open MIDI ports: {e}")
        sys.exit(1)

    with out_port, in_port:
        if not step_identity(in_port, out_port):
            sys.exit(1)

        if not step_editor_open(in_port, out_port):
            sys.exit(1)

        step_capabilities_set(in_port, out_port)
        step_get_scene(in_port, out_port)
        step_get_params(in_port, out_port)

        if not args.skip_heartbeat:
            step_heartbeats(in_port, out_port)

    print()


if __name__ == "__main__":
    main()
