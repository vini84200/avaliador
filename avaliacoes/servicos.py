"""Regras de criação de pesquisa e importação de itens.

Vivem aqui, e não nos comandos, porque as mesmas regras precisam valer para a
linha de comando e para a interface do pesquisador. Duplicá-las abriria espaço
para os dois caminhos divergirem — e o que diverge silenciosamente num estudo é
justamente o que invalida a comparação.
"""
import random
import secrets

from django.db import transaction
from django.utils.text import slugify

from .models import Item, Pergunta, Pesquisa, Populacao, Rotulo

CAMPOS_DA_PESQUISA = (
    "descricao", "instrucoes", "campos_exibicao", "itens_por_avaliador",
    "fracao_sobreposicao", "fracao_reteste", "itens_ouro_por_avaliador",
    "semente", "cega_dupla", "modo_treino",
)


@transaction.atomic
def criar_pesquisa_de_definicao(config):
    """Cria pesquisa, roteiro e populações a partir de um dicionário."""
    nome = config.get("nome")
    if not nome:
        raise ValueError('A definição precisa de "nome".')
    slug = config.get("slug") or slugify(nome)[:50]
    if Pesquisa.objects.filter(slug=slug).exists():
        raise ValueError(f"Já existe pesquisa com slug '{slug}'.")
    if not config.get("perguntas"):
        raise ValueError("A definição precisa de ao menos uma pergunta.")
    if not config.get("populacoes"):
        raise ValueError("A definição precisa de ao menos uma população.")

    pesquisa = Pesquisa.objects.create(
        nome=nome, slug=slug,
        **{c: config[c] for c in CAMPOS_DA_PESQUISA if c in config},
    )

    for ordem, definicao in enumerate(config["perguntas"]):
        faltando = {"codigo", "texto"} - set(definicao)
        if faltando:
            raise ValueError(f"Pergunta sem {', '.join(sorted(faltando))}: {definicao}")
        Pergunta.objects.create(
            pesquisa=pesquisa, ordem=definicao.get("ordem", ordem),
            codigo=definicao["codigo"], texto=definicao["texto"],
            ajuda=definicao.get("ajuda", ""),
            tipo=definicao.get("tipo", Pergunta.Tipo.ESCALA),
            opcoes=definicao.get("opcoes", {}),
            obrigatoria=definicao.get("obrigatoria", True),
        )

    for ordem, definicao in enumerate(config.get("rotulos") or []):
        Rotulo.objects.create(
            pesquisa=pesquisa, ordem=definicao.get("ordem", ordem),
            codigo=definicao["codigo"], nome=definicao["nome"],
            descricao=definicao.get("descricao", ""),
            gravidade=definicao.get("gravidade", 1),
        )

    # Aleatoriedade do sistema, não a semente da pesquisa: a semente é
    # registrada e divulgada para auditoria, e derivar os códigos dela
    # permitiria refazer o sorteio e quebrar o cegamento.
    populacoes = list(config["populacoes"])
    secrets.SystemRandom().shuffle(populacoes)
    for indice, definicao in enumerate(populacoes):
        Populacao.objects.create(
            pesquisa=pesquisa,
            codigo=definicao.get("codigo") or chr(ord("A") + indice),
            nome=definicao["nome"],
            descricao=definicao.get("descricao", ""),
            tamanho_total=definicao.get("tamanho_total", 0),
            metadados=definicao.get("metadados", {}),
        )
    return pesquisa


def importar_registros(populacao, registros, chave_externa=None, chave_equivalencia=None,
                       campo_gabarito=None, campo_explicacao=None, amostra=0, semente=None):
    """Converte registros em itens de uma população."""
    if not registros:
        raise ValueError("Nenhum registro no arquivo.")

    universo = len(registros)
    if amostra and universo > amostra:
        # A semente da pesquisa mantém a amostra auditável: reimportar com os
        # mesmos parâmetros seleciona exatamente os mesmos itens.
        semente = semente if semente is not None else populacao.pesquisa.semente
        registros = random.Random(semente).sample(registros, amostra)

    itens = []
    for indice, registro in enumerate(registros, 1):
        if not isinstance(registro, dict):
            raise ValueError(f"Registro {indice} não é um objeto: {registro!r}")
        dados = dict(registro)
        gabarito = dados.pop(campo_gabarito, None) if campo_gabarito else None
        explicacao = dados.pop(campo_explicacao, "") if campo_explicacao else ""
        chave = str(registro.get(chave_externa, indice)) if chave_externa else str(indice)
        equivalencia = ""
        if chave_equivalencia:
            equivalencia = str(registro.get(chave_equivalencia, "")).strip().casefold()
        itens.append(Item(
            populacao=populacao,
            chave_externa=chave[:200],
            chave_equivalencia=equivalencia[:200],
            dados=dados,
            e_ouro=bool(gabarito),
            gabarito=gabarito or {},
            explicacao=explicacao or "",
        ))

    criados = Item.objects.bulk_create(itens, ignore_conflicts=True)
    # O universo é o total do arquivo, não a amostra: é dele que sai o
    # rendimento estimado, e usar o tamanho da amostra o subestimaria.
    if not populacao.tamanho_total:
        populacao.tamanho_total = universo
        populacao.save(update_fields=["tamanho_total"])

    return {"criados": len(criados), "universo": universo,
            "ouro": sum(1 for i in itens if i.e_ouro)}
