import os

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from accounts.models import Rol, UsuarioRol

User = get_user_model()

DEMO_ACCOUNTS = [
    {
        "email": "admin@unitec.edu.ve",
        "nombre": "Ricardo",
        "apellido": "Valero",
        "rol": "Administrador",
        "is_staff": True,
        "is_superuser": True,
    },
    {
        "email": "coordinador@unitec.edu.ve",
        "nombre": "Mariana",
        "apellido": "Rivas",
        "rol": "Coordinador",
        "is_staff": False,
        "is_superuser": False,
    },
    {
        "email": "v.acevedo@unitec.edu.ve",
        "nombre": "Valentina",
        "apellido": "Acevedo",
        "rol": "Tutor",
        "is_staff": False,
        "is_superuser": False,
    },
    {
        "email": "estudiante@unitec.edu.ve",
        "nombre": "Gabriel",
        "apellido": "Morales",
        "rol": "Estudiante",
        "is_staff": False,
        "is_superuser": False,
    },
]


class Command(BaseCommand):
    help = "Crea usuarios de prueba para los 4 roles institucionales en entorno de desarrollo."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            dest="password",
            default=os.environ.get("UNITECA_DEMO_PASSWORD", ""),
            help="Contraseña para las cuentas de prueba (o definir UNITECA_DEMO_PASSWORD).",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Permite ejecutar el comando aunque DEBUG esté desactivado.",
        )

    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            raise CommandError("seed_demo no debe ejecutarse con DEBUG=False sin --force.")

        raw_password = options["password"].strip()
        if not raw_password:
            raise CommandError(
                "Indique --password <clave> o defina la variable UNITECA_DEMO_PASSWORD."
            )

        for item in DEMO_ACCOUNTS:
            rol = Rol.objects.filter(nombre=item["rol"]).first()
            if rol is None:
                raise CommandError(
                    f"El rol '{item['rol']}' no existe. Ejecute 'python manage.py migrate'."
                )

            user, created = User.objects.get_or_create(
                email=item["email"],
                defaults={
                    "nombre": item["nombre"],
                    "apellido": item["apellido"],
                    "is_staff": item["is_staff"],
                    "is_superuser": item["is_superuser"],
                },
            )
            user.nombre = item["nombre"]
            user.apellido = item["apellido"]
            user.is_staff = item["is_staff"]
            user.is_superuser = item["is_superuser"]
            user.estado = User.Estado.ACTIVO
            user.set_password(raw_password)
            user.save()

            UsuarioRol.objects.get_or_create(usuario=user, rol=rol)
            action = "Creado" if created else "Actualizado"
            self.stdout.write(self.style.SUCCESS(f"{action}: {user.email} [{rol.nombre}]"))
