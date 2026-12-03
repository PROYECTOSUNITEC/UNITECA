from django.contrib import messages
from django.contrib.auth import logout
from django.http import HttpRequest, JsonResponse
from django.shortcuts import redirect


class ActiveUserEnforcementMiddleware:
    """Invalida inmediatamente la sesión si una cuenta fue suspendida o desactivada."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not user.is_active:
            logout(request)
            if request.path.startswith("/api/"):
                return JsonResponse(
                    {"detail": "Su cuenta se encuentra suspendida o inactiva."},
                    status=403,
                )
            messages.error(
                request,
                "Su cuenta se encuentra suspendida o inactiva. Contacte al administrador.",
            )
            return redirect("login")

        return self.get_response(request)
