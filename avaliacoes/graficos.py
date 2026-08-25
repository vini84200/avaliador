"""Gráficos da análise, desenhados como SVG no servidor.

SVG no servidor, e não uma biblioteca de gráficos no navegador, por dois
motivos: a plataforma não carrega dependência de JS para nada, e um gráfico que
existe no HTML entregue é um gráfico que aparece igual no PDF, na impressão e
no relatório arquivado junto dos resultados.

As cores saem exclusivamente dos tokens de tema (`var(--acento)`,
`var(--erro)`, `var(--tinta2)`), com a intensidade dada por opacidade. Cor fixa
aqui viraria cartão branco no tema escuro.
"""

ALTURA_BARRA = 22
ESPACO = 10
MARGEM_ESQUERDA = 120
MARGEM_DIREITA = 20
MARGEM_TOPO = 26
MARGEM_BAIXO = 8
LARGURA_EIXO = 420


def _cor(ponto, fronteira, minimo, maximo):
    """Cor divergente: negativo em alerta, positivo em acento, neutro apagado.

    A intensidade cresce com a distância do centro, para que o extremo da
    escala se distinga do ponto adjacente sem depender de matiz nova.
    """
    if ponto == fronteira:
        return "var(--tinta2)", 0.35
    if ponto < fronteira:
        alcance = fronteira - minimo
        intensidade = (fronteira - ponto) / alcance if alcance else 1
        return "var(--erro)", round(0.4 + 0.55 * intensidade, 2)
    alcance = maximo - fronteira
    intensidade = (ponto - fronteira) / alcance if alcance else 1
    return "var(--acento)", round(0.4 + 0.55 * intensidade, 2)


def barras_divergentes(linhas, minimo, maximo):
    """Barras empilhadas divergentes para uma pergunta em escala ordinal.

    `linhas` é [{"rotulo": str, "contagem": {ponto: n}}] — uma por população.

    O desenho segue a recomendação de Heiberger & Robbins para escalas Likert:
    a categoria neutra é dividida ao meio e o eixo zero passa por ela, de modo
    que a comparação entre populações seja a de quanto pende para cada lado —
    e não a de alturas de barras que começam em pontos diferentes.
    """
    linhas = [linha for linha in linhas if sum(linha["contagem"].values())]
    if not linhas or maximo <= minimo:
        return ""

    pontos = list(range(minimo, maximo + 1))
    fronteira = (minimo + maximo) / 2

    # Percentuais e extensão de cada lado, por linha.
    calculadas = []
    for linha in linhas:
        total = sum(linha["contagem"].values())
        pct = {p: 100 * linha["contagem"].get(p, 0) / total for p in pontos}
        esquerda = sum(v for p, v in pct.items() if p < fronteira) + pct.get(fronteira, 0) / 2
        direita = sum(v for p, v in pct.items() if p > fronteira) + pct.get(fronteira, 0) / 2
        calculadas.append({"rotulo": linha["rotulo"], "pct": pct, "esquerda": esquerda,
                           "total": total, "direita": direita})

    # Eixo simétrico: o zero precisa cair no mesmo x em todas as linhas, senão a
    # comparação visual entre populações não vale nada.
    extremo = max(max(c["esquerda"] for c in calculadas),
                  max(c["direita"] for c in calculadas), 10)
    escala = (LARGURA_EIXO / 2) / extremo
    x_zero = MARGEM_ESQUERDA + LARGURA_EIXO / 2

    altura = MARGEM_TOPO + len(calculadas) * (ALTURA_BARRA + ESPACO) + MARGEM_BAIXO
    largura = MARGEM_ESQUERDA + LARGURA_EIXO + MARGEM_DIREITA

    partes = [
        f'<svg viewBox="0 0 {largura:.0f} {altura:.0f}" width="100%" '
        f'style="max-width:{largura:.0f}px;height:auto" role="img" '
        f'aria-label="Distribuição das respostas por população">'
    ]

    for indice, calculada in enumerate(calculadas):
        y = MARGEM_TOPO + indice * (ALTURA_BARRA + ESPACO)
        partes.append(
            f'<text x="{MARGEM_ESQUERDA - 8:.0f}" y="{y + ALTURA_BARRA * 0.7:.0f}" '
            f'text-anchor="end" font-size="12" fill="var(--tinta)">'
            f'{_escapar(calculada["rotulo"])}</text>'
        )
        x = x_zero - calculada["esquerda"] * escala
        for ponto in pontos:
            largura_segmento = calculada["pct"][ponto] * escala
            if largura_segmento <= 0:
                continue
            cor, opacidade = _cor(ponto, fronteira, minimo, maximo)
            partes.append(
                f'<rect x="{x:.1f}" y="{y}" width="{largura_segmento:.1f}" '
                f'height="{ALTURA_BARRA}" fill="{cor}" fill-opacity="{opacidade}">'
                f'<title>{ponto}: {calculada["pct"][ponto]:.1f}% '
                f'(n={calculada["total"]})</title></rect>'
            )
            x += largura_segmento

    # Linha do zero por cima das barras, para permanecer legível sobre elas.
    partes.append(
        f'<line x1="{x_zero:.1f}" y1="{MARGEM_TOPO - 6:.0f}" x2="{x_zero:.1f}" '
        f'y2="{altura - MARGEM_BAIXO:.0f}" stroke="var(--tinta)" stroke-width="1" '
        f'stroke-opacity="0.5"/>'
    )

    # Legenda dos pontos da escala.
    x_legenda = MARGEM_ESQUERDA
    for ponto in pontos:
        cor, opacidade = _cor(ponto, fronteira, minimo, maximo)
        partes.append(
            f'<rect x="{x_legenda}" y="4" width="10" height="10" fill="{cor}" '
            f'fill-opacity="{opacidade}"/>'
            f'<text x="{x_legenda + 13}" y="13" font-size="11" fill="var(--tinta2)">{ponto}</text>'
        )
        x_legenda += 34

    partes.append("</svg>")
    return "".join(partes)


def _escapar(texto):
    return (str(texto).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))
