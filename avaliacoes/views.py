"""Telas do avaliador e da análise.

A tela de avaliação é a única que o avaliador vê, e é deliberadamente
minimalista: um item por vez, sem navegação para trás e sem qualquer pista de
origem. Não voltar é uma decisão de desenho — revisar julgamentos anteriores
depois de ver itens de outra população introduz exatamente a comparação
implícita que o cegamento existe para evitar.
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .amostragem import proxima_atribuicao
from .analise import montar_analise
from .exportacao import exportar_respostas_csv, gerar_script_analise
from . import auditoria
from .servicos import campos_para_exibir as _campos_para_exibir
from .servicos import (
    eh_pesquisador, pode_gerenciar, pode_visualizar, registrar_consentimento,
    revelar_semente,
)
from .models import (
    ChecagemCegamento, Participacao, Pergunta, Pesquisa, Resposta,
    RespostaPergunta, RespostaRotulo,
)


def requer_visualizacao(view):
    """Login + acesso de leitura à pesquisa do `slug` — dono, superusuário, ou
    visualizador concedido. Não exige `is_staff`: é isso que permite conceder
    acesso de leitura a alguém sem conta de gestão nenhuma.

    404, não 403 — quem não tem acesso não deve nem saber que a pesquisa
    existe.
    """
    @wraps(view)
    @login_required
    def wrapper(request, slug, *args, **kwargs):
        pesquisa = get_object_or_404(Pesquisa, slug=slug)
        if not pode_visualizar(request.user, pesquisa):
            raise Http404()
        return view(request, slug, *args, **kwargs)
    return wrapper


def requer_gerencia(view):
    """Como `requer_visualizacao`, mas nunca para um mero visualizador —
    reservado a ações de gestão (hoje, só o desbloqueio, que é irreversível)."""
    @wraps(view)
    @login_required
    def wrapper(request, slug, *args, **kwargs):
        pesquisa = get_object_or_404(Pesquisa, slug=slug)
        if not pode_gerenciar(request.user, pesquisa):
            raise Http404()
        return view(request, slug, *args, **kwargs)
    return wrapper


# Ordem de apresentação: o que dá para fazer agora vem primeiro, o que está
# esperando outra coisa vem depois, e o que já acabou vai para o fim.
ORDEM_SITUACAO = {"disponivel": 0, "bloqueada": 1, "concluida": 2, "encerrada": 3}

# A cada quantos itens sugerir uma pausa. Trinta é o meio de uma fila típica de
# sessenta, que o protocolo recomenda dividir em duas sessões.
BLOCO_DE_PAUSA = 30


@login_required
def painel(request):
    participacoes = (
        Participacao.objects.filter(avaliador=request.user, ativa=True)
        .select_related("pesquisa", "pesquisa__treino", "pesquisa__requer")
        # Rascunho é pesquisa em montagem: aparecer para o avaliador só geraria
        # a dúvida de por que ela não abre.
        .exclude(pesquisa__estado=Pesquisa.Estado.RASCUNHO)
        .order_by("pesquisa__nome")
    )

    linhas = []
    for participacao in participacoes:
        feitas, total = participacao.progresso()
        pendencia = participacao.treino_pendente() or participacao.pesquisa_pendente()

        if participacao.concluida():
            situacao = "concluida"
        elif participacao.pesquisa.estado == Pesquisa.Estado.ENCERRADA:
            situacao = "encerrada"
        elif pendencia is not None:
            situacao = "bloqueada"
        else:
            situacao = "disponivel"

        linhas.append({
            "participacao": participacao,
            "feitas": feitas,
            "total": total,
            "percentual": round(100 * feitas / total) if total else 0,
            "situacao": situacao,
            "pendencia": pendencia,
            "e_calibracao": bool(participacao.pesquisa.modo_treino),
        })

    linhas.sort(key=lambda l: (ORDEM_SITUACAO[l["situacao"]], l["participacao"].pesquisa.nome))

    # Geridas: só as do próprio pesquisador (mais as órfãs), nunca as alheias
    # — era aqui que qualquer staff via TODA pesquisa do sistema. Visualizáveis:
    # concessões explícitas de Visualizador, para QUALQUER usuário — é o que
    # dá a alguém sem conta de gestão nenhuma um lugar para chegar após o login.
    if eh_pesquisador(request.user):
        from django.db.models import Q

        geridas = (Pesquisa.objects.all() if request.user.is_superuser else
                  Pesquisa.objects.filter(Q(dono=request.user) | Q(dono__isnull=True)))
    else:
        geridas = Pesquisa.objects.none()
    visualizaveis = Pesquisa.objects.filter(visualizadores__usuario=request.user)

    return render(request, "avaliacoes/painel.html", {
        "linhas": linhas,
        "pode_analisar": eh_pesquisador(request.user),
        "pesquisas": geridas,
        "pesquisas_visualizaveis": visualizaveis,
    })


@login_required
def instrucoes(request, slug):
    """Instruções e, quando a pesquisa exige, o termo de consentimento.

    O aceite fica aqui e não numa tela à parte porque é aqui que o avaliador
    lê o que vai fazer — consentir sem ter lido o que se consente não é
    consentimento.
    """
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    participacao = get_object_or_404(
        Participacao, pesquisa=pesquisa, avaliador=request.user, ativa=True)

    precisa_consentir = bool(pesquisa.termo_consentimento.strip()) and not participacao.consentimento_em

    if request.method == "POST" and precisa_consentir:
        if not request.POST.get("aceito"):
            messages.error(request, "É preciso marcar o aceite para começar.")
        else:
            registrar_consentimento(participacao, request.user)
            return redirect("avaliar", slug=slug)

    return render(request, "avaliacoes/instrucoes.html", {
        "pesquisa": pesquisa,
        "precisa_consentir": precisa_consentir,
    })


@login_required
def avaliar(request, slug):
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    participacao = get_object_or_404(Participacao, pesquisa=pesquisa, avaliador=request.user, ativa=True)

    if pesquisa.estado != Pesquisa.Estado.COLETA:
        messages.info(request, "Esta pesquisa não está em coleta.")
        return redirect("painel")

    # O aceite vem antes de qualquer item: um julgamento coletado sem
    # consentimento registrado não pode ser usado, e descobrir isso depois
    # significaria descartar o trabalho já feito.
    if pesquisa.termo_consentimento.strip() and not participacao.consentimento_em:
        messages.info(request, "Leia e aceite o termo de consentimento antes de começar.")
        return redirect("instrucoes", slug=slug)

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
        return _fim_da_fila(request, pesquisa, participacao)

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
    # Lembrete de pausa. 40 a 60 segundos por item é realista para julgamento
    # com leitura de contexto, então uma fila de 60 passa de 40 minutos — a
    # plataforma mede a fadiga depois, mas preveni-la é melhor que constatá-la.
    # Não há sessão modelada no banco de propósito: o lembrete resolve sem
    # inventar estado que ninguém pediu.
    lembrar_pausa = feitas and total > BLOCO_DE_PAUSA and feitas % BLOCO_DE_PAUSA == 0

    return render(request, "avaliacoes/avaliar.html", {
        "pesquisa": pesquisa,
        "lembrar_pausa": lembrar_pausa,
        "bloco_de_pausa": BLOCO_DE_PAUSA,
        "atribuicao": atribuicao,
        "campos": _campos_para_exibir(pesquisa, atribuicao.item),
        "perguntas": perguntas,
        "rotulos": pesquisa.rotulos.all(),
        "feitas": feitas,
        "total": total,
        "percentual": round(100 * feitas / total) if total else 0,
    })


def _fim_da_fila(request, pesquisa, participacao):
    """Fecha a participação — com a checagem de cegamento, quando ela é pedida.

    A pergunta só aparece aqui, no fim: feita antes, ensinaria o avaliador a
    procurar agrupamentos que ele não procuraria sozinho, e passaria a criar a
    percepção que pretendia medir.
    """
    if not pesquisa.checagem_cegamento or hasattr(participacao, "checagem_cegamento"):
        return render(request, "avaliacoes/concluido.html", {"pesquisa": pesquisa})

    if request.method == "POST":
        try:
            confianca = min(5, max(1, int(request.POST.get("confianca") or 1)))
        except ValueError:
            confianca = 1
        ChecagemCegamento.objects.create(
            participacao=participacao,
            percebeu=request.POST.get("percebeu") == "sim",
            descricao=(request.POST.get("descricao") or "")[:5000],
            confianca=confianca,
        )
        return render(request, "avaliacoes/concluido.html", {"pesquisa": pesquisa})

    return render(request, "avaliacoes/checagem_cegamento.html", {"pesquisa": pesquisa})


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


@requer_visualizacao
def analise(request, slug):
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    return render(request, "avaliacoes/analise.html", montar_analise(pesquisa))


@requer_gerencia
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
        if conclusoes:
            auditoria.registrar(pesquisa, "conclusoes_cegas_registradas",
                                {"tamanho": len(conclusoes)}, request.user)
        if not pesquisa.pode_desbloquear():
            messages.error(
                request,
                "Registre as conclusões da leitura cega antes de revelar as populações — "
                "escrevê-las depois de saber quem é quem não tem o mesmo valor.",
            )
            return redirect("analise", slug=slug)
        pesquisa.desbloquear()
        # A revelação da semente pega carona no desbloqueio: ele já é
        # irreversível e já exige as conclusões cegas por escrito, então não
        # cria um segundo momento crítico para o pesquisador entender.
        for _nivel, texto in revelar_semente(pesquisa, request.user):
            messages.info(request, texto)
        auditoria.registrar(pesquisa, "populacoes_reveladas", {}, request.user)
        messages.warning(
            request,
            "Pesquisa aberta: as populações agora aparecem identificadas. "
            "Registre que a análise cega foi concluída antes deste ponto.",
        )
    return redirect("analise", slug=slug)


@requer_visualizacao
def exportar(request, slug):
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    # Exportar é liberar os dados para fora da plataforma; fazê-lo antes do
    # desbloqueio é legítimo, mas precisa aparecer no registro.
    auditoria.registrar(pesquisa, "dados_exportados",
                        {"formato": "csv", "cega": pesquisa.cega}, request.user)
    conteudo = exportar_respostas_csv(pesquisa)
    resposta = HttpResponse(conteudo, content_type="text/csv; charset=utf-8")
    resposta["Content-Disposition"] = f'attachment; filename="respostas_{pesquisa.slug}.csv"'
    return resposta


@requer_visualizacao
def exportar_script(request, slug):
    """Script R da análise confirmatória, pronto para rodar ao lado do CSV."""
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    resposta = HttpResponse(gerar_script_analise(pesquisa), content_type="text/plain")
    resposta["Content-Disposition"] = f'attachment; filename="analise_{pesquisa.slug}.R"'
    return resposta


@requer_visualizacao
def auditoria_ver(request, slug):
    """Registro de auditoria do estudo: cadeia, regras e eventos."""
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    vereditos = auditoria.avaliar_regras(pesquisa)
    return render(request, "avaliacoes/auditoria.html", {
        "pesquisa": pesquisa,
        "cadeia": auditoria.verificar_cadeia(pesquisa),
        "regras": vereditos,
        "resumo": auditoria.resumo_das_regras(vereditos),
        "eventos": pesquisa.eventos.order_by("sequencia"),
        "ancoras": pesquisa.ancoras.all(),
    })


@requer_visualizacao
def auditoria_json(request, slug):
    """Registro completo em JSON, para verificação independente."""
    import json

    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    conteudo = json.dumps(auditoria.exportar_json(pesquisa), indent=2,
                          ensure_ascii=False, default=str)
    resposta = HttpResponse(conteudo, content_type="application/json; charset=utf-8")
    resposta["Content-Disposition"] = f'attachment; filename="auditoria_{pesquisa.slug}.json"'
    return resposta


@requer_visualizacao
def auditoria_llm(request, slug):
    """Registro em texto, ordenado para inspeção automatizada."""
    pesquisa = get_object_or_404(Pesquisa, slug=slug)
    resposta = HttpResponse(auditoria.relatorio_para_llm(pesquisa),
                            content_type="text/plain; charset=utf-8")
    resposta["Content-Disposition"] = f'attachment; filename="auditoria_{pesquisa.slug}.txt"'
    return resposta
