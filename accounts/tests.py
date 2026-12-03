import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Rol, Usuario, UsuarioRol

User = get_user_model()


class UsuarioManagerTests(TestCase):
    def test_create_user_hashes_password_and_defaults_to_active(self):
        user = Usuario.objects.create_user(
            email="user@example.com", nombre="Ana", apellido="Pérez", password="s3cret!"
        )
        self.assertTrue(user.check_password("s3cret!"))
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)

    def test_estado_suspendido_desactiva_al_usuario(self):
        user = Usuario.objects.create_user(
            email="user2@example.com", nombre="Ana", apellido="Pérez", password="s3cret!"
        )
        user.estado = Usuario.Estado.SUSPENDIDO
        user.save()
        self.assertFalse(user.is_active)

    def test_create_superuser_sets_staff_and_superuser(self):
        admin = Usuario.objects.create_superuser(
            email="admin@example.com", nombre="Admin", apellido="Uniteca", password="s3cret!"
        )
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)


class RolTests(TestCase):
    def test_str_returns_nombre(self):
        rol = Rol.objects.create(nombre="Bibliotecario")
        self.assertEqual(str(rol), "Bibliotecario")


class SecurityAndRoleAdminTests(TestCase):
    def setUp(self):
        self.rol_admin, _ = Rol.objects.get_or_create(nombre="Administrador")
        self.rol_coord, _ = Rol.objects.get_or_create(nombre="Coordinador")
        self.rol_tutor, _ = Rol.objects.get_or_create(nombre="Tutor")
        self.rol_est, _ = Rol.objects.get_or_create(nombre="Estudiante")

        self.admin = self._make_user("admin@unitec.edu.ve", "Ricardo", "Valero", self.rol_admin)
        self.coord = self._make_user("coord@unitec.edu.ve", "Mariana", "Rivas", self.rol_coord)
        self.tutor = self._make_user("tutor@unitec.edu.ve", "Valentina", "Acevedo", self.rol_tutor)
        self.est = self._make_user("est@unitec.edu.ve", "Gabriel", "Morales", self.rol_est)

    def _make_user(self, email: str, nombre: str, apellido: str, rol: Rol) -> Usuario:
        user = User.objects.create_user(
            email=email, nombre=nombre, apellido=apellido, password="Unitec2026*"
        )
        UsuarioRol.objects.get_or_create(usuario=user, rol=rol)
        return user

    def test_register_requires_unitec_domain(self):
        resp = self.client.post(
            reverse("api_register"),
            data=json.dumps(
                {
                    "nombre": "Carlos",
                    "apellido": "Rojas",
                    "email": "carlos@gmail.com",
                    "password": "Unitec2026*",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_register_with_unitec_domain_assigns_estudiante(self):
        resp = self.client.post(
            reverse("api_register"),
            data=json.dumps(
                {
                    "nombre": "Carlos",
                    "apellido": "Rojas",
                    "email": "c.rojas@unitec.edu.ve",
                    "password": "Unitec2026*",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        created = User.objects.get(email="c.rojas@unitec.edu.ve")
        self.assertTrue(created.roles.filter(nombre="Estudiante").exists())

    def test_password_reset_does_not_enumerate_emails(self):
        resp_missing = self.client.post(
            reverse("api_recovery"),
            data=json.dumps({"email": "noexiste@unitec.edu.ve"}),
            content_type="application/json",
        )
        resp_exists = self.client.post(
            reverse("api_recovery"),
            data=json.dumps({"email": self.est.email}),
            content_type="application/json",
        )
        self.assertEqual(resp_missing.status_code, 200)
        self.assertEqual(resp_exists.status_code, 200)

    def test_non_admin_roles_forbidden_in_user_management(self):
        for usuario in (self.est, self.tutor, self.coord):
            self.client.force_login(usuario)
            html_resp = self.client.get(reverse("usuarios_admin"))
            api_resp = self.client.get("/api/accounts/usuarios/")
            self.assertEqual(html_resp.status_code, 403)
            self.assertEqual(api_resp.status_code, 403)

    def test_admin_can_manage_roles_and_estado_without_self_lockout(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("usuarios_admin")).status_code, 200)

        # No puede auto-suspenderse ni quitarse el rol Administrador
        self_suspend = self.client.patch(
            f"/api/accounts/usuarios/{self.admin.pk}/estado/",
            data=json.dumps({"estado": Usuario.Estado.SUSPENDIDO}),
            content_type="application/json",
        )
        self.assertEqual(self_suspend.status_code, 400)

        self_demote = self.client.put(
            f"/api/accounts/usuarios/{self.admin.pk}/roles/",
            data=json.dumps({"rol_ids": [self.rol_est.pk]}),
            content_type="application/json",
        )
        self.assertEqual(self_demote.status_code, 400)

        # Sí puede promover o suspender a otro usuario
        promote = self.client.put(
            f"/api/accounts/usuarios/{self.est.pk}/roles/",
            data=json.dumps({"rol_ids": [self.rol_tutor.pk]}),
            content_type="application/json",
        )
        self.assertEqual(promote.status_code, 200)
        self.assertTrue(self.est.roles.filter(nombre="Tutor").exists())

        suspend = self.client.patch(
            f"/api/accounts/usuarios/{self.est.pk}/estado/",
            data=json.dumps({"estado": Usuario.Estado.SUSPENDIDO}),
            content_type="application/json",
        )
        self.assertEqual(suspend.status_code, 200)
        self.est.refresh_from_db()
        self.assertFalse(self.est.is_active)

    def test_suspended_user_active_session_is_terminated_immediately(self):
        self.client.force_login(self.est)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)

        self.est.estado = Usuario.Estado.SUSPENDIDO
        self.est.save(update_fields=["estado"])

        blocked = self.client.get(reverse("dashboard"))
        self.assertEqual(blocked.status_code, 302)
        self.assertIn(reverse("login"), blocked.url)
        self.assertNotIn("_auth_user_id", self.client.session)
