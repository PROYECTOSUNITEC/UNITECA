from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Rol, UsuarioRol

User = get_user_model()


class CoreWireframesIntegrationTests(TestCase):
    def setUp(self):
        self.rol_estudiante, _ = Rol.objects.get_or_create(nombre="Estudiante")
        self.rol_tutor, _ = Rol.objects.get_or_create(nombre="Tutor")
        self.user = User.objects.create_user(
            email="v.acevedo@unitec.edu.ve",
            nombre="Valentina",
            apellido="Acevedo",
            password="Unitec2026*",
        )
        UsuarioRol.objects.get_or_create(usuario=self.user, rol=self.rol_tutor)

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

    def test_authenticated_flow_catalog_detail_upload_and_download(self):
        self.client.force_login(self.user)
        for url in (
            reverse("dashboard"),
            reverse("detalle", args=[1]),
            reverse("upload"),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Valentina Acevedo")

        # Registrar nuevo documento redirige a su vista de detalle y aparece en catálogo
        post_resp = self.client.post(
            reverse("upload"),
            {
                "titulo": "Sistema de monitoreo inteligente",
                "autor": "Ana Pérez",
                "tutor": "Dra. Valentina Acevedo",
                "carrera": "Ingeniería en Información",
                "linea": "Sistemas inteligentes",
                "fecha_defensa": "2026-11-19",
                "palabras_clave": "monitoreo, datos",
                "resumen": "Resumen de prueba del flujo completo.",
            },
        )
        self.assertEqual(post_resp.status_code, 302)
        self.assertIn("/teg/", post_resp.url)

        catalog_resp = self.client.get(reverse("dashboard"))
        self.assertContains(catalog_resp, "Sistema de monitoreo inteligente")

        # Descarga real de PDF permitida para Tutor
        dl_resp = self.client.get(reverse("descargar_archivo", args=[1, "pdf"]))
        self.assertEqual(dl_resp.status_code, 200)
        self.assertEqual(dl_resp["Content-Type"], "application/pdf")
