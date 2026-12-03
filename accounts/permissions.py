from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from rest_framework import permissions

ROL_ADMIN = "Administrador"
ROL_COORDINADOR = "Coordinador"
ROL_TUTOR = "Tutor"
ROL_ESTUDIANTE = "Estudiante"

ROLES_GESTION = (ROL_ADMIN, ROL_COORDINADOR)
ROLES_DESCARGA = (ROL_ADMIN, ROL_COORDINADOR, ROL_TUTOR)


def get_user_role_names(user) -> set[str]:
    """Retorna el conjunto de nombres de rol activos del usuario autenticado."""
    if not user or not user.is_authenticated or not user.is_active:
        return set()
    names = set(user.roles.values_list("nombre", flat=True))
    if user.is_superuser:
        names.add(ROL_ADMIN)
    return names


def user_has_any_role(user, allowed_roles: tuple[str, ...] | list[str] | set[str]) -> bool:
    """Verifica si el usuario está activo y posee alguno de los roles permitidos."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    return bool(get_user_role_names(user) & set(allowed_roles))


def get_user_profile(user) -> dict:
    """Construye el perfil de permisos para las plantillas a partir del usuario real."""
    roles = get_user_role_names(user)
    is_admin = ROL_ADMIN in roles
    is_coordinator = ROL_COORDINADOR in roles
    is_tutor = ROL_TUTOR in roles

    if is_admin:
        role_key = "admin"
        role_label = ROL_ADMIN
    elif is_coordinator:
        role_key = "coordinador"
        role_label = ROL_COORDINADOR
    elif is_tutor:
        role_key = "academico"
        role_label = "Personal Académico"
    else:
        role_key = "estudiante"
        role_label = next(iter(roles), ROL_ESTUDIANTE)

    full_name = user.get_full_name() or user.email
    initials = "".join(p[0].upper() for p in full_name.split()[:2]) or "U"
    return {
        "role_key": role_key,
        "role_label": role_label,
        "roles": sorted(roles),
        "name": full_name,
        "initials": initials,
        "is_admin": is_admin,
        "can_download": is_admin or is_coordinator or is_tutor,
        "can_manage": is_admin or is_coordinator,
    }


def render_forbidden(request: HttpRequest, message: str = "") -> HttpResponse:
    """Renderiza la página 403 institucional con código HTTP 403."""
    msg = message or "No cuenta con los permisos requeridos para acceder a esta sección."
    context = {
        "current_user": get_user_profile(request.user) if request.user.is_authenticated else None,
        "forbidden_message": msg,
    }
    return render(request, "403.html", context, status=403)


def role_required(*allowed_roles: str):
    """Restringe una vista HTML a usuarios autenticados con alguno de los roles indicados."""

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request: HttpRequest, *args, **kwargs):
            if not user_has_any_role(request.user, allowed_roles):
                return render_forbidden(request)
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


class RoleRequiredMixin:
    """Mixin para CBVs HTML que exige autenticación y alguno de los roles permitidos."""

    required_roles: tuple[str, ...] = ()

    def dispatch(self, request: HttpRequest, *args, **kwargs):
        if not request.user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login

            return redirect_to_login(request.get_full_path())
        if self.required_roles and not user_has_any_role(request.user, self.required_roles):
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                raise PermissionDenied
            return render_forbidden(request)
        return super().dispatch(request, *args, **kwargs)


class IsAdminRole(permissions.BasePermission):
    """Permite acceso únicamente a usuarios activos con rol Administrador."""

    message = "Se requiere el rol de Administrador para realizar esta acción."

    def has_permission(self, request, view) -> bool:
        return user_has_any_role(request.user, (ROL_ADMIN,))


class IsCoordinatorOrAdminRole(permissions.BasePermission):
    """Permite acceso a usuarios activos con rol Administrador o Coordinador."""

    message = "Se requiere rol de Administrador o Coordinador para realizar esta acción."

    def has_permission(self, request, view) -> bool:
        return user_has_any_role(request.user, ROLES_GESTION)


class IsCatalogReadOrManagerWrite(permissions.BasePermission):
    """Lectura para usuarios autenticados activos; escritura solo para Admin o Coordinador."""

    message = "No tiene permisos para modificar registros del catálogo."

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated or not user.is_active:
            return False
        if request.method in permissions.SAFE_METHODS:
            return True
        return user_has_any_role(user, ROLES_GESTION)
