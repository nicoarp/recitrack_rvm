# Lógica crítica – Recitrack RVM (firmware/embebido)

> **Para qué sirve este archivo:** referencia para trabajar en VS Code con IA (Claude Code u otra).
> Antes de modificar el código del RVM, lee esto. Marca lo que **NO se debe cambiar** porque
> rompe el flujo, la calibración o la comunicación con el hardware.
>
> **Fuente:** documentación "Desarrollo de Prototipo Recitrack RVM" (M. Rojas, 52 págs.).
> No reemplaza al código real del repo; resume sus invariantes.

## Leyenda

- 🔒 **NO MODIFICAR** – romperlo deja el sistema sin funcionar o descalibrado.
- ⚠️ **CAMBIAR CON CUIDADO** – modificable, pero exige re-validar / re-calibrar.
- 💡 **Contexto** – por qué se hizo así (decisión de diseño tomada, no revertir a la ligera).

---

## 0. Arquitectura general (no romper la separación)

- 🔒 **Estructura modular en `src/`**: `state_machine.py`, `conveyor_serial.py`, `qr_reader.py`, `bottle_detector.py`, `ui.py`, `shared_state.py`. Cada módulo aísla una responsabilidad. La UI **nunca** accede directo al hardware: solo lee `SharedState`.
- 🔒 **`SharedState` es el único punto de intercambio** entre la lógica de control y la UI, y está protegido por **lock (mutex)**. Toda lectura/escritura de estado pasa por ahí. No agregar accesos directos a sensores desde la UI ni quitar el lock → condiciones de carrera.
- 💡 La inferencia de visión corre **en la cámara IMX500**, no en la Raspberry. No mover la inferencia a la CPU de la RPi.

---

## 1. Máquina de estados (`state_machine.py`)

### Estados y orden 🔒
```python
class State(Enum):
    WAIT_FOR_QR
    WAIT_FOR_BOTTLE
    MOVE_CONVEYOR
    VERIFY_EXIT
    ERROR
    REJECT_BOTTLE
```
Flujo: `WAIT_FOR_QR → WAIT_FOR_BOTTLE → MOVE_CONVEYOR → VERIFY_EXIT → (vuelve a inicio)`, con salidas a `REJECT_BOTTLE` y `ERROR`.

- 🔒 **No avanzar por una sola señal.** Para pasar de `WAIT_FOR_BOTTLE` se exige **visión Y peso** simultáneos (corroboración cruzada). Esto reduce falsos positivos; no relajarlo a "solo visión" o "solo peso".
- 🔒 **Umbral de rechazo por líquido: peso > 0.1 kg → `REJECT_BOTTLE`** (devuelve el envase). Es el criterio "botella con líquido residual". ⚠️ Si lo ajustas, re-valida: es uno de los riesgos monitoreados (deriva del umbral de rechazo).
- 🔒 **Timeouts por etapa.** `change_state()` reinicia `state_start_time` en cada transición. No quitar los timeouts: sin ellos una etapa colgada bloquea todo el equipo.

### Validación de QR 🔒
```python
def validate_qr_sequence(qr_data):
    if not qr_data: return False, "Empty QR"
    if "-" in qr_data and len(qr_data) > ...:
        username, unique_id = qr_data.split("-", 1)
        return True, ...
    return False, "Invalid Format"
```
- 🔒 **Formato del QR: `nombreusuario-id`** (separador `-`, `split("-", 1)`). El generador y el lector dependen de esto. Cambiar el formato obliga a tocar generador, lector y parser a la vez.

### Snapshot thread-safe 🔒
```python
def snapshot(self) -> dict:
    with self._lock:
        return {
            "state_name", "state_elapsed", "current_user",
            "confidence", "weight", "bottle_detected", "last_event"
        }
```
- 🔒 **Las claves del dict son un contrato con la UI.** Si renombras una clave aquí, debes renombrarla en `ui.py`. No leer estado sin el `with self._lock`.

---

## 2. Conveyor – lado Python (`conveyor_serial.py`, clase `ArduinoSerial`)

### Conexión serial 🔒
- 🔒 `BAUDRATE = 115200`, `TIMEOUT = 0.2` → **deben coincidir con el firmware Arduino**.
- 🔒 **`time.sleep(2.0)` después de abrir el puerto** (espera el auto-reset del Arduino) + `reset_input_buffer()`. Si lo quitas, se pierden los primeros datos / comandos.
- ⚠️ **Auto-detección de puerto por keywords**: `arduino, ch340, cp210, ft232, usb serial, ttyacm, ttyusb`. Puedes ampliar la lista, pero no la dejes vacía: el puerto USB puede cambiar de número.
- 💡 **Se usa serial USB, NO I2C.** I2C se descartó por ruido/degradación de señal con motores. No volver a I2C.

### Comandos al Arduino 🔒
| Comando | Acción |
|---|---|
| `m300`  | avanzar cinta (botella validada entra) |
| `m-300` | retroceder (rechazo / retorno al cliente) |
| `t`     | tara / cero de peso |

Estos strings deben coincidir exactos con el parser del firmware.

### Tratamiento de la señal de peso 🔒⚠️
- 🔒 `_parse_weight_line`: la línea **debe contener `"kg"`**; el peso crudo es `parts[-2]` (penúltimo token). Si cambias el formato de salida del Arduino (`printStatus`), rompes este parser.
- 🔒 `corrected = raw - weight_offset`, con clamp a 0. No quitar el offset.
- ⚠️ Filtros/umbrales (re-calibrar si se tocan): `weight_offset`, `MIN_SAVE_WEIGHT`, `MAX_SAVE_WEIGHT`, `MAX_REASONABLE_RAW`, tamaño del buffer (media móvil).
- 🔒 `bottle_present = smooth_weight > 0.03` (kg). Umbral de presencia de botella.

### Detección de evento (plateau) ⚠️
`_detect_signal_event` usa: `SEGMENT_SAMPLES` (ventana), `MIN_EVENT_GAP` (anti-rebote temporal), `STABLE_STD_MA` (rango máximo para considerar "estable"), `EVENT_THRESHOLD` (salto mínimo = colocar/retirar botella).
- ⚠️ Son los parámetros que evitan falsas transiciones. Tócalos solo con datos de prueba; afectan directo a la máquina de estados.

---

## 3. Lector QR (`qr_reader.py`, clase `QRReaderUSB`)

- 💡 El lector se comporta como **teclado HID USB** (evdev), no como cámara/escáner con SDK.
- ⚠️ **Detección del dispositivo** (en orden): nombres `'SM-2D PRODUCT'` o `'HID KBW'` → luego `'keyboard'`/`'scanner'` → luego cualquier dispositivo con `EV_KEY`. Puedes agregar nombres, no quitar el fallback.
- 🔒 **`grab()` exclusivo**: el lector se toma en exclusiva para que sus pulsaciones no se filtren a otros procesos. No quitarlo.
- 🔒 **`KEY_ENTER` termina el QR**; el código acumulado se publica y el buffer se limpia.
- ⚠️ `buffer_timeout = 3.0` s: descarta lecturas parciales. Ajustable.
- 🔒 **Hilo daemon `"QRReader"` + `scanned_queue` (Queue).** La lectura es asíncrona y desacoplada: la máquina de estados consume de la cola. No convertir esto en lectura bloqueante en el hilo principal.
- 🔒 Respeta `key_map` / `key_map_shift` (traducción scancode→ASCII y manejo de Shift). Si el lector entrega caracteres raros, es el mapa, no el flujo.

### Generador de QR (script auxiliar) 🔒
```python
qrcode.QRCode(version=1,
              error_correction=ERROR_CORRECT_H,
              box_size=10, border=4)
```
- 🔒 **Mismo formato `nombre-id`** (ej. `user-001`) y `ERROR_CORRECT_H`. Debe ser legible por el lector del punto 3.

---

## 4. Interfaz de usuario (`ui.py`, `PygameUI`)

- 🔒 Corre en **hilo daemon `"pygame-ui"`**, separado del control. 30 FPS, ventana `NOFRAME`. No mover el render al hilo principal.
- 🔒 **Solo consume `shared_state.snapshot()`.** No leer sensores/módulos directo desde la UI.
- 🔒 Escritura de estado vía `set_state` / `set_user` / `set_sensor`, **siempre con `with self._lock`**.
- ⚠️ `_draw_camera` toma el frame de `picam2.capture_array()` con **fallback** si falla la captura. Mantener el `try/except`: en embebido la cámara puede no estar disponible un instante y la UI no debe caerse.
- 💡 La UI es desacoplable: el mismo núcleo de control puede alimentar después una web/app sin tocar la lógica.

---

## 5. Visión IA (`bottle_detector.py`, `IMX500BottleDetector`)

- 🔒 **Inferencia en la IMX500** (modelo `.rpk`), no en la RPi. `Picamera2(imx500.camera_num)`, `task = "object detection"`, `buffer_count = 12`, FrameRate = `inference_rate`.
- 🔒 **Warmup en `start(warmup_timeout=30)`**: espera a la primera salida de inferencia válida antes de marcar `is_running`. No saltarse el warmup → detecciones basura al arranque.
- 🔒 **Contrato de `get_detection(max_retries=10)`**:
  - `outputs[0][0]` = **boxes**, `outputs[1][0]` = **scores** (orden fijo del modelo).
  - Se elige la detección de **mayor confianza que supere `confidence_threshold`**, con `x>0 and y>0`.
  - Hace varios reintentos porque la IMX500 puede no entregar salida en una llamada puntual.
- ⚠️ `confidence_threshold` (≈0.40 por defecto): ajustable, pero re-valida. La detección en condiciones reales (cenital) es uno de los riesgos monitoreados.

### Entrenamiento y empaquetado del modelo 🔒
```python
# Dataset
workspace = "snapcyclev2"; project = "plastic-bottles-ip5yb"; version = 3
# Entrenamiento
YOLO("yolov8n.pt").train(epochs=100, imgsz=640, batch=32, amp=True, device=0/cpu)
# Export cuantizado (calibración con data.yaml real)
model.export(format="imx", int8=True, data="path/to/data.yaml")
# Empaquetado final
imx500-package -i packerOut.zip -o bottle_model.rpk
```
- 🔒 **`yolov8n` + `int8=True`**: elegido para correr en hardware embebido. No cambiar a un modelo pesado sin verificar que quepa en la IMX500.
- 🔒 La **cuantización INT8 necesita el dataset real de calibración** (`data.yaml`). Cuantizar sin datos representativos degrada la precisión.
- 🔒 El artefacto final que carga la app es **`.rpk`**, no `.pt`.
- 📊 Métricas finales reportadas en la doc: **precision 0.984 · recall 0.964 · mAP@50 0.993 · mAP@50‑95 0.909**.

---

## 6. Firmware Arduino (conveyor)

### Comandos (parser `processCommand`) 🔒
| Comando | Acción |
|---|---|
| `z`    | cero de posición acumulada + detiene servo |
| `gX`   | objetivo **absoluto** en mm (ej. `g10`) |
| `mX`   | movimiento **relativo** en mm (ej. `m-5`) |
| `kpX`  | ajusta ganancia proporcional `Kp` en runtime |
| `stop` | detiene servo sin cambiar la referencia |

Deben coincidir con lo que envía la RPi. Cambiar el set de comandos rompe la comunicación.

### Peso – HX711 (sin librería, bit-banging) 🔒
- 🔒 Lectura de **24 bits + pulso extra para ganancia 128**, con extensión de signo. No tocar la secuencia de pulsos.
- 🔒 `currentWeightKg = (raw - ZERO_OFFSET) / CALIBRATION_FACTOR`.
- 🔒 **`ZERO_OFFSET` y `CALIBRATION_FACTOR` son específicos de TU celda de carga.** Cambiar la celda/montaje → recalibrar ambos.
- 🔒 Lectura **no bloqueante** (`updateWeightNonBlocking`): no convertirla en espera activa o se cae el lazo de control.
- 💡 `read_raw` con timeout 5000 ms → devuelve `0x7FFFFFFF` (HX711 timeout). Es el centinela de error; mantenerlo.

### Posición – AS5600 🔒
```c
const float RADIUS_MM = 8.5f;
const float MM_PER_COUNT = (2.0f * PI * RADIUS_MM) / 4096.0f;
// conteo de vueltas por cruce de frontera (encoder absoluto de 12 bits)
if (delta > 2048) turnCount--;
else if (delta < -2048) turnCount++;
```
- 🔒 **`RADIUS_MM = 8.5` es el radio efectivo de la rueda motriz.** Si cambias la rueda/mecánica, recalcula. `MM_PER_COUNT` deriva de él y del encoder de 4096 counts.
- 🔒 No quitar la lógica de cruce de frontera (`±2048`): sin ella solo mides una vuelta.

### Control proporcional + anti-atasco 🔒⚠️
- 🔒 Lazo: error = `targetMM - currentCumMM`; dentro de `POSITION_TOL_MM` → detiene servo.
- 🔒 `servoOffset = Kp * error`, saturado a `±MAX_SERVO_OFFSET`, con **zona mínima efectiva `MIN_EFFECTIVE_OFFSET`** (vence la inercia). `myServo.write(constrain(SERVO_STOP + offset, 0, 180))`.
- 🔒 **`checkForStall`**: si se ordena movimiento pero la posición casi no cambia durante `stallTimeout`, detiene el servo (seguridad). No eliminarlo.
- ⚠️ `Kp`, `POSITION_TOL_MM`, `MAX_SERVO_OFFSET`, `MIN_EFFECTIVE_OFFSET`, `SERVO_STOP`, `minMotionPerCheckMM`, `stallTimeout`: calibración mecánica. Tócalos solo con pruebas.

### Salida de estado 🔒
- 🔒 `printStatus` emite tabulado: `cumMM \t cumPos \t servoCmd \t weight kg`. **Este formato es el que parsea Python** (`_parse_weight_line` espera `"... <peso> kg"`). Cambiar el formato aquí obliga a cambiar el parser en `conveyor_serial.py`.

---

## 7. Arranque automático (despliegue actual)

- 🔒 Script `launch_rvm.sh` (cd al proyecto → activa venv `rvm` → `python main.py`), registrado en `~/.config/autostart/recitrack.desktop`.
- ⚠️ **Ojo con la ruta real usada en la doc/equipo: `/home/nicolas/Documents/reictrack_rvm`** (está escrito "reictrack", con la `i` antes que la `c`). El `.desktop` y el `chmod +x` apuntan a esa ruta. No la "corrijas" sin actualizar todos los archivos a la vez.
- 🔒 Requiere **Desktop Autologin** en `raspi-config` (System Options → Boot/Auto Login).

---

## 8. Criterios de validación (no relajar sin re-validar)

- Pesaje: variación **< ±5 g** con motor encendido/apagado, y **≥ 20 ciclos** consecutivos sin bloqueo.
- Control avanzado: error **< ±1 cm** en desplazamientos de 10–30 cm; **detección de atasco con alarma en < 5 s**.
- Conveyor real medido: error **1–2 mm por cada 10 cm** (aceptable para el prototipo).

---

## 9. Reglas de oro al editar con IA

1. **No avanzar la máquina de estados con una sola señal** (visión + peso siempre).
2. **Pesar antes de cualquier acción destructiva**; la botella debe llegar intacta a la celda.
3. **Los strings de comandos serial (Python ↔ Arduino) y el formato de `printStatus` son un contrato.** Si cambias uno, cambia el otro en el mismo commit.
4. **`SharedState` + lock es la única vía de comunicación con la UI.** No accesos directos al hardware desde la UI.
5. **Constantes de calibración (`ZERO_OFFSET`, `CALIBRATION_FACTOR`, `RADIUS_MM`, `Kp`, offsets de peso) son del montaje físico actual.** Cambiar hardware = recalibrar, no copiar valores.
6. **No revertir a I2C** ni mover la inferencia fuera de la IMX500.
7. **No quitar timeouts, warmup, anti-stall ni fallback de cámara**: son la robustez del sistema embebido.
