"""Carimba a ponta da cadeia de auditoria num serviço externo de tempo."""
from django.core.management.base import BaseCommand, CommandError

from avaliacoes import auditoria
from avaliacoes.models import Pesquisa


class Command(BaseCommand):
    help = ("Ancora a ponta da cadeia de auditoria de uma pesquisa. É o que transforma o "
            "registro em prova: a cadeia liga os eventos entre si, a âncora liga a cadeia "
            "ao mundo.")

    def add_arguments(self, parser):
        parser.add_argument("slug")

    def handle(self, *args, **opcoes):
        try:
            pesquisa = Pesquisa.objects.get(slug=opcoes["slug"])
        except Pesquisa.DoesNotExist:
            raise CommandError(f"Pesquisa '{opcoes['slug']}' não existe.")

        estilos = {"sucesso": self.style.SUCCESS, "aviso": self.style.WARNING,
                   "erro": self.style.ERROR}
        for nivel, texto in auditoria.ancorar(pesquisa):
            self.stdout.write(estilos[nivel](texto))

        ponta = auditoria.ponta(pesquisa)
        if ponta:
            self.stdout.write(
                f"\nHash da ponta: {ponta}\n"
                f"Registre-o também fora da plataforma — caderno do experimento, "
                f"pré-registro, e-mail. Custa nada e não depende de rede.")
