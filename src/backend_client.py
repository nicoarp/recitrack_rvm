# src/backend_client.py
#
# Cliente HTTP hacia el backend recitrack2.0 (NestJS) + cola SQLite offline.
#
# Diseño:
#   - validate_user() es síncrono con timeout corto (se llama desde WAIT_FOR_QR).
#     Si no hay red, entra en modo degradado: acepta UUIDs bien formados.
#   - enqueue_deposit() solo inserta en SQLite y despierta al worker;
#     nunca bloquea ni lanza excepciones hacia la máquina de estados.
#   - Un worker thread (daemon) envía los depósitos pendientes con
#     backoff exponencial. Un depósito se marca 'sent' solo tras un 2xx.
#     Errores 4xx son definitivos ('failed'); errores de red/5xx se reintentan.

import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone

import requests


class BackendClient:

    BACKOFF_INITIAL = 5.0    # segundos
    BACKOFF_MAX = 60.0
    IDLE_WAIT = 30.0         # espera del worker cuando no hay pendientes

    def __init__(self, base_url, rvm_id,
                 db_path="data/deposits.db",
                 request_timeout=(2, 3)):
        self.base_url = base_url.rstrip("/")
        self.rvm_id = rvm_id
        self.db_path = db_path
        self.request_timeout = request_timeout  # (connect, read)

        self._stop_event = threading.Event()
        self._wakeup_event = threading.Event()
        self._worker = None

        # Estado cacheado para la UI (no toca SQLite por tick)
        self._status_lock = threading.Lock()
        self._online = False
        self._pending = 0

    # --------------------------------------------------
    # Ciclo de vida
    # --------------------------------------------------

    def start(self):
        self._init_db()
        self._refresh_pending_count()
        self._worker = threading.Thread(
            target=self._worker_loop,
            daemon=True,
            name="backend-worker"
        )
        self._worker.start()
        print(f"🌐 BackendClient iniciado → {self.base_url} "
              f"({self._pending} depósitos pendientes)")

    def stop(self):
        self._stop_event.set()
        self._wakeup_event.set()
        if self._worker:
            self._worker.join(timeout=2)

    # --------------------------------------------------
    # SQLite
    # --------------------------------------------------

    def _init_db(self):
        db_dir = os.path.dirname(self.db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS deposits (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id      TEXT    NOT NULL,
                    rvm_id       TEXT    NOT NULL,
                    bottle_count INTEGER NOT NULL DEFAULT 1,
                    timestamp    TEXT    NOT NULL,
                    status       TEXT    NOT NULL DEFAULT 'pending',
                    attempts     INTEGER NOT NULL DEFAULT 0,
                    last_error   TEXT,
                    created_at   TEXT    NOT NULL DEFAULT (datetime('now')),
                    sent_at      TEXT
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_deposits_status "
                "ON deposits(status)"
            )

    def _connect(self):
        # Conexión por operación: enqueue (main thread) y worker
        # usan conexiones separadas — seguro entre threads.
        return sqlite3.connect(self.db_path, timeout=5)

    def _refresh_pending_count(self):
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM deposits WHERE status = 'pending'"
                ).fetchone()
            with self._status_lock:
                self._pending = row[0]
        except Exception as e:
            print(f"[BACKEND] Error contando pendientes: {e}")

    # --------------------------------------------------
    # Estado para la UI (valores cacheados)
    # --------------------------------------------------

    def is_online(self):
        with self._status_lock:
            return self._online

    def pending_count(self):
        with self._status_lock:
            return self._pending

    def _set_online(self, online):
        with self._status_lock:
            self._online = online

    # --------------------------------------------------
    # Validación de usuario (síncrona, desde WAIT_FOR_QR)
    # --------------------------------------------------

    def validate_user(self, qr_code):
        """
        El QR físico codifica el UUID puro del usuario.
        Retorna:
          {"ok": True,  "user_id", "first_name", "offline": bool}
          {"ok": False, "reason": "invalid_format" | "not_found" | "inactive"}
        """
        qr_code = (qr_code or "").strip()

        try:
            uuid.UUID(qr_code)
        except (ValueError, AttributeError):
            return {"ok": False, "reason": "invalid_format"}

        try:
            resp = requests.post(
                f"{self.base_url}/rvm/validate-user",
                json={"qrCode": qr_code},
                timeout=self.request_timeout,
            )

            if resp.status_code == 404:
                self._set_online(True)
                return {"ok": False, "reason": "not_found"}

            if resp.status_code == 400:
                self._set_online(True)
                return {"ok": False, "reason": "inactive"}

            resp.raise_for_status()  # 5xx → modo degradado (except de abajo)

            data = resp.json()
            self._set_online(True)
            return {
                "ok": True,
                "user_id": data["id"],
                "first_name": data.get("firstName") or "Usuario",
                "offline": False,
            }

        except (requests.RequestException, ValueError, KeyError) as e:
            # Sin red / backend caído / respuesta malformada → modo degradado:
            # el UUID ya está bien formado, se acepta y el depósito se encola.
            print(f"[BACKEND] ⚠️ Sin conexión ({type(e).__name__}) — modo degradado")
            self._set_online(False)
            return {
                "ok": True,
                "user_id": qr_code,
                "first_name": "Usuario",
                "offline": True,
            }

    # --------------------------------------------------
    # Cola de depósitos
    # --------------------------------------------------

    def enqueue_deposit(self, user_id, bottle_count=1):
        """Inserta el depósito en la cola local y despierta al worker.
        Nunca lanza excepciones hacia la máquina de estados."""
        try:
            ts = datetime.now(timezone.utc).isoformat()
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO deposits (user_id, rvm_id, bottle_count, timestamp) "
                    "VALUES (?, ?, ?, ?)",
                    (user_id, self.rvm_id, bottle_count, ts),
                )
            with self._status_lock:
                self._pending += 1
            print(f"📨 Depósito encolado (user={user_id[:8]}…, botellas={bottle_count})")
            self._wakeup_event.set()
        except Exception as e:
            print(f"[BACKEND] ❌ Error encolando depósito: {e}")

    # --------------------------------------------------
    # Worker de envío
    # --------------------------------------------------

    def _worker_loop(self):
        backoff = self.BACKOFF_INITIAL

        while not self._stop_event.is_set():

            sent_any, had_network_error = self._flush_pending()

            if had_network_error:
                # Backend inalcanzable: esperar con backoff exponencial
                wait = backoff
                backoff = min(backoff * 2, self.BACKOFF_MAX)
            else:
                # Todo enviado (o nada que enviar): espera tranquila
                backoff = self.BACKOFF_INITIAL
                wait = self.IDLE_WAIT

            # wait() retorna antes si llega un depósito nuevo o un stop
            self._wakeup_event.wait(timeout=wait)
            self._wakeup_event.clear()

    def _flush_pending(self):
        """Intenta enviar todos los pendientes en orden.
        Retorna (sent_any, had_network_error)."""
        sent_any = False

        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT id, user_id, rvm_id, bottle_count, timestamp "
                    "FROM deposits WHERE status = 'pending' ORDER BY id"
                ).fetchall()
        except Exception as e:
            print(f"[BACKEND] Error leyendo cola: {e}")
            return False, False

        for dep_id, user_id, rvm_id, bottle_count, ts in rows:
            if self._stop_event.is_set():
                break

            payload = {
                "userId": user_id,
                "rvmId": rvm_id,
                "bottleCount": bottle_count,
                "timestamp": ts,
            }

            try:
                resp = requests.post(
                    f"{self.base_url}/rvm/deposits",
                    json=payload,
                    timeout=self.request_timeout,
                )
            except requests.RequestException as e:
                # Sin red: dejar 'pending' y cortar el lote (backoff)
                self._set_online(False)
                self._mark_attempt(dep_id, f"red: {type(e).__name__}")
                return sent_any, True

            self._set_online(True)

            if 200 <= resp.status_code < 300:
                self._mark_sent(dep_id)
                sent_any = True
                print(f"✅ Depósito #{dep_id} reportado al backend")

            elif 400 <= resp.status_code < 500:
                # El backend rechazó el payload: reintentar es inútil
                body = resp.text[:200]
                self._mark_failed(dep_id, f"HTTP {resp.status_code}: {body}")
                print(f"❌ Depósito #{dep_id} rechazado por el backend "
                      f"(HTTP {resp.status_code}): {body}")

            else:
                # 5xx: error transitorio del servidor → reintentar después
                self._mark_attempt(dep_id, f"HTTP {resp.status_code}")
                return sent_any, True

        return sent_any, False

    def _mark_sent(self, dep_id):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE deposits SET status='sent', sent_at=?, "
                "attempts = attempts + 1 WHERE id=?",
                (now, dep_id),
            )
        with self._status_lock:
            self._pending = max(self._pending - 1, 0)

    def _mark_failed(self, dep_id, error):
        with self._connect() as conn:
            conn.execute(
                "UPDATE deposits SET status='failed', last_error=?, "
                "attempts = attempts + 1 WHERE id=?",
                (error, dep_id),
            )
        with self._status_lock:
            self._pending = max(self._pending - 1, 0)

    def _mark_attempt(self, dep_id, error):
        with self._connect() as conn:
            conn.execute(
                "UPDATE deposits SET last_error=?, attempts = attempts + 1 "
                "WHERE id=?",
                (error, dep_id),
            )


# --------------------------------------------------
# Prueba manual standalone (sin hardware):
#   python3 -m src.backend_client [uuid-usuario-real]
# Requiere el backend corriendo y .env con BACKEND_URL y RVM_ID.
# --------------------------------------------------

if __name__ == "__main__":
    import sys
    from src import config

    client = BackendClient(config.BACKEND_URL, config.RVM_ID,
                           db_path=config.DEPOSITS_DB,
                           request_timeout=(config.HTTP_CONNECT_TIMEOUT,
                                            config.HTTP_READ_TIMEOUT))
    client.start()

    print("\n--- validate_user: formato inválido ---")
    print(client.validate_user("no-soy-un-uuid"))

    print("\n--- validate_user: UUID inexistente ---")
    print(client.validate_user(str(uuid.uuid4())))

    if len(sys.argv) > 1:
        real_uuid = sys.argv[1]
        print(f"\n--- validate_user: usuario real {real_uuid} ---")
        result = client.validate_user(real_uuid)
        print(result)

        if result["ok"]:
            print("\n--- enqueue_deposit x2 ---")
            client.enqueue_deposit(result["user_id"], bottle_count=1)
            client.enqueue_deposit(result["user_id"], bottle_count=1)

            print("Esperando al worker (10s)…")
            time.sleep(10)
            print(f"online={client.is_online()} pendientes={client.pending_count()}")
    else:
        print("\n(Pasa un UUID de usuario real como argumento para probar depósitos)")

    client.stop()
    print("Fin de la prueba.")
