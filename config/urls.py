from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("catalog.urls")),
    path("", include("catalog.web_urls")),
    path("", include("accounts.urls")),
    path("", include("core.urls")),
]
