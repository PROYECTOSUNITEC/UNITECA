from django.urls import path

from .web_views import CatalogosAdminView

urlpatterns = [
    path("catalogos/", CatalogosAdminView.as_view(), name="catalogos_admin"),
]
