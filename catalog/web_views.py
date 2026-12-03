import logging

from django.contrib import messages
from django.db.models import Count, ProtectedError, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views import View

from accounts.permissions import ROLES_GESTION, RoleRequiredMixin, get_user_profile

from .models import CategoriaDocumento, LineaInvestigacion
from .serializers import CategoriaDocumentoSerializer, LineaInvestigacionSerializer

logger = logging.getLogger(__name__)

_TAXONOMY_CONFIG = {
    "categoria": {
        "model": CategoriaDocumento,
        "serializer": CategoriaDocumentoSerializer,
        "label": "categoría",
        "title": "Categoría",
    },
    "linea": {
        "model": LineaInvestigacion,
        "serializer": LineaInvestigacionSerializer,
        "label": "línea de investigación",
        "title": "Línea de investigación",
    },
}


def _first_serializer_error(errors: dict, fallback: str) -> str:
    for value in errors.values():
        if value:
            return str(value[0])
    return fallback


class CatalogosAdminView(RoleRequiredMixin, View):
    """Pantalla de gestión de categorías y líneas de investigación."""

    required_roles = ROLES_GESTION
    template_name = "catalog/catalogos.html"

    def _query_queryset(self, model, q: str):
        qs = model.objects.annotate(documentos_count=Count("documentos")).order_by("nombre", "id")
        if q:
            qs = qs.filter(Q(nombre__icontains=q) | Q(descripcion__icontains=q))
        return qs

    def _build_context(self, request):
        q = request.GET.get("q", "").strip()
        return {
            "current_user": get_user_profile(request.user),
            "categorias": self._query_queryset(CategoriaDocumento, q),
            "lineas": self._query_queryset(LineaInvestigacion, q),
            "filters": {"q": q},
        }

    def _redirect_with_filter(self, request, anchor: str = ""):
        url = reverse("catalogos_admin")
        q = request.POST.get("q", "").strip()
        if q:
            url = f"{url}?{urlencode({'q': q})}"
        if anchor:
            url = f"{url}#{anchor}"
        return redirect(url)

    def get(self, request):
        return render(request, self.template_name, self._build_context(request))

    def post(self, request):
        accion = request.POST.get("accion", "").strip()
        if "_" not in accion:
            messages.error(request, "Acción de catálogo no reconocida.")
            return self._redirect_with_filter(request)

        op, kind = accion.split("_", 1)
        config = _TAXONOMY_CONFIG.get(kind)
        if config is None or op not in {"crear", "editar", "eliminar"}:
            messages.error(request, "Acción de catálogo no reconocida.")
            return self._redirect_with_filter(request)

        model = config["model"]
        serializer_cls = config["serializer"]
        label = config["label"]
        title = config["title"]
        anchor = "categorias" if kind == "categoria" else "lineas"

        if op == "crear":
            serializer = serializer_cls(
                data={
                    "nombre": request.POST.get("nombre", ""),
                    "descripcion": request.POST.get("descripcion", ""),
                }
            )
            if serializer.is_valid():
                created = serializer.save()
                logger.info(
                    "Catalogo usuario_id=%s creo %s id=%s",
                    request.user.pk,
                    label,
                    created.pk,
                )
                messages.success(request, f"{title} «{created.nombre}» registrada correctamente.")
            else:
                messages.error(
                    request,
                    _first_serializer_error(
                        serializer.errors, f"No se pudo registrar la {label}."
                    ),
                )
            return self._redirect_with_filter(request, anchor)

        target = get_object_or_404(model, pk=request.POST.get("item_id"))

        if op == "editar":
            serializer = serializer_cls(
                instance=target,
                data={
                    "nombre": request.POST.get("nombre", ""),
                    "descripcion": request.POST.get("descripcion", ""),
                },
            )
            if serializer.is_valid():
                updated = serializer.save()
                logger.info(
                    "Catalogo usuario_id=%s actualizo %s id=%s",
                    request.user.pk,
                    label,
                    updated.pk,
                )
                messages.success(request, f"{title} «{updated.nombre}» actualizada.")
            else:
                messages.error(
                    request,
                    _first_serializer_error(
                        serializer.errors, f"No se pudo actualizar la {label}."
                    ),
                )
            return self._redirect_with_filter(request, anchor)

        nombre_objetivo = target.nombre
        target_id = target.pk
        try:
            target.delete()
        except ProtectedError:
            messages.error(
                request,
                f"No se puede eliminar la {label} «{nombre_objetivo}» "
                "porque tiene documentos asociados.",
            )
            return self._redirect_with_filter(request, anchor)

        logger.info(
            "Catalogo usuario_id=%s elimino %s id=%s",
            request.user.pk,
            label,
            target_id,
        )
        messages.success(request, f"{title} «{nombre_objetivo}» eliminada correctamente.")
        return self._redirect_with_filter(request, anchor)
