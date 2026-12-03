from django.contrib import messages
from django.contrib.auth import SESSION_KEY, get_user_model, logout
from django.http import HttpRequest, JsonResponse
from django.shortcuts import redirect

User = get_user_model()


class ActiveUserEnforcementMiddleware:
    """Invalida inmediatamente la sesión si una cuenta fue suspendida o desactivada."""

    def __init__(self, get_response):
        self.get_response = get_response

    def _reject_inactive(self, request: HttpRequest):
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

    def __call__(self, request: HttpRequest):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            if not user.is_active:
                return self._reject_inactive(request)
            return self.get_response(request)

        session_user_id = request.session.get(SESSION_KEY)
        if session_user_id is not None:
            try:
                session_user = User.objects.filter(pk=session_user_id).first()
            except (TypeError, ValueError):
                session_user = None
            if session_user is None or not session_user.is_active:
                return self._reject_inactive(request)

        return self.get_response(request)
