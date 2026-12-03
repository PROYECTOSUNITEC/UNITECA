import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.signals import request_finished
from django.db import close_old_connections
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Rol, UsuarioRol
from catalog.models import CategoriaDocumento, Documento, LineaInvestigacion
from catalog.services import build_sample_pdf_bytes

User = get_user_model()


def _read_streaming_response(response) -> bytes:
    """Lee y cierra FileResponse sin cerrar la conexión transaccional de TestCase."""
    request_finished.disconnect(close_old_connections)
    try:
        return b"".join(response.streaming_content)
    finally:
        request_finished.connect(close_old_connections)


class CoreWireframesIntegrationTests(TestCase):
    def setUp(self):
        self._media_dir = tempfile.mkdtemp(prefix="uniteca_core_tests_")
        self.addCleanup(shutil.rmtree, self._media_dir, True)
        storages_override = override_settings(
            MEDIA_ROOT=self._media_dir,
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
            },
        )
        storages_override.enable()
        self.addCleanup(storages_override.disable)

        self.rol_admin, _ = Rol.objects.get_or_create(nombre="Administrador")
        self.rol_coord, _ = Rol.objects.get_or_create(nombre="Coordinador")
        self.rol_tutor, _ = Rol.objects.get_or_create(nombre="Tutor")
        self.rol_est, _ = Rol.objects.get_or_create(nombre="Estudiante")

        self.coord = self._make_user("coord@unitec.edu.ve", "Mariana", "Rivas", self.rol_coord)
        self.tutor = self._make_user(
            "v.acevedo@unitec.edu.ve", "Valentina", "Acevedo", self.rol_tutor
        )
        self.est = self._make_user("est@unitec.edu.ve", "Gabriel", "Morales", self.rol_est)

        self.cat, _ = CategoriaDocumento.objects.get_or_create(nombre="Tesis de Pregrado")
        self.linea, _ = LineaInvestigacion.objects.get_or_create(
            nombre="Inteligencia Artificial y Datos"
        )

        pdf_bytes = build_sample_pdf_bytes("Documento Base", "Prueba integral")
        self.doc_pub = Documento.objects.create(
            titulo="Documento Publicado Base",
            resumen="Resumen de prueba para el catálogo real.",
            categoria=self.cat,
            linea=self.linea,
            anio_publicacion=2026,
            archivo=SimpleUploadedFile("base.pdf", pdf_bytes, content_type="application/pdf"),
            palabras_clave="prueba, catalogo",
            estado=Documento.Estado.PUBLICADO,
            subido_por=self.coord,
        )
        self.doc_borrador = Documento.objects.create(
            titulo="Documento Borrador Interno",
            resumen="Borrador oculto para lectores.",
            categoria=self.cat,
            linea=self.linea,
            anio_publicacion=2026,
            archivo=SimpleUploadedFile("borrador.pdf", pdf_bytes, content_type="application/pdf"),
            palabras_clave="borrador",
            estado=Documento.Estado.BORRADOR,
            subido_por=self.coord,
        )

    def _make_user(self, email: str, nombre: str, apellido: str, rol: Rol):
        user = User.objects.create_user(
            email=email, nombre=nombre, apellido=apellido, password="Unitec2026*"
        )
        UsuarioRol.objects.get_or_create(usuario=user, rol=rol)
        return user

    def test_root_redirects_to_login(self):
        response = self.client.get("/")
        self.assertRedirects(response, reverse("login"))

    def test_dashboard_requires_authentication(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_auth_pages_render_successfully(self):
        for name in ("login", "register", "recovery"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200)

    def test_estudiante_only_sees_published_and_cannot_upload_edit_or_download(self):
        self.client.force_login(self.est)
        dash = self.client.get(reverse("dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, self.doc_pub.titulo)
        self.assertNotContains(dash, self.doc_borrador.titulo)

        self.assertEqual(
            self.client.get(reverse("detalle", args=[self.doc_pub.pk])).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("detalle", args=[self.doc_borrador.pk])).status_code, 404
        )

        # Lectura en línea sí permitida para publicado, descarga prohibida
        inline_resp = self.client.get(
            f"{reverse('descargar_archivo', args=[self.doc_pub.pk, 'pdf'])}?modo=inline"
        )
        self.assertEqual(inline_resp.status_code, 200)
        self.assertEqual(inline_resp["X-Frame-Options"], "SAMEORIGIN")
        self.assertTrue(_read_streaming_response(inline_resp).startswith(b"%PDF-"))

        self.assertEqual(self.client.get(reverse("upload")).status_code, 403)
        self.assertEqual(self.client.get(f"{reverse('upload')}?rol=admin").status_code, 403)
        self.assertEqual(
            self.client.get(reverse("editar_teg", args=[self.doc_pub.pk])).status_code, 403
        )
        dl_url = reverse("descargar_archivo", args=[self.doc_pub.pk, "pdf"])
        self.assertEqual(self.client.get(dl_url).status_code, 403)
        dl_bypass_url = f"{reverse('descargar_archivo', args=[self.doc_pub.pk, 'pdf'])}?rol=admin"
        self.assertEqual(self.client.get(dl_bypass_url).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("cambiar_estado_teg", args=[self.doc_borrador.pk]),
                {"estado": Documento.Estado.PUBLICADO},
            ).status_code,
            403,
        )

    def test_tutor_can_download_published_but_cannot_upload(self):
        self.client.force_login(self.tutor)
        self.assertEqual(self.client.get(reverse("upload")).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("detalle", args=[self.doc_borrador.pk])).status_code, 404
        )

        dl_resp = self.client.get(reverse("descargar_archivo", args=[self.doc_pub.pk, "pdf"]))
        self.assertEqual(dl_resp.status_code, 200)
        self.assertEqual(dl_resp["Content-Type"], "application/pdf")
        self.assertTrue(_read_streaming_response(dl_resp).startswith(b"%PDF-"))

    def test_coordinador_can_upload_edit_and_follow_strict_transitions(self):
        self.client.force_login(self.coord)
        self.assertEqual(self.client.get(reverse("upload")).status_code, 200)

        # Rechaza falso PDF en formulario web
        bad_file = SimpleUploadedFile("falso.pdf", b"NOT_A_PDF", content_type="application/pdf")
        bad_resp = self.client.post(
            reverse("upload"),
            {
                "titulo": "Intento PDF inválido",
                "categoria": self.cat.pk,
                "linea": self.linea.pk,
                "anio_publicacion": 2026,
                "palabras_clave": "test",
                "resumen": "Resumen inválido.",
                "estado": Documento.Estado.BORRADOR,
                "archivo": bad_file,
            },
        )
        self.assertEqual(bad_resp.status_code, 200)
        self.assertFalse(Documento.objects.filter(titulo="Intento PDF inválido").exists())

        # Carga válida en borrador -> publicar -> archivar -> intento inválido volver a borrador
        valid_pdf = SimpleUploadedFile(
            "tesis.pdf",
            build_sample_pdf_bytes("Sistema inteligente", "Prueba web"),
            content_type="application/pdf",
        )
        post_resp = self.client.post(
            reverse("upload"),
            {
                "titulo": "Sistema de monitoreo inteligente",
                "categoria": self.cat.pk,
                "linea": self.linea.pk,
                "institucion": "Universidad Tecnológica del Centro",
                "anio_publicacion": 2026,
                "palabras_clave": "monitoreo, datos",
                "resumen": "Resumen de prueba del flujo completo.",
                "estado": Documento.Estado.BORRADOR,
                "archivo": valid_pdf,
            },
        )
        self.assertEqual(post_resp.status_code, 302)
        created = Documento.objects.get(titulo="Sistema de monitoreo inteligente")
        self.assertEqual(created.subido_por, self.coord)
        self.assertEqual(created.estado, Documento.Estado.BORRADOR)

        catalog_resp = self.client.get(reverse("dashboard"))
        self.assertContains(catalog_resp, "Sistema de monitoreo inteligente")

        # Publicar desde endpoint web
        pub_resp = self.client.post(
            reverse("cambiar_estado_teg", args=[created.pk]),
            {"estado": Documento.Estado.PUBLICADO},
        )
        self.assertEqual(pub_resp.status_code, 302)
        created.refresh_from_db()
        self.assertEqual(created.estado, Documento.Estado.PUBLICADO)

        # Intentar volver de publicado a borrador debe ser rechazado
        back_resp = self.client.post(
            reverse("cambiar_estado_teg", args=[created.pk]),
            {"estado": Documento.Estado.BORRADOR},
        )
        self.assertEqual(back_resp.status_code, 302)
        created.refresh_from_db()
        self.assertEqual(created.estado, Documento.Estado.PUBLICADO)

    def test_catalog_api_requires_auth_and_restricts_writes(self):
        self.assertEqual(self.client.get("/api/categorias/").status_code, 403)
        self.client.force_login(self.est)
        self.assertEqual(self.client.get("/api/categorias/").status_code, 200)
        self.assertEqual(
            self.client.post("/api/documentos/", {"titulo": "Intento"}).status_code,
            403,
        )
