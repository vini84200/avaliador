"""Roda a ancoragem da cadeia de auditoria sem intervenção humana."""
import time

from django.core.management.base import BaseCommand

from avaliacoes import auditoria
from avaliacoes.models import Pesquisa


class Command(BaseCommand):
    help = (
        "Carimba automaticamente a ponta da cadeia de toda pesquisa com eventos ainda não "
        "ancorados, e promove as âncoras pendentes assim que o Bitcoin as atesta. Pensado "
        "para rodar como um serviço de fundo (ver o serviço 'ancoragem' do compose), não "
        "por trás de uma requisição HTTP: carimbar depende de rede, e nenhuma ação do "
        "pesquisador deveria ficar esperando por ela."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--intervalo", type=int, default=1800,
            help="Segundos entre rodadas. 0 roda uma única vez e sai (padrão: 1800 — meia "
                 "hora é cadência sensata: a atestação no Bitcoin leva horas de qualquer forma, "
                 "e tentar de novo com mais frequência só bate à toa nos calendários quando a "
                 "rede está fora).")

    def handle(self, *args, **opcoes):
        intervalo = opcoes["intervalo"]
        while True:
            self._rodada()
            if intervalo <= 0:
                return
            time.sleep(intervalo)

    def _rodada(self):
        # Todo estudo com pelo menos um evento é candidato — `auditoria.ancorar`
        # já verifica sozinho se a ponta atual já está coberta por uma âncora
        # pendente ou confirmada, e nesse caso nem chega a chamar a rede. Isso é
        # o que torna seguro chamar aqui a cada rodada, mesmo sem nada de novo.
        for pesquisa in Pesquisa.objects.filter(eventos__isnull=False).distinct():
            try:
                for nivel, texto in auditoria.ancorar(pesquisa):
                    self._log(pesquisa, nivel, texto)
            except Exception as erro:
                # Um erro inesperado numa pesquisa não pode impedir a rodada
                # das demais — é exatamente o tipo de falha silenciosa que a
                # auditoria existe para não deixar passar despercebida.
                self.stderr.write(self.style.ERROR(f"[{pesquisa.slug}] erro inesperado: {erro}"))

        try:
            for nivel, texto in auditoria.atualizar_ancoras():
                self._log(None, nivel, texto)
        except Exception as erro:
            self.stderr.write(self.style.ERROR(f"atualizar_ancoras: erro inesperado: {erro}"))

    def _log(self, pesquisa, nivel, texto):
        if nivel == "aviso" and ("já está ancorada" in texto or "ainda pendente" in texto
                                 or "Nenhuma âncora pendente" in texto):
            return  # ruído esperado a cada rodada — não vale poluir o log
        estilos = {"sucesso": self.style.SUCCESS, "aviso": self.style.WARNING,
                   "erro": self.style.ERROR}
        prefixo = f"[{pesquisa.slug}] " if pesquisa else ""
        self.stdout.write(estilos[nivel](prefixo + texto))
