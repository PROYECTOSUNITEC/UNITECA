import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, ProtectedError, Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from accounts.permissions import ROLES_DESCARGA, IsCatalogReadOrManagerWrite, user_has_any_role

from .models import CategoriaDocumento, Documento, LineaInvestigacion
from .serializers import (
    CategoriaDocumentoSerializer,
    DocumentoEstadoSerializer,
    DocumentoSerializer,
    LineaInvestigacionSerializer,
)
from .services import (
    search_documents,
    stream_document_pdf_response,
    transition_document_state,
    user_can_manage_documents,
    visible_documents_queryset,
)

logger = logging.getLogger(__name__)


class _BaseTaxonomyViewSet(viewsets.ModelViewSet):
    """CRUD completo de taxonomías del catálogo con conteo y borrado protegido."""

    permission_classes = [IsCatalogReadOrManagerWrite]
    resource_label = "elemento"

    def get_queryset(self):
        qs = (
            super()
            .get_queryset()
            .annotate(documentos_count=Count("documentos"))
            .order_by("nombre", "id")
        )
        q = self.request.query_params.get("q", "").strip()
        if q:
            qs = qs.filter(Q(nombre__icontains=q) | Q(descripcion__icontains=q))
        return qs

    def perform_create(self, serializer):
        instance = serializer.save()
        logger.info(
            "Catalogo usuario_id=%s creo %s id=%s",
            self.request.user.pk,
            self.resource_label,
            instance.pk,
        )

    def perform_update(self, serializer):
        instance = serializer.save()
        logger.info(
            "Catalogo usuario_id=%s actualizo %s id=%s",
            self.request.user.pk,
            self.resource_label,
            instance.pk,
        )

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance_id = instance.pk
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {
                    "detail": (
                        f"No se puede eliminar esta {self.resource_label} "
                        "porque tiene documentos asociados."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        logger.info(
            "Catalogo usuario_id=%s elimino %s id=%s",
            request.user.pk,
            self.resource_label,
            instance_id,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class CategoriaDocumentoViewSet(_BaseTaxonomyViewSet):
    queryset = CategoriaDocumento.objects.all()
    serializer_class = CategoriaDocumentoSerializer
    resource_label = "categoría"


class LineaInvestigacionViewSet(_BaseTaxonomyViewSet):
    queryset = LineaInvestigacion.objects.all()
    serializer_class = LineaInvestigacionSerializer
    resource_label = "línea de investigación"


class DocumentoPagination(PageNumberPagination):
    page_size = 12
    page_size_query_param = "page_size"
    max_page_size = 50


class DocumentoViewSet(viewsets.ModelViewSet):
    queryset = Documento.objects.all()
    serializer_class = DocumentoSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    permission_classes = [IsCatalogReadOrManagerWrite]
    pagination_class = DocumentoPagination

    def get_queryset(self):
        return visible_documents_queryset(self.request.user)

    def filter_queryset(self, queryset):
        params = self.request.query_params
        q = params.get("q", "").strip()
        default_ordering = "relevancia" if q else "recientes"
        return search_documents(
            queryset,
            q=q,
            categoria_id=params.get("categoria"),
            linea_id=params.get("linea"),
            anio=params.get("anio"),
            anio_desde=params.get("anio_desde"),
            anio_hasta=params.get("anio_hasta"),
            estado=params.get("estado", ""),
            can_manage=user_can_manage_documents(self.request.user),
            ordering=params.get("ordering", default_ordering).strip() or default_ordering,
        )

    def perform_create(self, serializer):
        instance = serializer.save(subido_por=self.request.user)
        logger.info(
            "Documento creado id=%s estado=%s por usuario_id=%s",
            instance.pk,
            instance.estado,
            self.request.user.pk,
        )

    def perform_update(self, serializer):
        instance = serializer.save()
        logger.info(
            "Documento actualizado id=%s estado=%s por usuario_id=%s",
            instance.pk,
            instance.estado,
            self.request.user.pk,
        )

    @action(detail=True, methods=["post"], url_path="cambiar-estado")
    def cambiar_estado(self, request, pk=None):
        documento = self.get_object()
        serializer = DocumentoEstadoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            updated = transition_document_state(
                documento, serializer.validated_data["estado"], request.user
            )
        except DjangoValidationError as exc:
            raise DRFValidationError({"estado": exc.messages}) from exc
        return Response(self.get_serializer(updated).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["get"], url_path="archivo")
    def archivo(self, request, pk=None):
        documento = self.get_object()
        modo = request.query_params.get("modo", "inline").lower().strip()
        if modo not in {"inline", "download"}:
            raise DRFValidationError({"modo": "Modo inválido. Use 'inline' o 'download'."})
        if modo == "download" and not user_has_any_role(request.user, ROLES_DESCARGA):
            return Response(
                {
                    "detail": (
                        "Su rol actual solo permite lectura en línea. "
                        "La descarga requiere perfil académico."
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        logger.info(
            "Archivo documento_id=%s servido modo=%s usuario_id=%s",
            documento.pk,
            modo,
            request.user.pk,
        )
        return stream_document_pdf_response(documento, attachment=(modo == "download"))
