"""Exportação das respostas em formato longo (uma linha por julgamento).

Formato longo em vez de largo porque é o que ferramentas estatísticas
esperam para modelos com efeitos aleatórios — a análise mais adequada a este
desenho (avaliador e item como efeitos aleatórios) é feita fora daqui, e este
CSV é a porta de saída para ela.
"""
import csv
import io


def exportar_respostas_csv(pesquisa):
    from .models import Resposta

    buffer = io.StringIO()
    escritor = csv.writer(buffer)
    escritor.writerow([
        "pesquisa", "populacao_codigo", "populacao_nome", "item", "chave_externa",
        "avaliador", "e_especialista", "ordem_na_fila", "tipo_atribuicao", "item_ouro",
        "pergunta", "valor", "rotulos", "comentario", "segundos", "enviada_em",
        # No fim, para não deslocar as colunas de quem já consome este CSV.
        # Sem elas o script de análise confirmatória não teria como reproduzir
        # as exclusões que a plataforma aplicou.
        "item_excluido", "participacao_excluida",
    ])

    respostas = (
        Resposta.objects.filter(atribuicao__participacao__pesquisa=pesquisa, enviada_em__isnull=False)
        .select_related(
            "atribuicao__item__populacao",
            "atribuicao__participacao__avaliador",
        )
        .prefetch_related("valores__pergunta", "rotulos_marcados__rotulo")
        .order_by("atribuicao__participacao_id", "atribuicao__ordem")
    )
    for resposta in respostas:
        atribuicao = resposta.atribuicao
        item = atribuicao.item
        participacao = atribuicao.participacao
        rotulos = ";".join(sorted(m.rotulo.codigo for m in resposta.rotulos_marcados.all()))
        # O nome real da população só sai depois do desbloqueio: um CSV
        # exportado durante a coleta não deve permitir quebrar o cegamento.
        nome_populacao = "" if pesquisa.cega else item.populacao.nome
        for valor in resposta.valores.all():
            escritor.writerow([
                pesquisa.slug, item.populacao.codigo, nome_populacao, item.id, item.chave_externa,
                participacao.avaliador.get_username(), int(participacao.e_especialista),
                atribuicao.ordem, atribuicao.tipo, int(item.e_ouro),
                valor.pergunta.codigo, valor.valor, rotulos,
                resposta.comentario.replace("\n", " "), resposta.segundos_gastos or "",
                resposta.enviada_em.isoformat() if resposta.enviada_em else "",
                int(item.excluido), int(participacao.excluida),
            ])
    return buffer.getvalue()


def gerar_script_analise(pesquisa):
    """Script R para a análise confirmatória, já parametrizado com este estudo.

    Os testes que a plataforma roda tratam cada resposta como observação
    independente, e elas não são: o mesmo avaliador julga dezenas de itens, e o
    mesmo item recebe vários julgamentos. Essa simplificação é aceitável para a
    leitura rápida durante a coleta, não para a conclusão de um estudo
    publicável — para essa, o modelo é ordinal misto com interceptos aleatórios
    cruzados de avaliador e item.

    Gerar o script em vez de documentá-lo evita o erro mais provável nessa
    passagem: escrever o filtro à mão e esquecer de excluir retestes, itens-ouro
    ou exclusões declaradas, o que mudaria silenciosamente o que está sendo
    modelado.
    """
    ordinais = [p.codigo for p in pesquisa.perguntas.all() if p.e_ordinal]
    arquivo = f"respostas_{pesquisa.slug}.csv"

    linhas = [
        "# Análise confirmatória — gerado pela plataforma.",
        f"# Estudo: {pesquisa.nome} ({pesquisa.slug})",
        "#",
        "# Os testes exibidos na tela de análise tratam as observações como",
        "# independentes, e elas não são. Este script roda o modelo apropriado:",
        "# ordinal misto, com avaliador e item como efeitos aleatórios cruzados.",
        "#",
        "# Requer: install.packages(\"ordinal\")",
        "",
        "library(ordinal)",
        "",
        f'd <- read.csv("{arquivo}")',
        "",
        "# Só o que entra na análise das populações: retestes são o mesmo",
        "# julgamento contado duas vezes, itens-ouro medem o avaliador e não a",
        "# população, e as exclusões foram declaradas antes da coleta.",
        "d <- subset(d, tipo_atribuicao == \"normal\" & item_ouro == 0 &",
        "            item_excluido == 0 & participacao_excluida == 0)",
        "",
        "d$populacao <- factor(d$populacao_codigo)",
        "d$avaliador <- factor(d$avaliador)",
        "d$item <- factor(d$item)",
        "",
    ]

    if not ordinais:
        linhas.append("# Este estudo não tem pergunta em escala ordinal — nada a modelar aqui.")
        return "\n".join(linhas) + "\n"

    for codigo in ordinais:
        linhas += [
            f'# ---------------------------------------------------- {codigo}',
            f'dq <- subset(d, pergunta == "{codigo}")',
            "dq$valor <- ordered(dq$valor)",
            "",
            "m <- clmm(valor ~ populacao + (1|avaliador) + (1|item), data = dq)",
            "print(summary(m))",
            "",
            "# Efeito de ordem: se a posição na fila prevê a nota, inclua-a como",
            "# covariável e reporte as duas versões.",
            "m_ordem <- clmm(valor ~ populacao + ordem_na_fila + (1|avaliador) + (1|item),",
            "                data = dq)",
            "print(summary(m_ordem))",
            "print(anova(m, m_ordem))",
            "",
        ]
    return "\n".join(linhas) + "\n"
