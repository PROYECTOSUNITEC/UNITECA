import json
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.signals import request_finished
from django.db import DatabaseError, close_old_connections
from django.test import TestCase, override_settings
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
from .services import build_sample_pdf_bytes


def _read_streaming_response(response) -> bytes:
    """Lee y cierra FileResponse sin cerrar la conexión transaccional de TestCase."""
    request_finished.disconnect(close_old_connections)
    try:
        return b"".join(response.streaming_content)
    finally:
        request_finished.connect(close_old_connections)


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


class DocumentoWorkflowAndSearchTests(TestCase):
    def setUp(self):
        self._media_dir = tempfile.mkdtemp(prefix="uniteca_doc_tests_")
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

        self.coord = self._make_user("coord_doc@unitec.edu.ve", "Coord", self.rol_coord)
        self.tutor = self._make_user("tutor_doc@unitec.edu.ve", "Tutor", self.rol_tutor)
        self.est = self._make_user("est_doc@unitec.edu.ve", "Est", self.rol_est)

        self.cat_pre, _ = CategoriaDocumento.objects.get_or_create(nombre="Tesis de Pregrado")
        self.cat_post, _ = CategoriaDocumento.objects.get_or_create(nombre="Tesis de Postgrado")
        self.lin_ia, _ = LineaInvestigacion.objects.get_or_create(
            nombre="Inteligencia Artificial y Datos"
        )
        self.lin_seg, _ = LineaInvestigacion.objects.get_or_create(
            nombre="Seguridad Informática y Redes"
        )

        self.doc_pub_1 = self._create_doc(
            titulo="Análisis predictivo en transformadores eléctricos",
            resumen="Modelos neuronales para mantenimiento de potencia.",
            categoria=self.cat_pre,
            linea=self.lin_ia,
            anio=2025,
            palabras_clave="transformadores, mantenimiento, ia",
            estado=Documento.Estado.PUBLICADO,
        )
        self.doc_pub_2 = self._create_doc(
            titulo="Ciberseguridad Zero Trust en redes académicas",
            resumen="Control de acceso y auditoría continua.",
            categoria=self.cat_post,
            linea=self.lin_seg,
            anio=2026,
            palabras_clave="zero trust, seguridad, redes",
            estado=Documento.Estado.PUBLICADO,
        )
        self.doc_borrador = self._create_doc(
            titulo="Borrador de arquitectura distribuida",
            resumen="Documento en revisión interna sobre microservicios.",
            categoria=self.cat_pre,
            linea=self.lin_ia,
            anio=2026,
            palabras_clave="arquitectura, borrador",
            estado=Documento.Estado.BORRADOR,
        )
        self.doc_archivado = self._create_doc(
            titulo="Manual archivado de formatos antiguos",
            resumen="Versión retirada del catálogo principal.",
            categoria=self.cat_post,
            linea=self.lin_seg,
            anio=2022,
            palabras_clave="manual, archivado",
            estado=Documento.Estado.ARCHIVADO,
        )

    def _make_user(self, email: str, nombre: str, rol: Rol) -> Usuario:
        user = Usuario.objects.create_user(
            email=email, nombre=nombre, apellido="Prueba", password="Unitec2026*"
        )
        UsuarioRol.objects.get_or_create(usuario=user, rol=rol)
        return user

    def _make_pdf(
        self, name: str = "prueba.pdf", title: str = "Tesis Prueba"
    ) -> SimpleUploadedFile:
        return SimpleUploadedFile(
            name,
            build_sample_pdf_bytes(title, "UNITECa Test PDF"),
            content_type="application/pdf",
        )

    def _create_doc(
        self,
        *,
        titulo: str,
        resumen: str,
        categoria: CategoriaDocumento,
        linea: LineaInvestigacion,
        anio: int,
        palabras_clave: str,
        estado: str,
    ) -> Documento:
        return Documento.objects.create(
            titulo=titulo,
            resumen=resumen,
            categoria=categoria,
            linea=linea,
            anio_publicacion=anio,
            archivo=self._make_pdf(title=titulo),
            palabras_clave=palabras_clave,
            estado=estado,
            subido_por=self.coord,
        )

    def test_pdf_upload_validation_rejects_invalid_and_oversized_files(self):
        self.client.force_login(self.coord)
        base_payload = {
            "titulo": "Tesis de Validación PDF",
            "resumen": "Resumen de prueba de validación binaria.",
            "categoria": self.cat_pre.pk,
            "linea": self.lin_ia.pk,
            "anio_publicacion": 2026,
            "palabras_clave": "pdf, seguridad",
        }

        # 1. Extensión no permitida
        res_ext = self.client.post(
            reverse("documento-list"),
            {
                **base_payload,
                "archivo": SimpleUploadedFile("script.txt", b"%PDF-1.4", content_type="text/plain"),
            },
        )
        self.assertEqual(res_ext.status_code, 400)
        self.assertIn("archivo", res_ext.json())

        # 2. Archivo con extensión .pdf pero firma binaria adulterada
        res_magic = self.client.post(
            reverse("documento-list"),
            {
                **base_payload,
                "archivo": SimpleUploadedFile(
                    "malicioso.pdf", b"MZ_FAKE_EXECUTABLE", content_type="application/pdf"
                ),
            },
        )
        self.assertEqual(res_magic.status_code, 400)
        self.assertIn("archivo", res_magic.json())

        # 3. Archivo vacío
        res_empty = self.client.post(
            reverse("documento-list"),
            {
                **base_payload,
                "archivo": SimpleUploadedFile("vacio.pdf", b"", content_type="application/pdf"),
            },
        )
        self.assertEqual(res_empty.status_code, 400)

        # 4. Archivo excede límite máximo configurado
        with override_settings(MAX_PDF_UPLOAD_BYTES=50):
            res_size = self.client.post(
                reverse("documento-list"),
                {**base_payload, "archivo": self._make_pdf("grande.pdf")},
            )
        self.assertEqual(res_size.status_code, 400)

        # 5. Archivo válido se guarda con nombre UUID seguro y subido_por del servidor
        res_ok = self.client.post(
            reverse("documento-list"),
            {
                **base_payload,
                "subido_por": self.est.pk,
                "archivo": self._make_pdf("mi tesis final.pdf"),
            },
        )
        self.assertEqual(res_ok.status_code, 201)
        data = res_ok.json()
        self.assertEqual(data["subido_por"], self.coord.pk)
        self.assertEqual(data["estado"], Documento.Estado.BORRADOR)
        self.assertTrue(data["archivo"].endswith(".pdf"))
        self.assertNotIn("mi tesis", data["archivo"])

    def test_visibility_by_state_and_role_on_api_and_files(self):
        # Estudiante solo ve documentos publicados
        self.client.force_login(self.est)
        list_est = self.client.get(reverse("documento-list"))
        self.assertEqual(list_est.status_code, 200)
        ids_est = {item["id"] for item in list_est.json()["results"]}
        self.assertEqual(ids_est, {self.doc_pub_1.pk, self.doc_pub_2.pk})

        self.assertEqual(
            self.client.get(reverse("documento-detail", args=[self.doc_borrador.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("documento-detail", args=[self.doc_archivado.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("documento-archivo", args=[self.doc_borrador.pk])).status_code,
            404,
        )

        # Estudiante puede ver inline un publicado, pero descargar da 403
        inline_est = self.client.get(
            f"{reverse('documento-archivo', args=[self.doc_pub_1.pk])}?modo=inline"
        )
        self.assertEqual(inline_est.status_code, 200)
        self.assertEqual(inline_est["Content-Type"], "application/pdf")
        self.assertEqual(inline_est["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("inline;", inline_est["Content-Disposition"])
        self.assertTrue(_read_streaming_response(inline_est).startswith(b"%PDF-"))

        dl_est = self.client.get(
            f"{reverse('documento-archivo', args=[self.doc_pub_1.pk])}?modo=download"
        )
        self.assertEqual(dl_est.status_code, 403)

        # Tutor solo ve publicados, pero sí puede descargar
        self.client.force_login(self.tutor)
        self.assertEqual(
            self.client.get(reverse("documento-detail", args=[self.doc_borrador.pk])).status_code,
            404,
        )
        dl_tutor = self.client.get(
            f"{reverse('documento-archivo', args=[self.doc_pub_1.pk])}?modo=download"
        )
        self.assertEqual(dl_tutor.status_code, 200)
        self.assertIn("attachment;", dl_tutor["Content-Disposition"])
        self.assertTrue(_read_streaming_response(dl_tutor).startswith(b"%PDF-"))

        # Coordinador ve todos los estados
        self.client.force_login(self.coord)
        list_coord = self.client.get(reverse("documento-list"))
        ids_coord = {item["id"] for item in list_coord.json()["results"]}
        self.assertTrue(
            {self.doc_pub_1.pk, self.doc_pub_2.pk, self.doc_borrador.pk, self.doc_archivado.pk}
            <= ids_coord
        )

    def test_strict_state_transitions(self):
        # Lectores no pueden cambiar estado
        self.client.force_login(self.tutor)
        self.assertEqual(
            self.client.post(
                reverse("documento-cambiar-estado", args=[self.doc_pub_1.pk]),
                data=json.dumps({"estado": Documento.Estado.ARCHIVADO}),
                content_type="application/json",
            ).status_code,
            403,
        )

        self.client.force_login(self.coord)
        url_borrador = reverse("documento-cambiar-estado", args=[self.doc_borrador.pk])

        # borrador -> publicado OK
        res_pub = self.client.post(
            url_borrador,
            data=json.dumps({"estado": Documento.Estado.PUBLICADO}),
            content_type="application/json",
        )
        self.assertEqual(res_pub.status_code, 200)
        self.doc_borrador.refresh_from_db()
        self.assertEqual(self.doc_borrador.estado, Documento.Estado.PUBLICADO)

        # publicado -> borrador PROHIBIDO (flujo estricto)
        res_back = self.client.post(
            url_borrador,
            data=json.dumps({"estado": Documento.Estado.BORRADOR}),
            content_type="application/json",
        )
        self.assertEqual(res_back.status_code, 400)
        self.assertIn("trazabilidad", str(res_back.json()).lower())

        # publicado -> archivado OK
        res_arch = self.client.post(
            url_borrador,
            data=json.dumps({"estado": Documento.Estado.ARCHIVADO}),
            content_type="application/json",
        )
        self.assertEqual(res_arch.status_code, 200)
        self.doc_borrador.refresh_from_db()
        self.assertEqual(self.doc_borrador.estado, Documento.Estado.ARCHIVADO)

        # archivado -> borrador PROHIBIDO incluso vía PATCH
        res_patch_back = self.client.patch(
            reverse("documento-detail", args=[self.doc_borrador.pk]),
            data=json.dumps({"estado": Documento.Estado.BORRADOR}),
            content_type="application/json",
        )
        self.assertEqual(res_patch_back.status_code, 400)

        # archivado -> publicado OK (reactivación directa)
        res_reactivar = self.client.post(
            url_borrador,
            data=json.dumps({"estado": Documento.Estado.PUBLICADO}),
            content_type="application/json",
        )
        self.assertEqual(res_reactivar.status_code, 200)
        self.doc_borrador.refresh_from_db()
        self.assertEqual(self.doc_borrador.estado, Documento.Estado.PUBLICADO)

    def test_fulltext_search_filters_and_pagination(self):
        self.client.force_login(self.est)

        # Búsqueda full-text sobre documento_vector en español (stemming)
        res_q = self.client.get(reverse("documento-list"), {"q": "transformador"})
        self.assertEqual(res_q.status_code, 200)
        results_q = res_q.json()["results"]
        self.assertEqual([item["id"] for item in results_q], [self.doc_pub_1.pk])

        # Búsqueda no filtra borradores aunque coincida el texto
        res_hidden = self.client.get(reverse("documento-list"), {"q": "microservicios"})
        self.assertEqual(res_hidden.status_code, 200)
        self.assertEqual(res_hidden.json()["results"], [])

        # Filtros por categoría, línea y año
        res_filt = self.client.get(
            reverse("documento-list"),
            {"categoria": self.cat_post.pk, "linea": self.lin_seg.pk, "anio": 2026},
        )
        self.assertEqual(res_filt.status_code, 200)
        self.assertEqual([item["id"] for item in res_filt.json()["results"]], [self.doc_pub_2.pk])

        # Paginación controlada
        res_page1 = self.client.get(reverse("documento-list"), {"page": 1, "page_size": 1})
        self.assertEqual(res_page1.status_code, 200)
        payload1 = res_page1.json()
        self.assertEqual(payload1["count"], 2)
        self.assertEqual(len(payload1["results"]), 1)
        self.assertIsNotNone(payload1["next"])
