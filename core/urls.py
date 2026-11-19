from django.urls import path

from . import views

urlpatterns = [
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("teg/<int:teg_id>/", views.detalle_view, name="detalle"),
    path("upload/", views.upload_view, name="upload"),
    path("api/hello/", views.hello_world, name="hello-world"),
]
