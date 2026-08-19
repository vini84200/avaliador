"""Cria contas de avaliador e as inclui numa pesquisa.

Gera senhas aleatórias e as imprime uma única vez — não ficam recuperáveis
depois, como convém a credenciais.
"""
import secrets

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from avaliacoes.models import Participacao, Pesquisa


class Command(BaseCommand):
    help = "Cria avaliadores e os inclui numa pesquisa."

    def add_arguments(self, parser):
        parser.add_argument("slug")
        parser.add_argument("usuarios", nargs="+", help="Nomes de usuário a criar/incluir.")
        parser.add_argument("--nao-especialista", action="store_true")

    def handle(self, *args, **opcoes):
        try:
            pesquisa = Pesquisa.objects.get(slug=opcoes["slug"])
        except Pesquisa.DoesNotExist:
            raise CommandError(f"Pesquisa '{opcoes['slug']}' não existe.")

        Usuario = get_user_model()
        for nome in opcoes["usuarios"]:
            usuario, criado = Usuario.objects.get_or_create(username=nome)
            if criado:
                senha = secrets.token_urlsafe(9)
                usuario.set_password(senha)
                usuario.save()
                self.stdout.write(f"  {nome}: senha {senha}")
            else:
                self.stdout.write(f"  {nome}: já existia (senha inalterada)")
            Participacao.objects.get_or_create(
                pesquisa=pesquisa, avaliador=usuario,
                defaults={"e_especialista": not opcoes["nao_especialista"]},
            )
        self.stdout.write(self.style.SUCCESS("Avaliadores incluídos. Sorteie as filas em seguida."))
