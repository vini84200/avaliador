"""Sorteia (ou re-sorteia) as filas de avaliação de uma pesquisa."""
from django.core.management.base import BaseCommand, CommandError

from avaliacoes.amostragem import sortear
from avaliacoes.models import Pesquisa


class Command(BaseCommand):
    help = "Gera as filas de itens de cada avaliador, com balanceamento e sobreposição."

    def add_arguments(self, parser):
        parser.add_argument("slug")
        parser.add_argument(
            "--substituir", action="store_true",
            help="Refaz filas de quem ainda não respondeu nada. Nunca descarta respostas já enviadas.",
        )

    def handle(self, *args, **opcoes):
        try:
            pesquisa = Pesquisa.objects.get(slug=opcoes["slug"])
        except Pesquisa.DoesNotExist:
            raise CommandError(f"Pesquisa '{opcoes['slug']}' não existe.")

        participacoes = pesquisa.participacoes.filter(ativa=True).count()
        if not participacoes:
            raise CommandError("Nenhum avaliador ativo — inclua participações antes de sortear.")

        criadas = sortear(pesquisa, substituir=opcoes["substituir"])
        # A semente não é impressa: ela fica selada até o desbloqueio, e o que
        # prova que não mudou é o compromisso registrado na cadeia de auditoria.
        self.stdout.write(self.style.SUCCESS(
            f"{criadas} atribuições criadas para {participacoes} avaliadores. "
            f"O sorteio é reproduzível a partir da semente, revelada no desbloqueio."
        ))
