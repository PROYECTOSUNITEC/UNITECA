from django.contrib.auth.views import LogoutView
from django.urls import include, path
from django.views.generic import RedirectView
from rest_framework.routers import DefaultRouter

from .views import (
    LoginAPIView,
    LoginView,
    PasswordResetAPIView,
    PasswordResetConfirmView,
    RecoveryView,
    RegisterAPIView,
    RegisterView,
    UsuarioAdminViewSet,
    UsuariosAdminView,
)

router = DefaultRouter()
router.register("usuarios", UsuarioAdminViewSet, basename="usuario-admin")

urlpatterns = [
    path("", RedirectView.as_view(url="/login/", permanent=False), name="index"),
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(next_page="/login/"), name="logout"),
    path("register/", RegisterView.as_view(), name="register"),
    path("recovery/", RecoveryView.as_view(), name="recovery"),
    path("usuarios/", UsuariosAdminView.as_view(), name="usuarios_admin"),
    path("api/accounts/login/", LoginAPIView.as_view(), name="api_login"),
    path("api/accounts/register/", RegisterAPIView.as_view(), name="api_register"),
    path("api/accounts/password-reset/", PasswordResetAPIView.as_view(), name="api_recovery"),
    path("api/accounts/", include(router.urls)),
    path(
        "reset_password/<uidb64>/<token>/",
        PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
]
