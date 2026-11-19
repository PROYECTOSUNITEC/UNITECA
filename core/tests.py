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

    def test_authenticated_user_can_navigate_catalog_detail_and_upload(self):
        self.client.force_login(self.user)
        for url in (
            reverse("dashboard"),
            reverse("detalle", args=[1]),
            reverse("upload"),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Valentina Acevedo")
