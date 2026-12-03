from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse

from accounts.models import Rol, Usuario, UsuarioRol

from .models import (
    CategoriaDocumento,
    Documento,
    DocumentoAutor,
    DocumentoTutor,
    HistorialConsulta,
    LineaInvestigacion,
)


class DocumentoTests(TestCase):
    def setUp(self):
        self.categoria = CategoriaDocumento.objects.create(nombre="Categoría de prueba")
        self.linea = LineaInvestigacion.objects.create(nombre="Línea de prueba")
        self.usuario = Usuario.objects.create_user(
            email="autor@example.com", nombre="Autor", apellido="Uno", password="s3cret!"
        )

    def _crear_documento(self):
        return Documento.objects.create(
            titulo="Sistema de gestión bibliotecaria",
            resumen="Resumen de prueba",
            categoria=self.categoria,
            linea=self.linea,
            anio_publicacion=2026,
            archivo="documentos/prueba.pdf",
            subido_por=self.usuario,
        )

    def test_documento_vector_se_genera_con_el_contenido(self):
        documento = self._crear_documento()
        documento.refresh_from_db()
        self.assertIn("sistem", str(documento.documento_vector))

    def test_historial_incrementa_vistas_via_trigger(self):
        documento = self._crear_documento()
        self.assertEqual(documento.vistas_contador, 0)
        HistorialConsulta.objects.create(usuario=self.usuario, documento=documento)
        documento.refresh_from_db()
        self.assertEqual(documento.vistas_contador, 1)

    def test_autor_no_puede_ser_tutor_de_su_propio_documento(self):
        documento = self._crear_documento()
        DocumentoAutor.objects.create(documento=documento, usuario=self.usuario)
        with self.assertRaises(DatabaseError):
            DocumentoTutor.objects.create(documento=documento, tutor=self.usuario)


class CatalogoApiAndWebTests(TestCase):
    def setUp(self):
        self.rol_admin, _ = Rol.objects.get_or_create(nombre="Administrador")
        self.rol_coord, _ = Rol.objects.get_or_create(nombre="Coordinador")
        self.rol_tutor, _ = Rol.objects.get_or_create(nombre="Tutor")
        self.rol_est, _ = Rol.objects.get_or_create(nombre="Estudiante")

        self.admin = self._make_user("admin.cat@unitec.edu.ve", self.rol_admin)
        self.coord = self._make_user("coord.cat@unitec.edu.ve", self.rol_coord)
        self.tutor = self._make_user("tutor.cat@unitec.edu.ve", self.rol_tutor)
        self.est = self._make_user("est.cat@unitec.edu.ve", self.rol_est)

        self.cat_uso = CategoriaDocumento.objects.create(
            nombre="Cat Test En Uso", descripcion="Con documento asociado"
        )
        self.cat_libre = CategoriaDocumento.objects.create(
            nombre="Cat Test Libre", descripcion="Sin documentos"
        )
        self.linea_uso = LineaInvestigacion.objects.create(
            nombre="Linea Test En Uso", descripcion="Con documento asociado"
        )
        self.linea_libre = LineaInvestigacion.objects.create(
            nombre="Linea Test Libre", descripcion="Sin documentos"
        )
        self.doc = Documento.objects.create(
            titulo="Documento Vinculado",
            resumen="Resumen vinculado",
            categoria=self.cat_uso,
            linea=self.linea_uso,
            anio_publicacion=2026,
            archivo="documentos/vinculado.pdf",
            subido_por=self.admin,
        )

    def _make_user(self, email: str, rol: Rol) -> Usuario:
        user = Usuario.objects.create_user(
            email=email, nombre="Nombre", apellido="Apellido", password="ClaveSegura2026*"
        )
        UsuarioRol.objects.create(usuario=user, rol=rol)
        return user

    def test_anonymous_cannot_access_catalog_api_or_web(self):
        self.assertEqual(self.client.get(reverse("categoria-list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("linea-list")).status_code, 403)
        web_res = self.client.get(reverse("catalogos_admin"))
        self.assertEqual(web_res.status_code, 302)
        self.assertIn(reverse("login"), web_res.url)

    def test_estudiante_y_tutor_solo_pueden_leer_api_y_no_entrar_a_ui(self):
        for usuario in (self.est, self.tutor):
            self.client.force_login(usuario)
            self.assertEqual(self.client.get(reverse("categoria-list")).status_code, 200)
            self.assertEqual(self.client.get(reverse("linea-list")).status_code, 200)
            self.assertEqual(
                self.client.post(reverse("categoria-list"), {"nombre": "No Permitida"}).status_code,
                403,
            )
            self.assertEqual(
                self.client.patch(
                    reverse("linea-detail", args=[self.linea_libre.pk]),
                    {"nombre": "Cambio"},
                    content_type="application/json",
                ).status_code,
                403,
            )
            del_res = self.client.delete(reverse("categoria-detail", args=[self.cat_libre.pk]))
            self.assertEqual(del_res.status_code, 403)
            self.assertEqual(self.client.get(reverse("catalogos_admin")).status_code, 403)

    def test_coordinador_y_admin_crud_api_y_proteccion_borrado(self):
        for gestor in (self.coord, self.admin):
            self.client.force_login(gestor)
            creada = self.client.post(
                reverse("categoria-list"),
                {"nombre": f"Nueva {gestor.pk}", "descripcion": "Descripción"},
            )
            self.assertEqual(creada.status_code, 201)
            cat_id = creada.json()["id"]
            self.assertEqual(creada.json()["documentos_count"], 0)

            editada = self.client.patch(
                reverse("categoria-detail", args=[cat_id]),
                {"nombre": f"Editada {gestor.pk}"},
                content_type="application/json",
            )
            self.assertEqual(editada.status_code, 200)
            self.assertEqual(editada.json()["nombre"], f"Editada {gestor.pk}")

            eliminada = self.client.delete(reverse("categoria-detail", args=[cat_id]))
            self.assertEqual(eliminada.status_code, 204)

        self.client.force_login(self.coord)
        duplicada = self.client.post(
            reverse("categoria-list"),
            {"nombre": "  cat test en uso  "},
        )
        self.assertEqual(duplicada.status_code, 400)

        conflicto_cat = self.client.delete(reverse("categoria-detail", args=[self.cat_uso.pk]))
        self.assertEqual(conflicto_cat.status_code, 409)
        self.assertTrue(CategoriaDocumento.objects.filter(pk=self.cat_uso.pk).exists())

        conflicto_linea = self.client.delete(reverse("linea-detail", args=[self.linea_uso.pk]))
        self.assertEqual(conflicto_linea.status_code, 409)
        self.assertTrue(LineaInvestigacion.objects.filter(pk=self.linea_uso.pk).exists())

    def test_web_ui_gestion_catalogos_crud_y_borrado_protegido(self):
        self.client.force_login(self.coord)
        page = self.client.get(reverse("catalogos_admin"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Gestión de catálogos")

        res_create = self.client.post(
            reverse("catalogos_admin"),
            {
                "accion": "crear_linea",
                "nombre": "Robótica Educativa",
                "descripcion": "Sistemas embebidos y automatización",
            },
        )
        self.assertEqual(res_create.status_code, 302)
        linea = LineaInvestigacion.objects.get(nombre="Robótica Educativa")

        res_edit = self.client.post(
            reverse("catalogos_admin"),
            {
                "accion": "editar_linea",
                "item_id": linea.pk,
                "nombre": "Robótica y Control",
                "descripcion": "Descripción actualizada",
            },
        )
        self.assertEqual(res_edit.status_code, 302)
        linea.refresh_from_db()
        self.assertEqual(linea.nombre, "Robótica y Control")

        res_del_uso = self.client.post(
            reverse("catalogos_admin"),
            {"accion": "eliminar_categoria", "item_id": self.cat_uso.pk},
        )
        self.assertEqual(res_del_uso.status_code, 302)
        self.assertTrue(CategoriaDocumento.objects.filter(pk=self.cat_uso.pk).exists())

        res_del_ok = self.client.post(
            reverse("catalogos_admin"),
            {"accion": "eliminar_linea", "item_id": linea.pk},
        )
        self.assertEqual(res_del_ok.status_code, 302)
        self.assertFalse(LineaInvestigacion.objects.filter(pk=linea.pk).exists())
