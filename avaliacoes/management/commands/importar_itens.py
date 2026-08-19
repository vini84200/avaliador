"""Carrega itens em uma população, a partir de JSON ou CSV.

Cada registro do arquivo vira o `dados` de um item — um JSON livre, que a
pesquisa sabe exibir através de `campos_exibicao`. A plataforma não impõe
esquema nenhum ao conteúdo: é o que a torna aplicável a qualquer domínio.

Uso:
    python manage.py importar_itens <slug> --populacao "nome" --arquivo itens.json
    python manage.py importar_itens <slug> --populacao "nome" --arquivo itens.csv \\
        --chave-externa id --chave-equivalencia nome_normalizado --amostra 200
"""
import csv
import json
import random
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from avaliacoes.models import Populacao
from avaliacoes.servicos import importar_registros


def _ler_registros(caminho):
    if caminho.suffix.lower() == ".csv":
        with open(caminho, encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))
    with open(caminho, encoding="utf-8") as f:
        dados = json.load(f)
    if isinstance(dados, dict):
        # Aceita {"itens": [...]} além de uma lista no topo.
        dados = dados.get("itens") or dados.get("items") or []
    if not isinstance(dados, list):
        raise CommandError("O JSON precisa ser uma lista de objetos, ou {\"itens\": [...]}.")
    return dados


class Command(BaseCommand):
    help = "Importa itens de um JSON ou CSV para uma população."

    def add_arguments(self, parser):
        parser.add_argument("slug", help="slug da pesquisa")
        parser.add_argument("--populacao", required=True, help="nome da população (não o código)")
        parser.add_argument("--arquivo", required=True)
        parser.add_argument("--chave-externa", default=None,
                            help="campo do registro usado como identificador (padrão: índice)")
        parser.add_argument("--chave-equivalencia", default=None,
                            help="campo que identifica o MESMO objeto em populações diferentes; "
                                 "o sorteio evita dar dois equivalentes ao mesmo avaliador")
        parser.add_argument("--campo-gabarito", default=None,
                            help="campo com as respostas esperadas; marca o item como item-ouro")
        parser.add_argument("--campo-explicacao", default=None,
                            help="campo com a justificativa do gabarito (usada em treino)")
        parser.add_argument("--amostra", type=int, default=0, help="0 = importa tudo")
        parser.add_argument("--semente", type=int, default=None,
                            help="padrão: a semente da própria pesquisa, mantendo o sorteio auditável")

    def handle(self, *args, **opcoes):
        try:
            populacao = Populacao.objects.select_related("pesquisa").get(
                pesquisa__slug=opcoes["slug"], nome=opcoes["populacao"]
            )
        except Populacao.DoesNotExist:
            existentes = Populacao.objects.filter(pesquisa__slug=opcoes["slug"]).values_list("nome", flat=True)
            raise CommandError(
                f"População '{opcoes['populacao']}' não existe em '{opcoes['slug']}'. "
                f"Existentes: {', '.join(existentes) or '(nenhuma)'}"
            )

        caminho = Path(opcoes["arquivo"])
        if not caminho.exists():
            raise CommandError(f"Não achei {caminho}")
        registros = _ler_registros(caminho)
        if not registros:
            raise CommandError("Arquivo sem registros.")

        total_bruto = len(registros)
        if opcoes["amostra"] and total_bruto > opcoes["amostra"]:
            semente = opcoes["semente"] if opcoes["semente"] is not None else populacao.pesquisa.semente
            registros = random.Random(semente).sample(registros, opcoes["amostra"])
        # O universo é o arquivo inteiro, não a amostra: é dele que sai o
        # rendimento estimado, e usar o tamanho da amostra o subestimaria.
        if not populacao.tamanho_total:
            populacao.tamanho_total = total_bruto
            populacao.save(update_fields=["tamanho_total"])

        try:
            resumo = importar_registros(
                populacao, registros,
                chave_externa=opcoes["chave_externa"],
                chave_equivalencia=opcoes["chave_equivalencia"],
                campo_gabarito=opcoes["campo_gabarito"],
                campo_explicacao=opcoes["campo_explicacao"],
                amostra=0,  # a amostragem já foi aplicada acima
                semente=opcoes["semente"],
            )
        except ValueError as erro:
            raise CommandError(str(erro))

        self.stdout.write(self.style.SUCCESS(
            f"{resumo['criados']} itens importados em '{populacao.nome}' "
            f"(universo de {total_bruto}; itens-ouro: {resumo['ouro']})."
        ))
        if not opcoes["chave_equivalencia"] and populacao.pesquisa.populacoes.count() > 1:
            self.stdout.write(self.style.WARNING(
                "Sem --chave-equivalencia: se o mesmo objeto existe em mais de uma população, "
                "um avaliador pode receber as duas versões e ancorar o segundo julgamento no primeiro."
            ))
