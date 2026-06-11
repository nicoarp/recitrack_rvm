# src/conveyor_serial.py

import time
import serial
import collections
from statistics import mean
from serial.tools import list_ports


class ArduinoSerial:
    BAUDRATE = 115200
    TIMEOUT = 0.2

    KEYWORDS = [
        "arduino", "ch340", "cp210", "ft232", "usb serial", "ttyacm", "ttyusb",
    ]

    # ----------------------------
    # Verbosity levels
    # ----------------------------
    VERBOSE_SILENT = 0   # no logs
    VERBOSE_EVENTS = 1   # only bottle events
    VERBOSE_INFO = 2     # connection/info logs + events
    VERBOSE_DEBUG = 3    # full debug output

    # ----------------------------
    # Signal / filter configuration
    # ----------------------------
    WEIGHT_BUFFER_SIZE = 16
    SMOOTHING_WINDOW = 3

    MAX_REASONABLE_RAW = 2.0

    MIN_SAVE_WEIGHT = 0.0
    MAX_SAVE_WEIGHT = 1.0

    # Stable-state detector
    EVENT_THRESHOLD = 0.008      # 8 grams
    MIN_EVENT_GAP = 0.50         # seconds

    SEGMENT_SAMPLES = 6          # stable samples required
    STABLE_STD_MAX = 0.003       # max spread within stable region

    def __init__(self, baudrate=115200, timeout=0.2, verbose=VERBOSE_EVENTS):
        self.baudrate = baudrate
        self.timeout = timeout
        self.verbose = verbose

        self.ser = None
        self.port_name = None

        self.weight_offset = 0.00

        self.raw_weight_buffer = collections.deque(maxlen=self.SMOOTHING_WINDOW)
        self.weight_buffer = collections.deque(maxlen=self.WEIGHT_BUFFER_SIZE)

        self.on_bottle_placed = None
        self.on_bottle_dropped = None

        # Stable-state detector
        self._stable_level = None
        self._last_event_time = 0.0
        
        self.current_weight = 0.0
        self.bottle_present = False
        self.last_event = None

    # ----------------------------
    # Logging helpers
    # ----------------------------

    def _log(self, message, level=VERBOSE_INFO):
        if self.verbose >= level:
            print(message)

    def _log_event(self, event_name, weight):
        if self.verbose >= self.VERBOSE_EVENTS:
            print(f"\n{event_name}")
            print(f"⚖️  Weight: {weight:.3f} kg")

    def set_verbose(self, verbose):
        self.verbose = verbose

    # ----------------------------
    # Serial connection methods
    # ----------------------------

    def score_port(self, port):
        text = " ".join([
            str(port.device or ""),
            str(port.description or ""),
            str(port.manufacturer or ""),
            str(port.product or ""),
            str(port.hwid or ""),
        ]).lower()

        score = 0
        for kw in self.KEYWORDS:
            if kw in text:
                score += 1
        if "arduino" in text:
            score += 3
        if "ttyacm" in text:
            score += 2
        if "ttyusb" in text:
            score += 1
        return score

    def list_candidate_ports(self):
        ports = list(list_ports.comports())
        return sorted(ports, key=self.score_port, reverse=True)

    def auto_choose_port(self):
        ports = self.list_candidate_ports()
        if not ports:
            raise RuntimeError("No serial ports found.")

        self._log("\nDetected serial ports:", self.VERBOSE_INFO)
        for i, p in enumerate(ports):
            self._log(f"[{i}] {p.device} | {p.description}", self.VERBOSE_INFO)

        best = ports[0]
        self._log(f"\nAuto-selected: {best.device}", self.VERBOSE_INFO)
        return best.device

    def connect(self):
        if self.ser and self.ser.is_open:
            self._log(f"Already connected to {self.port_name}", self.VERBOSE_INFO)
            return True

        self.port_name = self.auto_choose_port()
        self.ser = serial.Serial(self.port_name, self.baudrate, timeout=self.timeout)
        time.sleep(2.0)
        self.ser.reset_input_buffer()
        self._log(f"Connected to {self.port_name} @ {self.baudrate}", self.VERBOSE_INFO)
        return True

    def reconnect(self):
        self.close()
        return self.connect()

    def close(self):
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
            finally:
                self.ser = None

    def is_connected(self):
        return self.ser is not None and self.ser.is_open

    def send_command(self, cmd):
        if not self.is_connected():
            raise RuntimeError("Serial port is not connected.")
        self.ser.write((cmd + "\n").encode("utf-8"))
        self.ser.flush()

    def read_line(self):
        if not self.is_connected():
            raise RuntimeError("Serial port is not connected.")

        if self.ser.in_waiting:
            line = self.ser.readline().decode(errors="ignore").strip()
            if line:
                return line
        return None

    def read_available_lines(self):
        if not self.is_connected():
            raise RuntimeError("Serial port is not connected.")

        lines = []
        while self.ser.in_waiting:
            line = self.ser.readline().decode(errors="ignore").strip()
            if line:
                lines.append(line)
        return lines

    def send_command_and_collect(self, cmd, wait_time=0.5):
        self.send_command(cmd)
        time.sleep(0.05)

        lines = []
        t0 = time.time()
        while time.time() - t0 < wait_time:
            lines.extend(self.read_available_lines())
            time.sleep(0.01)
        return lines

    # ----------------------------
    # Helpers
    # ----------------------------

    def move_conveyor_m300(self):
        self._log("🏭 Sending command: m300", self.VERBOSE_INFO)
        self.send_command("m300")
        
    def move_conveyor_m300negative(self):
        self._log("🏭 Sending command: m-300", self.VERBOSE_INFO)
        self.send_command("m-300")

    def send_tare(self):
        self._log("🎯 Sending Tare (Zero) command...", self.VERBOSE_INFO)
        self.send_command("t")

    def set_offset(self, offset_kg):
        self.weight_offset = offset_kg
        self._log(f"⚙️ Software offset set to: {offset_kg:.3f} kg", self.VERBOSE_INFO)

    def _parse_weight_line(self, line):
        if not line or "kg" not in line:
            return None

        try:
            parts = line.split()
            if len(parts) < 2:
                return None

            raw_weight = float(parts[-2])

            if raw_weight < 0 or raw_weight > self.MAX_REASONABLE_RAW:
                return None

            corrected_weight = raw_weight - self.weight_offset
            if corrected_weight < 0:
                corrected_weight = 0.0

            return corrected_weight

        except (ValueError, IndexError):
            return None

    def _smooth_weight(self, corrected_weight):
        self.raw_weight_buffer.append(corrected_weight)
        return mean(self.raw_weight_buffer)

    def _segment_is_stable(self, segment):
        if len(segment) < 2:
            return False
        return (max(segment) - min(segment)) <= self.STABLE_STD_MAX

    # ----------------------------
    # Event detection
    # ----------------------------

    def _detect_signal_event(self):
        n = self.SEGMENT_SAMPLES

        if len(self.weight_buffer) < n:
            return None

        now = time.time()

        if (now - self._last_event_time) < self.MIN_EVENT_GAP:
            return None

        window = list(self.weight_buffer)[-n:]
        current_range = max(window) - min(window)

        if self.verbose >= self.VERBOSE_DEBUG:
            print("\n========================")
            print("STABLE DETECTOR")
            print("========================")
            print(f"WINDOW: {[round(v, 3) for v in window]}")
            print(f"RANGE : {current_range:.4f}")

        if current_range > self.STABLE_STD_MAX:
            if self.verbose >= self.VERBOSE_DEBUG:
                print("STATE : UNSTABLE")
            return None

        current_level = mean(window)

        if self.verbose >= self.VERBOSE_DEBUG:
            print(f"LEVEL : {current_level:.4f}")

        # First stable plateau
        if self._stable_level is None:

            self._stable_level = current_level

            if self.verbose >= self.VERBOSE_DEBUG:
                print(f"INIT LEVEL -> {current_level:.4f}")

            return None

        delta = current_level - self._stable_level

        if self.verbose >= self.VERBOSE_DEBUG:
            print(
                f"PREV={self._stable_level:.4f} "
                f"CURR={current_level:.4f} "
                f"DELTA={delta:.4f}"
            )

        if abs(delta) < self.EVENT_THRESHOLD:
            return None

        previous_level = self._stable_level

        self._stable_level = current_level
        self._last_event_time = now

        bottle_weight = abs(delta)

        # ---------------------------------
        # Bottle placed
        # ---------------------------------

        if delta > 0:

            event = {
                "event": "bottle_placed",
                "delta_weight": bottle_weight,
                "from_weight": previous_level,
                "to_weight": current_level,
                "timestamp": now,
            }

            self.last_event = event

            self._log_event("📈 BOTTLE PLACED", bottle_weight)

            if self.on_bottle_placed:
                self.on_bottle_placed(bottle_weight)

            return event

        # ---------------------------------
        # Bottle removed
        # ---------------------------------

        event = {
            "event": "bottle_removed",
            "delta_weight": bottle_weight,
            "from_weight": previous_level,
            "to_weight": current_level,
            "timestamp": now,
        }

        self.last_event = event

        self._log_event("📉 BOTTLE REMOVED", bottle_weight)

        if self.on_bottle_dropped:
            self.on_bottle_dropped(bottle_weight)

        return event

    # ----------------------------
    # Public API
    # ----------------------------

    def get_weight(self):
        raw_data = self.read_available_lines()

        if not raw_data:
            return None

        last_line = raw_data[-1]
        corrected_weight = self._parse_weight_line(last_line)

        if corrected_weight is None:
            return None

        if self.MIN_SAVE_WEIGHT <= corrected_weight <= self.MAX_SAVE_WEIGHT:
            smooth_weight = self._smooth_weight(corrected_weight)
            self.weight_buffer.append(smooth_weight)

            if self.verbose >= self.VERBOSE_DEBUG:
                print(
                    f"BUFFER({len(self.weight_buffer)}): "
                    f"{[round(v, 3) for v in self.weight_buffer]}"
                )

            self._detect_signal_event()
            self.current_weight = smooth_weight
            self.bottle_present = smooth_weight > 0.03
            return smooth_weight

        return None


if __name__ == "__main__":
    arduino = ArduinoSerial(verbose=ArduinoSerial.VERBOSE_EVENTS)

    try:
        arduino.connect()

        while True:
            arduino.get_weight()
            time.sleep(0.02)

    except KeyboardInterrupt:
        print("\nExiting...")
    finally:
        arduino.close()