"""Cria uma pesquisa a partir de execuções do pipeline de extração.

É a única parte do sistema que conhece o domínio de ontologias — o restante é
genérico. Monta dois tipos de pesquisa, conforme a pergunta a responder:

- ``precisao``: uma entidade por item. O especialista julga se a instância
  extraída é uma entidade real do texto e se a classe atribuída está correta.
- ``recall``: um bloco de texto por item, com a lista do que foi extraído dele.
  O especialista julga o que ficou de fora.

Cada execução vira uma população e recebe um código opaco (A, B, C...) sorteado
com aleatoriedade do sistema — não derivado da semente da pesquisa nem da ordem
dos argumentos. Assim o código não é dedutível nem por quem monta o estudo nem
por quem conhece a semente; o vínculo real fica apenas no banco, e é revelado
pela ação explícita de desbloqueio.

Uso:
    python manage.py importar_extracao --tipo precisao \\
        --execucao "Qwen local=/caminho/results/2026-08-18T19-48-55Z" \\
        --execucao "gpt-5-mini=/caminho/results/2026-08-19T00-25-01Z" \\
        --amostra 200
"""
import json
import random
import re
import secrets
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify

from avaliacoes.models import Item, Pergunta, Pesquisa, Populacao, Rotulo

CAMPOS_PRECISAO = [
    {"chave": "nome", "rotulo": "Entidade extraída", "tipo": "destaque"},
    # O rótulo da classe vem antes do identificador: "email address" comunica ao
    # geólogo o que "IAO_0000429" esconde. Julgar adequação de classe por um
    # código opaco não é possível, e pedir isso ao avaliador produziria ruído.
    {"chave": "classe_rotulo", "rotulo": "Classe atribuída", "tipo": "destaque"},
    {"chave": "classe", "rotulo": "Identificador da classe", "tipo": "texto"},
    {"chave": "definicao_classe", "rotulo": "Definição na ontologia", "tipo": "texto"},
    {"chave": "hierarquia", "rotulo": "Posição na hierarquia", "tipo": "texto",
     "ajuda": "Da classe mais geral até a atribuída."},
    {"chave": "contexto", "rotulo": "Trecho do paper (menção destacada)", "tipo": "citacao"},
    {"chave": "descricao", "rotulo": "Descrição gerada", "tipo": "texto"},
    {"chave": "aliases", "rotulo": "Outros nomes", "tipo": "lista"},
]

# Quantos caracteres mostrar de cada lado da menção. Suficiente para julgar se a
# entidade é real e se a classe cabe, sem obrigar a ler o bloco inteiro a cada item.
JANELA_CONTEXTO = 350

CAMPOS_RECALL = [
    {"chave": "texto", "rotulo": "Trecho do paper", "tipo": "citacao"},
    {"chave": "extraidas", "rotulo": "Entidades extraídas deste trecho", "tipo": "lista"},
]

PERGUNTAS_PRECISAO = [
    {
        "codigo": "e_entidade",
        "texto": "O trecho citado corresponde a uma entidade real mencionada no texto?",
        "tipo": Pergunta.Tipo.BINARIA,
        "ajuda": "Responda 'não' se o sistema inventou a menção ou se o trecho não nomeia nada.",
    },
    {
        "codigo": "classe_correta",
        "texto": "Quão adequada é a classe atribuída a essa entidade?",
        "tipo": Pergunta.Tipo.ESCALA,
        "opcoes": {"minimo": 1, "maximo": 5, "ancoras": {
            "1": "errada", "2": "muito ruim", "3": "aceitável", "4": "boa", "5": "exata"}},
        "ajuda": "Considere a definição da classe mostrada acima, não apenas o nome dela. "
                 "3 = uma classe mais específica existiria, mas esta não está errada.",
    },
    {
        "codigo": "utilidade_revisao",
        "texto": "Esta instância ajudaria ou atrapalharia numa revisão manual?",
        "tipo": Pergunta.Tipo.ESCALA,
        "opcoes": {"minimo": 1, "maximo": 5, "ancoras": {
            "1": "atrapalha", "3": "indiferente", "5": "ajuda muito"}},
        "ajuda": "O sistema existe para acelerar revisão humana: um acerto trivial ajuda pouco, "
                 "um erro plausível atrapalha mais que um erro óbvio.",
    },
]

PERGUNTAS_RECALL = [
    {
        "codigo": "cobertura",
        "texto": "Quanto do que era relevante neste trecho foi extraído?",
        "tipo": Pergunta.Tipo.ESCALA,
        "opcoes": {"minimo": 1, "maximo": 5, "ancoras": {
            "1": "quase nada", "3": "metade", "5": "praticamente tudo"}},
    },
    {
        "codigo": "faltantes",
        "texto": "Quais entidades relevantes ficaram de fora?",
        "tipo": Pergunta.Tipo.TEXTO,
        "obrigatoria": False,
        "ajuda": "Liste os termos do trecho que deveriam ter sido extraídos e não foram.",
    },
]

ROTULOS_PRECISAO = [
    ("mencao_inexistente", "Menção não existe no texto", "O trecho citado não aparece no paper.", 3),
    ("classe_alucinada", "Classe não faz sentido para a entidade", "", 3),
    ("classe_generica", "Classe correta mas genérica demais", "Existe classe mais específica na ontologia.", 1),
    ("fora_de_dominio", "Não é entidade geológica", "Autor, referência, elemento de diagramação.", 2),
    ("fragmento", "Fragmento de entidade", "Pedaço de um nome maior, ou nome cortado.", 2),
    ("duplicata", "Duplicata de outra entidade", "Mesma entidade real com outro nome canônico.", 1),
    ("descricao_incorreta", "Descrição gerada contradiz o texto", "", 2),
]

ROTULOS_RECALL = [
    ("faltou_entidade", "Entidade relevante não extraída", "", 2),
    ("faltou_relacao", "Relação evidente não capturada", "", 2),
    ("sem_classe_na_ontologia", "Conceito relevante sem classe correspondente", "Falha da ontologia, não da extração.", 1),
]


def _carregar_entidades(pasta):
    caminho = Path(pasta) / "entidades.json"
    if not caminho.exists():
        raise CommandError(f"Não achei {caminho}")
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def _rotulo_classe(classe):
    """Nome legível da classe, com recuo para o identificador quando não há rótulo."""
    for chave in ("pref_labels", "labels", "alt_labels"):
        valores = classe.get(chave) or []
        if valores:
            return valores[0]
    return classe.get("name", "")


def _info_classes(pasta):
    """Índice {nome_da_classe: {rotulo, definicao, hierarquia}}.

    A hierarquia é a cadeia de superclasses diretas, do topo até a própria
    classe, com os rótulos legíveis. Ela é o que permite ao geólogo perceber
    que uma classe está no ramo errado da ontologia mesmo sem conhecer o
    identificador.
    """
    caminho = Path(pasta) / "ontologia_extraida.json"
    if not caminho.exists():
        return {}
    with open(caminho, encoding="utf-8") as f:
        ontologia = json.load(f)

    por_nome = {c["name"]: c for c in ontologia.get("classes", [])}
    indice = {}
    for nome, classe in por_nome.items():
        cadeia = []
        atual, visitados = nome, set()
        while atual and atual not in visitados:
            visitados.add(atual)
            dados = por_nome.get(atual)
            if not dados:
                break
            cadeia.append(_rotulo_classe(dados))
            pais = [p for p in (dados.get("subclass_of") or []) if p in por_nome]
            atual = pais[0] if pais else None
        indice[nome] = {
            "rotulo": _rotulo_classe(classe),
            "definicao": (classe.get("definitions") or [""])[0],
            "hierarquia": " › ".join(reversed(cadeia)),
        }
    return indice


def _recortar_contexto(texto_bloco, mencao, janela=JANELA_CONTEXTO):
    """Trecho do bloco em torno da menção, com ela destacada.

    Sem isso, o campo "contexto" acabava sendo a própria menção repetida — o que
    não permite julgar se a entidade é real, justamente a primeira pergunta do
    roteiro. A busca é tolerante a diferenças de espaçamento e de caixa, que são
    o desencontro típico entre o texto do PDF e o que o modelo reproduziu.
    """
    if not texto_bloco:
        return f"<mark>{mencao}</mark>" if mencao else ""
    if not mencao:
        return texto_bloco[: janela * 2]

    normalizado = re.sub(r"\s+", " ", texto_bloco)
    alvo = re.sub(r"\s+", " ", mencao).strip()

    posicao = normalizado.find(alvo)
    if posicao < 0:
        posicao = normalizado.casefold().find(alvo.casefold())
    if posicao < 0:
        # Menção não localizada: mostra o começo do bloco e sinaliza, em vez de
        # fingir um destaque que não corresponde ao texto.
        return (f"<em>(menção não localizada neste trecho)</em><br>"
                f"{normalizado[: janela * 2]}")

    inicio = max(0, posicao - janela)
    fim = min(len(normalizado), posicao + len(alvo) + janela)
    antes = ("… " if inicio > 0 else "") + normalizado[inicio:posicao]
    depois = normalizado[posicao + len(alvo):fim] + (" …" if fim < len(normalizado) else "")
    return f"{antes}<mark>{normalizado[posicao:posicao + len(alvo)]}</mark>{depois}"


def _blocos_do_paper(pasta):
    """Texto de cada bloco e o que foi extraído dele.

    O texto vem de `blocos.json`, gravado pelo pipeline justamente para que a
    validação não precise reprocessar o PDF. Execuções anteriores a esse
    arquivo ainda são importáveis, mas sem o trecho — e aí a pesquisa de
    cobertura perde o sentido, então o comando avisa.
    """
    caminho = Path(pasta) / "blocos.json"
    textos = {}
    if caminho.exists():
        with open(caminho, encoding="utf-8") as f:
            for paper, blocos in json.load(f).items():
                for indice, texto in enumerate(blocos, 1):
                    textos[(paper, indice)] = texto

    extraidas = {}
    for entidade in _carregar_entidades(pasta):
        for evidencia in entidade.get("evidencias") or []:
            chave = (evidencia.get("paper"), evidencia.get("bloco"))
            extraidas.setdefault(chave, set()).add(entidade.get("nome_canonico", ""))
    return textos, extraidas


class Command(BaseCommand):
    help = "Cria uma pesquisa de validação a partir de execuções do pipeline."

    def add_arguments(self, parser):
        parser.add_argument("--tipo", choices=["precisao", "recall"], required=True)
        parser.add_argument("--nome", default=None)
        parser.add_argument(
            "--execucao", action="append", required=True,
            help='"Nome da população=/caminho/da/execucao" (repetível)',
        )
        parser.add_argument("--amostra", type=int, default=200,
                            help="Itens sorteados por população (0 = todos).")
        parser.add_argument("--semente", type=int, default=20260819)
        parser.add_argument("--itens-por-avaliador", type=int, default=60)

    def handle(self, *args, **opcoes):
        tipo = opcoes["tipo"]
        nome = opcoes["nome"] or f"Validação de {tipo} — extração de ontologia"
        slug = slugify(nome)[:50]
        if Pesquisa.objects.filter(slug=slug).exists():
            raise CommandError(f"Já existe pesquisa com slug '{slug}'. Use --nome diferente.")

        pesquisa = Pesquisa.objects.create(
            nome=nome,
            slug=slug,
            descricao=(
                "Comparação cega entre execuções do pipeline de extração de instâncias."
                if tipo == "precisao"
                else "Avaliação de cobertura: o que cada execução deixou de extrair."
            ),
            instrucoes=(
                "Você verá instâncias extraídas automaticamente de um artigo de geologia, "
                "uma por vez. Julgue cada uma apenas pelo que está na tela.\n\n"
                "As instâncias vêm de sistemas diferentes, em ordem sorteada, e você não "
                "saberá qual gerou cada uma. Isso é proposital.\n\n"
                "Considere que o objetivo do sistema é acelerar a revisão humana: é preferível "
                "um candidato plausível e errado a uma omissão silenciosa — mas um erro que "
                "parece certo custa caro ao revisor."
                if tipo == "precisao"
                else "Você verá trechos do artigo com a lista de entidades que o sistema extraiu "
                     "de cada um. Julgue o que ficou de fora."
            ),
            campos_exibicao=CAMPOS_PRECISAO if tipo == "precisao" else CAMPOS_RECALL,
            itens_por_avaliador=opcoes["itens_por_avaliador"],
            semente=opcoes["semente"],
            estado=Pesquisa.Estado.RASCUNHO,
        )

        for ordem, definicao in enumerate(PERGUNTAS_PRECISAO if tipo == "precisao" else PERGUNTAS_RECALL):
            Pergunta.objects.create(pesquisa=pesquisa, ordem=ordem, **definicao)
        for ordem, (codigo, nome_rotulo, descricao, gravidade) in enumerate(
            ROTULOS_PRECISAO if tipo == "precisao" else ROTULOS_RECALL
        ):
            Rotulo.objects.create(
                pesquisa=pesquisa, codigo=codigo, nome=nome_rotulo,
                descricao=descricao, gravidade=gravidade, ordem=ordem,
            )

        aleatorio = random.Random(opcoes["semente"])

        # A amostragem usa a semente da pesquisa (reprodutível, auditável), mas a
        # atribuição de códigos usa aleatoriedade do sistema: se ela derivasse da
        # semente, que é registrada e divulgada, qualquer pessoa poderia refazer o
        # sorteio e quebrar o cegamento. Ordem alfabética seria pior ainda — basta
        # conhecer os nomes das execuções para deduzir o mapeamento.
        entradas = list(opcoes["execucao"])
        secrets.SystemRandom().shuffle(entradas)

        for indice, entrada in enumerate(entradas):
            if "=" not in entrada:
                raise CommandError(f'Formato esperado: "Nome=/caminho". Recebi: {entrada}')
            nome_pop, caminho = entrada.split("=", 1)
            populacao = Populacao.objects.create(
                pesquisa=pesquisa,
                codigo=chr(ord("A") + indice),
                nome=nome_pop.strip(),
                descricao=str(caminho),
                metadados={"pasta": str(caminho)},
            )
            criados = (
                self._itens_precisao if tipo == "precisao" else self._itens_recall
            )(populacao, Path(caminho.strip()), opcoes["amostra"], aleatorio)
            # O total (não a amostra) é o que permite estimar rendimento depois.
            populacao.tamanho_total = self._total_da_populacao(Path(caminho.strip()), tipo)
            populacao.save(update_fields=["tamanho_total"])
            # Deliberadamente sem o código: quem roda o import é normalmente quem
            # vai analisar, e imprimir o par código–nome aqui entregaria o
            # mapeamento logo no terminal, anulando o cegamento do analista.
            self.stdout.write(f"  {populacao.nome}: {criados} itens")

        self.stdout.write(self.style.SUCCESS(
            f"Pesquisa '{pesquisa.nome}' criada (slug: {pesquisa.slug}).\n"
            f"Códigos das populações sorteados e não exibidos — o vínculo só aparece "
            f"após o desbloqueio na tela de análise.\n"
            f"Próximos passos: incluir avaliadores no admin, rodar "
            f"'python manage.py sortear_filas {pesquisa.slug}' e mudar o estado para 'coleta'."
        ))

    @staticmethod
    def _total_da_populacao(pasta, tipo):
        if tipo == "precisao":
            return len(_carregar_entidades(pasta))
        _, extraidas = _blocos_do_paper(pasta)
        return len(extraidas)

    def _itens_precisao(self, populacao, pasta, amostra, aleatorio):
        entidades = _carregar_entidades(pasta)
        info_classes = _info_classes(pasta)
        textos_blocos, _ = _blocos_do_paper(pasta)
        if amostra and len(entidades) > amostra:
            entidades = aleatorio.sample(entidades, amostra)

        itens = []
        for entidade in entidades:
            evidencias = entidade.get("evidencias") or []
            primeira = evidencias[0] if evidencias else {}
            mencao = primeira.get("mencao", "")
            bloco = textos_blocos.get((primeira.get("paper"), primeira.get("bloco")), "")
            info = info_classes.get(entidade.get("classe", ""), {})
            itens.append(Item(
                populacao=populacao,
                chave_externa=f"{entidade.get('nome_canonico','?')}|{entidade.get('classe','?')}"[:200],
                # Duas execuções que extraíram a mesma entidade produzem itens
                # equivalentes; o nome canônico normalizado os une, para que o
                # sorteio não entregue os dois ao mesmo avaliador.
                chave_equivalencia=re.sub(r"\s+", " ", entidade.get("nome_canonico", "")).strip().casefold()[:200],
                dados={
                    "nome": entidade.get("nome_canonico", ""),
                    "classe": entidade.get("classe", ""),
                    "classe_rotulo": info.get("rotulo") or entidade.get("classe", ""),
                    "definicao_classe": info.get("definicao", ""),
                    "hierarquia": info.get("hierarquia", ""),
                    "mencao": mencao,
                    "contexto": _recortar_contexto(bloco, mencao),
                    "descricao": entidade.get("descricao", ""),
                    "aliases": entidade.get("aliases") or [],
                    "n_evidencias": len(evidencias),
                },
            ))
        Item.objects.bulk_create(itens, ignore_conflicts=True)
        return len(itens)

    def _itens_recall(self, populacao, pasta, amostra, aleatorio):
        textos, extraidas_por_bloco = _blocos_do_paper(pasta)
        if not textos:
            self.stdout.write(self.style.WARNING(
                f"  {pasta} não tem blocos.json — os itens sairão sem o texto do trecho, "
                f"o que inviabiliza julgar cobertura. Reexecute o pipeline para gerá-lo."
            ))
        chaves = sorted(extraidas_por_bloco, key=lambda c: (str(c[0]), c[1] or 0))
        if amostra and len(chaves) > amostra:
            chaves = aleatorio.sample(chaves, amostra)

        itens = []
        for paper, bloco in chaves:
            extraidas = sorted(extraidas_por_bloco[(paper, bloco)])
            itens.append(Item(
                populacao=populacao,
                chave_externa=f"{paper}|bloco{bloco}"[:200],
                chave_equivalencia=f"{paper}|bloco{bloco}"[:200].casefold(),
                dados={
                    "texto": textos.get((paper, bloco), ""),
                    "extraidas": extraidas,
                    "n_extraidas": len(extraidas),
                },
            ))
        Item.objects.bulk_create(itens, ignore_conflicts=True)
        return len(itens)
