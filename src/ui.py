# src/ui.py

import os
os.environ["DISPLAY"] = ":0"

import time
import threading
import numpy as np

import pygame
import pygame.freetype

# --------------------------------------------------
# Layout constants  (1280 x 720 landscape)
# --------------------------------------------------

SCREEN_W = 1280
SCREEN_H = 720

CAM_W    = 640
CAM_H    = 480
CAM_X    = 0
CAM_Y    = (SCREEN_H - CAM_H) // 2   # vertically centered on left half

PANEL_X  = CAM_W
PANEL_Y  = 0
PANEL_W  = SCREEN_W - CAM_W
PANEL_H  = SCREEN_H

HEADER_H = 54

# --------------------------------------------------
# Palette
# --------------------------------------------------

BG          = (10,  12,  18)
PANEL_BG    = (15,  18,  26)
HEADER_BG   = (18,  22,  34)
DIVIDER     = (35,  42,  60)

WHITE       = (230, 235, 245)
DIM         = (90,  100, 125)
ACCENT      = (56,  189, 248)    # sky blue

# State colours
COL = {
    "WELCOME":          (56,  189, 248),   # sky blue — pantalla de reposo
    "WAIT_FOR_QR":      (90,  100, 125),   # grey
    "WAIT_FOR_BOTTLE":  (251, 191,  36),   # amber
    "MOVE_CONVEYOR":    (56,  189, 248),   # sky blue
    "VERIFY_EXIT":      (99,  102, 241),   # indigo
    "ERROR":            (239,  68,  68),   # red
    "SUCCESS":          (34,  197,  94),   # green
    "REJECT_BOTTLE":    (251, 100,  36),   # deep orange — liquid detected
    "SESSION_END":      (34,  197,  94),   # green — resumen de la sesión
}

HINTS = {
    "WELCOME":         "Toca el botón\npara comenzar",
    "WAIT_FOR_QR":     "Escanea tu código QR\ncon la cámara",
    "WAIT_FOR_BOTTLE": "Coloca la botella\nen la cinta",
    "MOVE_CONVEYOR":   "Transportando\nla botella...",
    "VERIFY_EXIT":     "Verificando\nposición...",
    "ERROR":           "Retira el objeto\ny vuelve a intentar",
    "SUCCESS":         "¡Botella almacenada!\nPuedes seguir depositando",
    "REJECT_BOTTLE":   "Botella con líquido\ndetectado. Retírela.",
    "SESSION_END":     "¡Gracias!\nDepósito registrado",
}

LABELS = {
    "WELCOME":         "BIENVENIDO",
    "WAIT_FOR_QR":     "ESCANEAR CÓDIGO QR",
    "WAIT_FOR_BOTTLE": "SESIÓN ACTIVA",
    "MOVE_CONVEYOR":   "MOVIENDO CINTA",
    "VERIFY_EXIT":     "VERIFICANDO SALIDA",
    "ERROR":           "ERROR",
    "SUCCESS":         "ÉXITO",
    "REJECT_BOTTLE":   "BOTELLA RECHAZADA",
    "SESSION_END":     "SESIÓN FINALIZADA",
}

SESSION_TIMEOUT = 30   # keep in sync with main.py

# --------------------------------------------------
# Botón táctil (Touch Display 2) — coordenadas de PANTALLA.
# Un solo rect compartido; qué botón está activo depende del estado.
# --------------------------------------------------

BTN_RECT = pygame.Rect(PANEL_X + 40, 440, PANEL_W - 80, 90)

# estado → (evento hacia la máquina de estados, texto, color)
BUTTONS = {
    "WELCOME":         ("start_session",  "INICIAR SESIÓN",     ACCENT),
    "WAIT_FOR_BOTTLE": ("finish_session", "FINALIZAR DEPÓSITO", (34, 197, 94)),
}

TOUCH_DEBOUNCE = 0.3   # FINGERDOWN y MOUSEBUTTONDOWN llegan duplicados


# --------------------------------------------------
# Helpers
# --------------------------------------------------

def _load_fonts():
    pygame.freetype.init()
    try:
        mono = pygame.freetype.SysFont("DejaVu Sans Mono", 16)
    except Exception:
        mono = pygame.freetype.SysFont(None, 16)

    fonts = {}
    for name, size in [
        ("tiny",    13),
        ("small",   16),
        ("body",    20),
        ("label",   22),
        ("state",   32),
        ("big",     48),
        ("hero",    64),
    ]:
        f = pygame.freetype.SysFont("DejaVu Sans Mono", size)
        fonts[name] = f
    return fonts


def _render_text(surface, fonts, text, pos, size="body",
                 color=WHITE, anchor="topleft", bold=False):
    f = fonts[size]
    f.strong = bold
    rect = f.get_rect(text)
    x, y = pos
    if anchor == "center":
        x -= rect.width // 2
        y -= rect.height // 2
    elif anchor == "topright":
        x -= rect.width
    elif anchor == "midleft":
        y -= rect.height // 2
    f.render_to(surface, (x, y), text, color)


def _draw_rounded_rect(surface, color, rect, radius=8):
    pygame.draw.rect(surface, color, rect, border_radius=radius)


def _lerp_color(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


# --------------------------------------------------
# UI Thread
# --------------------------------------------------

class PygameUI:

    def __init__(self, shared_state, picam2):
        self.shared_state = shared_state
        self.picam2 = picam2
        self._thread = None
        self._stop = threading.Event()

        # Animation state
        self._pulse_t = 0.0
        self._last_state = None
        self._state_change_t = 0.0

        # Touch
        self._last_touch_t = 0.0
        self._btn_flash_t = 0.0

    def start(self):
        self._thread = threading.Thread(
            target=self._run,
            daemon=True,
            name="pygame-ui"
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    # --------------------------------------------------
    # Main render loop
    # --------------------------------------------------

    def _run(self):
        pygame.init()
        screen = pygame.display.set_mode(
            (SCREEN_W, SCREEN_H),
            pygame.NOFRAME
        )
        pygame.display.set_caption("ReciTrack RVM")
        pygame.mouse.set_visible(False)

        fonts  = _load_fonts()
        clock  = pygame.time.Clock()

        # Off-screen surfaces
        cam_surf   = pygame.Surface((CAM_W, CAM_H))
        panel_surf = pygame.Surface((PANEL_W, PANEL_H))

        frame_count = 0

        while not self._stop.is_set():

            # ── Events ───────────────────────────────
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self._stop.set()
                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        self._stop.set()

                # Touch: el Touch Display 2 emite FINGERDOWN (SDL2,
                # coords normalizadas 0..1) y además el mouse emulado
                self._handle_touch(event)

            snap = self.shared_state.snapshot()
            now  = time.time()

            # ── Animation tick ────────────────────────
            self._pulse_t += 0.04
            if snap["state_name"] != self._last_state:
                self._last_state    = snap["state_name"]
                self._state_change_t = now

            state_age = now - self._state_change_t  # seconds in current state

            # ── Background ───────────────────────────
            screen.fill(BG)

            # ── Camera frame ─────────────────────────
            self._draw_camera(screen, cam_surf)

            # ── Right panel ──────────────────────────
            self._draw_panel(screen, panel_surf, fonts, snap,
                             state_age, now)

            # ── Divider line ─────────────────────────
            pygame.draw.line(screen, DIVIDER,
                             (CAM_W, 0), (CAM_W, SCREEN_H), 2)

            pygame.display.flip()
            clock.tick(30)
            frame_count += 1

        pygame.quit()

    # --------------------------------------------------
    # Touch handling
    # --------------------------------------------------

    def _handle_touch(self, event):
        if event.type == pygame.MOUSEBUTTONDOWN:
            pos = event.pos
        elif event.type == pygame.FINGERDOWN:
            pos = (int(event.x * SCREEN_W), int(event.y * SCREEN_H))
        else:
            return

        now = time.time()
        if now - self._last_touch_t < TOUCH_DEBOUNCE:
            return

        state = self.shared_state.snapshot()["state_name"]
        button = BUTTONS.get(state)

        if button and BTN_RECT.collidepoint(pos):
            self._last_touch_t = now
            self._btn_flash_t = now
            self.shared_state.push_ui_event(button[0])

    # --------------------------------------------------
    # Camera panel
    # --------------------------------------------------

    def _draw_camera(self, screen, cam_surf):
        try:
            frame = self.picam2.capture_array()           # (H, W, 4) BGRA
            # Picamera2 returns XBGR — convert to RGB for pygame
            rgb = frame[:, :, :3][:, :, ::-1]            # drop alpha, BGR→RGB
            # Resize to CAM_W x CAM_H if needed
            if rgb.shape[1] != CAM_W or rgb.shape[0] != CAM_H:
                surf = pygame.surfarray.make_surface(
                    np.transpose(
                        np.array(
                            pygame.transform.scale(
                                pygame.surfarray.make_surface(
                                    np.transpose(rgb, (1, 0, 2))
                                ),
                                (CAM_W, CAM_H)
                            )
                        ),
                        (1, 0, 2)
                    )
                )
            else:
                surf = pygame.surfarray.make_surface(
                    np.transpose(rgb, (1, 0, 2))
                )
            screen.blit(surf, (CAM_X, CAM_Y))

        except Exception:
            # If camera frame unavailable, show placeholder
            pygame.draw.rect(screen, (20, 24, 36),
                             (CAM_X, CAM_Y, CAM_W, CAM_H))

        # Vignette border around camera area
        pygame.draw.rect(screen, BG,
                         (0, 0, CAM_W, CAM_Y))           # top bar
        pygame.draw.rect(screen, BG,
                         (0, CAM_Y + CAM_H, CAM_W,
                          SCREEN_H - CAM_Y - CAM_H))     # bottom bar
        pygame.draw.rect(screen, DIVIDER,
                         (CAM_X, CAM_Y, CAM_W, CAM_H), 1)

    # --------------------------------------------------
    # Right panel
    # --------------------------------------------------

    def _draw_panel(self, screen, panel_surf, fonts, snap,
                    state_age, now):

        panel_surf.fill(PANEL_BG)
        pw = PANEL_W
        ph = PANEL_H

        state   = snap["state_name"]
        user    = snap["current_user"]
        conf    = snap["confidence"]
        weight  = snap["weight"]
        elapsed = snap["state_elapsed"]

        col = COL.get(state, DIM)

        # ── Header ───────────────────────────────────
        pygame.draw.rect(panel_surf, HEADER_BG,
                         (0, 0, pw, HEADER_H))
        pygame.draw.line(panel_surf, DIVIDER,
                         (0, HEADER_H), (pw, HEADER_H), 1)

        _render_text(panel_surf, fonts, "ReciTrack  RVM",
                     (18, HEADER_H // 2), size="label",
                     color=ACCENT, anchor="midleft", bold=True)

        user_str = user.upper() if user else "—"
        _render_text(panel_surf, fonts, user_str,
                     (pw - 18, HEADER_H // 2), size="label",
                     color=WHITE, anchor="topright")

        # ── State indicator dot + label ──────────────
        dot_y   = HEADER_H + 60
        dot_x   = 28

        # Pulsing dot
        pulse   = (1 + np.sin(self._pulse_t * 3)) / 2   # 0..1
        dot_r   = int(8 + pulse * 4)
        dot_col = _lerp_color(col, WHITE, pulse * 0.3)
        pygame.draw.circle(panel_surf, dot_col,
                           (dot_x, dot_y + 6), dot_r)

        _render_text(panel_surf, fonts,
                     LABELS.get(state, state),
                     (dot_x + 22, dot_y), size="label",
                     color=col, bold=True)

        # ── Hint text ────────────────────────────────
        hint_y = dot_y + 52
        hint   = HINTS.get(state, "")
        for i, line in enumerate(hint.split("\n")):
            _render_text(panel_surf, fonts, line,
                         (18, hint_y + i * 30),
                         size="state", color=WHITE)

        # ── REJECT_BOTTLE: weight callout ─────────────
        if state == "REJECT_BOTTLE":
            reject_y = hint_y + 110
            # Warning icon row
            _render_text(panel_surf, fonts, "⚠  LÍQUIDO DETECTADO",
                         (18, reject_y), size="small",
                         color=col, bold=True)
            # Detected weight value
            _render_text(panel_surf, fonts, "PESO DETECTADO",
                         (18, reject_y + 28), size="tiny", color=DIM)
            _render_text(panel_surf, fonts,
                         f"{weight:.3f} kg",
                         (18, reject_y + 46), size="big",
                         color=col, bold=True)
            # Sub-hint
            _render_text(panel_surf, fonts,
                         "Retira la botella del",
                         (18, reject_y + 106), size="small", color=DIM)
            _render_text(panel_surf, fonts,
                         "extremo de salida.",
                         (18, reject_y + 126), size="small", color=DIM)

        # ── Sesión: contador de botellas + barra de timeout ───
        if state == "WAIT_FOR_BOTTLE":
            sess = snap.get("session_bottles", 0)

            _render_text(panel_surf, fonts, "BOTELLAS EN ESTA SESIÓN",
                         (18, hint_y + 84), size="tiny", color=DIM)
            _render_text(panel_surf, fonts, f"{sess}",
                         (18, hint_y + 102), size="big",
                         color=col if sess > 0 else DIM, bold=True)
            bar_y = hint_y + 190
            bar_w = pw - 36
            bar_h = 10
            bar_x = 18
            progress  = min(elapsed / SESSION_TIMEOUT, 1.0)
            remaining = max(SESSION_TIMEOUT - elapsed, 0)

            # Track
            _draw_rounded_rect(panel_surf, DIVIDER,
                                (bar_x, bar_y, bar_w, bar_h), 5)
            # Fill — colour shifts red as time runs out
            fill_col = _lerp_color(col, (239, 68, 68), progress)
            fill_w   = max(int(bar_w * (1 - progress)), 0)
            if fill_w > 0:
                _draw_rounded_rect(panel_surf, fill_col,
                                   (bar_x, bar_y, fill_w, bar_h), 5)

            _render_text(panel_surf, fonts,
                         f"{remaining:.1f}s",
                         (bar_x + bar_w + 8,
                          bar_y - 1),
                         size="small", color=DIM)

        # ── SESSION_END: resumen del depósito ─────────
        if state == "SESSION_END":
            sess = snap.get("session_bottles", 0)
            _render_text(panel_surf, fonts, "TOTAL DEPOSITADO",
                         (18, hint_y + 84), size="tiny", color=DIM)
            _render_text(panel_surf, fonts,
                         f"{sess} botella{'s' if sess != 1 else ''}",
                         (18, hint_y + 102), size="big",
                         color=col, bold=True)

        # ── Sensor readings ──────────────────────────
        sensor_y = ph - 150

        pygame.draw.line(panel_surf, DIVIDER,
                         (18, sensor_y - 20),
                         (pw - 18, sensor_y - 20), 1)

        # Confidence
        conf_col = col if snap["bottle_detected"] else DIM
        _render_text(panel_surf, fonts, "CONFIDENCE",
                     (18, sensor_y), size="tiny", color=DIM)
        _render_text(panel_surf, fonts,
                     f"{conf * 100:.0f}%",
                     (18, sensor_y + 20), size="big",
                     color=conf_col, bold=True)

        # Weight
        wt_col = col if state == "REJECT_BOTTLE" else (ACCENT if weight > 0.01 else DIM)
        _render_text(panel_surf, fonts, "WEIGHT",
                     (pw // 2, sensor_y), size="tiny", color=DIM)
        _render_text(panel_surf, fonts,
                     f"{weight:.3f} kg",
                     (pw // 2, sensor_y + 20), size="big",
                     color=wt_col, bold=True)

        # ── Botón táctil del estado actual ───────────
        button = BUTTONS.get(state)
        if button:
            _, btn_label, btn_col = button
            local = pygame.Rect(BTN_RECT.x - PANEL_X, BTN_RECT.y,
                                BTN_RECT.w, BTN_RECT.h)
            # Flash breve al tocar
            pressed = (now - self._btn_flash_t) < 0.15
            fill = _lerp_color(btn_col, WHITE, 0.45) if pressed else btn_col
            _draw_rounded_rect(panel_surf, fill, local, 14)
            _render_text(panel_surf, fonts, btn_label,
                         (local.centerx, local.centery),
                         size="state", color=BG,
                         anchor="center", bold=True)

        # ── Backend connection indicator ─────────────
        online  = snap.get("backend_online", False)
        pending = snap.get("pending_deposits", 0)

        net_col = (34, 197, 94) if online else (239, 68, 68)
        net_txt = "ONLINE" if online else "OFFLINE"
        if pending > 0:
            net_txt += f"  ({pending} pendiente{'s' if pending != 1 else ''})"

        net_y = ph - 30
        pygame.draw.circle(panel_surf, net_col, (24, net_y + 7), 5)
        _render_text(panel_surf, fonts, net_txt,
                     (38, net_y), size="tiny", color=net_col)

        # ── Bottom accent bar ────────────────────────
        pygame.draw.rect(panel_surf, col,
                         (0, ph - 4, pw, 4))

        screen.blit(panel_surf, (PANEL_X, PANEL_Y))
