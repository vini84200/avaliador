"""Promove âncoras pendentes a confirmadas quando a atestação já existe."""
from django.core.management.base import BaseCommand

from avaliacoes import auditoria
from avaliacoes.models import Pesquisa


class Command(BaseCommand):
    help = ("Confere as âncoras pendentes. Com OpenTimestamps a prova nasce pendente e só "
            "vira atestação quando o bloco do Bitcoin fecha, algumas horas depois.")

    def add_arguments(self, parser):
        parser.add_argument("slug", nargs="?", help="Restringe a uma pesquisa.")

    def handle(self, *args, **opcoes):
        pesquisa = None
        if opcoes.get("slug"):
            pesquisa = Pesquisa.objects.filter(slug=opcoes["slug"]).first()

        estilos = {"sucesso": self.style.SUCCESS, "aviso": self.style.WARNING,
                   "erro": self.style.ERROR}
        for nivel, texto in auditoria.atualizar_ancoras(pesquisa):
            self.stdout.write(estilos[nivel](texto))
