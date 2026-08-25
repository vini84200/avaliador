"""Monta o relatório analítico de uma pesquisa a partir das respostas.

Separado das views para poder ser usado também por linha de comando e por
testes — a análise é o produto do sistema, e precisa ser verificável sem passar
pelo navegador.
"""
from collections import defaultdict

from django.db.models import Count

from . import estatistica
from .graficos import barras_divergentes
from .models import Atribuicao, Item, Pergunta, Resposta


def _base_respostas(pesquisa, aplicar_exclusoes=True):
    """Respostas enviadas que entram na análise.

    Retestes saem sempre: a segunda apresentação do mesmo item pelo mesmo
    avaliador é o mesmo julgamento contado duas vezes, e incluí-la estreitaria
    artificialmente os intervalos de confiança. Itens-ouro também saem — eles
    medem o avaliador, não a população.

    Exclusões declaradas — de avaliador ou de item — só valem quando
    `aplicar_exclusoes`: a análise sem exclusão alguma roda em paralelo, e
    precisa enxergar tudo.
    """
    consulta = (
        Resposta.objects.filter(
            atribuicao__participacao__pesquisa=pesquisa, enviada_em__isnull=False
        )
        .exclude(atribuicao__tipo=Atribuicao.Tipo.RETESTE)
        .exclude(atribuicao__item__e_ouro=True)
    )
    if aplicar_exclusoes:
        consulta = (
            consulta
            .exclude(atribuicao__participacao__excluida=True)
            .exclude(atribuicao__item__excluido=True)
        )
    return consulta


def _valores_por_populacao(pesquisa, pergunta, aplicar_exclusoes=True):
    """{populacao_id: [valores]} considerando só respostas enviadas.

    Retestes são excluídos: incluir a segunda apresentação do mesmo item pelo
    mesmo avaliador contaria o mesmo julgamento duas vezes e estreitaria
    artificialmente os intervalos de confiança.
    """
    dados = defaultdict(list)
    consulta = (
        _base_respostas(pesquisa, aplicar_exclusoes)
        .filter(valores__pergunta=pergunta)
        .values_list("atribuicao__item__populacao_id", "valores__valor")
    )
    for populacao_id, valor in consulta:
        if valor is not None:
            dados[populacao_id].append(valor)
    return dados


def _numericos(valores):
    saida = []
    for v in valores:
        try:
            saida.append(float(v))
        except (TypeError, ValueError):
            continue
    return saida


def analisar_pergunta(pesquisa, pergunta, populacoes, aplicar_exclusoes=True):
    bruto = _valores_por_populacao(pesquisa, pergunta, aplicar_exclusoes)
    por_populacao = []
    grupos = []
    for populacao in populacoes:
        valores = _numericos(bruto.get(populacao.id, [])) if pergunta.e_ordinal else bruto.get(populacao.id, [])
        grupos.append(valores if pergunta.e_ordinal else [])
        entrada = {
            "populacao": populacao,
            "rotulo": pesquisa.rotulo_populacao(populacao),
            "n": len(valores),
        }
        if pergunta.e_ordinal or pergunta.tipo == Pergunta.Tipo.NUMERO:
            entrada["descritivas"] = estatistica.descritivas(_numericos(valores))
            if pergunta.e_ordinal:
                # Contagem por ponto da escala: é o que o gráfico de barras
                # divergentes consome, e o que mostra a forma da distribuição —
                # duas populações podem ter a mesma mediana e discordâncias
                # muito diferentes.
                minimo, maximo = pergunta.faixa()
                contagem = {ponto: 0 for ponto in range(minimo, maximo + 1)}
                for v in _numericos(valores):
                    ponto = int(round(v))
                    if ponto in contagem:
                        contagem[ponto] += 1
                entrada["contagem_escala"] = contagem
            # O rendimento depende do tamanho total da população, que é um número
            # conhecido de quem montou o estudo — exibi-lo durante a fase cega
            # entregaria o mapeamento código→execução. É, por natureza, uma
            # quantidade não cegável, então só aparece após o desbloqueio.
            if pergunta.e_ordinal and populacao.tamanho_total and not pesquisa.cega:
                # Limiar de "aproveitável": nota igual ou acima do penúltimo
                # ponto da escala (4 numa escala de 1 a 5).
                _, maximo = pergunta.faixa()
                entrada["rendimento"] = estatistica.rendimento_estimado(
                    _numericos(valores), limiar=maximo - 1, total_populacao=populacao.tamanho_total
                )
        else:
            contagem = defaultdict(int)
            for v in valores:
                contagem[str(v)] += 1
            total = sum(contagem.values()) or 1
            entrada["distribuicao"] = sorted(
                ((k, v, round(100 * v / total, 1)) for k, v in contagem.items()),
                key=lambda t: -t[1],
            )
        por_populacao.append(entrada)

    comparacao = None
    if pergunta.e_ordinal and sum(1 for g in grupos if g) >= 2:
        comparacao = {"global": estatistica.kruskal_wallis(grupos)}
        pares = []
        detalhes = {}
        for i, pi in enumerate(populacoes):
            for j, pj in enumerate(populacoes):
                if j <= i or not grupos[i] or not grupos[j]:
                    continue
                rotulo = f"{pi.codigo} vs {pj.codigo}"
                teste = estatistica.mann_whitney(grupos[i], grupos[j])
                delta = estatistica.delta_de_cliff(grupos[i], grupos[j])
                ic_baixo, ic_alto = estatistica.ic_delta_de_cliff(grupos[i], grupos[j])
                detalhes[rotulo] = {
                    "teste": teste,
                    "delta": round(delta, 3) if delta is not None else None,
                    "delta_ic": (ic_baixo, ic_alto) if ic_baixo is not None else None,
                    "magnitude": estatistica.classificar_delta(delta),
                }
                pares.append((rotulo, teste.get("p")))
        comparacao["pares"] = [
            {**detalhes[rotulo], "rotulo": rotulo, "p": p, "p_ajustado": ajustado}
            for rotulo, p, ajustado in estatistica.corrigir_holm(pares)
        ]

    # Concordância entre avaliadores nos itens sobrepostos.
    por_item = defaultdict(list)
    consulta = (
        Resposta.objects.filter(
            atribuicao__participacao__pesquisa=pesquisa,
            enviada_em__isnull=False,
            valores__pergunta=pergunta,
        )
        .exclude(atribuicao__tipo=Atribuicao.Tipo.RETESTE)
        .values_list("atribuicao__item_id", "atribuicao__participacao_id", "valores__valor")
    )
    vistos = set()
    for item_id, participacao_id, valor in consulta:
        if (item_id, participacao_id) in vistos:
            continue
        vistos.add((item_id, participacao_id))
        if valor is not None:
            por_item[item_id].append(valor)
    nivel = "ordinal" if pergunta.e_ordinal else "nominal"
    if pergunta.e_ordinal:
        por_item = {k: _numericos(v) for k, v in por_item.items()}
    alpha = estatistica.alpha_krippendorff(por_item, nivel=nivel)
    alpha_baixo, alpha_alto = estatistica.ic_alpha_krippendorff(por_item, nivel=nivel)

    grafico = ""
    if pergunta.e_ordinal:
        minimo, maximo = pergunta.faixa()
        grafico = barras_divergentes(
            [{"rotulo": e["rotulo"], "contagem": e["contagem_escala"]}
             for e in por_populacao if e.get("contagem_escala")],
            minimo, maximo,
        )

    return {
        "pergunta": pergunta,
        "e_primaria": pesquisa.pergunta_primaria_id == pergunta.id,
        "por_populacao": por_populacao,
        "grafico": grafico,
        "comparacao": comparacao,
        "alpha": alpha,
        "alpha_ic": (alpha_baixo, alpha_alto) if alpha_baixo is not None else None,
        "alpha_leitura": estatistica.classificar_alpha(alpha),
        "itens_sobrepostos": sum(1 for v in por_item.values() if len(v) >= 2),
    }


def analisar_rotulos(pesquisa, populacoes):
    """Frequência de cada problema por população — a leitura qualitativa do estudo."""
    base = (
        Resposta.objects.filter(atribuicao__participacao__pesquisa=pesquisa, enviada_em__isnull=False)
        .exclude(atribuicao__tipo=Atribuicao.Tipo.RETESTE)
        .exclude(atribuicao__item__e_ouro=True)
    )

    # Denominador: quantas respostas cada população recebeu (marcadas ou não).
    totais = {
        populacao_id: quantidade
        for populacao_id, quantidade in base.values_list("atribuicao__item__populacao_id")
        .annotate(quantidade=Count("id"))
        .values_list("atribuicao__item__populacao_id", "quantidade")
    }

    contagens = defaultdict(lambda: defaultdict(int))
    for populacao_id, codigo in base.filter(rotulos_marcados__isnull=False).values_list(
        "atribuicao__item__populacao_id", "rotulos_marcados__rotulo__codigo"
    ):
        contagens[codigo][populacao_id] += 1

    linhas = []
    for rotulo in pesquisa.rotulos.all():
        celulas = []
        for populacao in populacoes:
            marcadas = contagens[rotulo.codigo].get(populacao.id, 0)
            total = totais.get(populacao.id, 0)
            celulas.append({
                "populacao": populacao,
                "rotulo": pesquisa.rotulo_populacao(populacao),
                "marcadas": marcadas,
                "total": total,
                "taxa": round(100 * marcadas / total, 1) if total else None,
            })
        linhas.append({"rotulo": rotulo, "celulas": celulas})
    return linhas


def qualidade_dos_avaliadores(pesquisa):
    """Acerto em itens-ouro e consistência no reteste, por avaliador.

    Serve para decidir, com critério declarado antes da análise, se algum
    avaliador deve ser excluído — e não para escolher a posteriori quem
    "concorda com o resultado esperado", o que seria viés de seleção.
    """
    saida = []
    for participacao in pesquisa.participacoes.select_related("avaliador").all():
        feitas, total = participacao.progresso()

        acertos = tentativas = 0
        for resposta in Resposta.objects.filter(
            atribuicao__participacao=participacao,
            enviada_em__isnull=False,
            atribuicao__item__e_ouro=True,
        ).prefetch_related("valores__pergunta", "atribuicao__item"):
            gabarito = resposta.atribuicao.item.gabarito or {}
            for valor in resposta.valores.all():
                esperado = gabarito.get(valor.pergunta.codigo)
                if esperado is None:
                    continue
                tentativas += 1
                if estatistica.avaliar_acerto_ouro(valor.valor, esperado):
                    acertos += 1

        pares = []
        for atribuicao in Atribuicao.objects.filter(
            participacao=participacao, tipo=Atribuicao.Tipo.RETESTE, original__isnull=False
        ).select_related("original"):
            try:
                depois = atribuicao.resposta
                antes = atribuicao.original.resposta
            except Resposta.DoesNotExist:
                continue
            if not (antes.enviada_em and depois.enviada_em):
                continue
            valores_antes = {v.pergunta_id: v.valor for v in antes.valores.all()}
            for valor in depois.valores.all():
                if valor.pergunta.e_ordinal and valor.pergunta_id in valores_antes:
                    pares.append((valores_antes[valor.pergunta_id], valor.valor))

        enviadas = list(
            Resposta.objects.filter(atribuicao__participacao=participacao,
                                    enviada_em__isnull=False)
            .select_related("atribuicao")
        )
        tempos = [r.segundos_gastos for r in enviadas if r.segundos_gastos is not None]

        # Fadiga aparece como queda entre a primeira e a segunda metade da fila.
        # O agregado esconde isso: um avaliador atento no começo e desatento no
        # fim tem taxa média aceitável. Os dados já existem em `Atribuicao.ordem`.
        metades = _por_metade_da_fila(participacao, enviadas)
        saida.append({
            "participacao": participacao,
            "feitas": feitas,
            "total": total,
            "ouro_acertos": acertos,
            "ouro_tentativas": tentativas,
            "ouro_taxa": round(100 * acertos / tentativas, 1) if tentativas else None,
            "reteste": estatistica.concordancia_reteste(pares),
            "tempo_mediano": round(estatistica.percentil(tempos, 0.5) or 0),
            "metades": metades,
        })
    return saida


def _por_metade_da_fila(participacao, enviadas):
    """Acerto em itens-ouro e tempo, separados por metade inicial e final."""
    total = participacao.atribuicoes.count()
    if total < 4 or not enviadas:
        return None
    corte = total / 2

    saida = {}
    for nome, filtro in (("inicio", lambda o: o <= corte), ("fim", lambda o: o > corte)):
        respostas = [r for r in enviadas if filtro(r.atribuicao.ordem)]
        tempos = [r.segundos_gastos for r in respostas if r.segundos_gastos is not None]
        acertos = tentativas = 0
        for resposta in respostas:
            if not resposta.atribuicao.item.e_ouro:
                continue
            gabarito = resposta.atribuicao.item.gabarito or {}
            for valor in resposta.valores.all():
                esperado = gabarito.get(valor.pergunta.codigo)
                if esperado is None:
                    continue
                tentativas += 1
                if estatistica.avaliar_acerto_ouro(valor.valor, esperado):
                    acertos += 1
        saida[nome] = {
            "n": len(respostas),
            "ouro_taxa": round(100 * acertos / tentativas, 1) if tentativas else None,
            "tempo_mediano": round(estatistica.percentil(tempos, 0.5) or 0),
        }
    return saida


def verificar_efeito_de_ordem(pesquisa, perguntas):
    """Posição na fila contra nota: detecta fadiga ou aprendizado."""
    saida = []
    for pergunta in perguntas:
        if not pergunta.e_ordinal:
            continue
        pares = list(
            _base_respostas(pesquisa)
            .filter(valores__pergunta=pergunta)
            .values_list("atribuicao__ordem", "valores__valor")
        )
        posicoes = [p for p, _ in pares]
        notas = _numericos([v for _, v in pares])
        if len(notas) != len(posicoes):
            continue
        resultado = estatistica.spearman(posicoes, notas)
        resultado["pergunta"] = pergunta
        resultado["preocupante"] = bool(
            resultado.get("p") is not None and resultado["p"] < 0.05
            and abs(resultado.get("rho") or 0) >= 0.2
        )
        saida.append(resultado)
    return saida


def verificar_consistencia_entre_avaliadores(pesquisa, pergunta, populacoes):
    """Repete a comparação dentro de cada avaliador.

    Cada avaliador recebe itens de todas as populações, então serve como seu
    próprio controle. Se o sinal da diferença não for o mesmo entre eles, o
    resultado agregado não deve ser lido como efeito da população — pode ser
    efeito de quem julgou o quê.
    """
    if len(populacoes) < 2 or not pergunta.e_ordinal:
        return None
    referencia, alternativa = populacoes[0], populacoes[1]
    linhas = []
    for participacao in pesquisa.participacoes.select_related("avaliador").all():
        valores = defaultdict(list)
        for populacao_id, valor in (
            _base_respostas(pesquisa)
            .filter(valores__pergunta=pergunta, atribuicao__participacao=participacao)
            .values_list("atribuicao__item__populacao_id", "valores__valor")
        ):
            valores[populacao_id].append(valor)
        a = _numericos(valores.get(referencia.id, []))
        b = _numericos(valores.get(alternativa.id, []))
        if not a or not b:
            continue
        delta = estatistica.delta_de_cliff(a, b)
        linhas.append({
            "participacao": participacao,
            "n_a": len(a), "n_b": len(b),
            "delta": round(delta, 3) if delta is not None else None,
            "sinal": "+" if (delta or 0) > 0.05 else "−" if (delta or 0) < -0.05 else "0",
        })
    sinais = {l["sinal"] for l in linhas if l["sinal"] != "0"}
    return {
        "par": f"{referencia.codigo} vs {alternativa.codigo}",
        "linhas": linhas,
        "consistente": len(sinais) <= 1,
    }


def comparar_especialistas(pesquisa, pergunta, populacoes):
    """A conclusão muda entre especialistas e não-especialistas?"""
    if not pergunta.e_ordinal or len(populacoes) < 2:
        return None
    saida = []
    for rotulo, filtro in (("especialistas", True), ("não-especialistas", False)):
        grupos = []
        for populacao in populacoes[:2]:
            valores = _numericos(list(
                _base_respostas(pesquisa)
                .filter(
                    valores__pergunta=pergunta,
                    atribuicao__participacao__e_especialista=filtro,
                    atribuicao__item__populacao=populacao,
                )
                .values_list("valores__valor", flat=True)
            ))
            grupos.append(valores)
        if not all(grupos):
            continue
        delta = estatistica.delta_de_cliff(*grupos)
        saida.append({
            "subamostra": rotulo,
            "n": [len(g) for g in grupos],
            "delta": round(delta, 3) if delta is not None else None,
            "magnitude": estatistica.classificar_delta(delta),
        })
    if len(saida) < 2:
        return None
    sinais = {(1 if (s["delta"] or 0) > 0 else -1 if (s["delta"] or 0) < 0 else 0) for s in saida}
    return {"par": f"{populacoes[0].codigo} vs {populacoes[1].codigo}",
            "linhas": saida, "concordam": len(sinais) <= 1}


def _ha_exclusoes(pesquisa):
    """Alguma exclusão declarada — de avaliador ou de item?"""
    from .models import Item

    return (
        pesquisa.participacoes.filter(excluida=True).exists()
        or Item.objects.filter(populacao__pesquisa=pesquisa, excluido=True).exists()
    )


def resumo_checagem_cegamento(pesquisa):
    """O que os avaliadores declararam perceber sobre a origem dos itens.

    Não é um índice formal de cegamento — para isso seria preciso coletar
    palpites item a item e conferir contra a população real. É a percepção
    autodeclarada, que já responde à pergunta prática: houve quem dissesse ter
    notado agrupamentos, e por qual pista?
    """
    from .models import ChecagemCegamento

    checagens = list(
        ChecagemCegamento.objects
        .filter(participacao__pesquisa=pesquisa)
        .select_related("participacao__avaliador")
    )
    if not checagens:
        return None
    perceberam = [c for c in checagens if c.percebeu]
    return {
        "n": len(checagens),
        "perceberam": len(perceberam),
        "taxa": round(100 * len(perceberam) / len(checagens), 1),
        "confianca_mediana": estatistica.percentil([c.confianca for c in perceberam], 0.5),
        "relatos": [
            {"avaliador": c.participacao.avaliador, "confianca": c.confianca,
             "descricao": c.descricao}
            for c in perceberam if c.descricao.strip()
        ],
    }


def montar_analise(pesquisa):
    populacoes = list(pesquisa.populacoes.all())
    perguntas = list(pesquisa.perguntas.all())
    return {
        "pesquisa": pesquisa,
        "populacoes": populacoes,
        "cabecalhos_populacao": [pesquisa.rotulo_populacao(p) for p in populacoes],
        "cega": pesquisa.cega,
        "perguntas": [analisar_pergunta(pesquisa, p, populacoes) for p in perguntas],
        # A análise sem exclusão alguma roda em paralelo, sempre: se as
        # conclusões divergirem, essa divergência é o resultado principal.
        "perguntas_sem_exclusao": (
            [analisar_pergunta(pesquisa, p, populacoes, aplicar_exclusoes=False) for p in perguntas]
            if _ha_exclusoes(pesquisa) else None
        ),
        "efeito_de_ordem": verificar_efeito_de_ordem(pesquisa, perguntas),
        "consistencia_avaliadores": [
            r for r in (verificar_consistencia_entre_avaliadores(pesquisa, p, populacoes) for p in perguntas) if r
        ],
        "especialistas": [
            r for r in (comparar_especialistas(pesquisa, p, populacoes) for p in perguntas) if r
        ],
        "rotulos": analisar_rotulos(pesquisa, populacoes),
        "avaliadores": qualidade_dos_avaliadores(pesquisa),
        "total_respostas": Resposta.objects.filter(
            atribuicao__participacao__pesquisa=pesquisa, enviada_em__isnull=False
        ).count(),
        "excluidos": list(pesquisa.participacoes.filter(excluida=True).select_related("avaliador")),
        "itens_excluidos": Item.objects.filter(
            populacao__pesquisa=pesquisa, excluido=True).count(),
        "checagem_cegamento": resumo_checagem_cegamento(pesquisa),
    }
