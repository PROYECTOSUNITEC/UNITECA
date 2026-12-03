from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Rol, UsuarioRol

User = get_user_model()


class CoreWireframesIntegrationTests(TestCase):
    def setUp(self):
        self.rol_admin, _ = Rol.objects.get_or_create(nombre="Administrador")
        self.rol_coord, _ = Rol.objects.get_or_create(nombre="Coordinador")
        self.rol_tutor, _ = Rol.objects.get_or_create(nombre="Tutor")
        self.rol_est, _ = Rol.objects.get_or_create(nombre="Estudiante")

        self.coord = self._make_user("coord@unitec.edu.ve", "Mariana", "Rivas", self.rol_coord)
        self.tutor = self._make_user(
            "v.acevedo@unitec.edu.ve", "Valentina", "Acevedo", self.rol_tutor
        )
        self.est = self._make_user("est@unitec.edu.ve", "Gabriel", "Morales", self.rol_est)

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

    def test_estudiante_cannot_bypass_role_or_access_upload_or_download(self):
        self.client.force_login(self.est)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("detalle", args=[1])).status_code, 200)

        # Prohibido subir, editar o descargar — incluso con ?rol=admin
        self.assertEqual(self.client.get(reverse("upload")).status_code, 403)
        self.assertEqual(self.client.get(f"{reverse('upload')}?rol=admin").status_code, 403)
        self.assertEqual(self.client.get(reverse("editar_teg", args=[1])).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("descargar_archivo", args=[1, "pdf"])).status_code,
            403,
        )
        dl_bypass_url = f"{reverse('descargar_archivo', args=[1, 'pdf'])}?rol=admin"
        self.assertEqual(self.client.get(dl_bypass_url).status_code, 403)

    def test_tutor_can_download_but_cannot_upload(self):
        self.client.force_login(self.tutor)
        self.assertEqual(self.client.get(reverse("upload")).status_code, 403)

        dl_resp = self.client.get(reverse("descargar_archivo", args=[1, "pdf"]))
        self.assertEqual(dl_resp.status_code, 200)
        self.assertEqual(dl_resp["Content-Type"], "application/pdf")

    def test_coordinador_can_upload_and_edit(self):
        self.client.force_login(self.coord)
        self.assertEqual(self.client.get(reverse("upload")).status_code, 200)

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

    def test_catalog_api_requires_auth_and_restricts_writes(self):
        # Anónimo rechazado en API
        self.assertEqual(self.client.get("/api/categorias/").status_code, 403)

        # Estudiante puede leer catálogo API, pero no escribir
        self.client.force_login(self.est)
        self.assertEqual(self.client.get("/api/categorias/").status_code, 200)
        self.assertEqual(
            self.client.post("/api/documentos/", {"titulo": "Intento"}).status_code,
            403,
        )
