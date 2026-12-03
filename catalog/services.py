import logging

from django.contrib.postgres.search import SearchQuery, SearchRank
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import F, Q, QuerySet
from django.http import FileResponse, Http404
from django.utils.text import slugify

from accounts.permissions import ROLES_GESTION, user_has_any_role

from .models import Documento

logger = logging.getLogger(__name__)

ALLOWED_STATE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    Documento.Estado.BORRADOR: (
        Documento.Estado.PUBLICADO,
        Documento.Estado.ARCHIVADO,
    ),
    Documento.Estado.PUBLICADO: (Documento.Estado.ARCHIVADO,),
    Documento.Estado.ARCHIVADO: (Documento.Estado.PUBLICADO,),
}

STATE_TRANSITION_UI: dict[tuple[str, str], dict[str, str]] = {
    (Documento.Estado.BORRADOR, Documento.Estado.PUBLICADO): {
        "label": "Publicar documento",
        "style": "primario",
        "confirm": (
            "¿Confirma publicar este documento? Pasará a ser visible para todos los usuarios "
            "autorizados y no podrá regresar a borrador."
        ),
    },
    (Documento.Estado.BORRADOR, Documento.Estado.ARCHIVADO): {
        "label": "Archivar borrador",
        "style": "secundario",
        "confirm": "¿Confirma archivar este borrador? No aparecerá en el catálogo público.",
    },
    (Documento.Estado.PUBLICADO, Documento.Estado.ARCHIVADO): {
        "label": "Archivar documento",
        "style": "peligro",
        "confirm": (
            "¿Confirma archivar este documento publicado? Dejará de ser visible para "
            "estudiantes y tutores."
        ),
    },
    (Documento.Estado.ARCHIVADO, Documento.Estado.PUBLICADO): {
        "label": "Reactivar como publicado",
        "style": "primario",
        "confirm": "¿Confirma reactivar este documento como publicado en el catálogo?",
    },
}

STRICT_FLOW_EXPLANATION = (
    "Flujo estricto de estados: un Borrador puede publicarse o archivarse; un documento "
    "Publicado solo puede archivarse y no regresa a borrador para preservar citas e "
    "historial; un documento Archivado puede reactivarse directamente como Publicado."
)


def user_can_manage_documents(user) -> bool:
    """Indica si el usuario puede gestionar documentos y ver todos los estados."""
    return user_has_any_role(user, ROLES_GESTION)


def visible_documents_queryset(user) -> QuerySet[Documento]:
    """Retorna el queryset de documentos visibles según el rol del usuario."""
    qs = Documento.objects.select_related("categoria", "linea", "subido_por").prefetch_related(
        "autores", "tutores"
    )
    if not user_can_manage_documents(user):
        qs = qs.filter(estado=Documento.Estado.PUBLICADO)
    return qs


def validate_state_transition(current_state: str, target_state: str) -> str:
    """Valida que el cambio de estado respete el flujo estricto del repositorio."""
    if target_state not in Documento.Estado.values:
        raise ValidationError(
            "Estado inválido. Valores permitidos: borrador, publicado o archivado."
        )
    if current_state == target_state:
        raise ValidationError(f"El documento ya se encuentra en estado «{current_state}».")

    allowed = ALLOWED_STATE_TRANSITIONS.get(current_state, ())
    if target_state not in allowed:
        if target_state == Documento.Estado.BORRADOR:
            raise ValidationError(
                f"Transición no permitida: un documento en estado «{current_state}» no puede "
                "regresar a «borrador» para preservar la trazabilidad bibliográfica."
            )
        allowed_text = ", ".join(allowed) or "ninguno"
        raise ValidationError(
            f"Transición no permitida de «{current_state}» a «{target_state}». "
            f"Transiciones válidas: {allowed_text}."
        )
    return target_state


def transition_document_state(documento: Documento, target_state: str, actor) -> Documento:
    """Ejecuta de forma atómica una transición estricta de estado con registro de auditoría."""
    with transaction.atomic():
        locked = Documento.objects.select_for_update().get(pk=documento.pk)
        previous = locked.estado
        validate_state_transition(previous, target_state)
        locked.estado = target_state
        locked.save(update_fields=["estado"])

    logger.info(
        "Documento id=%s cambio estado %s -> %s por usuario_id=%s",
        locked.pk,
        previous,
        target_state,
        getattr(actor, "pk", None),
    )
    return locked


def get_allowed_transitions_for_ui(current_state: str) -> list[dict[str, str]]:
    """Devuelve las acciones permitidas desde un estado dado para renderizar controles en UI."""
    actions = []
    for target in ALLOWED_STATE_TRANSITIONS.get(current_state, ()):
        meta = STATE_TRANSITION_UI.get((current_state, target))
        if meta:
            actions.append({"target": target, **meta})
    return actions


def search_documents(
    queryset: QuerySet[Documento],
    *,
    q: str = "",
    categoria_id: int | str | None = None,
    linea_id: int | str | None = None,
    anio: int | str | None = None,
    anio_desde: int | str | None = None,
    anio_hasta: int | str | None = None,
    estado: str = "",
    can_manage: bool = False,
    ordering: str = "recientes",
) -> QuerySet[Documento]:
    """Aplica búsqueda full-text sobre documento_vector, filtros y ordenamiento seguro."""
    qs = queryset
    query_text = (q or "").strip()

    if categoria_id is not None and str(categoria_id).isdigit():
        qs = qs.filter(categoria_id=int(categoria_id))
    if linea_id is not None and str(linea_id).isdigit():
        qs = qs.filter(linea_id=int(linea_id))
    if anio is not None and str(anio).isdigit():
        qs = qs.filter(anio_publicacion=int(anio))
    if anio_desde is not None and str(anio_desde).isdigit():
        qs = qs.filter(anio_publicacion__gte=int(anio_desde))
    if anio_hasta is not None and str(anio_hasta).isdigit():
        qs = qs.filter(anio_publicacion__lte=int(anio_hasta))

    cleaned_estado = (estado or "").strip()
    if cleaned_estado and cleaned_estado in Documento.Estado.values:
        if can_manage or cleaned_estado == Documento.Estado.PUBLICADO:
            qs = qs.filter(estado=cleaned_estado)
        else:
            qs = qs.none()

    if query_text:
        if connection.vendor == "postgresql":
            search_query = SearchQuery(query_text, config="spanish", search_type="websearch")
            qs = qs.filter(documento_vector=search_query).annotate(
                search_rank=SearchRank(F("documento_vector"), search_query)
            )
        else:
            qs = qs.filter(
                Q(titulo__icontains=query_text)
                | Q(resumen__icontains=query_text)
                | Q(palabras_clave__icontains=query_text)
            )

    if ordering == "relevancia" and query_text and connection.vendor == "postgresql":
        return qs.order_by("-search_rank", "-anio_publicacion", "-id")
    if ordering in {"leidos", "vistas"}:
        return qs.order_by("-vistas_contador", "-anio_publicacion", "-id")
    if ordering == "titulo":
        return qs.order_by("titulo", "id")
    return qs.order_by("-anio_publicacion", "-fecha_subida", "-id")


def build_download_filename(documento: Documento) -> str:
    """Genera un nombre de archivo seguro y legible para descarga/visor."""
    slug = slugify(documento.titulo)[:80]
    base = slug or f"documento-{documento.pk}"
    return f"{base}.pdf"


def stream_document_pdf_response(documento: Documento, *, attachment: bool) -> FileResponse:
    """Entrega el PDF almacenado vía streaming sin exponer URLs internas de MinIO."""
    if not documento.archivo or not documento.archivo.name:
        raise Http404("El documento no tiene un archivo PDF asociado.")

    try:
        file_handle = documento.archivo.open("rb")
    except Exception as exc:
        logger.warning("No se pudo abrir PDF de documento_id=%s: %s", documento.pk, exc)
        raise Http404("El archivo PDF solicitado no está disponible en el almacenamiento.") from exc

    response = FileResponse(
        file_handle,
        as_attachment=attachment,
        filename=build_download_filename(documento),
        content_type="application/pdf",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    if not attachment:
        response["X-Frame-Options"] = "SAMEORIGIN"
    return response


def cleanup_storage_object(storage, file_name: str | None) -> None:
    """Elimina un archivo huérfano en object storage si falla el guardado o al reemplazar."""
    if not storage or not file_name:
        return
    try:
        if storage.exists(file_name):
            storage.delete(file_name)
    except Exception as exc:
        logger.warning("No se pudo limpiar objeto %s en storage: %s", file_name, exc)


def build_sample_pdf_bytes(title: str, subtitle: str) -> bytes:
    """Genera un PDF %PDF-1.4 válido y liviano para pruebas y documentos semilla."""
    safe_title = title.encode("latin-1", "replace").decode("latin-1")
    safe_sub = subtitle.encode("latin-1", "replace").decode("latin-1")
    safe_title = safe_title.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    safe_sub = safe_sub.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream = (
        "BT /F1 14 Tf 50 750 Td (UNITECa - Repositorio Digital de TEG) Tj "
        f"0 -28 Td /F1 12 Tf ({safe_title[:85]}) Tj "
        f"0 -22 Td /F1 10 Tf ({safe_sub[:95]}) Tj ET"
    )
    obj3 = (
        "3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n"
    )
    objects = [
        "1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        "2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        obj3,
        f"4 0 obj << /Length {len(stream)} >> stream\n{stream}\nendstream\nendobj\n",
        "5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    header = "%PDF-1.4\n"
    offsets = []
    pos = len(header)
    for obj in objects:
        offsets.append(pos)
        pos += len(obj)

    xref_pos = pos
    xref = f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    for off in offsets:
        xref += f"{off:010d} 00000 n \n"
    trailer = "\n".join(
        [
            f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>",
            "startxref",
            str(xref_pos),
            "%%EOF",
            "",
        ]
    )
    return (header + "".join(objects) + xref + trailer).encode("latin-1")
