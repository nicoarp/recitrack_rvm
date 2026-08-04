# src/config.py
#
# Configuración de la máquina RVM, leída desde un archivo .env plano
# (KEY=VALUE). Copiar .env.example a .env y completar los valores.

import os


def _load_env(path=".env"):
    """Parser mínimo de .env: KEY=VALUE, ignora comentarios y líneas vacías."""
    env = {}
    if not os.path.exists(path):
        return env
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip().strip('"').strip("'")
    return env


_env = _load_env()

# URL base del backend recitrack2.0 (NestJS, puerto 3001)
BACKEND_URL = _env.get("BACKEND_URL", "http://localhost:3001")

# UUID del CollectionPoint que identifica a ESTA máquina en el backend
RVM_ID = _env.get("RVM_ID", "")

# Ruta de la base SQLite con la cola local de depósitos
DEPOSITS_DB = _env.get("DEPOSITS_DB", "data/deposits.db")

# Timeouts HTTP (connect, read) en segundos. Defaults pensados para
# backend en internet (Railway): TLS + latencia + posible cold start.
HTTP_CONNECT_TIMEOUT = float(_env.get("HTTP_CONNECT_TIMEOUT", "5"))
HTTP_READ_TIMEOUT = float(_env.get("HTTP_READ_TIMEOUT", "10"))

if not RVM_ID:
    print("⚠️  RVM_ID no configurado en .env — los depósitos al backend fallarán (400).")
