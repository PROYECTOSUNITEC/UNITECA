from django.urls import path

from . import views

urlpatterns = [
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("teg/<int:teg_id>/", views.detalle_view, name="detalle"),
    path(
        "teg/<int:teg_id>/descargar/<str:tipo>/",
        views.descargar_archivo_view,
        name="descargar_archivo",
    ),
    path("teg/<int:teg_id>/estado/", views.cambiar_estado_view, name="cambiar_estado_teg"),
    path("teg/<int:teg_id>/editar/", views.editar_view, name="editar_teg"),
    path("upload/", views.upload_view, name="upload"),
    path("api/hello/", views.hello_world, name="hello-world"),
]
