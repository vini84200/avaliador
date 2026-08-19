"""Cria uma conta de pesquisador: acesso à gestão, sem poderes de servidor."""
import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Cria (ou promove) contas com permissão de conduzir pesquisas."

    def add_arguments(self, parser):
        parser.add_argument("usuarios", nargs="+")

    def handle(self, *args, **opcoes):
        try:
            grupo = Group.objects.get(name="Pesquisador")
        except Group.DoesNotExist:
            raise CommandError("Grupo 'Pesquisador' não existe — rode as migrações.")

        Usuario = get_user_model()
        for nome in opcoes["usuarios"]:
            usuario, criado = Usuario.objects.get_or_create(username=nome)
            if criado:
                senha = secrets.token_urlsafe(9)
                usuario.set_password(senha)
                self.stdout.write(f"  {nome}: senha {senha}")
            else:
                self.stdout.write(f"  {nome}: conta já existia (senha inalterada)")
            usuario.is_staff = True   # acesso à área de gestão
            usuario.save()
            usuario.groups.add(grupo)
        self.stdout.write(self.style.SUCCESS(
            "Pronto. Estes usuários conduzem pesquisas pela interface, sem acesso de superusuário."
        ))
