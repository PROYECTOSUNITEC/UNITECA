import os
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError

PDF_MAGIC_BYTES = b"%PDF-"
ALLOWED_PDF_CONTENT_TYPES = {
    "",
    "application/pdf",
    "application/x-pdf",
    "application/acrobat",
    "applications/vnd.pdf",
    "application/octet-stream",
}
DEFAULT_MAX_PDF_BYTES = 25 * 1024 * 1024  # 25 MiB


def get_max_pdf_upload_bytes() -> int:
    """Retorna el tamaño máximo permitido en bytes para archivos PDF."""
    raw = getattr(settings, "MAX_PDF_UPLOAD_BYTES", None) or os.environ.get(
        "MAX_PDF_UPLOAD_BYTES", DEFAULT_MAX_PDF_BYTES
    )
    try:
        value = int(raw)
        return value if value > 0 else DEFAULT_MAX_PDF_BYTES
    except (TypeError, ValueError):
        return DEFAULT_MAX_PDF_BYTES


def validate_pdf_file(uploaded_file):
    """Valida extensión, tamaño y firma binaria real (%PDF-) de un archivo subido."""
    if uploaded_file is None:
        raise ValidationError("Debe adjuntar un archivo PDF válido.")

    filename = getattr(uploaded_file, "name", "") or ""
    if Path(filename).suffix.lower() != ".pdf":
        raise ValidationError("Formato no permitido: el archivo debe tener extensión .pdf.")

    size = getattr(uploaded_file, "size", None)
    if size is None or size <= 0:
        raise ValidationError("El archivo PDF está vacío.")

    max_bytes = get_max_pdf_upload_bytes()
    if size > max_bytes:
        max_mb = max_bytes / (1024 * 1024)
        raise ValidationError(
            f"El archivo excede el tamaño máximo permitido ({max_mb:.0f} MB)."
        )

    content_type = (getattr(uploaded_file, "content_type", "") or "").lower().strip()
    if content_type not in ALLOWED_PDF_CONTENT_TYPES:
        raise ValidationError("Tipo MIME no permitido: solo se aceptan documentos PDF.")

    current_pos = None
    try:
        current_pos = uploaded_file.tell()
    except (AttributeError, OSError):
        current_pos = None

    try:
        uploaded_file.seek(0)
        header = uploaded_file.read(len(PDF_MAGIC_BYTES))
    except (AttributeError, OSError) as exc:
        raise ValidationError("No se pudo leer el contenido del archivo PDF.") from exc
    finally:
        try:
            uploaded_file.seek(0 if current_pos is None else current_pos)
        except (AttributeError, OSError):
            pass

    if header != PDF_MAGIC_BYTES:
        raise ValidationError(
            "El archivo no contiene una firma PDF válida (%PDF-). "
            "Verifique que no esté dañado ni adulterado."
        )
    return uploaded_file


def assign_safe_pdf_filename(uploaded_file) -> None:
    """Asigna un nombre UUID seguro al archivo antes de guardarlo en object storage."""
    if uploaded_file is not None:
        uploaded_file.name = f"{uuid.uuid4().hex}.pdf"
