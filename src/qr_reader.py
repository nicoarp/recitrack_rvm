# src/qr_reader.py

import time
import queue
from threading import Thread

import evdev
from evdev import InputDevice, categorize, ecodes


class QRReaderUSB:
    def __init__(self, on_qr_scanned=None, buffer_timeout=3.0, debug=True):
        self.device = None
        self.running = False
        self.thread = None
        self.on_qr_scanned = on_qr_scanned
        self.qr_buffer = ""
        self.shift_pressed = False
        self.last_char_time = 0
        self.buffer_timeout = buffer_timeout
        self.debug = debug
        self.scanned_queue = queue.Queue()

        self.key_map = {
            ecodes.KEY_1: '1', ecodes.KEY_2: '2', ecodes.KEY_3: '3',
            ecodes.KEY_4: '4', ecodes.KEY_5: '5', ecodes.KEY_6: '6',
            ecodes.KEY_7: '7', ecodes.KEY_8: '8', ecodes.KEY_9: '9',
            ecodes.KEY_0: '0',
            ecodes.KEY_A: 'a', ecodes.KEY_B: 'b', ecodes.KEY_C: 'c',
            ecodes.KEY_D: 'd', ecodes.KEY_E: 'e', ecodes.KEY_F: 'f',
            ecodes.KEY_G: 'g', ecodes.KEY_H: 'h', ecodes.KEY_I: 'i',
            ecodes.KEY_J: 'j', ecodes.KEY_K: 'k', ecodes.KEY_L: 'l',
            ecodes.KEY_M: 'm', ecodes.KEY_N: 'n', ecodes.KEY_O: 'o',
            ecodes.KEY_P: 'p', ecodes.KEY_Q: 'q', ecodes.KEY_R: 'r',
            ecodes.KEY_S: 's', ecodes.KEY_T: 't', ecodes.KEY_U: 'u',
            ecodes.KEY_V: 'v', ecodes.KEY_W: 'w', ecodes.KEY_X: 'x',
            ecodes.KEY_Y: 'y', ecodes.KEY_Z: 'z',
            ecodes.KEY_MINUS: '-',
            ecodes.KEY_SPACE: ' ',
            ecodes.KEY_SLASH: '/',
            ecodes.KEY_DOT: '.',
            ecodes.KEY_COMMA: ',',
            ecodes.KEY_SEMICOLON: ';',
            ecodes.KEY_APOSTROPHE: "'",
            ecodes.KEY_EQUAL: '=',
            ecodes.KEY_LEFTBRACE: '[',
            ecodes.KEY_RIGHTBRACE: ']',
            ecodes.KEY_BACKSLASH: '\\',
        }

        self.key_map_shift = {
            ecodes.KEY_1: '!', ecodes.KEY_2: '@', ecodes.KEY_3: '#',
            ecodes.KEY_4: '$', ecodes.KEY_5: '%', ecodes.KEY_6: '^',
            ecodes.KEY_7: '&', ecodes.KEY_8: '*', ecodes.KEY_9: '(',
            ecodes.KEY_0: ')',
            ecodes.KEY_MINUS: '_',
            ecodes.KEY_APOSTROPHE: '"',
            ecodes.KEY_COMMA: '<',
            ecodes.KEY_DOT: '>',
            ecodes.KEY_SLASH: '?',
            ecodes.KEY_SEMICOLON: ':',
            ecodes.KEY_EQUAL: '+',
            ecodes.KEY_LEFTBRACE: '{',
            ecodes.KEY_RIGHTBRACE: '}',
            ecodes.KEY_BACKSLASH: '|',
        }

    def _log(self, message):
        if self.debug:
            print(message)

    def find_qr_device(self):
        devices = [evdev.InputDevice(path) for path in evdev.list_devices()]

        self._log("\n📱 Buscando lector QR USB...")
        self._log("Dispositivos USB encontrados:")
        for device in devices:
            self._log(f"  - {device.path}: {device.name}")

        for device in devices:
            if 'SM-2D PRODUCT' in device.name or 'HID KBW' in device.name:
                self._log(f"✅ Lector QR encontrado: {device.name} ({device.path})")
                return device

        for device in devices:
            if 'keyboard' in device.name.lower() or 'scanner' in device.name.lower():
                self._log(f"✅ Lector QR encontrado: {device.name} ({device.path})")
                return device

        for device in devices:
            capabilities = device.capabilities()
            if ecodes.EV_KEY in capabilities:
                self._log(f"⚠️ Usando dispositivo por defecto: {device.name} ({device.path})")
                return device

        return None

    def _check_buffer_timeout(self):
        if self.qr_buffer and self.last_char_time > 0:
            elapsed = time.time() - self.last_char_time
            if elapsed > self.buffer_timeout:
                self._log(f"[QR DEBUG] ⚠️ TIMEOUT! Buffer descartado después de {elapsed:.2f}s")
                self.qr_buffer = ""
                self.last_char_time = 0

    def _process_completed_qr(self, qr_code):
        self.scanned_queue.put(qr_code)

        if self.on_qr_scanned:
            self.on_qr_scanned(qr_code)

    def _read_loop(self):
        self._log(f"🔍 Iniciando lectura de QR desde {self.device.path}...")

        try:
            for event in self.device.read_loop():
                if not self.running:
                    break

                self._check_buffer_timeout()

                if event.type == ecodes.EV_KEY:
                    key_event = categorize(event)

                    if event.code in (ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT):
                        self.shift_pressed = (key_event.keystate == 1)
                        continue

                    if key_event.keystate == 1:
                        if event.code == ecodes.KEY_ENTER:
                            if self.qr_buffer:
                                qr_code = self.qr_buffer.strip()
                                self._log(f"📱 QR Leído: {qr_code}")
                                self._process_completed_qr(qr_code)
                                self.qr_buffer = ""
                                self.last_char_time = 0
                        else:
                            char = None

                            if self.shift_pressed and event.code in self.key_map_shift:
                                char = self.key_map_shift[event.code]
                            elif event.code in self.key_map:
                                char = self.key_map[event.code]
                            elif self.shift_pressed and ecodes.KEY_A <= event.code <= ecodes.KEY_Z:
                                char = self.key_map[event.code].upper()

                            if char:
                                current_time = time.time()
                                self.qr_buffer += char
                                self.last_char_time = current_time

        except Exception as e:
            self._log(f"❌ Error leyendo QR: {e}")
        finally:
            self._log("🛑 Lectura de QR detenida")

    def start(self):
        if self.running:
            return True

        if self.thread and self.thread.is_alive():
            self.stop()
            time.sleep(0.5)

        self.qr_buffer = ""
        self.last_char_time = 0
        self.device = self.find_qr_device()

        if not self.device:
            self._log("❌ No se encontró lector QR USB")
            return False

        try:
            self.device.grab()
        except Exception as e:
            self._log(f"[QR DEBUG] ⚠️ No se pudo tomar control exclusivo: {e}")

        self.running = True
        self.thread = Thread(target=self._read_loop, daemon=True, name="QRReader")
        self.thread.start()

        self._log("✅ Lector QR activo y esperando escaneo...")
        return True

    def stop(self):
        if not self.running:
            return

        self._log("[QR DEBUG] 🛑 Deteniendo lector QR...")
        self.running = False

        if self.thread:
            self.thread.join(timeout=2)

        if self.device:
            try:
                self.device.ungrab()
                self.device.close()
            except Exception:
                pass
            finally:
                self.device = None

        self.qr_buffer = ""
        self.last_char_time = 0
        self._log("✅ Lector QR detenido")

    def get_scanned_qr(self, block=True, timeout=None):
        return self.scanned_queue.get(block=block, timeout=timeout)

    def get_scanned_qr_nowait(self):
        return self.scanned_queue.get_nowait()
    
    def clear_queue(self):

        while not self.scanned_queue.empty():

            try:
                self.scanned_queue.get_nowait()
            except queue.Empty:
                break