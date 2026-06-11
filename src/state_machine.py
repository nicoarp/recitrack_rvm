# src/state_machine.py

from enum import Enum, auto
import time
import queue


class State(Enum):
    WAIT_FOR_QR = auto()
    VERIFY_BOTTLE = auto()
    MOVE_CONVEYOR = auto()
    VERIFY_STORAGE = auto()
    ERROR = auto()


class BottleStateMachine:

    BOTTLE_TIMEOUT = 5.0
    CONVEYOR_WAIT_TIME = 2.0
    ERROR_TIMEOUT = 3.0

    def __init__(self, detector, arduino, qr_reader, validate_qr_fn):
        self.detector = detector
        self.arduino = arduino
        self.qr_reader = qr_reader
        self.validate_qr = validate_qr_fn

        self.state = State.WAIT_FOR_QR
        self.state_start_time = time.time()

        self.current_qr = None
        self.command_sent = False

    def elapsed(self):
        return time.time() - self.state_start_time

    def change_state(self, new_state):
        print(f"\nSTATE -> {new_state.name}")
        self.state = new_state
        self.state_start_time = time.time()

    def update(self):

        if self.state == State.WAIT_FOR_QR:
            self._wait_for_qr()

        elif self.state == State.VERIFY_BOTTLE:
            self._verify_bottle()

        elif self.state == State.MOVE_CONVEYOR:
            self._move_conveyor()

        elif self.state == State.VERIFY_STORAGE:
            self._verify_storage()

        elif self.state == State.ERROR:
            self._error_state()

    def _wait_for_qr(self):

        try:
            qr = self.qr_reader.get_scanned_qr_nowait()
        except queue.Empty:
            return

        valid, msg = self.validate_qr(qr)

        if not valid:
            print(f"❌ {msg}")
            return

        print(f"✅ {msg}")
        # discard any additional scans
        self.qr_reader.clear_queue()
        self.current_qr = qr
        self.change_state(State.VERIFY_BOTTLE)

    def _verify_bottle(self):

        result = self.detector.get_detection()

        if result and result.get("detected", False):

            print(
                f"🍾 Bottle detected | "
                f"Weight={self.arduino.current_weight:.3f}kg"
            )

            self.change_state(State.MOVE_CONVEYOR)
            return

        if self.elapsed() > self.BOTTLE_TIMEOUT:
            print("⏰ No bottle detected")
            self.qr_reader.clear_queue()
            self.current_qr = None
            self.change_state(State.WAIT_FOR_QR)

    def _move_conveyor(self):

        if not self.command_sent:
            print("🏭 Moving conveyor")
            self.arduino.move_conveyor_m300()
            self.command_sent = True
            return

        if self.elapsed() > self.CONVEYOR_WAIT_TIME:
            self.command_sent = False
            self.change_state(State.VERIFY_STORAGE)

    def _verify_storage(self):

        result = self.detector.get_detection()

        bottle_visible = (
            result is not None and result.get("detected", False)
        )

        weight_ok = self.arduino.current_weight < 0.03

        if not bottle_visible and weight_ok:
            print("✅ Bottle successfully stored")
            self.qr_reader.clear_queue()
            self.current_qr = None
            self.change_state(State.WAIT_FOR_QR)
            return

        print("❌ ISSUE: bottle stuck")
        self.change_state(State.ERROR)

    def _error_state(self):

        if self.elapsed() > self.ERROR_TIMEOUT:
            self.current_qr = None
            self.change_state(State.WAIT_FOR_QR)
