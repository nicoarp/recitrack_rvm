#!/usr/bin/env python3
"""
Lector de QR USB para ScanHome SH-400 (VERSIÓN MEJORADA)
Lee desde dispositivo USB HID (teclado) y emite eventos cuando detecta QR
"""

import evdev
from evdev import InputDevice, categorize, ecodes
from threading import Thread
import time

class QRReaderUSB:
    """
    Lee códigos QR desde lector USB (ScanHome SH-400)
    El lector funciona como teclado USB, lee caracteres y detecta ENTER
    """

    def __init__(self, on_qr_scanned=None):
        self.device = None
        self.running = False
        self.thread = None
        self.on_qr_scanned = on_qr_scanned  # Callback cuando se lee QR
        self.qr_buffer = ""
        self.shift_pressed = False  # Rastrear si Shift está presionado
        self.last_char_time = 0  # Para timeout de buffer
        self.buffer_timeout = 3.0  # 3 segundos sin caracteres = reset buffer (aumentado para sistema integrado)

        # Mapeo de keycodes a caracteres (minúsculas)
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
        
        # Mapeo cuando Shift está presionado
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

    def find_qr_device(self):
        """Busca el dispositivo USB del lector QR"""
        devices = [evdev.InputDevice(path) for path in evdev.list_devices()]

        print("\n📱 Buscando lector QR USB...")
        print("Dispositivos USB encontrados:")
        for device in devices:
            print(f"  - {device.path}: {device.name}")

        # Buscar por nombre específico ScanHome
        for device in devices:
            if 'SM-2D PRODUCT' in device.name or 'HID KBW' in device.name:
                print(f"✅ Lector QR encontrado: {device.name} ({device.path})")
                return device

        # Buscar por nombre genérico
        for device in devices:
            if 'keyboard' in device.name.lower() or 'scanner' in device.name.lower():
                print(f"✅ Lector QR encontrado: {device.name} ({device.path})")
                return device

        # Si no encontró, usar el primero que tenga capacidad de teclado
        for device in devices:
            capabilities = device.capabilities()
            if ecodes.EV_KEY in capabilities:
                print(f"⚠️  Usando dispositivo por defecto: {device.name} ({device.path})")
                return device

        return None

    def _check_buffer_timeout(self):
        """Verifica si el buffer debe resetearse por timeout"""
        if self.qr_buffer and self.last_char_time > 0:
            elapsed = time.time() - self.last_char_time
            if elapsed > self.buffer_timeout:
                print(f"[QR DEBUG] ⚠️ TIMEOUT! Buffer descartado después de {elapsed:.2f}s")
                print(f"[QR DEBUG] Buffer era: '{self.qr_buffer}'")
                self.qr_buffer = ""
                self.last_char_time = 0

    def _read_loop(self):
        """Loop de lectura del dispositivo USB (corre en thread)"""
        print(f"🔍 Iniciando lectura de QR desde {self.device.path}...")

        try:
            for event in self.device.read_loop():
                if not self.running:
                    break

                # Verificar timeout del buffer
                self._check_buffer_timeout()

                # Solo procesar eventos de teclas
                if event.type == ecodes.EV_KEY:
                    key_event = categorize(event)

                    # Detectar Shift presionado/liberado
                    if event.code in (ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT):
                        self.shift_pressed = (key_event.keystate == 1)
                        continue

                    # Solo teclas presionadas (no liberadas)
                    if key_event.keystate == 1:  # Key down

                        # ENTER = fin del QR code
                        if event.code == ecodes.KEY_ENTER:
                            current_time = time.time()
                            time_since_last_char = current_time - self.last_char_time if self.last_char_time > 0 else 0

                            print(f"[QR DEBUG] ENTER recibido!")
                            print(f"[QR DEBUG] Buffer final: '{self.qr_buffer}'")
                            print(f"[QR DEBUG] Longitud: {len(self.qr_buffer)} caracteres")
                            print(f"[QR DEBUG] Tiempo desde último char: {time_since_last_char*1000:.1f}ms")

                            if self.qr_buffer:
                                qr_code = self.qr_buffer.strip()
                                print(f"📱 QR Leído: {qr_code}")

                                # Emitir callback
                                if self.on_qr_scanned:
                                    self.on_qr_scanned(qr_code)

                                # Limpiar buffer
                                self.qr_buffer = ""
                                self.last_char_time = 0

                        # Agregar carácter al buffer
                        else:
                            char = None
                            
                            # Si Shift está presionado, usar mapeo con shift
                            if self.shift_pressed and event.code in self.key_map_shift:
                                char = self.key_map_shift[event.code]
                            # Si no, usar mapeo normal
                            elif event.code in self.key_map:
                                char = self.key_map[event.code]
                            # Para letras con Shift = mayúscula
                            elif self.shift_pressed and ecodes.KEY_A <= event.code <= ecodes.KEY_Z:
                                char = self.key_map[event.code].upper()
                            
                            if char:
                                current_time = time.time()
                                time_since_last = current_time - self.last_char_time if self.last_char_time > 0 else 0
                                self.qr_buffer += char
                                self.last_char_time = current_time

                                # DEBUG: Log detallado
                                print(f"[QR DEBUG] Char: '{char}' | Buffer len: {len(self.qr_buffer)} | Time gap: {time_since_last*1000:.1f}ms")

                                # Debug: mostrar progreso cada 10 caracteres
                                if len(self.qr_buffer) % 10 == 0:
                                    print(f"  📝 Buffer: {len(self.qr_buffer)} caracteres...")

        except Exception as e:
            print(f"❌ Error leyendo QR: {e}")
            import traceback
            traceback.print_exc()

        finally:
            print("🛑 Lectura de QR detenida")

    def start(self):
        """Inicia la lectura del QR"""
        # CRÍTICO: Verificar si ya está corriendo
        if self.running:
            print("[QR DEBUG] ⚠️  Lector QR YA ESTÁ CORRIENDO - ignorando start()")
            return True

        # CRÍTICO: Verificar si hay un thread anterior aún vivo
        if self.thread and self.thread.is_alive():
            print("[QR DEBUG] ⚠️  Thread anterior aún vivo - deteniendo primero...")
            self.stop()
            time.sleep(0.5)  # Dar tiempo para que termine

        # Limpiar buffer antes de iniciar
        self.qr_buffer = ""
        self.last_char_time = 0

        # Buscar dispositivo
        self.device = self.find_qr_device()

        if not self.device:
            print("❌ No se encontró lector QR USB")
            return False

        # CRÍTICO: Intentar tomar control exclusivo del dispositivo
        try:
            self.device.grab()
            print("[QR DEBUG] ✅ Dispositivo en modo EXCLUSIVO (solo este proceso puede leer)")
        except Exception as e:
            print(f"[QR DEBUG] ⚠️  No se pudo tomar control exclusivo: {e}")

        # Iniciar thread de lectura
        self.running = True
        self.thread = Thread(target=self._read_loop, daemon=True, name="QRReader")
        self.thread.start()

        print("✅ Lector QR activo y esperando escaneo...")
        return True

    def stop(self):
        """Detiene la lectura del QR"""
        if not self.running:
            print("[QR DEBUG] Lector QR ya estaba detenido")
            return

        print("[QR DEBUG] 🛑 Deteniendo lector QR...")
        self.running = False

        # Esperar a que el thread termine
        if self.thread:
            self.thread.join(timeout=2)
            if self.thread.is_alive():
                print("[QR DEBUG] ⚠️  Thread no terminó en 2 segundos")
            else:
                print("[QR DEBUG] ✅ Thread terminado correctamente")

        # Liberar control exclusivo del dispositivo
        if self.device:
            try:
                self.device.ungrab()
                print("[QR DEBUG] Control exclusivo liberado")
            except:
                pass

            try:
                self.device.close()
                print(f"[QR DEBUG] Dispositivo {self.device.path} cerrado")
            except Exception as e:
                print(f"[QR DEBUG] Error cerrando dispositivo: {e}")
            finally:
                self.device = None

        self.qr_buffer = ""
        self.last_char_time = 0
        print("✅ Lector QR detenido")


# ═══════════════════════════════════════════════════════════
# EJEMPLO DE USO (para testing standalone)
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("="*60)
    print("🧪 Modo de prueba - Lector QR USB")
    print("="*60)

    def on_qr(qr_code):
        print(f"\n✅ QR COMPLETO detectado ({len(qr_code)} caracteres):")
        print(f"   {qr_code}")
        print()

    reader = QRReaderUSB(on_qr_scanned=on_qr)

    if reader.start():
        print("\n📱 Acerca un QR al lector...")
        print("Presiona Ctrl+C para salir\n")

        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n👋 Cerrando...")
            reader.stop()
    else:
        print("❌ No se pudo iniciar el lector QR")