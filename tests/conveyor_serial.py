#!/usr/bin/env python3
import sys
import time
import serial
from serial.tools import list_ports

BAUDRATE = 115200
TIMEOUT = 0.2

KEYWORDS = [
    "arduino",
    "ch340",
    "cp210",
    "ft232",
    "usb serial",
    "ttyacm",
    "ttyusb",
]

def score_port(port):
    text = " ".join([
        str(port.device or ""),
        str(port.description or ""),
        str(port.manufacturer or ""),
        str(port.product or ""),
        str(port.hwid or ""),
    ]).lower()

    score = 0
    for kw in KEYWORDS:
        if kw in text:
            score += 1

    if "arduino" in text:
        score += 3
    if "ttyacm" in text:
        score += 2
    if "ttyusb" in text:
        score += 1

    return score

def list_candidate_ports():
    ports = list(list_ports.comports())
    ranked = sorted(ports, key=score_port, reverse=True)
    return ranked

def choose_port():
    ports = list_candidate_ports()
    if not ports:
        raise RuntimeError("No serial ports found.")

    print("\nDetected serial ports:")
    for i, p in enumerate(ports):
        print(f"[{i}] {p.device} | {p.description} | {p.manufacturer}")

    best = ports[0]
    if score_port(best) > 0:
        print(f"\nAuto-selected: {best.device}")
        use = input("Press Enter to use it, or type another index: ").strip()
        if use == "":
            return best.device
        if use.isdigit() and int(use) < len(ports):
            return ports[int(use)].device
    else:
        sel = input("\nNo obvious Arduino found. Select port index: ").strip()
        if sel.isdigit() and int(sel) < len(ports):
            return ports[int(sel)].device

    raise RuntimeError("Invalid port selection.")

def open_serial(port_name):
    ser = serial.Serial(port_name, BAUDRATE, timeout=TIMEOUT)
    time.sleep(2.0)
    ser.reset_input_buffer()
    return ser

def print_help():
    print("\nCommands you can type:")
    print("  z        -> zero cumulative position")
    print("  stop     -> stop servo")
    print("  g10      -> go to absolute 10 mm")
    print("  m-5      -> move relative -5 mm")
    print("  kp3.5    -> set Kp to 3.5")
    print("  ports    -> rescan serial ports")
    print("  reconnect-> reopen current port")
    print("  quit     -> exit\n")

def main():
    try:
        port_name = choose_port()
        ser = open_serial(port_name)
        print(f"\nConnected to {port_name} @ {BAUDRATE}")
        print_help()

        while True:
            while ser.in_waiting:
                line = ser.readline().decode(errors="ignore").strip()
                if line:
                    print(f"[ARDUINO] {line}")

            cmd = input("> ").strip()

            if not cmd:
                continue

            if cmd.lower() in ("quit", "exit"):
                break

            if cmd.lower() == "help":
                print_help()
                continue

            if cmd.lower() == "ports":
                for i, p in enumerate(list_candidate_ports()):
                    print(f"[{i}] {p.device} | {p.description} | {p.manufacturer}")
                continue

            if cmd.lower() == "reconnect":
                ser.close()
                ser = open_serial(port_name)
                print(f"Reconnected to {port_name}")
                continue

            ser.write((cmd + "\n").encode("utf-8"))
            ser.flush()
            time.sleep(0.05)

            t0 = time.time()
            while time.time() - t0 < 0.5:
                while ser.in_waiting:
                    line = ser.readline().decode(errors="ignore").strip()
                    if line:
                        print(f"[ARDUINO] {line}")
                time.sleep(0.01)

    except KeyboardInterrupt:
        print("\nExiting.")
    except Exception as e:
        print(f"\nError: {e}")
        sys.exit(1)
    finally:
        try:
            ser.close()
        except:
            pass

if __name__ == "__main__":
    main()