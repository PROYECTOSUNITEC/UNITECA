import logging

from django.db.models import Count, ProtectedError, Q
from rest_framework import status, viewsets
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from accounts.permissions import IsCatalogReadOrManagerWrite

from .models import CategoriaDocumento, Documento, LineaInvestigacion
from .serializers import (
    CategoriaDocumentoSerializer,
    DocumentoSerializer,
    LineaInvestigacionSerializer,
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


class DocumentoViewSet(viewsets.ModelViewSet):
    queryset = Documento.objects.all()
    serializer_class = DocumentoSerializer
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [IsCatalogReadOrManagerWrite]
