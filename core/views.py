import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Max, Min, Q, Sum
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from rest_framework.decorators import api_view
from rest_framework.response import Response

from accounts.permissions import (
    ROL_ADMIN,
    ROL_COORDINADOR,
    get_user_profile,
    render_forbidden,
    role_required,
)
from catalog.forms import DocumentoWebForm
from catalog.models import CategoriaDocumento, Documento, LineaInvestigacion
from catalog.services import (
    ALLOWED_STATE_TRANSITIONS,
    STRICT_FLOW_EXPLANATION,
    build_download_filename,
    cleanup_storage_object,
    get_allowed_transitions_for_ui,
    search_documents,
    stream_document_pdf_response,
    transition_document_state,
    visible_documents_queryset,
)
from catalog.validators import get_max_pdf_upload_bytes

logger = logging.getLogger(__name__)

ROLE_MATRIX = [
    {
        "name": "Estudiante",
        "key": "estudiante",
        "summary": "Consulta del catálogo general y lectura completa en el visor en línea.",
        "permissions": ["Búsqueda en el catálogo", "Lectura en visor en línea", "Cita APA 7"],
        "restriction": "Sin descarga local de archivos",
    },
    {
        "name": "Personal Académico",
        "key": "academico",
        "summary": "Docentes, tutores y jurados examinadores con permiso de descarga.",
        "permissions": [
            "Búsqueda y lectura en línea",
            "Descarga del tomo en PDF",
            "Acceso a trabajos publicados",
        ],
        "restriction": "Acceso completo de lectura y descarga",
    },
    {
        "name": "Administrador",
        "key": "admin",
        "summary": "Personal encargado del registro, catalogación y preservación digital.",
        "permissions": [
            "Depósito de nuevos documentos PDF",
            "Edición de fichas bibliográficas",
            "Control de ciclo borrador → publicado → archivado",
        ],
        "restriction": "Control y gestión del repositorio",
    },
]

_SPINE_COLORS = (
    "#12409A",
    "#1D5B79",
    "#8E2C24",
    "#2F5D50",
    "#5B4B8A",
    "#8C5A2B",
)

_ORDENES_BASE = [
    ("recientes", "Más recientes"),
    ("leidos", "Más consultados"),
    ("titulo", "Título A–Z"),
]


def _format_size(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024)
    if mb >= 1:
        return f"{mb:.1f}".replace(".", ",") + " MB"
    kb = max(1, num_bytes // 1024)
    return f"{kb} KB"


def _safe_file_size_label(documento: Documento) -> str:
    if not documento.archivo or not documento.archivo.name:
        return "Sin archivo"
    try:
        return _format_size(documento.archivo.size)
    except Exception:
        return "PDF"


def _present_documento(doc: Documento, *, include_size: bool = False) -> dict:
    autores = [u.get_full_name() or u.email for u in doc.autores.all()]
    tutores = [u.get_full_name() or u.email for u in doc.tutores.all()]
    subido_por = doc.subido_por.get_full_name() or doc.subido_por.email
    autores_texto = ", ".join(autores) if autores else f"Registrado por {subido_por}"
    tutores_texto = ", ".join(tutores) if tutores else "Por asignar"
    institucion = doc.institucion or "Universidad Tecnológica del Centro"
    claves = [c.strip() for c in doc.palabras_clave.split(",") if c.strip()]
    autores_apa = ", ".join(autores) if autores else subido_por
    color_idx = (doc.categoria_id or 0) % len(_SPINE_COLORS)

    return {
        "id": doc.pk,
        "codigo": f"DOC-{doc.anio_publicacion}-{doc.pk:04d}",
        "titulo": doc.titulo,
        "resumen": doc.resumen,
        "categoria": doc.categoria.nombre,
        "categoria_id": doc.categoria_id,
        "linea": doc.linea.nombre,
        "linea_id": doc.linea_id,
        "institucion": institucion,
        "anio": doc.anio_publicacion,
        "palabras_clave": claves,
        "vistas": doc.vistas_contador,
        "estado": doc.estado,
        "estado_display": doc.get_estado_display(),
        "fecha_subida": doc.fecha_subida,
        "subido_por": subido_por,
        "autores": autores,
        "autores_texto": autores_texto,
        "tutores": tutores,
        "tutores_texto": tutores_texto,
        "color_acento": _SPINE_COLORS[color_idx],
        "archivo_nombre": build_download_filename(doc),
        "archivo_disponible": bool(doc.archivo and doc.archivo.name),
        "peso_pdf": _safe_file_size_label(doc) if include_size else "PDF",
        "visor_url": f"{reverse('descargar_archivo', args=[doc.pk, 'pdf'])}?modo=inline",
        "descarga_url": f"{reverse('descargar_archivo', args=[doc.pk, 'pdf'])}?modo=download",
        "cita_apa": (
            f"{autores_apa} ({doc.anio_publicacion}). {doc.titulo}. "
            f"[{doc.categoria.nombre}, {institucion}]. UNITECa."
        ),
    }


def _first_form_error(form: DocumentoWebForm, fallback: str) -> str:
    for errors in form.errors.values():
        if errors:
            return str(errors[0])
    return fallback


def _save_documento_from_form(
    form: DocumentoWebForm, user, existing_doc: Documento | None = None
) -> Documento:
    is_new = existing_doc is None
    has_new_file = "archivo" in form.files
    old_name = existing_doc.archivo.name if (existing_doc and existing_doc.archivo) else None
    old_storage = existing_doc.archivo.storage if (existing_doc and existing_doc.archivo) else None

    instance = form.save(commit=False)
    if is_new:
        instance.subido_por = user

    try:
        with transaction.atomic():
            instance.save()
            if has_new_file and old_name and instance.archivo.name != old_name:
                transaction.on_commit(lambda: cleanup_storage_object(old_storage, old_name))
    except Exception:
        if has_new_file and instance.archivo and instance.archivo.name != old_name:
            cleanup_storage_object(instance.archivo.storage, instance.archivo.name)
        raise

    logger.info(
        "Documento id=%s %s estado=%s por usuario_id=%s",
        instance.pk,
        "creado" if is_new else "actualizado",
        instance.estado,
        user.pk,
    )
    return instance


@api_view(["GET"])
def hello_world(request: HttpRequest) -> Response:
    return Response({"message": "UNITECa API operativa"})


@login_required
def dashboard_view(request: HttpRequest) -> HttpResponse:
    current_user = get_user_profile(request.user)
    can_manage = current_user["can_manage"]

    consulta = request.GET.get("q", "").strip()
    categoria_sel = request.GET.get("categoria", "").strip()
    linea_sel = request.GET.get("linea", "").strip()
    desde = request.GET.get("desde", "").strip()
    hasta = request.GET.get("hasta", "").strip()
    estado_sel = request.GET.get("estado", "").strip() if can_manage else ""
    default_orden = "relevancia" if consulta else "recientes"
    orden = request.GET.get("orden", default_orden).strip() or default_orden

    base_qs = visible_documents_queryset(request.user)
    stats = base_qs.aggregate(
        min_y=Min("anio_publicacion"),
        max_y=Max("anio_publicacion"),
        total_vistas=Sum("vistas_contador"),
    )
    total_tegs = base_qs.count()

    filtered_qs = search_documents(
        base_qs,
        q=consulta,
        categoria_id=categoria_sel,
        linea_id=linea_sel,
        anio_desde=desde,
        anio_hasta=hasta,
        estado=estado_sel,
        can_manage=can_manage,
        ordering=orden,
    )

    paginator = Paginator(filtered_qs, 8)
    page_obj = paginator.get_page(request.GET.get("page"))
    tegs = [_present_documento(doc) for doc in page_obj.object_list]

    ordenes = ([("relevancia", "Relevancia")] + _ORDENES_BASE) if consulta else list(_ORDENES_BASE)
    if orden not in {key for key, _ in ordenes}:
        orden = default_orden

    params_copy = request.GET.copy()
    params_copy.pop("page", None)
    query_without_page = params_copy.urlencode()

    current_year = timezone.now().year
    context = {
        "current_user": current_user,
        "tegs": tegs,
        "page_obj": page_obj,
        "total_resultados": paginator.count,
        "total_tegs": total_tegs,
        "total_lecturas": stats["total_vistas"] or 0,
        "anio_min": stats["min_y"] or 2020,
        "anio_max": stats["max_y"] or current_year,
        "current_year": current_year,
        "categorias": CategoriaDocumento.objects.order_by("nombre", "id"),
        "lineas": LineaInvestigacion.objects.order_by("nombre", "id"),
        "estados": Documento.Estado.choices,
        "ordenes": ordenes,
        "hay_filtros": bool(consulta or categoria_sel or linea_sel or desde or hasta or estado_sel),
        "query_without_page": query_without_page,
        "filters": {
            "q": consulta,
            "categoria": categoria_sel,
            "linea": linea_sel,
            "desde": desde,
            "hasta": hasta,
            "estado": estado_sel,
            "orden": orden,
        },
    }
    return render(request, "core/dashboard.html", context)


@login_required
def detalle_view(request: HttpRequest, teg_id: int) -> HttpResponse:
    current_user = get_user_profile(request.user)
    base_qs = visible_documents_queryset(request.user)
    doc = get_object_or_404(base_qs, pk=teg_id)
    teg = _present_documento(doc, include_size=True)

    relacionados_qs = (
        base_qs.exclude(pk=doc.pk)
        .filter(Q(categoria_id=doc.categoria_id) | Q(linea_id=doc.linea_id))
        .order_by("-vistas_contador", "-anio_publicacion", "-id")[:3]
    )

    context = {
        "current_user": current_user,
        "teg": teg,
        "relacionados": [_present_documento(item) for item in relacionados_qs],
        "allowed_transitions": (
            get_allowed_transitions_for_ui(doc.estado) if current_user["can_manage"] else []
        ),
        "strict_flow_explanation": STRICT_FLOW_EXPLANATION,
    }
    return render(request, "core/detalle.html", context)


@login_required
def descargar_archivo_view(request: HttpRequest, teg_id: int, tipo: str) -> HttpResponse:
    if tipo != "pdf":
        raise Http404("El tipo de archivo solicitado no existe.")

    modo = request.GET.get("modo", "download").lower().strip()
    if modo not in {"inline", "download"}:
        raise Http404("Modo de acceso al archivo inválido.")

    doc = get_object_or_404(visible_documents_queryset(request.user), pk=teg_id)
    current_user = get_user_profile(request.user)
    if modo == "download" and not current_user["can_download"]:
        return render_forbidden(
            request,
            "Su rol actual solo permite lectura en línea. La descarga requiere rol académico.",
        )

    logger.info(
        "Archivo web documento_id=%s modo=%s usuario_id=%s",
        doc.pk,
        modo,
        request.user.pk,
    )
    return stream_document_pdf_response(doc, attachment=(modo == "download"))


@role_required(ROL_ADMIN, ROL_COORDINADOR)
@require_POST
def cambiar_estado_view(request: HttpRequest, teg_id: int) -> HttpResponse:
    doc = get_object_or_404(Documento, pk=teg_id)
    target_state = request.POST.get("estado", "").strip()
    try:
        updated = transition_document_state(doc, target_state, request.user)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(
            request,
            f"Estado de «{updated.titulo}» actualizado a {updated.get_estado_display()}.",
        )
    return redirect("detalle", teg_id=doc.pk)


@role_required(ROL_ADMIN, ROL_COORDINADOR)
def upload_view(request: HttpRequest) -> HttpResponse:
    current_user = get_user_profile(request.user)
    if request.method == "POST":
        form = DocumentoWebForm(request.POST, request.FILES)
        if form.is_valid():
            doc = _save_documento_from_form(form, request.user)
            messages.success(
                request,
                f"El documento «{doc.titulo}» fue registrado ({doc.get_estado_display()}).",
            )
            return redirect("detalle", teg_id=doc.pk)
        messages.error(request, _first_form_error(form, "No se pudo registrar el documento."))
    else:
        form = DocumentoWebForm()

    context = {
        "current_user": current_user,
        "form": form,
        "editing_doc": None,
        "max_pdf_mb": get_max_pdf_upload_bytes() // (1024 * 1024),
        "strict_flow_explanation": STRICT_FLOW_EXPLANATION,
        "allowed_edit_states": [],
    }
    return render(request, "core/upload.html", context)


@role_required(ROL_ADMIN, ROL_COORDINADOR)
def editar_view(request: HttpRequest, teg_id: int) -> HttpResponse:
    current_user = get_user_profile(request.user)
    doc = get_object_or_404(visible_documents_queryset(request.user), pk=teg_id)
    allowed_targets = ALLOWED_STATE_TRANSITIONS.get(doc.estado, ())
    allowed_codes = [doc.estado, *allowed_targets]

    if request.method == "POST":
        form = DocumentoWebForm(request.POST, request.FILES, instance=doc)
        if form.is_valid():
            updated = _save_documento_from_form(form, request.user, existing_doc=doc)
            messages.success(request, "La ficha del documento fue actualizada correctamente.")
            return redirect("detalle", teg_id=updated.pk)
        messages.error(request, _first_form_error(form, "No se pudo actualizar el documento."))
    else:
        form = DocumentoWebForm(instance=doc)

    state_labels = dict(Documento.Estado.choices)
    allowed_edit_states = [(code, state_labels[code]) for code in allowed_codes]

    context = {
        "current_user": current_user,
        "form": form,
        "editing_doc": _present_documento(doc, include_size=True),
        "max_pdf_mb": get_max_pdf_upload_bytes() // (1024 * 1024),
        "strict_flow_explanation": STRICT_FLOW_EXPLANATION,
        "allowed_edit_states": allowed_edit_states,
    }
    return render(request, "core/upload.html", context)
