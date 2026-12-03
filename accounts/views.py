import logging
from smtplib import SMTPException

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views import View
from django.views.generic import TemplateView
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.views import ROLE_MATRIX

from .models import Rol, UsuarioRol
from .permissions import ROL_ADMIN, IsAdminRole, RoleRequiredMixin, get_user_profile
from .serializers import (
    LoginSerializer,
    RegisterSerializer,
    UsuarioAdminListSerializer,
    UsuarioAdminWriteSerializer,
    UsuarioEstadoSerializer,
    UsuarioRolesSerializer,
)

User = get_user_model()
logger = logging.getLogger("uniteca.security")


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
            logger.info("Inicio de sesion exitoso usuario_id=%s", user.pk)
            return Response({"detail": "Inicio de sesión exitoso."}, status=status.HTTP_200_OK)
        logger.warning("Intento fallido de inicio de sesion")
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class RegisterAPIView(APIView):
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.save()
            logger.info("Registro de cuenta nuevo usuario_id=%s", user.pk)
            return Response(
                {"detail": "Usuario registrado exitosamente. Redirigiendo al inicio de sesión..."},
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PasswordResetAPIView(APIView):
    def post(self, request):
        correo = request.data.get("email", "").strip().lower()
        if not correo:
            return Response(
                {"error": "Por favor, ingresa un correo electrónico."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        generic_ok = Response(
            {
                "detail": (
                    "Si el correo está registrado, recibirá las instrucciones de recuperación."
                )
            },
            status=status.HTTP_200_OK,
        )

        usuario = User.objects.filter(email=correo).first()
        if usuario is None or not usuario.is_active:
            return generic_ok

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
            logger.info("Solicitud de recuperacion enviada usuario_id=%s", usuario.pk)
            return generic_ok
        except (SMTPException, OSError):
            logger.exception("Error enviando correo de recuperacion usuario_id=%s", usuario.pk)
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
            new_password = request.POST.get("password", "")
            confirm_password = request.POST.get("confirmPassword", "")

            if not new_password or new_password != confirm_password:
                messages.error(request, "Las contraseñas no coinciden o están vacías.")
                return render(request, self.template_name, {"uidb64": uidb64, "token": token})

            try:
                validate_password(new_password, user=usuario)
            except DjangoValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return render(request, self.template_name, {"uidb64": uidb64, "token": token})

            usuario.set_password(new_password)
            usuario.save()
            logger.info("Contrasena restablecida usuario_id=%s", usuario.pk)
            msg = "¡Contraseña actualizada con éxito! Ya puedes iniciar sesión."
            messages.success(request, msg)
            return redirect("login")

        messages.error(request, "El enlace de recuperación es inválido o ha expirado.")
        return redirect("login")

    def get_user(self, uidb64):
        try:
            decoded_uid = urlsafe_base64_decode(uidb64).decode()
            return User.objects.get(pk=decoded_uid)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            return None


def _can_modify_target_estado(actor, target, nuevo_estado: str) -> str | None:
    if target.pk == actor.pk and nuevo_estado != User.Estado.ACTIVO:
        return "No puedes suspender ni desactivar tu propia cuenta de administrador."
    return None


def _can_modify_target_roles(actor, target, nuevos_roles: list[Rol]) -> str | None:
    nombres = {rol.nombre for rol in nuevos_roles}
    if target.pk == actor.pk and ROL_ADMIN not in nombres:
        return "No puedes quitarte el rol de Administrador a tu propia cuenta."
    return None


class UsuarioAdminViewSet(viewsets.ModelViewSet):
    """API administrativa de usuarios, estados y roles (solo Administrador)."""

    permission_classes = [IsAuthenticated, IsAdminRole]

    def get_queryset(self):
        qs = User.objects.prefetch_related("roles").order_by("apellido", "nombre", "email")
        q = self.request.query_params.get("q", "").strip()
        estado = self.request.query_params.get("estado", "").strip()
        rol_id = self.request.query_params.get("rol", "").strip()
        if q:
            qs = qs.filter(
                Q(nombre__icontains=q) | Q(apellido__icontains=q) | Q(email__icontains=q)
            )
        if estado in User.Estado.values:
            qs = qs.filter(estado=estado)
        if rol_id.isdigit():
            qs = qs.filter(roles__id=int(rol_id))
        return qs.distinct()

    def get_serializer_class(self):
        if self.action in ("list", "retrieve"):
            return UsuarioAdminListSerializer
        return UsuarioAdminWriteSerializer

    def perform_create(self, serializer):
        user = serializer.save()
        logger.info(
            "Admin usuario_id=%s creo cuenta objetivo_id=%s",
            self.request.user.pk,
            user.pk,
        )

    def update(self, request, *args, **kwargs):
        target = self.get_object()
        nuevo_estado = request.data.get("estado")
        if nuevo_estado:
            err = _can_modify_target_estado(request.user, target, nuevo_estado)
            if err:
                return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        target = self.get_object()
        if target.pk == request.user.pk:
            return Response(
                {"detail": "No puedes eliminar ni desactivar tu propia cuenta."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        target.estado = User.Estado.INACTIVO
        target.save(update_fields=["estado"])
        logger.info(
            "Admin usuario_id=%s desactivo cuenta objetivo_id=%s",
            request.user.pk,
            target.pk,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["patch"], url_path="estado")
    def cambiar_estado(self, request, pk=None):
        target = self.get_object()
        serializer = UsuarioEstadoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        nuevo_estado = serializer.validated_data["estado"]

        err = _can_modify_target_estado(request.user, target, nuevo_estado)
        if err:
            return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)

        target.estado = nuevo_estado
        target.save(update_fields=["estado"])
        logger.info(
            "Admin usuario_id=%s cambio estado objetivo_id=%s estado=%s",
            request.user.pk,
            target.pk,
            nuevo_estado,
        )
        return Response(UsuarioAdminListSerializer(target).data)

    @action(detail=True, methods=["put"], url_path="roles")
    def asignar_roles(self, request, pk=None):
        target = self.get_object()
        serializer = UsuarioRolesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        nuevos_roles = serializer.validated_data["rol_ids"]

        err = _can_modify_target_roles(request.user, target, nuevos_roles)
        if err:
            return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)

        target.roles.set(nuevos_roles)
        logger.info(
            "Admin usuario_id=%s actualizo roles objetivo_id=%s",
            request.user.pk,
            target.pk,
        )
        return Response(UsuarioAdminListSerializer(target).data)


class UsuariosAdminView(RoleRequiredMixin, View):
    """Panel HTML de administración de usuarios, roles y estados (solo Administrador)."""

    required_roles = (ROL_ADMIN,)
    template_name = "accounts/usuarios.html"

    def _build_context(self, request):
        q = request.GET.get("q", "").strip()
        estado = request.GET.get("estado", "").strip()
        rol_id = request.GET.get("rol", "").strip()

        qs = User.objects.prefetch_related("roles").order_by("apellido", "nombre", "email")
        if q:
            qs = qs.filter(
                Q(nombre__icontains=q) | Q(apellido__icontains=q) | Q(email__icontains=q)
            )
        if estado in User.Estado.values:
            qs = qs.filter(estado=estado)
        if rol_id.isdigit():
            qs = qs.filter(roles__id=int(rol_id))
        qs = qs.distinct()

        paginator = Paginator(qs, 12)
        page_obj = paginator.get_page(request.GET.get("page"))

        return {
            "current_user": get_user_profile(request.user),
            "page_obj": page_obj,
            "usuarios": page_obj.object_list,
            "roles": Rol.objects.order_by("id"),
            "estados": User.Estado.choices,
            "filters": {"q": q, "estado": estado, "rol": rol_id},
        }

    def get(self, request):
        return render(request, self.template_name, self._build_context(request))

    def post(self, request):
        accion = request.POST.get("accion", "")

        if accion == "crear_usuario":
            serializer = UsuarioAdminWriteSerializer(
                data={
                    "nombre": request.POST.get("nombre", ""),
                    "apellido": request.POST.get("apellido", ""),
                    "email": request.POST.get("email", ""),
                    "password": request.POST.get("password", ""),
                    "estado": request.POST.get("estado", User.Estado.ACTIVO),
                    "rol_ids": request.POST.getlist("rol_ids"),
                }
            )
            if serializer.is_valid():
                created = serializer.save()
                if not created.roles.exists():
                    default_rol = Rol.objects.filter(nombre="Estudiante").first()
                    if default_rol:
                        UsuarioRol.objects.get_or_create(usuario=created, rol=default_rol)
                logger.info(
                    "Admin usuario_id=%s creo usuario objetivo_id=%s",
                    request.user.pk,
                    created.pk,
                )
                messages.success(request, f"Usuario {created.email} creado correctamente.")
            else:
                errores = " ".join(str(v[0]) for v in serializer.errors.values() if v)
                messages.error(request, errores or "No se pudo crear el usuario.")
            return redirect("usuarios_admin")

        target = get_object_or_404(User, pk=request.POST.get("usuario_id"))

        if accion == "cambiar_estado":
            nuevo_estado = request.POST.get("estado", "")
            if nuevo_estado not in User.Estado.values:
                messages.error(request, "Estado inválido.")
                return redirect("usuarios_admin")
            err = _can_modify_target_estado(request.user, target, nuevo_estado)
            if err:
                messages.error(request, err)
                return redirect("usuarios_admin")
            target.estado = nuevo_estado
            target.save(update_fields=["estado"])
            logger.info(
                "Admin usuario_id=%s cambio estado objetivo_id=%s estado=%s",
                request.user.pk,
                target.pk,
                nuevo_estado,
            )
            messages.success(request, f"Estado de {target.email} actualizado a {nuevo_estado}.")
            return redirect("usuarios_admin")

        if accion == "actualizar_roles":
            rol_ids = request.POST.getlist("rol_ids")
            roles = list(Rol.objects.filter(id__in=rol_ids))
            if not roles:
                messages.error(request, "El usuario debe tener al menos un rol asignado.")
                return redirect("usuarios_admin")
            err = _can_modify_target_roles(request.user, target, roles)
            if err:
                messages.error(request, err)
                return redirect("usuarios_admin")
            target.roles.set(roles)
            logger.info(
                "Admin usuario_id=%s actualizo roles objetivo_id=%s",
                request.user.pk,
                target.pk,
            )
            messages.success(request, f"Roles actualizados para {target.email}.")
            return redirect("usuarios_admin")

        messages.error(request, "Acción administrativa no reconocida.")
        return redirect("usuarios_admin")
