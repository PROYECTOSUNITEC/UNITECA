from rest_framework import serializers

from .models import CategoriaDocumento, Documento, LineaInvestigacion


class _BaseTaxonomySerializer(serializers.ModelSerializer):
    """Serializer compartido para categorías y líneas con conteo de documentos."""

    documentos_count = serializers.SerializerMethodField()

    def get_documentos_count(self, obj) -> int:
        annotated = getattr(obj, "documentos_count", None)
        if annotated is not None:
            return annotated
        return obj.documentos.count()

    def validate_nombre(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("El nombre es obligatorio.")
        qs = self.Meta.model.objects.filter(nombre__iexact=cleaned)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Ya existe un registro con ese nombre.")
        return cleaned

    def validate_descripcion(self, value: str) -> str:
        return value.strip()


class CategoriaDocumentoSerializer(_BaseTaxonomySerializer):
    class Meta:
        model = CategoriaDocumento
        fields = ["id", "nombre", "descripcion", "documentos_count"]


class LineaInvestigacionSerializer(_BaseTaxonomySerializer):
    class Meta:
        model = LineaInvestigacion
        fields = ["id", "nombre", "descripcion", "documentos_count"]


class DocumentoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Documento
        fields = [
            "id",
            "titulo",
            "resumen",
            "categoria",
            "linea",
            "institucion",
            "anio_publicacion",
            "archivo",
            "palabras_clave",
            "vistas_contador",
            "estado",
            "fecha_subida",
            "subido_por",
        ]
        read_only_fields = ["vistas_contador", "fecha_subida"]
