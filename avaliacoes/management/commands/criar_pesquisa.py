"""Cria uma pesquisa a partir de um arquivo de configuração JSON.

É a porta de entrada genérica da plataforma: define o roteiro (perguntas e
rótulos de problema), como cada item deve ser exibido e quais populações serão
comparadas — sem que nada disso esteja no código. O conteúdo dos itens entra
depois, por `importar_itens`.

Os códigos das populações (A, B, C...) são sorteados com aleatoriedade do
sistema e não são impressos: derivá-los da ordem do arquivo ou de uma semente
registrada permitiria deduzir o mapeamento e quebraria o cegamento de quem
analisa.

Uso:
    python manage.py criar_pesquisa configuracao.json
"""
import json
import secrets
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from avaliacoes.models import Pesquisa
from avaliacoes.servicos import criar_pesquisa_de_definicao

CAMPOS_DA_PESQUISA = (
    "descricao", "instrucoes", "campos_exibicao", "itens_por_avaliador",
    "fracao_sobreposicao", "fracao_reteste", "itens_ouro_por_avaliador",
    "semente", "cega_dupla", "modo_treino",
)


class Command(BaseCommand):
    help = "Cria uma pesquisa (roteiro, exibição e populações) a partir de um JSON."

    def add_arguments(self, parser):
        parser.add_argument("configuracao", help="arquivo JSON com a definição da pesquisa")
        parser.add_argument(
            "--dono", default=None,
            help="usuário dono da pesquisa — só ele (e superusuários) a verá no admin. "
                 "Sem esta opção, a pesquisa fica órfã e visível a qualquer pesquisador, "
                 "como toda pesquisa criada antes deste controle existir.")

    @transaction.atomic
    def handle(self, *args, **opcoes):
        caminho = Path(opcoes["configuracao"])
        if not caminho.exists():
            raise CommandError(f"Não achei {caminho}")

        dono = None
        if opcoes["dono"]:
            from django.contrib.auth import get_user_model

            try:
                dono = get_user_model().objects.get(username=opcoes["dono"])
            except get_user_model().DoesNotExist:
                raise CommandError(f"Usuário '{opcoes['dono']}' não existe.")
        try:
            config = json.loads(caminho.read_text(encoding="utf-8"))
        except json.JSONDecodeError as erro:
            raise CommandError(f"JSON inválido: {erro}")

        nome = config.get("nome")
        if not nome:
            raise CommandError('A configuração precisa de "nome".')
        slug = config.get("slug") or slugify(nome)[:50]
        if Pesquisa.objects.filter(slug=slug).exists():
            raise CommandError(f"Já existe pesquisa com slug '{slug}'.")

        if not config.get("perguntas"):
            raise CommandError('A configuração precisa de ao menos uma pergunta em "perguntas".')
        if not config.get("populacoes"):
            raise CommandError('A configuração precisa de ao menos uma população em "populacoes".')

        try:
            pesquisa = criar_pesquisa_de_definicao(config, dono=dono)
        except ValueError as erro:
            raise CommandError(str(erro))

        self.stdout.write(self.style.SUCCESS(
            f"Pesquisa '{pesquisa.nome}' criada (slug: {pesquisa.slug}) com "
            f"{pesquisa.perguntas.count()} perguntas, {pesquisa.rotulos.count()} rótulos "
            f"e {pesquisa.populacoes.count()} populações.\n"
            f"Códigos sorteados e não exibidos. Próximo passo: importar_itens."
        ))
