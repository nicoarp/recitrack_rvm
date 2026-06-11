import qrcode
import os

# ── Configuración ──────────────────────────────────────────
textos = [
    "user-001",
]

# Carpeta donde se guardarán los QR (misma ubicación del script)
carpeta = os.path.dirname(os.path.abspath(__file__))
# ──────────────────────────────────────────────────────────


def generar_qr(texto: str, carpeta: str) -> str:
    """Genera un QR a partir de texto y lo guarda como PNG."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=4,
    )
    qr.add_data(texto)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")

    # Nombre de archivo seguro (reemplaza caracteres especiales)
    nombre = texto.replace("/", "_").replace("\\", "_").replace(":", "_")
    ruta = os.path.join(carpeta, f"{nombre}.png")
    img.save(ruta)
    return ruta


if __name__ == "__main__":
    print(f"Guardando QRs en: {carpeta}\n")
    for texto in textos:
        ruta = generar_qr(texto, carpeta)
        print(f"  ✓ {texto}  →  {os.path.basename(ruta)}")
    print("\nListo.")