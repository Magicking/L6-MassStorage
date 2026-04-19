# Zoom LiveTrak L6 — USB File Transfer Mode: Protocol Specification

> Derived by reverse-engineering USB packet captures (`deactivateFS.pcapng`,
> `activatedeactivateFS-small.pcapng`, `activatedeactivate.pcapng`) of the
> Zoom LiveTrak L6 USB audio/MIDI interface.

---

## 1. Overview

The Zoom LiveTrak L6 exposes a **file transfer (mass storage) mode** that can be
toggled at runtime without physically unplugging the device.  Switching is done
by sending a Zoom-proprietary MIDI System Exclusive (SysEx) command over the
device's USB-MIDI interface.  On activation, the device re-enumerates on the USB
bus with a different Product ID and presents as a standard USB Mass Storage device
(BBB / SCSI Transparent Command Set).  Deactivation reverses the process.

---

## 2. USB Device Identifiers

| Mode | VID | PID | Description |
|------|-----|-----|-------------|
| Audio / MIDI | `0x1686` | `0x089e` | Normal operating mode |
| File Transfer (mass storage) | `0x1686` | `0x088e` | SD card visible as USB drive |

Both modes share the same Vendor ID (`0x1686`, ZOOM Corporation).

---

## 3. USB Interface and Endpoint Map

### 3.1 Audio / MIDI mode (`PID 0x089e`)

The USB-MIDI interface uses bulk endpoints:

| Direction | Endpoint address | Use |
|-----------|-----------------|-----|
| OUT (host→device) | `0x03` | MIDI data to device |
| IN  (device→host) | `0x84` | MIDI data from device |

### 3.2 File Transfer mode (`PID 0x088e`)

The device retains the USB-MIDI interface alongside the new mass storage interface.

| Direction | Endpoint address | Use |
|-----------|-----------------|-----|
| OUT (host→device) | `0x03` | MIDI data to device |
| IN  (device→host) | `0x84` | MIDI data from device |
| OUT (host→device) | `0x06` | Mass Storage CBW (SCSI commands) |
| IN  (device→host) | `0x85` | Mass Storage CSW + data |

The MIDI interface remains fully functional while in file transfer mode; this is
how the deactivation command is sent without physically reconnecting the device.

---

## 4. SysEx Message Format

All Zoom-proprietary messages follow this envelope:

```
F0  52  DD  MM  <command bytes>  F7
│   │   │   │                    └── End of SysEx
│   │   │   └── Model ID (always 0x00 for L6)
│   │   └────── Device ID (always 0x00 — broadcast)
│   └────────── Zoom Manufacturer ID
└────────────── Start of SysEx
```

USB-MIDI framing wraps the raw SysEx in 4-byte USB-MIDI Event Packets (Code
Index Numbers 0x4–0x7) as defined by the USB MIDI Class specification.

---

## 5. Message Reference

### 5.1 Universal MIDI: Identity Request / Reply

**Request (host → device)**
```
F0 7E 00 06 01 F7
```

**Reply (device → host)**
```
F0 7E 00 06 02 52 72 00 0B 00 31 2E 31 30 F7
```

| Field | Value | Meaning |
|-------|-------|---------|
| `7E` | — | Universal Non-Real Time |
| `00` | — | Device ID (all) |
| `06 02` | — | General Info: Identity Reply |
| `52` | 0x52 | Manufacturer: Zoom Corporation |
| `72 00` | — | Manufacturer family code |
| `0B 00` | — | Model number (LiveTrak L6) |
| `31 2E 31 30` | ASCII | Firmware version: `1.10` |

### 5.2 Editor Open

Sent by the host to announce that an editor session is starting.

**Request (host → device)**
```
F0 52 00 00 2B F7
```

**Response (device → host)**
```
F0 52 00 00 2A 03 <capabilities blob> F7
```

The capabilities blob encodes supported parameter IDs and device state (≈120 bytes).

### 5.3 Heartbeat / Keep-alive

The host sends a heartbeat at roughly 100 ms intervals while the editor session
is open.  The device echoes an acknowledgement.

**Host → device**
```
F0 52 00 00 31 0B F7
```

**Device → host (ACK)**
```
F0 52 00 00 00 0B F7
```

### 5.4 File Transfer Mode Control *(primary feature)*

**Activate file transfer mode (host → device)**
```
F0 52 00 00 31 09 01 F7
                    ^^
                    01 = enable
```

**Deactivate file transfer mode (host → device)**
```
F0 52 00 00 31 09 00 F7
                    ^^
                    00 = disable
```

**Acknowledgement (device → host)**
```
F0 52 00 00 00 09 F7
```

The ACK is sent immediately before the device disconnects from USB to
re-enumerate.  In some cases the host does not receive it because the
disconnect races with the ACK delivery; this is normal.

---

## 6. Activation Procedure

### 6.1 Minimal (as implemented by `zooml6_fs.py`)

```
Host                              Zoom L6 (PID 0x089e, EP 0x03/0x84)
 │                                          │
 │── F0 7E 00 06 01 F7 ──────────────────►  │  Identity Request
 │◄─ F0 7E 00 06 02 52 72 00 0B 00 …  F7 ── │  Identity Reply (verify 0x52 = Zoom)
 │                                          │
 │── F0 52 00 00 2B F7 ─────────────────►   │  Editor Open
 │◄─ F0 52 00 00 2A 03 … F7 ────────────── │  Editor Open ACK
 │                                          │
 │── F0 52 00 00 31 09 01 F7 ────────────►  │  ACTIVATE file transfer
 │◄─ F0 52 00 00 00 09 F7 ───────────────── │  ACK (may not arrive)
 │                                          │
 │                           ← USB disconnect + re-enumerate as PID 0x088e →
```

### 6.2 Full (as observed in captures)

Before sending the activate command, the real Zoom editor:

1. Sends the Identity Request and verifies the reply.
2. Sends Editor Open and processes the capabilities blob.
3. Queries device parameters with commands `0x45`, `0x67`, and `0x46`.
4. Sends a device state sync message (`F0 52 00 00 31 00 …`).
5. Sends heartbeats (`F0 52 00 00 31 0B F7`) at ≈100 ms intervals for several
   seconds while the user interacts with the UI.
6. Sends the `ACTIVATE_FS` command when the user triggers file transfer mode.

Steps 3–5 are not required to activate file transfer; the device responds
correctly to the activate command immediately after Editor Open.

---

## 7. Deactivation Procedure

While in file transfer mode (`PID 0x088e`), the device still exposes its USB-MIDI
interface (endpoints `0x03` / `0x84`).  Deactivation therefore follows the
same pattern as activation:

```
Host                              Zoom L6 (PID 0x088e, EP 0x03/0x84)
 │                                          │
 │── F0 7E 00 06 01 F7 ──────────────────►  │  Identity Request
 │◄─ F0 7E 00 06 02 52 72 00 0B 00 …  F7 ── │  Identity Reply
 │                                          │
 │── F0 52 00 00 2B F7 ─────────────────►   │  Editor Open
 │◄─ F0 52 00 00 2A 03 … F7 ────────────── │  Editor Open ACK
 │                                          │
 │── F0 52 00 00 31 09 00 F7 ────────────►  │  DEACTIVATE file transfer
 │◄─ F0 52 00 00 00 09 F7 ───────────────── │  ACK (may not arrive)
 │                                          │
 │                           ← USB disconnect + re-enumerate as PID 0x089e →
```

---

## 8. Reference Implementation

`zooml6_fs.py` (in this directory) implements the minimal procedure using the
`mido` + `python-rtmidi` stack.  The script:

* Auto-detects the Zoom L6 MIDI port by name.
* Runs the Identity Request → Editor Open handshake.
* Sends the activate or deactivate SysEx.
* Waits up to 1 s for the ACK.

```
# Activate
python3 zooml6_fs.py activate

# Deactivate
python3 zooml6_fs.py deactivate

# Show identity info only
python3 zooml6_fs.py status
```

---

## 9. Capture File Index

| File | Device states captured | Notes |
|------|------------------------|-------|
| `deactivateFS.pcapng` | audio (3.6) → FS (3.7) → audio (3.8) | Full init + activate + deactivate |
| `activatedeactivateFS-small.pcapng` | FS→audio toggle starting mid-session (3.12→3.13→3.14) | Shorter; fewer heartbeats |
| `activatedeactivate.pcapng` | audio (3.5) → FS (3.6) → audio (3.7) | Longest; many heartbeats before activate |

All captures were taken on USB bus 3 (`usbmon3`).  Device address numbers
differ across captures because they depend on USB enumeration order at the time
of capture.

---

## 10. SysEx Byte-Level Quick Reference

```
Identity Request      F0 7E 00 06 01 F7
Identity Reply        F0 7E 00 06 02 52 72 00 0B 00 31 2E 31 30 F7

Editor Open (req)     F0 52 00 00 2B F7
Editor Open (ack)     F0 52 00 00 2A 03 … F7   (variable length)

Heartbeat (req)       F0 52 00 00 31 0B F7
Heartbeat (ack)       F0 52 00 00 00 0B F7

Activate FS (req)     F0 52 00 00 31 09 01 F7
Deactivate FS (req)   F0 52 00 00 31 09 00 F7
FS toggle (ack)       F0 52 00 00 00 09 F7
```
