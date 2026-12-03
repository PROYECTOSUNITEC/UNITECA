from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework import serializers

from .models import CategoriaDocumento, Documento, LineaInvestigacion
from .services import cleanup_storage_object, validate_state_transition
from .validators import assign_safe_pdf_filename, validate_pdf_file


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
    categoria_nombre = serializers.CharField(source="categoria.nombre", read_only=True)
    linea_nombre = serializers.CharField(source="linea.nombre", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    subido_por_nombre = serializers.SerializerMethodField()
    autores_nombres = serializers.SerializerMethodField()
    tutores_nombres = serializers.SerializerMethodField()
    archivo_url = serializers.SerializerMethodField()
    descarga_url = serializers.SerializerMethodField()
    estado = serializers.ChoiceField(
        choices=Documento.Estado.choices,
        default=Documento.Estado.BORRADOR,
        required=False,
    )

    class Meta:
        model = Documento
        fields = [
            "id",
            "titulo",
            "resumen",
            "categoria",
            "categoria_nombre",
            "linea",
            "linea_nombre",
            "institucion",
            "anio_publicacion",
            "archivo",
            "archivo_url",
            "descarga_url",
            "palabras_clave",
            "vistas_contador",
            "estado",
            "estado_display",
            "fecha_subida",
            "subido_por",
            "subido_por_nombre",
            "autores_nombres",
            "tutores_nombres",
        ]
        read_only_fields = ["vistas_contador", "fecha_subida", "subido_por"]
        extra_kwargs = {
            "archivo": {"use_url": False},
        }

    def get_subido_por_nombre(self, obj) -> str:
        return obj.subido_por.get_full_name() or obj.subido_por.email

    def get_autores_nombres(self, obj) -> list[str]:
        return [u.get_full_name() or u.email for u in obj.autores.all()]

    def get_tutores_nombres(self, obj) -> list[str]:
        return [u.get_full_name() or u.email for u in obj.tutores.all()]

    def get_archivo_url(self, obj) -> str:
        return f"{reverse('documento-archivo', args=[obj.pk])}?modo=inline"

    def get_descarga_url(self, obj) -> str:
        return f"{reverse('documento-archivo', args=[obj.pk])}?modo=download"

    def validate_titulo(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("El título es obligatorio.")
        return cleaned

    def validate_resumen(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("El resumen es obligatorio.")
        return cleaned

    def validate_institucion(self, value: str) -> str:
        return value.strip() or "Universidad Tecnológica del Centro"

    def validate_palabras_clave(self, value: str) -> str:
        return value.strip()

    def validate_anio_publicacion(self, value: int) -> int:
        current_year = timezone.now().year
        if value < 1900 or value > current_year:
            raise serializers.ValidationError(
                f"El año de publicación debe estar entre 1900 y {current_year}."
            )
        return value

    def validate_archivo(self, value):
        try:
            validate_pdf_file(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        assign_safe_pdf_filename(value)
        return value

    def validate_estado(self, value: str) -> str:
        if self.instance is None:
            if value == Documento.Estado.ARCHIVADO:
                raise serializers.ValidationError(
                    "Un documento nuevo debe registrarse como «borrador» o «publicado»."
                )
            return value
        if value != self.instance.estado:
            try:
                validate_state_transition(self.instance.estado, value)
            except DjangoValidationError as exc:
                raise serializers.ValidationError(exc.messages) from exc
        return value

    def create(self, validated_data):
        try:
            return super().create(validated_data)
        except Exception:
            archivo = validated_data.get("archivo")
            if archivo and getattr(archivo, "name", None):
                cleanup_storage_object(Documento._meta.get_field("archivo").storage, archivo.name)
            raise

    def update(self, instance, validated_data):
        old_name = instance.archivo.name if instance.archivo else None
        old_storage = instance.archivo.storage if instance.archivo else None
        new_file = validated_data.get("archivo")
        try:
            updated = super().update(instance, validated_data)
        except Exception:
            if new_file and getattr(new_file, "name", None) and new_file.name != old_name:
                cleanup_storage_object(old_storage, new_file.name)
            raise
        if new_file and old_name and updated.archivo.name != old_name:
            transaction.on_commit(lambda: cleanup_storage_object(old_storage, old_name))
        return updated


class DocumentoEstadoSerializer(serializers.Serializer):
    estado = serializers.ChoiceField(choices=Documento.Estado.choices)
