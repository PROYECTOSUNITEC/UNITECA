from django import forms
from django.utils import timezone

from .models import CategoriaDocumento, Documento, LineaInvestigacion
from .services import validate_state_transition
from .validators import assign_safe_pdf_filename, validate_pdf_file


class DocumentoWebForm(forms.ModelForm):
    """Formulario web para registrar y editar documentos validando PDF y flujo estricto."""

    class Meta:
        model = Documento
        fields = [
            "titulo",
            "categoria",
            "linea",
            "institucion",
            "anio_publicacion",
            "palabras_clave",
            "resumen",
            "estado",
            "archivo",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = CategoriaDocumento.objects.order_by("nombre", "id")
        self.fields["linea"].queryset = LineaInvestigacion.objects.order_by("nombre", "id")
        self.fields["institucion"].required = False
        self.fields["palabras_clave"].required = False
        self.fields["archivo"].required = self.instance.pk is None
        if self.instance.pk is None:
            self.fields["estado"].choices = [
                (Documento.Estado.BORRADOR, "Borrador (solo gestores)"),
                (Documento.Estado.PUBLICADO, "Publicado (visible en catálogo)"),
            ]
            self.initial.setdefault("estado", Documento.Estado.BORRADOR)
            self.initial.setdefault("anio_publicacion", timezone.now().year)
            self.initial.setdefault("institucion", "Universidad Tecnológica del Centro")

    def clean_titulo(self) -> str:
        titulo = (self.cleaned_data.get("titulo") or "").strip()
        if not titulo:
            raise forms.ValidationError("El título del documento es obligatorio.")
        return titulo

    def clean_resumen(self) -> str:
        resumen = (self.cleaned_data.get("resumen") or "").strip()
        if not resumen:
            raise forms.ValidationError("El resumen del documento es obligatorio.")
        return resumen

    def clean_institucion(self) -> str:
        institucion = (self.cleaned_data.get("institucion") or "").strip()
        return institucion or "Universidad Tecnológica del Centro"

    def clean_palabras_clave(self) -> str:
        return (self.cleaned_data.get("palabras_clave") or "").strip()

    def clean_anio_publicacion(self) -> int:
        anio = self.cleaned_data.get("anio_publicacion")
        current_year = timezone.now().year
        if anio is None or anio < 1900 or anio > current_year:
            raise forms.ValidationError(
                f"El año de publicación debe estar entre 1900 y {current_year}."
            )
        return anio

    def clean_archivo(self):
        uploaded = self.cleaned_data.get("archivo")
        if not uploaded:
            if self.instance.pk is None:
                raise forms.ValidationError("Debe adjuntar el archivo PDF del documento.")
            return self.instance.archivo
        # En edición sin reemplazo, Django entrega el FieldFile existente (sin upload nuevo).
        if self.instance.pk is not None and "archivo" not in self.files:
            return uploaded
        validate_pdf_file(uploaded)
        assign_safe_pdf_filename(uploaded)
        return uploaded

    def clean_estado(self) -> str:
        target = (self.cleaned_data.get("estado") or "").strip()
        if self.instance.pk is None:
            if target not in {Documento.Estado.BORRADOR, Documento.Estado.PUBLICADO}:
                raise forms.ValidationError(
                    "Un documento nuevo solo puede registrarse como «borrador» o «publicado»."
                )
            return target
        if target != self.instance.estado:
            validate_state_transition(self.instance.estado, target)
        return target
