from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.shortcuts import redirect, render
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views import View
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from core.views import ROLE_MATRIX

from .serializers import LoginSerializer, RegisterSerializer

User = get_user_model()


class LoginView(TemplateView):
    template_name = "accounts/login.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["role_matrix"] = ROLE_MATRIX
        return context


class RegisterView(TemplateView):
    template_name = "accounts/register.html"


class RecoveryView(TemplateView):
    template_name = "accounts/recovery.html"


class LoginAPIView(APIView):
    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={"request": request})
        if serializer.is_valid():
            user = serializer.validated_data["user"]
            login(request, user)
            return Response({"detail": "Inicio de sesión exitoso."}, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class RegisterAPIView(APIView):
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(
                {"detail": "Usuario registrado exitosamente. Redirigiendo al inicio de sesión..."},
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PasswordResetAPIView(APIView):
    def post(self, request):
        correo = request.data.get("email", "").strip()
        if not correo:
            return Response(
                {"error": "Por favor, ingresa un correo electrónico."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            usuario = User.objects.get(email=correo)
        except User.DoesNotExist:
            return Response(
                {"error": "El correo ingresado no pertenece a ningún usuario registrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        uid_b64 = urlsafe_base64_encode(force_bytes(usuario.pk))
        token = default_token_generator.make_token(usuario)
        protocolo = "https" if request.is_secure() else "http"
        host = request.get_host()
        enlace = f"{protocolo}://{host}/reset_password/{uid_b64}/{token}/"

        asunto = "UNITECa - Restablecer Contraseña"
        cuerpo = (
            f"Saludos {usuario.email},\n\n"
            "Se ha solicitado un restablecimiento de contraseña para tu cuenta.\n"
            "Por favor, haz clic en el siguiente enlace para ingresar tu nueva clave:\n\n"
            f"{enlace}\n\n"
            "El enlace expira en 15 minutos.\n\n"
            "Si usted no solicitó este cambio, puede ignorar este mensaje de forma segura."
        )

        try:
            send_mail(asunto, cuerpo, None, [usuario.email], fail_silently=False)
            return Response(
                {"detail": "Se ha enviado un enlace de recuperación a su correo institucional."},
                status=status.HTTP_200_OK,
            )
        except Exception:
            return Response(
                {"error": "Error al enviar el correo. Por favor, intente más tarde."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class PasswordResetConfirmView(View):
    template_name = "accounts/password_reset_confirm.html"

    def get(self, request, uidb64, token):
        usuario = self.get_user(uidb64)
        if usuario is not None and default_token_generator.check_token(usuario, token):
            return render(request, self.template_name, {"uidb64": uidb64, "token": token})

        messages.error(request, "El enlace de recuperación es inválido o ha expirado.")
        return redirect("login")

    def post(self, request, uidb64, token):
        usuario = self.get_user(uidb64)
        if usuario is not None and default_token_generator.check_token(usuario, token):
            new_password = request.POST.get("password")
            confirm_password = request.POST.get("confirmPassword")

            if not new_password or new_password != confirm_password:
                messages.error(request, "Las contraseñas no coinciden o están vacías.")
                return render(request, self.template_name, {"uidb64": uidb64, "token": token})

            usuario.set_password(new_password)
            usuario.save()
            messages.success(
                request, "¡Contraseña actualizada con éxito! Ya puedes iniciar sesión."
            )
            return redirect("login")

        messages.error(request, "El enlace de recuperación es inválido o ha expirado.")
        return redirect("login")

    def get_user(self, uidb64):
        try:
            decoded_uid = urlsafe_base64_decode(uidb64).decode()
            return User.objects.get(pk=decoded_uid)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            return None
