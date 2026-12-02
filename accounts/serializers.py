from django.contrib.auth import authenticate, get_user_model
from rest_framework import serializers

from .models import Rol, UsuarioRol

User = get_user_model()


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate(self, data):
        email = data.get("email")
        password = data.get("password")

        user = authenticate(
            request=self.context.get("request"),
            username=email,
            password=password,
        )
        if not user:
            raise serializers.ValidationError("Credenciales inválidas o cuenta no registrada.")

        data["user"] = user
        return data


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = ["nombre", "apellido", "email", "password"]

    def create(self, validated_data):
        user = User.objects.create_user(
            email=validated_data["email"],
            nombre=validated_data["nombre"],
            apellido=validated_data["apellido"],
            password=validated_data["password"],
        )
        rol_estudiante = Rol.objects.filter(nombre="Estudiante").first()
        if rol_estudiante is not None:
            UsuarioRol.objects.get_or_create(usuario=user, rol=rol_estudiante)
        return user
