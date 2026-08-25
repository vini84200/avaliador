"""Análise estatística das respostas.

Nada de estatística é implementado aqui: tudo é delegado a bibliotecas
consolidadas — scipy para os testes de postos, bootstrap e distribuições,
statsmodels para a correção de múltiplas comparações, e o pacote `krippendorff`
para a concordância entre avaliadores. O produto final da plataforma é um
p-valor, e uma rotina própria seria mais uma coisa a manter correta sozinha.

O que este módulo faz é **adaptar**: converter as estruturas do domínio para o
que cada biblioteca espera, tratar os casos de borda em que elas levantam ou
devolvem `nan`, e devolver um contrato estável para `analise.py`. O risco que
sobra, e que os testes cobrem, é o de chamar uma biblioteca errado — eixo
trocado, cauda errada, matriz transposta.

As escolhas de método são deliberadamente conservadoras, porque o desenho do
estudo viola as premissas dos testes paramétricos usuais de três formas: as
respostas são ordinais (uma escala Likert não tem distância constante entre
pontos), as observações não são independentes (o mesmo avaliador julga muitos
itens, e o mesmo item pode ser julgado por vários avaliadores), e as amostras
por população costumam ser pequenas.

Em consequência:

- **Tendência central** é reportada por mediana e intervalo interquartil, com
  intervalo de confiança por *bootstrap* (não assume normalidade). A média é
  mostrada apenas como referência secundária.
- **Comparação entre populações** usa Kruskal-Wallis (não-paramétrico) e, se
  houver diferença, Mann-Whitney par a par com correção de Holm para múltiplas
  comparações. Junto vai o tamanho de efeito (delta de Cliff), porque
  significância sozinha não informa magnitude.
- **Dependência de avaliador** é tratada reportando a comparação também dentro
  de cada avaliador (cada um julga itens de todas as populações, então serve
  como seu próprio controle) e sinalizando quando os sinais divergem entre
  avaliadores — situação em que o resultado agregado não deve ser lido como
  efeito da população.
- **Concordância** usa alpha de Krippendorff, que admite dados faltantes e
  qualquer número de avaliadores, com métrica ordinal para escalas e nominal
  para rótulos.
"""
import math
import warnings

import krippendorff
import numpy as np
from scipy import stats
from statsmodels.stats.multitest import multipletests

SEMENTE_PADRAO = 12345


# --------------------------------------------------------------- descritivas

def _ordenados(valores):
    return sorted(v for v in valores if v is not None)


def percentil(valores, p):
    dados = _ordenados(valores)
    if not dados:
        return None
    return float(np.percentile(dados, p * 100))


def descritivas(valores, repeticoes_bootstrap=2000, semente=SEMENTE_PADRAO):
    dados = _ordenados(valores)
    if not dados:
        return {"n": 0}
    arranjo = np.asarray(dados, dtype=float)
    resumo = {
        "n": len(dados),
        "media": round(float(arranjo.mean()), 3),
        "mediana": round(float(np.percentile(arranjo, 50)), 3),
        "q1": round(float(np.percentile(arranjo, 25)), 3),
        "q3": round(float(np.percentile(arranjo, 75)), 3),
        "minimo": dados[0],
        "maximo": dados[-1],
    }
    baixo, alto = ic_bootstrap(dados, repeticoes=repeticoes_bootstrap, semente=semente)
    resumo["ic95_mediana"] = (round(baixo, 3), round(alto, 3)) if baixo is not None else None
    return resumo


def ic_bootstrap(valores, repeticoes=2000, semente=SEMENTE_PADRAO, estatistica=None):
    """IC de 95% por percentil do bootstrap. Sem premissa de distribuição."""
    dados = _ordenados(valores)
    if len(dados) < 3:
        return None, None
    arranjo = np.asarray(dados, dtype=float)

    # Amostra degenerada (todos os valores iguais) não tem o que reamostrar: o
    # bootstrap devolveria nan com aviso, quando a resposta correta é o próprio
    # valor. Acontece de verdade — uma população em que todos deram nota 5.
    if arranjo.min() == arranjo.max():
        return float(arranjo[0]), float(arranjo[0])

    if estatistica is None:
        def estatistica(amostra, axis=-1):
            return np.percentile(amostra, 50, axis=axis)

    resultado = stats.bootstrap(
        (arranjo,), estatistica, n_resamples=repeticoes, method="percentile",
        confidence_level=0.95, random_state=np.random.default_rng(semente),
    )
    return float(resultado.confidence_interval.low), float(resultado.confidence_interval.high)


# ------------------------------------------------------------------- efeito

def _delta_de_cliff(a, b):
    """delta a partir do U de Mann-Whitney, sem laço próprio.

    U conta os pares em que a > b somando meio ponto por empate, então
    `2U/(n1·n2) − 1` é exatamente P(a>b) − P(a<b). Vale inclusive com empates.
    """
    n1, n2 = len(a), len(b)
    u = stats.mannwhitneyu(a, b, alternative="two-sided", method="asymptotic").statistic
    return 2 * float(u) / (n1 * n2) - 1


def delta_de_cliff(a, b):
    """Tamanho de efeito não-paramétrico: P(a>b) − P(a<b), em [−1, 1].

    Interpretação usual: |d| < 0,147 desprezível; < 0,33 pequeno;
    < 0,474 médio; acima disso, grande.
    """
    a, b = _ordenados(a), _ordenados(b)
    if not a or not b:
        return None
    return _delta_de_cliff(a, b)


def ic_delta_de_cliff(a, b, repeticoes=1000, semente=SEMENTE_PADRAO):
    """IC de 95% do delta por bootstrap sobre as duas amostras.

    Reportar só o ponto estimado esconde a informação mais útil quando o teste
    não é significante: o intervalo mostra quais magnitudes continuam
    compatíveis com os dados. Um IC de [-0,05; 0,08] sustenta equivalência
    prática; um de [-0,45; 0,10] significa apenas que o estudo não teve poder.
    """
    a, b = _ordenados(a), _ordenados(b)
    if len(a) < 3 or len(b) < 3:
        return None, None

    def estatistica(x, y, axis=-1):
        # scipy reamostra em lote; cada linha é uma reamostra independente.
        x = np.atleast_2d(x)
        y = np.atleast_2d(y)
        return np.array([_delta_de_cliff(list(lx), list(ly)) for lx, ly in zip(x, y)])

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        resultado = stats.bootstrap(
            (np.asarray(a, dtype=float), np.asarray(b, dtype=float)), estatistica,
            n_resamples=repeticoes, method="percentile", confidence_level=0.95,
            paired=False, vectorized=True, random_state=np.random.default_rng(semente),
        )
    baixo = resultado.confidence_interval.low
    alto = resultado.confidence_interval.high
    if not (np.isfinite(baixo) and np.isfinite(alto)):
        return None, None
    return round(float(baixo), 3), round(float(alto), 3)


def classificar_delta(d):
    if d is None:
        return "—"
    m = abs(d)
    if m < 0.147:
        return "desprezível"
    if m < 0.33:
        return "pequeno"
    if m < 0.474:
        return "médio"
    return "grande"


def spearman(x, y):
    """Correlação de postos entre duas séries pareadas.

    Usada para o efeito de ordem exigido pelo protocolo: se a nota cai (ou
    sobe) sistematicamente conforme a posição na fila avança, há fadiga ou
    aprendizado, e a posição precisa entrar como covariável na análise.
    """
    pares = [(a, b) for a, b in zip(x, y) if a is not None and b is not None]
    if len(pares) < 10:
        return {"rho": None, "n": len(pares), "aviso": "amostra pequena"}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        resultado = stats.spearmanr([p[0] for p in pares], [p[1] for p in pares])
    rho, p = float(resultado.statistic), float(resultado.pvalue)
    if not np.isfinite(rho):
        # Série constante: a correlação é indefinida, não zero.
        return {"rho": None, "n": len(pares)}
    return {"rho": round(rho, 3), "n": len(pares), "p": round(p, 5)}


def rendimento_estimado(valores, limiar, total_populacao, repeticoes=2000,
                        semente=SEMENTE_PADRAO):
    """Precisão × tamanho da população, com IC propagado por bootstrap.

    Responde a pergunta prática que a precisão sozinha não responde: qual
    configuração entrega mais itens aproveitáveis. Entre populações de tamanhos
    muito diferentes, é o único número comparável — uma precisão de 60% sobre
    3.000 itens rende o dobro de uma de 90% sobre 1.000.
    """
    dados = [v for v in valores if v is not None]
    if not dados or not total_populacao:
        return None

    aprovado = (np.asarray(dados, dtype=float) >= limiar).astype(float)
    proporcao = float(aprovado.mean())

    if len(dados) < 3 or aprovado.min() == aprovado.max():
        # Sem variação (todos aprovados ou nenhum), o bootstrap não tem o que
        # reamostrar e o intervalo colapsa no ponto.
        baixo = alto = proporcao
    else:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            resultado = stats.bootstrap(
                (aprovado,), np.mean, n_resamples=repeticoes, method="percentile",
                confidence_level=0.95, random_state=np.random.default_rng(semente),
            )
        baixo = float(resultado.confidence_interval.low)
        alto = float(resultado.confidence_interval.high)

    return {
        "n_amostra": len(dados),
        "proporcao": round(proporcao, 4),
        "proporcao_ic": (round(baixo, 4), round(alto, 4)),
        "total_populacao": total_populacao,
        "rendimento": round(proporcao * total_populacao),
        "rendimento_ic": (round(baixo * total_populacao), round(alto * total_populacao)),
    }


# -------------------------------------------------------------------- testes

def mann_whitney(a, b):
    """U de Mann-Whitney bilateral.

    `method="auto"` do scipy usa o **teste exato** quando as amostras são
    pequenas e não há empates, e a aproximação normal com correção de
    continuidade no resto — exatamente o que se quer, e melhor do que recusar
    p-valor em amostra pequena, como era feito antes.
    """
    a, b = _ordenados(a), _ordenados(b)
    if not a or not b:
        return {"u": None, "p": None, "n_a": len(a), "n_b": len(b)}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        resultado = stats.mannwhitneyu(a, b, alternative="two-sided", method="auto")
    u1 = float(resultado.statistic)
    n1, n2 = len(a), len(b)
    saida = {"u": min(u1, n1 * n2 - u1), "n_a": n1, "n_b": n2}

    # Sem variação alguma entre as duas amostras (todo mundo deu a mesma nota),
    # o scipy devolve p = nan. Não há diferença a testar, e propagar nan
    # quebraria a correção de Holm e a exibição — p indefinido é None.
    if not np.isfinite(resultado.pvalue):
        saida["p"] = None
        saida["aviso"] = "sem variação entre as amostras — p indefinido"
        return saida

    saida["p"] = round(float(resultado.pvalue), 5)

    # Com empates o exato não se aplica e o scipy cai na assintótica, que em
    # amostra minúscula é frágil — vale dizer isso a quem lê.
    houve_empate = len(set(a) & set(b)) > 0 or len(set(a)) < n1 or len(set(b)) < n2
    if (n1 < 8 or n2 < 8) and houve_empate:
        saida["aviso"] = "amostra pequena com empates — p pela aproximação normal"
    return saida


def kruskal_wallis(grupos):
    """H de Kruskal-Wallis com correção de empates."""
    grupos = [_ordenados(g) for g in grupos if _ordenados(g)]
    if len(grupos) < 2:
        return {"h": None, "p": None}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            resultado = stats.kruskal(*grupos)
    except ValueError:
        resultado = None

    # Quando todos os valores são idênticos o scipy devolve nan (e em outras
    # versões levanta). Não é erro: é o caso em que não há diferença alguma a
    # detectar, e o p correto é 1.
    if resultado is None or not np.isfinite(resultado.statistic):
        return {"h": 0.0, "gl": len(grupos) - 1, "p": 1.0}

    return {"h": round(float(resultado.statistic), 3), "gl": len(grupos) - 1,
            "p": round(float(resultado.pvalue), 5)}


def corrigir_holm(pares):
    """Holm-Bonferroni: controla o erro tipo I familiar sem a perda de poder
    do Bonferroni puro. `pares` é [(rotulo, p)]; devolve [(rotulo, p, p_ajustado)]."""
    validos = [(r, p) for r, p in pares if p is not None]
    faltantes = [(r, None, None) for r, p in pares if p is None]
    if not validos:
        return faltantes

    ajustados = multipletests([p for _, p in validos], method="holm")[1]
    # A ordem de saída do statsmodels acompanha a de entrada; o par rótulo↔p
    # ajustado é remontado por índice, e a lista sai ordenada por p bruto para
    # a leitura, como antes.
    saida = [(rotulo, p, round(float(ajustado), 5))
             for (rotulo, p), ajustado in zip(validos, ajustados)]
    saida.sort(key=lambda t: t[1])
    return saida + faltantes


# -------------------------------------------------------------- concordância

def _matriz_de_contagens(avaliacoes_por_item):
    """Converte {item: [valores]} na matriz unidades × categorias do pacote.

    Só entram unidades com dois ou mais julgamentos — uma unidade julgada uma
    vez não informa nada sobre concordância. As colunas ficam ordenadas pelo
    valor, o que é condição para a métrica ordinal significar o que deve.
    """
    unidades = [
        [v for v in vals if v is not None]
        for vals in avaliacoes_por_item.values()
    ]
    unidades = [u for u in unidades if len(u) >= 2]
    if not unidades:
        return None, []

    categorias = sorted({v for u in unidades for v in u}, key=_chave_de_ordem)
    indice = {c: i for i, c in enumerate(categorias)}
    matriz = np.zeros((len(unidades), len(categorias)), dtype=float)
    for linha, unidade in enumerate(unidades):
        for valor in unidade:
            matriz[linha, indice[valor]] += 1
    return matriz, categorias


def _chave_de_ordem(valor):
    """Ordena numéricos por valor e o resto por texto, sem misturar os tipos."""
    try:
        return (0, float(valor), "")
    except (TypeError, ValueError):
        return (1, 0.0, str(valor))


def alpha_krippendorff(avaliacoes_por_item, nivel="ordinal"):
    """Alpha de Krippendorff.

    `avaliacoes_por_item` é um dict {item: [valores de avaliadores distintos]}.
    Aceita número variável de avaliadores por item e itens sem sobreposição
    (que simplesmente não contribuem). Devolve None quando não há nenhum item
    com dois ou mais julgamentos — caso em que a concordância é indefinida, e
    reportar 0 seria enganoso.

    Referência de leitura: >= 0,80 confiável; 0,67--0,80 tolerável para
    conclusões preliminares; abaixo disso, o instrumento precisa de revisão
    (critérios mais explícitos, treinamento dos avaliadores).
    """
    matriz, categorias = _matriz_de_contagens(avaliacoes_por_item)
    if matriz is None:
        return None
    if len(categorias) < 2:
        return 1.0  # todos concordaram no mesmo valor único

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        valor = krippendorff.alpha(value_counts=matriz, level_of_measurement=nivel)
    if valor is None or not np.isfinite(valor):
        return None
    return round(float(valor), 4)


def ic_alpha_krippendorff(avaliacoes_por_item, nivel="ordinal", repeticoes=1000,
                          semente=SEMENTE_PADRAO):
    """IC de 95% do alpha por bootstrap sobre as unidades (itens).

    O alpha é usado como pré-requisito de interpretação — abaixo do limiar, as
    comparações entre populações não devem ser lidas como qualidade. Um ponto
    estimado de 0,70 e um intervalo de [0,55; 0,85] sustentam decisões
    diferentes sobre se o instrumento está pronto, e reportar só o primeiro
    esconde exatamente a incerteza que importa para essa decisão.

    Reamostra itens, não julgamentos: a unidade de replicação aqui é o item, e
    reamostrar julgamentos soltos destruiria a estrutura de quem avaliou o quê.
    """
    matriz, categorias = _matriz_de_contagens(avaliacoes_por_item)
    if matriz is None or len(matriz) < 3 or len(categorias) < 2:
        return None, None

    aleatorio = np.random.default_rng(semente)
    n = len(matriz)
    alphas = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for _ in range(repeticoes):
            amostra = matriz[aleatorio.integers(0, n, size=n)]
            # Uma reamostra pode cair toda numa categoria só; aí o alpha é
            # indefinido e a reamostra simplesmente não contribui.
            if (amostra.sum(axis=0) > 0).sum() < 2:
                continue
            valor = krippendorff.alpha(value_counts=amostra, level_of_measurement=nivel)
            if valor is not None and np.isfinite(valor):
                alphas.append(float(valor))
    if len(alphas) < 2:
        return None, None
    return round(float(np.percentile(alphas, 2.5)), 4), round(float(np.percentile(alphas, 97.5)), 4)


def classificar_alpha(a):
    if a is None:
        return "sem sobreposição suficiente"
    if a >= 0.8:
        return "confiável"
    if a >= 0.667:
        return "tolerável (conclusões preliminares)"
    return "insuficiente — revisar critérios"


# ----------------------------------------------------- qualidade do avaliador

def avaliar_acerto_ouro(valor, esperado):
    """Um item-ouro acerta se bate o valor exato ou cai na faixa tolerada."""
    if esperado is None:
        return None
    if isinstance(esperado, dict) and ("minimo" in esperado or "maximo" in esperado):
        try:
            v = float(valor)
        except (TypeError, ValueError):
            return False
        minimo = float(esperado.get("minimo", float("-inf")))
        maximo = float(esperado.get("maximo", float("inf")))
        return minimo <= v <= maximo
    return valor == esperado


def concordancia_reteste(pares):
    """Consistência intra-avaliador a partir de pares (primeira, segunda) do
    mesmo item. Devolve taxa de resposta idêntica e diferença média absoluta —
    duas leituras porque, numa escala, "quase igual" não é o mesmo que errado."""
    pares = [(a, b) for a, b in pares if a is not None and b is not None]
    if not pares:
        return {"n": 0}
    iguais = sum(1 for a, b in pares if a == b)
    try:
        diferencas = [abs(float(a) - float(b)) for a, b in pares]
        media_diferenca = round(sum(diferencas) / len(diferencas), 3)
    except (TypeError, ValueError):
        media_diferenca = None
    return {
        "n": len(pares),
        "taxa_identica": round(iguais / len(pares), 3),
        "diferenca_media": media_diferenca,
    }


# ----------------------------------------------------------- poder do desenho

def poder_aproximado(n_por_grupo, delta, alfa=0.05):
    """Poder aproximado do teste de Mann-Whitney para um delta de Cliff dado.

    Usa a fórmula de Noether, que expressa o poder do teste de postos em função
    de P(X > Y) — que é exatamente o que o delta de Cliff mede, por
    `p = (delta + 1) / 2`. Continua sendo uma fórmula escrita aqui porque
    nenhuma das bibliotecas calcula poder para Wilcoxon-Mann-Whitney; o que ela
    usa (quantis e acumulada da normal) vem do scipy.

    É uma aproximação: serve para dimensionar o estudo antes da coleta, não
    para reportar poder observado depois (poder calculado a partir do resultado
    obtido não informa nada).
    """
    if n_por_grupo < 2 or delta is None:
        return None
    p = (abs(delta) + 1) / 2
    n_total = 2 * n_por_grupo
    z_alfa = stats.norm.ppf(1 - alfa / 2)
    z_beta = math.sqrt(3 * n_total) * abs(p - 0.5) - z_alfa
    return round(float(stats.norm.cdf(z_beta)), 3)


def tamanho_amostra_necessario(delta, poder=0.8, alfa=0.05):
    """Quantos julgamentos por população para detectar um delta, com dado poder."""
    if not delta:
        return None
    p = (abs(delta) + 1) / 2
    if abs(p - 0.5) < 1e-9:
        return None
    z_alfa = stats.norm.ppf(1 - alfa / 2)
    z_beta = stats.norm.ppf(poder)
    n_total = (z_alfa + z_beta) ** 2 / (3 * (p - 0.5) ** 2)
    return math.ceil(n_total / 2)


# Faixas de referência do delta de Cliff, usadas para montar a tabela de poder
# do desenho. Não são leis da natureza — são convenções úteis para conversar
# sobre magnitude antes de ter dados.
DELTAS_DE_REFERENCIA = (
    (0.10, "desprezível"),
    (0.20, "pequeno"),
    (0.35, "médio"),
    (0.50, "grande"),
)


def tabela_de_poder(n_por_grupo, alfa=0.05):
    """Poder para cada magnitude de referência, para exibição."""
    if not n_por_grupo or n_por_grupo < 2:
        return []
    return [
        {"delta": delta, "rotulo": rotulo,
         "poder": poder_aproximado(n_por_grupo, delta, alfa)}
        for delta, rotulo in DELTAS_DE_REFERENCIA
    ]


def custo_das_comparacoes(n_populacoes, p_bruto=0.01):
    """Quanto a correção de Holm cobra por população a mais.

    Comparar k populações gera k(k-1)/2 pares, e Holm multiplica o menor p pelo
    número de pares. Com 4 populações são 6 comparações, e um p bruto de 0,01
    vira 0,06 — deixa de ser significante sem que nada nos dados tenha mudado.
    É a razão de limitar a três, ou eleger uma referência e comparar as demais
    só contra ela.
    """
    if not n_populacoes or n_populacoes < 2:
        return None
    pares = n_populacoes * (n_populacoes - 1) // 2
    return {
        "populacoes": n_populacoes,
        "pares": pares,
        "p_bruto": p_bruto,
        "p_ajustado": round(min(1.0, pares * p_bruto), 4),
        "preocupante": pares > 3,
    }
