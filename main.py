# main.py

import sys
import time
import threading
import queue
from enum import Enum, auto

from src import config
from src.backend_client import BackendClient
from src.bottle_detector import IMX500BottleDetector
from src.conveyor_serial import ArduinoSerial
from src.qr_reader import QRReaderUSB
from src.shared_state import SharedState
from src.ui import PygameUI


# --------------------------------------------------
# Configuration
# --------------------------------------------------

MODEL_PATH = "models/network.rpk"

WEIGHT_CHECK_INTERVAL = 0.05

BOTTLE_CONFIDENCE_THRESHOLD = 0.2

MIN_BOTTLE_WEIGHT = 0.01

BOTTLE_TIMEOUT = 10
VERIFY_DELAY = 1
ERROR_DELAY = 3

REJECT_DELAY = 3               
LIQUID_WEIGHT_THRESHOLD = 0.1 


# --------------------------------------------------
# States
# --------------------------------------------------

class State(Enum):
    WAIT_FOR_QR     = auto()
    WAIT_FOR_BOTTLE = auto()
    MOVE_CONVEYOR   = auto()
    VERIFY_EXIT     = auto()
    ERROR           = auto()
    REJECT_BOTTLE   = auto()


# --------------------------------------------------
# Weight Thread
# --------------------------------------------------

def weight_monitor_task(arduino, stop_event):
    while not stop_event.is_set():
        try:
            weight = arduino.get_weight()
            if weight is not None:
                arduino.current_weight = weight
        except Exception as e:
            print(f"[WEIGHT] Error: {e}")
        time.sleep(WEIGHT_CHECK_INTERVAL)


# --------------------------------------------------
# Helpers
# --------------------------------------------------

def camera_sees_bottle(detector):
    result = detector.get_detection()
    if result and result.get("detected", False):
        confidence = result.get("confidence", 0)
        return (
            confidence >= BOTTLE_CONFIDENCE_THRESHOLD,
            confidence
        )
    return False, 0


# --------------------------------------------------
# Main
# --------------------------------------------------

def main():

    print("\n🚀 Starting Bottle Recycling System\n")

    # ---------------------------------------------
    # Shared state  (UI reads this)
    # ---------------------------------------------

    shared = SharedState()

    # ---------------------------------------------
    # Detector
    # ---------------------------------------------

    detector = IMX500BottleDetector(
        model_path=MODEL_PATH,
        confidence_threshold=BOTTLE_CONFIDENCE_THRESHOLD
    )
    detector.start()

    # ---------------------------------------------
    # Arduino
    # ---------------------------------------------

    arduino = ArduinoSerial(verbose=ArduinoSerial.VERBOSE_INFO)  # TODO: volver a VERBOSE_EVENTS tras validar
    arduino.connect()

    # El firmware no implementa tara por serial ni en boot; el cero lo fija
    # el offset de software a partir del reposo medido. La balanza debe estar
    # vacía en este punto.
    arduino.weight_offset = arduino.measure_zero_offset()
    print(f"\n⚖️  Weight offset: {arduino.weight_offset:.4f} kg\n")

    arduino.reset_detector()   # arrancar con buffers limpios

    # ---------------------------------------------
    # QR Reader
    # ---------------------------------------------

    reader = QRReaderUSB(debug=False)
    if not reader.start():
        raise RuntimeError("QR Reader failed")

    # ---------------------------------------------
    # Backend (validación de usuarios + cola de depósitos)
    # ---------------------------------------------

    backend = BackendClient(
        config.BACKEND_URL,
        config.RVM_ID,
        db_path=config.DEPOSITS_DB,
        request_timeout=(config.HTTP_CONNECT_TIMEOUT, config.HTTP_READ_TIMEOUT),
    )
    backend.start()

    # ---------------------------------------------
    # Weight Thread
    # ---------------------------------------------

    stop_weight_thread = threading.Event()
    weight_thread = threading.Thread(
        target=weight_monitor_task,
        args=(arduino, stop_weight_thread),
        daemon=True
    )
    weight_thread.start()

    # ---------------------------------------------
    # UI
    # ---------------------------------------------

    ui = PygameUI(shared, detector.picam2)
    ui.start()

    # ---------------------------------------------
    # State Machine
    # ---------------------------------------------

    state           = State.WAIT_FOR_QR
    state_start_time = time.time()
    current_user_id = None

    shared.set_state(state.name)

    print("\n" + "=" * 60)
    print("✅ SYSTEM READY")
    print("=" * 60)

    try:

        while True:

            # Keep UI sensor readings fresh on every tick
            bottle_detected, confidence = camera_sees_bottle(detector)
            shared.set_sensor(confidence, arduino.current_weight, bottle_detected)
            shared.set_backend_status(backend.is_online(), backend.pending_count())
            CONVEYOR_TIMEOUT = 15

            # ==================================================
            # WAIT FOR QR
            # ==================================================

            if state == State.WAIT_FOR_QR:

                try:
                    qr_code = reader.get_scanned_qr(timeout=0.1)
                except queue.Empty:
                    time.sleep(0.05)
                    continue

                print(f"\n📱 QR SCANNED: {qr_code}")
                result = backend.validate_user(qr_code)

                if not result["ok"]:
                    reasons = {
                        "invalid_format": "QR inválido (no es un UUID)",
                        "not_found":      "Usuario no encontrado",
                        "inactive":       "Usuario inactivo",
                    }
                    print(f"❌ {reasons.get(result['reason'], result['reason'])}")
                    continue

                if result["offline"]:
                    print("⚠️ Sin conexión — modo degradado (UUID válido aceptado)")

                print(f"✅ Usuario: {result['first_name']}")
                current_user_id = result["user_id"]
                shared.set_user(result["first_name"])

                state = State.WAIT_FOR_BOTTLE
                state_start_time = time.time()
                shared.set_state(state.name)

                print("👀 Waiting for bottle...")

            # ==================================================
            # WAIT FOR BOTTLE
            # ==================================================

            elif state == State.WAIT_FOR_BOTTLE:

                weight_present = arduino.current_weight > MIN_BOTTLE_WEIGHT

                if bottle_detected and weight_present:
                    print(
                        f"🍾 Bottle detected "
                        f"({confidence*100:.1f}%) "
                        f"Weight={arduino.current_weight:.3f}kg"
                    )

                    if arduino.current_weight > LIQUID_WEIGHT_THRESHOLD:
                        # Bottle too heavy → likely has liquid inside
                        print(f"⚠️  Liquid detected ({arduino.current_weight:.3f} kg) — rejecting")
                        arduino.last_event = None
                        shared.set_state("REJECT_BOTTLE")
                        arduino.move_conveyor_m300negative()  # push bottle back to user
                        state = State.REJECT_BOTTLE
                        state_start_time = time.time()
                    else:
                        # Normal accepted bottle
                        print("🏭 Moving conveyor...")
                        arduino.last_event = None
                        arduino.move_conveyor_m300()
                        state = State.MOVE_CONVEYOR
                        state_start_time = time.time()
                        shared.set_state(state.name)
                    continue

                if time.time() - state_start_time > BOTTLE_TIMEOUT:
                    reader.clear_queue()
                    print("⏰ Bottle timeout")
                    arduino.reset_detector()
                    shared.set_user(None)
                    state = State.WAIT_FOR_QR
                    shared.set_state(state.name)

            # ==================================================
            # MOVE CONVEYOR
            # ==================================================
            
            elif state == State.MOVE_CONVEYOR:

                event = arduino.last_event

                if (
                    event is not None and
                    event["event"] == "bottle_removed"
                ):
                    print("📉 Bottle removed event detected")
                    arduino.last_event = None
                    state = State.VERIFY_EXIT
                    state_start_time = time.time()
                    shared.set_state(state.name)

                elif time.time() - state_start_time > CONVEYOR_TIMEOUT:
                    print("⏰ Conveyor timeout — bottle not removed")
                    arduino.last_event = None
                    state = State.ERROR
                    state_start_time = time.time()
                    shared.set_state(state.name)

            # ==================================================
            # VERIFY EXIT
            # ==================================================

            elif state == State.VERIFY_EXIT:

                if time.time() - state_start_time < VERIFY_DELAY:
                    continue

                if not bottle_detected:
                    reader.clear_queue()
                    print("✅ Bottle successfully stored")
                    arduino.reset_detector()
                    backend.enqueue_deposit(current_user_id, bottle_count=1)
                    shared.set_state("SUCCESS")
                    time.sleep(1.5)          # show SUCCESS briefly
                    current_user_id = None
                    shared.set_user(None)
                    state = State.WAIT_FOR_QR
                    shared.set_state(state.name)
                    print("\nWaiting for next QR...\n")

                else:
                    print("❌ ISSUE: bottle stuck")
                    state = State.ERROR
                    state_start_time = time.time()
                    shared.set_state(state.name)
                    
            # ==================================================
            # REJECT BOTTLE  (liquid detected — conveyor reversed)
            # ==================================================

            elif state == State.REJECT_BOTTLE:

                event = arduino.last_event

                # Return to QR when bottle is removed OR timeout expires
                if (
                    event is not None and
                    event["event"] == "bottle_removed"
                ) or (time.time() - state_start_time > REJECT_DELAY):
                    arduino.reset_detector()
                    reader.clear_queue()
                    current_user_id = None
                    shared.set_user(None)
                    state = State.WAIT_FOR_QR
                    state_start_time = time.time()
                    shared.set_state(state.name)
                    print("\n🔄 Rejection complete — waiting for next QR...\n")

            # ==================================================
            # ERROR
            # ==================================================

            elif state == State.ERROR:

                if time.time() - state_start_time > ERROR_DELAY:
                    arduino.reset_detector()
                    current_user_id = None
                    shared.set_user(None)
                    state = State.WAIT_FOR_QR
                    shared.set_state(state.name)
                    print("\nReturning to idle...\n")

            time.sleep(0.05)

    except KeyboardInterrupt:
        print("\n🛑 Shutdown requested")

    finally:
        print("🧹 Cleaning up...")

        stop_weight_thread.set()
        weight_thread.join(timeout=2)

        ui.stop()

        try:
            backend.stop()
        except Exception:
            pass
        try:
            reader.stop()
        except Exception:
            pass
        try:
            detector.stop()
        except Exception:
            pass
        try:
            arduino.close()
        except Exception:
            pass

        print("✅ Shutdown complete")


if __name__ == "__main__":
    main()
