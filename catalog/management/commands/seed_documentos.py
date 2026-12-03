import uuid

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.permissions import ROL_ADMIN, ROL_COORDINADOR
from catalog.models import CategoriaDocumento, Documento, LineaInvestigacion
from catalog.services import build_sample_pdf_bytes

User = get_user_model()

SAMPLE_DOCUMENTS = [
    {
        "titulo": "Detección temprana de fallas en transformadores mediante aprendizaje profundo",
        "resumen": (
            "Sistema predictivo basado en redes neuronales y análisis de gases disueltos "
            "para anticipar anomalías térmicas y eléctricas en subestaciones industriales."
        ),
        "categoria": "Tesis de Pregrado",
        "linea": "Inteligencia Artificial y Datos",
        "anio_publicacion": 2025,
        "palabras_clave": "aprendizaje profundo, transformadores, mantenimiento predictivo",
        "estado": Documento.Estado.PUBLICADO,
    },
    {
        "titulo": "Arquitectura Zero Trust para microservicios académicos en contenedores",
        "resumen": (
            "Diseño e implementación de controles de autenticación mutua, segmentación de red "
            "y auditoría continua sobre clústeres universitarios."
        ),
        "categoria": "Tesis de Postgrado",
        "linea": "Seguridad Informática y Redes",
        "anio_publicacion": 2026,
        "palabras_clave": "zero trust, ciberseguridad, microservicios, contenedores",
        "estado": Documento.Estado.PUBLICADO,
    },
    {
        "titulo": "Modelo de indexación semántica para repositorios institucionales en PostgreSQL",
        "resumen": (
            "Evaluación de índices GIN y vectores de texto completo en español para acelerar "
            "consultas documentales con alto volumen bibliográfico."
        ),
        "categoria": "Artículo Científico",
        "linea": "Sistemas de Información y Software",
        "anio_publicacion": 2024,
        "palabras_clave": "postgresql, busqueda full-text, gin, repositorios",
        "estado": Documento.Estado.BORRADOR,
    },
    {
        "titulo": "Guía de catalogación y preservación digital de Trabajos Especiales de Grado",
        "resumen": (
            "Lineamientos institucionales para la validación de archivos PDF/A, metadatos "
            "bibliográficos y políticas de conservación en almacenamiento de objetos."
        ),
        "categoria": "Guía Metodológica",
        "linea": "Sistemas de Información y Software",
        "anio_publicacion": 2023,
        "palabras_clave": "catalogacion, preservacion digital, metadatos, pdf",
        "estado": Documento.Estado.ARCHIVADO,
    },
]


class Command(BaseCommand):
    help = "Crea documentos académicos de muestra con PDFs válidos en almacenamiento de objetos."

    def handle(self, *args, **options):
        responsable = (
            User.objects.filter(roles__nombre__in=[ROL_COORDINADOR, ROL_ADMIN], estado="activo")
            .distinct()
            .order_by("id")
            .first()
            or User.objects.filter(estado="activo").order_by("id").first()
        )
        if responsable is None:
            raise CommandError(
                "No existe ningún usuario activo en la base de datos. "
                "Ejecute primero las migraciones y cree usuarios semilla."
            )

        creados = 0
        for item in SAMPLE_DOCUMENTS:
            if Documento.objects.filter(titulo=item["titulo"]).exists():
                continue

            categoria, _ = CategoriaDocumento.objects.get_or_create(nombre=item["categoria"])
            linea, _ = LineaInvestigacion.objects.get_or_create(nombre=item["linea"])
            pdf_bytes = build_sample_pdf_bytes(
                item["titulo"],
                f"{item['categoria']} | {item['linea']} | {item['anio_publicacion']}",
            )
            pdf_file = ContentFile(pdf_bytes, name=f"{uuid.uuid4().hex}.pdf")

            with transaction.atomic():
                Documento.objects.create(
                    titulo=item["titulo"],
                    resumen=item["resumen"],
                    categoria=categoria,
                    linea=linea,
                    institucion="Universidad Tecnológica del Centro",
                    anio_publicacion=item["anio_publicacion"],
                    archivo=pdf_file,
                    palabras_clave=item["palabras_clave"],
                    estado=item["estado"],
                    subido_por=responsable,
                )
            creados += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Seed de documentos completado: {creados} nuevos, "
                f"{len(SAMPLE_DOCUMENTS) - creados} ya existentes."
            )
        )
