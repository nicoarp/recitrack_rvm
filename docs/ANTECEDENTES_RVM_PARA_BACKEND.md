# Antecedentes: máquina RVM ReciTrack → integración con backend recitrack2.0

Documento para el equipo/código del backend **recitrack2.0** (NestJS, desplegado en
Railway). Describe qué es la máquina, exactamente qué espera del backend y qué
pasos quedan pendientes del lado backend para el piloto.

Fuente de verdad del lado máquina: `src/backend_client.py` en el repo
`recitrack_rvm_git` (corre en la Raspberry Pi de la máquina).

---

## 1. Qué es la máquina

Máquina de recepción de envases (RVM) prototipo:

- **Hardware**: Raspberry Pi 5 + cámara Sony IMX500 (detección de botellas con
  modelo embebido), Arduino por serial (celda de carga + cinta transportadora),
  lector QR USB, pantalla con UI en pygame.
- **Software**: máquina de estados en Python. Flujo: usuario escanea su QR →
  se valida contra el backend → deposita botellas (cámara + peso confirman) →
  cada botella aceptada se reporta al backend.
- **Red**: solo hace conexiones HTTP **salientes**. No expone puertos, no
  necesita IP fija. Funciona por WiFi del local.
- **Identidad**: cada máquina tiene un `RVM_ID` = UUID de su registro en la
  tabla `collection_points` del backend, configurado localmente en un `.env`.

## 2. Contrato API que la máquina consume

La máquina llama exactamente **dos endpoints**. Cambiar rutas, payloads o la
semántica de los códigos de estado rompe la máquina.

### 2.1 `POST /rvm/validate-user`

Se llama de forma síncrona cuando el usuario escanea su QR (el QR físico
codifica el UUID puro del usuario).

Request:
```json
{ "qrCode": "<uuid-del-usuario>" }
```

Semántica que la máquina asume según el código de estado:

| Respuesta | Interpretación de la máquina |
|---|---|
| `200` + `{ "id": "<uuid>", "firstName": "..." }` | Usuario válido; muestra `firstName` en pantalla |
| `404` | Usuario no existe → rechaza el QR |
| `400` | Usuario inactivo → rechaza el QR |
| `5xx`, timeout o sin red | **Modo degradado**: acepta el UUID (bien formado) igual y encola los depósitos |

### 2.2 `POST /rvm/deposits`

Reporta cada botella aceptada. Lo envía un worker en segundo plano desde una
cola local persistente (ver §3), no en tiempo real necesariamente.

Request:
```json
{
  "userId":      "<uuid-usuario>",
  "rvmId":       "<uuid-collection-point>",
  "bottleCount": 1,
  "timestamp":   "2026-07-10T14:32:05.123456+00:00"
}
```

- `timestamp` es ISO-8601 en **UTC**, tomado en el momento físico del depósito.
- Semántica según código de estado:

| Respuesta | Comportamiento de la máquina |
|---|---|
| `2xx` | Marca el depósito como enviado (definitivo) |
| `4xx` | Lo descarta **para siempre** (`failed`) — no reintenta |
| `5xx`, timeout o sin red | Reintenta con backoff exponencial (5 s → máx 60 s) hasta lograr 2xx o 4xx |

✅ **Reintentos / idempotencia**: si el backend responde 2xx pero la respuesta
se pierde (timeout de lectura), la máquina reenvía el mismo depósito. El
backend ya implementa idempotencia por `(userId, rvmId, timestamp)`
(confirmado julio 2026), así que los reenvíos son inocuos.

## 3. Cola offline (implicancias para el backend)

Los depósitos se persisten primero en SQLite local (`data/deposits.db`); nunca
se pierden por caídas de red o del backend. Consecuencias:

- Al reconectarse, los depósitos pueden llegar **en ráfaga** y con timestamps
  de horas/días atrás → el backend debe usar el campo `timestamp` del payload,
  **no** la hora de recepción, para acreditar/registrar el depósito.
- En modo degradado (§2.1) la máquina acepta cualquier UUID bien formado sin
  validar. Si luego `POST /rvm/deposits` llega con un `userId` inexistente, el
  backend debe responder `4xx` — la máquina lo descarta y no insiste. Ese es el
  comportamiento esperado; solo hay que asegurarse de que no responda `5xx`
  en ese caso (quedaría reintentando para siempre).

## 4. Estado de la integración (actualizado 2026-07-10)

Todos los pasos del despliegue inicial están **completados y verificados**:

1. ✅ CollectionPoint de la máquina creado en la BD de producción:
   `211dfee8-6963-4adf-a74a-3ed7a3de72c0` ("RVM Prot/Pilot", Planta Santiago
   Centro; dirección/coords rotativas — se actualizan sin cambiar el UUID).
   Configurado como `RVM_ID` en el `.env` de la máquina.
2. ✅ `/rvm/validate-user` y `/rvm/deposits` expuestos en Railway
   (`https://backend-production-04e6.up.railway.app`) y verificados con la
   semántica de §2 (404 usuario inexistente, 4xx definitivo, etc.).
3. ✅ Idempotencia por `(userId, rvmId, timestamp)` implementada en el backend.
4. ✅ **Prueba física end-to-end exitosa (2026-07-10)**: QR real → botella →
   depósito reportado → visible en la app Android asociado a esta RVM.

## 5. Próxima mejora acordada: peso real en el depósito (`weightKg`)

Hoy la app muestra un peso **estimado** (0.03 kg) por botella. La máquina pesa
cada botella con celda de carga (ej. 0.012 kg reales en la prueba E2E) y va a
empezar a enviarlo en el payload de `POST /rvm/deposits`:

```json
{
  "userId":      "<uuid-usuario>",
  "rvmId":       "<uuid-collection-point>",
  "bottleCount": 1,
  "weightKg":    0.012,
  "timestamp":   "..."
}
```

Lo que necesita el backend:

- Aceptar `weightKg` como campo **opcional** (float, kilogramos). Si no viene,
  comportamiento actual (compatibilidad: máquinas con software anterior o
  depósitos encolados antes del cambio no lo traen).
- Usar `weightKg` en la app / reportes en lugar del estimado de 0.03 kg.
- No debe volverse obligatorio en validación (un 400 por falta de `weightKg`
  descartaría depósitos legítimos encolados con el formato viejo).

## 6. Etapa siguiente (acordada, NO para ahora): API key por máquina

Hoy los endpoints `/rvm/*` son públicos. Plan acordado para después del primer
despliegue:

- El backend agrega un campo `apiKey` (o tabla aparte) asociado al
  CollectionPoint y valida un header `X-Api-Key` en ambos endpoints `/rvm/*`.
- La máquina agregará `RVM_API_KEY` a su `.env` y enviará el header en cada
  request (cambio de ~5 líneas en `backend_client.py`, ya previsto).
- Sin el header o con key inválida → `401` (la máquina lo tratará como 4xx).

---

*Generado desde el repo de la máquina (`recitrack_rvm_git`), julio 2026.*
