"""Análise estatística das respostas.

As escolhas aqui são deliberadamente conservadoras, porque o desenho do estudo
viola as premissas dos testes paramétricos usuais de três formas: as respostas
são ordinais (uma escala Likert não tem distância constante entre pontos), as
observações não são independentes (o mesmo avaliador julga muitos itens, e o
mesmo item pode ser julgado por vários avaliadores), e as amostras por
população costumam ser pequenas.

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
import random
from collections import defaultdict


# --------------------------------------------------------------- descritivas

def _ordenados(valores):
    return sorted(v for v in valores if v is not None)


def percentil(valores, p):
    dados = _ordenados(valores)
    if not dados:
        return None
    k = (len(dados) - 1) * p
    baixo, alto = math.floor(k), math.ceil(k)
    if baixo == alto:
        return float(dados[int(k)])
    return dados[baixo] * (alto - k) + dados[alto] * (k - baixo)


def descritivas(valores, repeticoes_bootstrap=2000, semente=12345):
    dados = _ordenados(valores)
    if not dados:
        return {"n": 0}
    media = sum(dados) / len(dados)
    resumo = {
        "n": len(dados),
        "media": round(media, 3),
        "mediana": round(percentil(dados, 0.5), 3),
        "q1": round(percentil(dados, 0.25), 3),
        "q3": round(percentil(dados, 0.75), 3),
        "minimo": dados[0],
        "maximo": dados[-1],
    }
    baixo, alto = ic_bootstrap(dados, repeticoes=repeticoes_bootstrap, semente=semente)
    resumo["ic95_mediana"] = (round(baixo, 3), round(alto, 3)) if baixo is not None else None
    return resumo


def ic_bootstrap(valores, repeticoes=2000, semente=12345, estatistica=None):
    """IC de 95% por percentil do bootstrap. Sem premissa de distribuição."""
    dados = _ordenados(valores)
    if len(dados) < 3:
        return None, None
    estatistica = estatistica or (lambda amostra: percentil(amostra, 0.5))
    aleatorio = random.Random(semente)
    n = len(dados)
    reamostras = []
    for _ in range(repeticoes):
        amostra = [dados[aleatorio.randrange(n)] for _ in range(n)]
        reamostras.append(estatistica(amostra))
    return percentil(reamostras, 0.025), percentil(reamostras, 0.975)


# ------------------------------------------------------------------- efeito

def delta_de_cliff(a, b):
    """Tamanho de efeito não-paramétrico: P(a>b) − P(a<b), em [−1, 1].

    Interpretação usual: |d| < 0,147 desprezível; < 0,33 pequeno;
    < 0,474 médio; acima disso, grande.
    """
    a, b = _ordenados(a), _ordenados(b)
    if not a or not b:
        return None
    maior = menor = 0
    for x in a:
        for y in b:
            if x > y:
                maior += 1
            elif x < y:
                menor += 1
    return (maior - menor) / (len(a) * len(b))


def ic_delta_de_cliff(a, b, repeticoes=1000, semente=12345):
    """IC de 95% do delta por bootstrap sobre as duas amostras.

    Reportar só o ponto estimado esconde a informação mais útil quando o teste
    não é significante: o intervalo mostra quais magnitudes continuam
    compatíveis com os dados. Um IC de [-0,05; 0,08] sustenta equivalência
    prática; um de [-0,45; 0,10] significa apenas que o estudo não teve poder.
    """
    a, b = _ordenados(a), _ordenados(b)
    if len(a) < 3 or len(b) < 3:
        return None, None
    aleatorio = random.Random(semente)
    deltas = []
    for _ in range(repeticoes):
        amostra_a = [a[aleatorio.randrange(len(a))] for _ in range(len(a))]
        amostra_b = [b[aleatorio.randrange(len(b))] for _ in range(len(b))]
        d = delta_de_cliff(amostra_a, amostra_b)
        if d is not None:
            deltas.append(d)
    if not deltas:
        return None, None
    return round(percentil(deltas, 0.025), 3), round(percentil(deltas, 0.975), 3)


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
    px = _postos([p[0] for p in pares])
    py = _postos([p[1] for p in pares])
    n = len(pares)
    media_x, media_y = sum(px) / n, sum(py) / n
    num = sum((a - media_x) * (b - media_y) for a, b in zip(px, py))
    den_x = sum((a - media_x) ** 2 for a in px)
    den_y = sum((b - media_y) ** 2 for b in py)
    if den_x <= 0 or den_y <= 0:
        return {"rho": None, "n": n}
    rho = num / math.sqrt(den_x * den_y)
    # t de Student com n-2 gl, aproximado pela normal (n aqui é grande).
    if abs(rho) >= 1:
        return {"rho": round(rho, 3), "n": n, "p": 0.0}
    z = rho * math.sqrt((n - 2) / (1 - rho ** 2))
    return {"rho": round(rho, 3), "n": n, "p": round(_fdp_normal_cauda(z), 5)}


def rendimento_estimado(valores, limiar, total_populacao, repeticoes=2000, semente=12345):
    """Precisão × tamanho da população, com IC propagado por bootstrap.

    Responde a pergunta prática que a precisão sozinha não responde: qual
    configuração entrega mais itens aproveitáveis. Entre populações de tamanhos
    muito diferentes, é o único número comparável — uma precisão de 60% sobre
    3.000 itens rende o dobro de uma de 90% sobre 1.000.
    """
    dados = [v for v in valores if v is not None]
    if not dados or not total_populacao:
        return None
    aprovados = sum(1 for v in dados if v >= limiar)
    proporcao = aprovados / len(dados)

    aleatorio = random.Random(semente)
    n = len(dados)
    proporcoes = []
    for _ in range(repeticoes):
        amostra = [dados[aleatorio.randrange(n)] for _ in range(n)]
        proporcoes.append(sum(1 for v in amostra if v >= limiar) / n)
    baixo, alto = percentil(proporcoes, 0.025), percentil(proporcoes, 0.975)
    return {
        "n_amostra": n,
        "proporcao": round(proporcao, 4),
        "proporcao_ic": (round(baixo, 4), round(alto, 4)),
        "total_populacao": total_populacao,
        "rendimento": round(proporcao * total_populacao),
        "rendimento_ic": (round(baixo * total_populacao), round(alto * total_populacao)),
    }


# -------------------------------------------------------------------- testes

def _postos(valores):
    """Postos com média em empates — necessário para Mann-Whitney correto."""
    indexados = sorted(enumerate(valores), key=lambda par: par[1])
    postos = [0.0] * len(valores)
    i = 0
    while i < len(indexados):
        j = i
        while j + 1 < len(indexados) and indexados[j + 1][1] == indexados[i][1]:
            j += 1
        posto_medio = (i + j) / 2 + 1
        for k in range(i, j + 1):
            postos[indexados[k][0]] = posto_medio
        i = j + 1
    return postos


def _fdp_normal_cauda(z):
    return 0.5 * math.erfc(abs(z) / math.sqrt(2)) * 2


def mann_whitney(a, b):
    """U de Mann-Whitney com aproximação normal e correção de empates.

    A aproximação normal exige amostras não minúsculas; abaixo de 8 por grupo
    o p-valor é devolvido como None, para não sugerir precisão inexistente.
    """
    a, b = _ordenados(a), _ordenados(b)
    if not a or not b:
        return {"u": None, "p": None, "n_a": len(a), "n_b": len(b)}
    juntos = a + b
    postos = _postos(juntos)
    soma_a = sum(postos[: len(a)])
    n1, n2 = len(a), len(b)
    u1 = soma_a - n1 * (n1 + 1) / 2
    u = min(u1, n1 * n2 - u1)

    if n1 < 8 or n2 < 8:
        return {"u": u, "p": None, "n_a": n1, "n_b": n2, "aviso": "amostra pequena para aproximação normal"}

    media_u = n1 * n2 / 2
    contagens = defaultdict(int)
    for v in juntos:
        contagens[v] += 1
    correcao = sum(c ** 3 - c for c in contagens.values())
    n = n1 + n2
    variancia = (n1 * n2 / 12) * ((n + 1) - correcao / (n * (n - 1)))
    if variancia <= 0:
        return {"u": u, "p": None, "n_a": n1, "n_b": n2}
    z = (u - media_u + 0.5) / math.sqrt(variancia)
    return {"u": u, "z": round(z, 3), "p": round(_fdp_normal_cauda(z), 5), "n_a": n1, "n_b": n2}


def kruskal_wallis(grupos):
    """H de Kruskal-Wallis com correção de empates; p por qui-quadrado."""
    grupos = [_ordenados(g) for g in grupos if _ordenados(g)]
    if len(grupos) < 2:
        return {"h": None, "p": None}
    juntos = [v for g in grupos for v in g]
    n = len(juntos)
    postos = _postos(juntos)
    h = 0.0
    inicio = 0
    for g in grupos:
        soma = sum(postos[inicio: inicio + len(g)])
        h += soma ** 2 / len(g)
        inicio += len(g)
    h = 12 / (n * (n + 1)) * h - 3 * (n + 1)

    contagens = defaultdict(int)
    for v in juntos:
        contagens[v] += 1
    correcao = 1 - sum(c ** 3 - c for c in contagens.values()) / (n ** 3 - n)
    if correcao > 0:
        h /= correcao
    return {"h": round(h, 3), "gl": len(grupos) - 1, "p": round(_p_qui_quadrado(h, len(grupos) - 1), 5)}


def _p_qui_quadrado(x, gl):
    """Cauda superior da qui-quadrado via função gama incompleta (série/fração)."""
    if x <= 0 or gl <= 0:
        return 1.0
    return _gama_incompleta_superior(gl / 2, x / 2)


def _gama_incompleta_superior(s, x, iteracoes=300):
    if x < s + 1:
        # série para a parte inferior, complementada
        termo = 1.0 / s
        soma = termo
        for n in range(1, iteracoes):
            termo *= x / (s + n)
            soma += termo
            if abs(termo) < abs(soma) * 1e-12:
                break
        return max(0.0, min(1.0, 1 - soma * math.exp(-x + s * math.log(x) - math.lgamma(s))))
    # fração continuada de Lentz para a parte superior
    minusculo = 1e-300
    b = x + 1 - s
    c = 1 / minusculo
    d = 1 / b
    h = d
    for i in range(1, iteracoes):
        a = -i * (i - s)
        b += 2
        d = a * d + b
        if abs(d) < minusculo:
            d = minusculo
        c = b + a / c
        if abs(c) < minusculo:
            c = minusculo
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-12:
            break
    return max(0.0, min(1.0, h * math.exp(-x + s * math.log(x) - math.lgamma(s))))


def corrigir_holm(pares):
    """Holm-Bonferroni: controla o erro tipo I familiar sem a perda de poder
    do Bonferroni puro. `pares` é [(rotulo, p)]; devolve [(rotulo, p, p_ajustado)]."""
    validos = [(r, p) for r, p in pares if p is not None]
    validos.sort(key=lambda par: par[1])
    m = len(validos)
    ajustados = []
    maximo_ate_agora = 0.0
    for i, (rotulo, p) in enumerate(validos):
        ajustado = min(1.0, (m - i) * p)
        maximo_ate_agora = max(maximo_ate_agora, ajustado)  # garante monotonicidade
        ajustados.append((rotulo, p, round(maximo_ate_agora, 5)))
    faltantes = [(r, None, None) for r, p in pares if p is None]
    return ajustados + faltantes


# -------------------------------------------------------------- concordância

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
    unidades = [vals for vals in avaliacoes_por_item.values() if len([v for v in vals if v is not None]) >= 2]
    if not unidades:
        return None

    valores = sorted({v for vals in unidades for v in vals if v is not None})
    if len(valores) < 2:
        return 1.0  # todos concordaram no mesmo valor único

    if nivel == "ordinal":
        indice = {v: i for i, v in enumerate(valores)}
        contagem_total = defaultdict(int)
        for vals in unidades:
            for v in vals:
                if v is not None:
                    contagem_total[v] += 1
        total = sum(contagem_total.values())

        def distancia(a, b):
            # métrica ordinal: soma das frequências entre os dois pontos
            i, j = sorted((indice[a], indice[b]))
            acumulado = sum(contagem_total[valores[k]] for k in range(i, j + 1))
            acumulado -= (contagem_total[a] + contagem_total[b]) / 2
            return (acumulado / total) ** 2 if total else 0.0
    else:
        def distancia(a, b):
            return 0.0 if a == b else 1.0

    desacordo_observado = 0.0
    peso_total = 0.0
    for vals in unidades:
        limpos = [v for v in vals if v is not None]
        m = len(limpos)
        if m < 2:
            continue
        soma = sum(distancia(a, b) for i, a in enumerate(limpos) for b in limpos[i + 1:])
        desacordo_observado += 2 * soma / (m - 1)
        peso_total += m

    if peso_total < 2:
        return None
    do = desacordo_observado / peso_total

    todos = [v for vals in unidades for v in vals if v is not None]
    n = len(todos)
    de = sum(distancia(a, b) for i, a in enumerate(todos) for b in todos[i + 1:]) * 2 / (n * (n - 1))
    if de == 0:
        return 1.0
    return round(1 - do / de, 4)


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
