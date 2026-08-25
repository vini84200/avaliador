"""Monta as filas de avaliação de uma pesquisa."""
from django.core.management.base import BaseCommand, CommandError

from avaliacoes.models import Pesquisa
from avaliacoes.servicos import sortear_filas


class Command(BaseCommand):
    help = ("Sorteia as filas dos avaliadores. Passa pela mesma camada de serviço que os "
            "botões do painel — é ela que sela a semente e registra o sorteio na cadeia "
            "de auditoria, e um caminho que a pulasse produziria estudos sem essas "
            "garantias sem ninguém notar.")

    def add_arguments(self, parser):
        parser.add_argument("slug")
        parser.add_argument(
            "--substituir", action="store_true",
            help="Refaz a fila de quem ainda não respondeu nada. Nunca descarta trabalho feito.")

    def handle(self, *args, **opcoes):
        try:
            pesquisa = Pesquisa.objects.get(slug=opcoes["slug"])
        except Pesquisa.DoesNotExist:
            raise CommandError(f"Pesquisa '{opcoes['slug']}' não existe.")

        estilos = {"sucesso": self.style.SUCCESS, "aviso": self.style.WARNING,
                   "erro": self.style.ERROR}
        resultado = sortear_filas(pesquisa, substituir=opcoes["substituir"])
        for nivel, texto in resultado:
            self.stdout.write(estilos[nivel](texto))

        if any(nivel == "erro" for nivel, _ in resultado):
            raise CommandError("Sorteio não realizado.")
