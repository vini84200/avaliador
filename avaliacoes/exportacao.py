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
            ])
    return buffer.getvalue()
