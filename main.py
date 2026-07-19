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

# Timeout de inactividad de la sesión: sin botellas ni toque de
# "FINALIZAR" durante este tiempo, la sesión se cierra sola y se envía
# lo acumulado (RVM.md §3b).
SESSION_TIMEOUT = 30

# Sin escanear el QR tras tocar "INICIAR SESIÓN" → volver al reposo
QR_WAIT_TIMEOUT = 30
VERIFY_DELAY = 1
ERROR_DELAY = 3

REJECT_DELAY = 3               
LIQUID_WEIGHT_THRESHOLD = 0.1 


# --------------------------------------------------
# States
# --------------------------------------------------

class State(Enum):
    WELCOME         = auto()   # reposo: botón táctil "INICIAR SESIÓN"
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

    arduino = ArduinoSerial(verbose=ArduinoSerial.VERBOSE_EVENTS)
    arduino.connect()
    arduino.send_tare()
    time.sleep(1.5)

    arduino.weight_offset = arduino.get_weight() or 0.0
    print(f"\n⚖️  Weight offset: {arduino.weight_offset:.4f} kg\n")

    arduino.last_event = None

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

    state           = State.WELCOME
    state_start_time = time.time()
    current_user_id = None
    session_bottles = 0

    def end_session(reason, show_summary=True):
        """Cierra la sesión de depósito: encola UN depósito con el total
        acumulado (el timestamp queda fijado aquí, en el INSERT — los
        reintentos del worker lo reutilizan y el backend deduplica)."""
        nonlocal current_user_id, session_bottles
        if current_user_id and session_bottles > 0:
            backend.enqueue_deposit(current_user_id,
                                    bottle_count=session_bottles)
            print(f"🧾 Sesión cerrada ({reason}): "
                  f"{session_bottles} botella(s) en un solo depósito")
            if show_summary:
                shared.set_state("SESSION_END")
                time.sleep(2.0)      # mostrar el resumen brevemente
        current_user_id = None
        session_bottles = 0
        shared.set_user(None)
        shared.set_session_bottles(0)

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

            # Evento del botón táctil (si lo hay en este tick)
            ui_event = shared.pop_ui_event()

            # ==================================================
            # WELCOME  (reposo — botón táctil INICIAR SESIÓN)
            # ==================================================

            if state == State.WELCOME:

                if ui_event == "start_session":
                    print("\n👆 INICIAR SESIÓN — esperando QR...")
                    reader.clear_queue()
                    state = State.WAIT_FOR_QR
                    state_start_time = time.time()
                    shared.set_state(state.name)

            # ==================================================
            # WAIT FOR QR
            # ==================================================

            elif state == State.WAIT_FOR_QR:

                if time.time() - state_start_time > QR_WAIT_TIMEOUT:
                    print("⏰ Sin QR — volviendo al reposo")
                    state = State.WELCOME
                    shared.set_state(state.name)
                    continue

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

                print(f"✅ Usuario: {result['first_name']} — sesión abierta")
                current_user_id = result["user_id"]
                session_bottles = 0
                shared.set_user(result["first_name"])
                shared.set_session_bottles(0)

                state = State.WAIT_FOR_BOTTLE
                state_start_time = time.time()
                shared.set_state(state.name)

                print("👀 Waiting for bottle...")

            # ==================================================
            # WAIT FOR BOTTLE
            # ==================================================

            elif state == State.WAIT_FOR_BOTTLE:

                # Botón táctil "FINALIZAR DEPÓSITO"
                if ui_event == "finish_session":
                    print("👆 FINALIZAR DEPÓSITO — cerrando sesión")
                    reader.clear_queue()
                    end_session("finalizada por el usuario")
                    state = State.WELCOME
                    state_start_time = time.time()
                    shared.set_state(state.name)
                    continue

                # El QR no cumple ningún rol durante la sesión: descartar
                reader.clear_queue()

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

                if time.time() - state_start_time > SESSION_TIMEOUT:
                    reader.clear_queue()
                    print("⏰ Timeout de inactividad")
                    end_session("inactividad")
                    state = State.WELCOME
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
                    print("✅ Bottle successfully stored")
                    session_bottles += 1
                    shared.set_session_bottles(session_bottles)
                    shared.set_state("SUCCESS")
                    time.sleep(1.0)          # show SUCCESS briefly
                    # La sesión sigue: mismo usuario, esperando otra botella
                    state = State.WAIT_FOR_BOTTLE
                    state_start_time = time.time()
                    shared.set_state(state.name)
                    print(f"👀 Sesión activa: {session_bottles} botella(s) "
                          "— otra botella, o FINALIZAR en pantalla...")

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
                    arduino.last_event = None
                    reader.clear_queue()
                    # La botella rechazada volvió al usuario; la sesión y lo
                    # ya acumulado siguen vigentes
                    state = State.WAIT_FOR_BOTTLE
                    state_start_time = time.time()
                    shared.set_state(state.name)
                    print("\n🔄 Rechazo completo — la sesión continúa\n")

            # ==================================================
            # ERROR
            # ==================================================

            elif state == State.ERROR:

                if time.time() - state_start_time > ERROR_DELAY:
                    # Las botellas ya almacenadas cuentan aunque la última
                    # quedara atascada: cerrar la sesión enviando el total
                    end_session("error de la máquina", show_summary=False)
                    state = State.WELCOME
                    shared.set_state(state.name)
                    print("\nReturning to idle...\n")

            time.sleep(0.05)

    except KeyboardInterrupt:
        print("\n🛑 Shutdown requested")

    finally:
        print("🧹 Cleaning up...")

        # No perder la sesión en curso: queda encolada en SQLite y se
        # enviará en el próximo arranque si el worker no alcanza ahora
        try:
            end_session("apagado del sistema", show_summary=False)
        except Exception:
            pass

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
