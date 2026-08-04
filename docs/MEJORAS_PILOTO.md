# Backlog de mejoras — piloto RVM

Backlog vivo de mejoras detectadas durante la puesta a punto y el piloto.
Nace de la **primera prueba física E2E exitosa (2026-07-10)**: QR real →
botella → depósito reportado a Railway → visible en la app Android asociado
a la RVM de producción.

Formato por ítem: qué se observó, causa raíz en el código, propuesta, lado
(máquina / backend / ambos) y estado.

---

## 1. Sesión multi-botella (QR una sola vez)

**Estado: pendiente · Lado: máquina (state machine + UI)**

**Observado:** para depositar N botellas seguidas, el usuario debe escanear su
QR N veces — una por botella.

**Causa:** tras cada botella exitosa la state machine limpia el usuario y
vuelve a `WAIT_FOR_QR` (`main.py:302-304`: `current_user_id = None` →
`State.WAIT_FOR_QR`).

**Propuesta:**
- El QR abre una **sesión**: tras `SUCCESS`, volver a `WAIT_FOR_BOTTLE`
  conservando `current_user_id` (y el nombre en pantalla).
- La sesión termina por:
  - **Botón "Finalizar" en la pantalla touch** (agregar manejo de tap en la UI
    pygame: `src/ui.py` + flag en `src/shared_state.py` que la state machine
    consulte), o
  - **Timeout de inactividad** (reutilizar `BOTTLE_TIMEOUT`, que ya devuelve a
    `WAIT_FOR_QR` cuando no llega botella).
- Reporte al backend: mantener 1 depósito por botella (el backend ya es
  idempotente por `(userId, rvmId, timestamp)`, y así un corte a mitad de
  sesión no pierde lo ya depositado). Alternativa: un solo depósito con
  `bottleCount` agregado al cerrar sesión — decidir con el equipo backend.
- La UI debería mostrar el contador de botellas de la sesión en curso.

---

## 2. Enviar el peso real al backend

**Estado: pendiente · Lado: ambos (máquina + backend)**

**Observado:** la app Android muestra un peso estimado (0.03 kg) por botella,
aunque la máquina pesó la botella real (ej. 0.012 kg en el log de la prueba).

**Causa:** el peso está disponible al aceptar la botella
(`arduino.current_weight`, `main.py:228-232`) pero no viaja: `enqueue_deposit()`
solo envía `bottleCount` (`main.py:299`) y ni la tabla `deposits` de SQLite ni
el payload de `POST /rvm/deposits` (`src/backend_client.py`, `_flush_pending`)
tienen campo de peso.

**Propuesta:**
- Máquina: capturar el peso en el momento de la aceptación (estado
  `WAIT_FOR_BOTTLE`, antes de mover la cinta — al llegar a `VERIFY_EXIT` la
  botella ya no está sobre la celda) → nueva columna `weight_kg` en SQLite
  (migración con `ALTER TABLE` para la BD existente) → campo `weightKg`
  (float, kg) en el payload.
- Backend: aceptar `weightKg` opcional en `POST /rvm/deposits` (ignorar su
  ausencia para compatibilidad) y usarlo en la app en lugar del estimado.
  Ver `ANTECEDENTES_RVM_PARA_BACKEND.md` §5.

---

## 3. Umbrales de peso rechazan botellas livianas (~7 g)

**Estado: pendiente (requiere prueba física) · Lado: máquina**

**Observado:** botellas de ~7 g (0.007 kg) no son aceptadas — hay que
reposicionarlas en la correa hasta que "pasen". La balanza pesa bien; **la
lectura de peso NO se toca**.

**Causa:** son **dos** umbrales, no uno:
- `MIN_BOTTLE_WEIGHT = 0.01` (10 g) en `main.py:28` — condición de aceptación
  en `WAIT_FOR_BOTTLE` (`main.py:226`).
- `EVENT_THRESHOLD = 0.008` (8 g) en `src/conveyor_serial.py:38` — mínimo delta
  para generar los eventos `bottle_placed` / `bottle_removed` (`:383`).

Una botella de 7 g queda bajo ambos: ni dispara la aceptación ni los eventos.

**Propuesta:** bajar `MIN_BOTTLE_WEIGHT` a `0.005` (5 g) y `EVENT_THRESHOLD` a
`0.004` (4 g), y validar físicamente (con la máquina en su superficie
definitiva) que el ruido de la celda de carga no genere falsos positivos.
Relacionado con la validación de la rama `fix/weight-stability` — hacer este
cambio después de cerrar esa validación.

---

## 4. Arranque automático para el piloto

**Estado: pendiente (por ahora se corre manual para ver logs) · Lado: máquina**

**Observado:** al encender la Pi la aplicación no parte sola; hay que correr
`main.py` a mano.

**Contexto:** ya existe el mecanismo, deshabilitado:
`~/.config/autostart/recitrack.desktop.disabled` apunta a `launch_rvm.sh` de
este repo. La sesión es Wayland con autologin → un `.desktop` de autostart es
la vía correcta para una app pygame (un servicio systemd de sistema no tiene
display; los `.service` de `~/yolo_rvm_test/` son de la arquitectura anterior).

**Propuesta (cuando se cierre la fase de pruebas manuales):**
- Robustecer `launch_rvm.sh`: log a archivo (`logs/rvm_YYYYMMDD_HHMMSS.log`) y
  loop de reinicio ante crash (`until python main.py; do sleep 5; done`).
- Renombrar `recitrack.desktop.disabled` → `recitrack.desktop` y agregar
  `X-GNOME-Autostart-Delay=10` (dar tiempo a red/cámara tras el boot).
- Limpieza: borrar `recitrack.desktop.bak` (apunta al repo viejo
  `reictrack_rvm`).

---

## 5. Otras mejoras de interfaz

*(sección abierta — anotar aquí lo que vaya saliendo del piloto)*

-

---

## Ítems de cierre ya conocidos (puesta a punto)

- [ ] Revertir verbose del Arduino en `main.py` de `VERBOSE_INFO` a
      `VERBOSE_EVENTS` cuando termine la validación de estabilidad de peso.
- [ ] Commitear y mergear `fix/weight-stability` (+ cambios de conexión a
      Railway) a `main`.
- [ ] API key por máquina (header `X-Api-Key`) — ver
      `ANTECEDENTES_RVM_PARA_BACKEND.md` §6.
- [ ] Acceso remoto para soporte (Tailscale o similar) — la máquina rotará de
      ubicación y estará detrás de NAT.
