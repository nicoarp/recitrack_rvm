# src/shared_state.py

import queue
import threading
import time


class SharedState:
    """
    Thread-safe shared state between the main state machine and the pygame UI.
    The state machine writes, the UI thread reads.
    La UI además empuja eventos táctiles (botones) hacia la máquina de
    estados vía push_ui_event/pop_ui_event.
    """

    def __init__(self):
        self._lock = threading.Lock()

        # State machine
        self._state_name = "WAIT_FOR_QR"
        self._state_start_time = time.time()

        # User
        self._current_user = None

        # Botellas acumuladas en la sesión de depósito en curso
        self._session_bottles = 0

        # Sensor readings
        self._confidence = 0.0
        self._weight = 0.0
        self._bottle_detected = False

        # Last event string for display
        self._last_event = None

        # Backend connection status
        self._backend_online = False
        self._pending_deposits = 0

        # Eventos táctiles UI → máquina de estados ("start_session", …)
        self._ui_events = queue.Queue()

    # --------------------------------------------------
    # Writers (called by state machine thread)
    # --------------------------------------------------

    def set_state(self, state_name: str):
        with self._lock:
            self._state_name = state_name
            self._state_start_time = time.time()

    def set_user(self, username: str | None):
        with self._lock:
            self._current_user = username

    def set_session_bottles(self, count: int):
        with self._lock:
            self._session_bottles = count

    def set_sensor(self, confidence: float, weight: float, bottle_detected: bool):
        with self._lock:
            self._confidence = confidence
            self._weight = weight
            self._bottle_detected = bottle_detected

    def set_last_event(self, event: str | None):
        with self._lock:
            self._last_event = event

    def set_backend_status(self, online: bool, pending: int):
        with self._lock:
            self._backend_online = online
            self._pending_deposits = pending

    # --------------------------------------------------
    # Eventos táctiles (UI empuja, máquina de estados consume)
    # --------------------------------------------------

    def push_ui_event(self, name: str):
        self._ui_events.put(name)

    def pop_ui_event(self) -> str | None:
        try:
            return self._ui_events.get_nowait()
        except queue.Empty:
            return None

    # --------------------------------------------------
    # Readers (called by UI thread)
    # --------------------------------------------------

    def snapshot(self) -> dict:
        """Return a consistent snapshot of all state at once."""
        with self._lock:
            return {
                "state_name": self._state_name,
                "state_elapsed": time.time() - self._state_start_time,
                "current_user": self._current_user,
                "session_bottles": self._session_bottles,
                "confidence": self._confidence,
                "weight": self._weight,
                "bottle_detected": self._bottle_detected,
                "last_event": self._last_event,
                "backend_online": self._backend_online,
                "pending_deposits": self._pending_deposits,
            }
