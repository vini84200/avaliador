"""Telas do avaliador e da análise.

A tela de avaliação é a única que o avaliador vê, e é deliberadamente
minimalista: um item por vez, sem navegação para trás e sem qualquer pista de
origem. Não voltar é uma decisão de desenho — revisar julgamentos anteriores
depois de ver itens de outra população introduz exatamente a comparação
implícita que o cegamento existe para evitar.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .amostragem import proxima_atribuicao
from .analise import montar_analise
from .exportacao import exportar_respostas_csv
from .models import Participacao, Pergunta, Pesquisa, Resposta, RespostaPergunta, RespostaRotulo


@login_required
def painel(request):
    participacoes = (
        Participacao.objects.filter(avaliador=request.user, ativa=True)
        .select_related("pesquisa")
        .order_by("pesquisa__nome")
    )
    linhas = []
    for participacao in participacoes:
        feitas, total = participacao.progresso()
        linhas.append({
            "participacao": participacao,
            "feitas": feitas,
            "total": total,
            "percentual": round(100 * feitas / total) if total else 0,
        })
    return render(request, "avaliacoes/painel.html", {
        "linhas": linhas,
        "pode_analisar": request.user.is_staff,
        "pesquisas": Pesquisa.objects.all() if request.user.is_staff else [],
    })


@login_required
def instrucoes(request, slug):
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    get_object_or_404(Participacao, pesquisa=pesquisa, avaliador=request.user, ativa=True)
    return render(request, "avaliacoes/instrucoes.html", {"pesquisa": pesquisa})


def _campos_para_exibir(pesquisa, item):
    """Aplica `campos_exibicao` ao JSON do item. Campos ausentes são omitidos
    em silêncio: uma população pode ter metadados que outra não tem, e mostrar
    'None' entregaria a origem do item."""
    campos = []
    for definicao in pesquisa.campos_exibicao or []:
        chave = definicao.get("chave")
        if not chave:
            continue
        valor = item.dados
        for parte in str(chave).split("."):
            if isinstance(valor, dict):
                valor = valor.get(parte)
            else:
                valor = None
                break
        if valor in (None, "", [], {}):
            continue
        campos.append({
            "rotulo": definicao.get("rotulo", chave),
            "tipo": definicao.get("tipo", "texto"),
            "valor": valor,
            "ajuda": definicao.get("ajuda", ""),
        })
    return campos


@login_required
def avaliar(request, slug):
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    participacao = get_object_or_404(Participacao, pesquisa=pesquisa, avaliador=request.user, ativa=True)

    if pesquisa.estado != Pesquisa.Estado.COLETA:
        messages.info(request, "Esta pesquisa não está em coleta.")
        return redirect("painel")

    pendente = participacao.treino_pendente()
    if pendente is not None:
        messages.info(
            request,
            f"Antes desta pesquisa, conclua a calibração: {pendente.pesquisa.nome}.",
        )
        return redirect("avaliar", slug=pendente.pesquisa.slug)

    anterior = participacao.pesquisa_pendente()
    if anterior is not None:
        messages.info(
            request,
            f"Esta pesquisa só abre depois de '{anterior.pesquisa.nome}'. Os dois estudos usam "
            f"o mesmo material, e fazê-los em paralelo contaminaria o segundo.",
        )
        return redirect("avaliar", slug=anterior.pesquisa.slug)

    atribuicao = proxima_atribuicao(participacao)
    if atribuicao is None:
        return render(request, "avaliacoes/concluido.html", {"pesquisa": pesquisa})

    resposta, _ = Resposta.objects.get_or_create(
        atribuicao=atribuicao, defaults={"aberta_em": timezone.now()}
    )
    perguntas = list(pesquisa.perguntas.all())

    if request.method == "POST":
        erros = _salvar_resposta(request, resposta, perguntas, pesquisa)
        if not erros:
            resposta.marcar_enviada()
            if pesquisa.modo_treino:
                # Em treino, o avaliador vê o gabarito antes de seguir. É a única
                # situação em que isso acontece: no estudo real, mostrar a resposta
                # esperada treinaria o avaliador durante a coleta e tornaria os
                # julgamentos posteriores incomparáveis com os anteriores.
                return render(request, "avaliacoes/retorno_treino.html", {
                    "pesquisa": pesquisa,
                    "atribuicao": atribuicao,
                    "campos": _campos_para_exibir(pesquisa, atribuicao.item),
                    "comparacoes": _comparar_com_gabarito(resposta, perguntas),
                    "explicacao": atribuicao.item.explicacao,
                })
            return redirect("avaliar", slug=slug)
        for erro in erros:
            messages.error(request, erro)

    feitas, total = participacao.progresso()
    return render(request, "avaliacoes/avaliar.html", {
        "pesquisa": pesquisa,
        "atribuicao": atribuicao,
        "campos": _campos_para_exibir(pesquisa, atribuicao.item),
        "perguntas": perguntas,
        "rotulos": pesquisa.rotulos.all(),
        "feitas": feitas,
        "total": total,
        "percentual": round(100 * feitas / total) if total else 0,
    })


@transaction.atomic
def _salvar_resposta(request, resposta, perguntas, pesquisa):
    erros = []
    valores = {}
    for pergunta in perguntas:
        bruto = request.POST.get(f"pergunta_{pergunta.id}", "").strip()
        if not bruto:
            if pergunta.obrigatoria:
                erros.append(f"Responda: {pergunta.texto}")
            valores[pergunta] = None
            continue
        if pergunta.tipo in (Pergunta.Tipo.ESCALA, Pergunta.Tipo.NUMERO):
            try:
                numero = float(bruto)
            except ValueError:
                erros.append(f"Valor inválido em: {pergunta.texto}")
                continue
            if pergunta.e_ordinal:
                minimo, maximo = pergunta.faixa()
                if not (minimo <= numero <= maximo):
                    erros.append(f"Valor fora da escala em: {pergunta.texto}")
                    continue
                numero = int(numero)
            valores[pergunta] = numero
        elif pergunta.tipo == Pergunta.Tipo.BINARIA:
            valores[pergunta] = bruto == "sim"
        else:
            valores[pergunta] = bruto

    if erros:
        return erros

    resposta.valores.all().delete()
    RespostaPergunta.objects.bulk_create(
        [RespostaPergunta(resposta=resposta, pergunta=p, valor=v) for p, v in valores.items()]
    )

    resposta.rotulos_marcados.all().delete()
    marcados = set(request.POST.getlist("rotulos"))
    if marcados:
        RespostaRotulo.objects.bulk_create([
            RespostaRotulo(
                resposta=resposta,
                rotulo=rotulo,
                observacao=request.POST.get(f"observacao_{rotulo.id}", "")[:500],
            )
            for rotulo in pesquisa.rotulos.all()
            if str(rotulo.id) in marcados
        ])

    resposta.comentario = request.POST.get("comentario", "")[:5000]
    resposta.save(update_fields=["comentario"])
    return []


def _comparar_com_gabarito(resposta, perguntas):
    """O que o avaliador respondeu ao lado do esperado, item a item."""
    from . import estatistica

    gabarito = resposta.atribuicao.item.gabarito or {}
    dados = {v.pergunta_id: v.valor for v in resposta.valores.all()}
    linhas = []
    for pergunta in perguntas:
        esperado = gabarito.get(pergunta.codigo)
        if esperado is None:
            continue
        dado = dados.get(pergunta.id)
        if isinstance(esperado, dict):
            texto_esperado = f"entre {esperado.get('minimo', '?')} e {esperado.get('maximo', '?')}"
        elif isinstance(esperado, bool):
            texto_esperado = "Sim" if esperado else "Não"
        else:
            texto_esperado = str(esperado)
        linhas.append({
            "pergunta": pergunta,
            "respondido": "Sim" if dado is True else "Não" if dado is False else dado,
            "esperado": texto_esperado,
            "acertou": estatistica.avaliar_acerto_ouro(dado, esperado),
        })
    return linhas


@user_passes_test(lambda u: u.is_staff)
def analise(request, slug):
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    return render(request, "avaliacoes/analise.html", montar_analise(pesquisa))


@user_passes_test(lambda u: u.is_staff)
def desbloquear(request, slug):
    """Revela a identidade das populações. Ação explícita e irreversível para
    que a leitura cega dos resultados seja o padrão, não uma disciplina
    individual."""
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    if request.method == "POST" and pesquisa.desbloqueada_em is None:
        conclusoes = request.POST.get("conclusoes_cegas", "").strip()
        if conclusoes:
            pesquisa.conclusoes_cegas = conclusoes
            pesquisa.save(update_fields=["conclusoes_cegas"])
        if not pesquisa.pode_desbloquear():
            messages.error(
                request,
                "Registre as conclusões da leitura cega antes de revelar as populações — "
                "escrevê-las depois de saber quem é quem não tem o mesmo valor.",
            )
            return redirect("analise", slug=slug)
        pesquisa.desbloquear()
        messages.warning(
            request,
            "Pesquisa aberta: as populações agora aparecem identificadas. "
            "Registre que a análise cega foi concluída antes deste ponto.",
        )
    return redirect("analise", slug=slug)


@user_passes_test(lambda u: u.is_staff)
def exportar(request, slug):
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    conteudo = exportar_respostas_csv(pesquisa)
    resposta = HttpResponse(conteudo, content_type="text/csv; charset=utf-8")
    resposta["Content-Disposition"] = f'attachment; filename="respostas_{pesquisa.slug}.csv"'
    return resposta
