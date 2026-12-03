from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import Rol, UsuarioRol

User = get_user_model()
ALLOWED_EMAIL_DOMAIN = "@unitec.edu.ve"


def _validate_django_password(password: str, user=None) -> str:
    try:
        validate_password(password, user=user)
    except DjangoValidationError as exc:
        raise serializers.ValidationError(list(exc.messages)) from exc
    return password


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate(self, data):
        email = data.get("email", "").strip().lower()
        password = data.get("password")

        user = authenticate(
            request=self.context.get("request"),
            username=email,
            password=password,
        )
        if not user:
            raise serializers.ValidationError("Credenciales inválidas o cuenta inactiva.")

        data["user"] = user
        return data


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = ["nombre", "apellido", "email", "password"]

    def validate_email(self, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized.endswith(ALLOWED_EMAIL_DOMAIN):
            raise serializers.ValidationError(
                f"Solo se permiten correos institucionales {ALLOWED_EMAIL_DOMAIN}."
            )
        return normalized

    def validate_password(self, value: str) -> str:
        return _validate_django_password(value)

    def create(self, validated_data):
        user = User.objects.create_user(
            email=validated_data["email"],
            nombre=validated_data["nombre"].strip(),
            apellido=validated_data["apellido"].strip(),
            password=validated_data["password"],
        )
        rol_estudiante = Rol.objects.filter(nombre="Estudiante").first()
        if rol_estudiante is not None:
            UsuarioRol.objects.get_or_create(usuario=user, rol=rol_estudiante)
        return user


class RolSerializer(serializers.ModelSerializer):
    class Meta:
        model = Rol
        fields = ["id", "nombre", "descripcion"]


class UsuarioAdminListSerializer(serializers.ModelSerializer):
    roles = RolSerializer(many=True, read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "nombre",
            "apellido",
            "email",
            "estado",
            "fecha_registro",
            "is_staff",
            "roles",
        ]


class UsuarioAdminWriteSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, min_length=8)
    rol_ids = serializers.PrimaryKeyRelatedField(
        queryset=Rol.objects.all(),
        many=True,
        write_only=True,
        required=False,
    )

    class Meta:
        model = User
        fields = ["nombre", "apellido", "email", "estado", "password", "rol_ids"]

    def validate_email(self, value: str) -> str:
        return value.strip().lower()

    def validate_password(self, value: str) -> str:
        return _validate_django_password(value, user=self.instance)

    def create(self, validated_data):
        roles = validated_data.pop("rol_ids", [])
        password = validated_data.pop("password", None)
        if not password:
            raise serializers.ValidationError(
                {"password": "Debe indicar una contraseña inicial al crear el usuario."}
            )
        user = User.objects.create_user(
            email=validated_data["email"],
            nombre=validated_data["nombre"].strip(),
            apellido=validated_data["apellido"].strip(),
            password=password,
            estado=validated_data.get("estado", User.Estado.ACTIVO),
        )
        for rol in roles:
            UsuarioRol.objects.get_or_create(usuario=user, rol=rol)
        return user

    def update(self, instance, validated_data):
        roles = validated_data.pop("rol_ids", None)
        password = validated_data.pop("password", None)
        for attr in ("nombre", "apellido", "email", "estado"):
            if attr in validated_data:
                val = validated_data[attr]
                setattr(instance, attr, val.strip() if isinstance(val, str) else val)
        if password:
            instance.set_password(password)
        instance.save()
        if roles is not None:
            instance.roles.set(roles)
        return instance


class UsuarioEstadoSerializer(serializers.Serializer):
    estado = serializers.ChoiceField(choices=User.Estado.choices)


class UsuarioRolesSerializer(serializers.Serializer):
    rol_ids = serializers.PrimaryKeyRelatedField(
        queryset=Rol.objects.all(),
        many=True,
        allow_empty=False,
    )
