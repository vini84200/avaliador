"""Área de gestão do pesquisador.

Construída sobre o admin do Django em vez de uma interface própria: ele já dá
CRUD completo de perguntas, rótulos, populações e itens-ouro, que é a maior
parte do trabalho de montar um estudo. O que falta — importar itens, criar
avaliadores, sortear filas, abrir e encerrar a coleta — entra aqui como ações e
telas próprias, para que o pesquisador não precise de linha de comando em
nenhuma etapa.
"""
import secrets

from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.text import slugify

from . import assistente, auditoria, estatistica
from .forms import (
    CriarAvaliadoresForm, CriarVisualizadoresForm, DefinicaoPesquisaForm, GabaritoForm,
    ImportarItensForm,
)
from .servicos import (
    abrir_coleta, campos_para_exibir, destravar_protocolo, diagnosticar_exibicao,
    diferencas_protocolo, encerrar_coleta, pode_gerenciar, protocolo_travado, reabrir_coleta,
    registrar_visualizador, remover_visualizador, resumo_itens_ouro, retravar_protocolo,
    sortear_filas,
)


def _pesquisa_gerenciavel_ou_404(request, pk):
    """Busca a pesquisa e barra quem não pode geri-la.

    404, não 403: um pesquisador que não é dono não deve nem saber que a
    pesquisa existe — 403 confirmaria a existência de algo que ele não pode
    ver, 404 não confirma nada.
    """
    pesquisa = get_object_or_404(Pesquisa, pk=pk)
    if not pode_gerenciar(request.user, pesquisa):
        raise Http404()
    return pesquisa

NIVEIS = {"sucesso": messages.SUCCESS, "aviso": messages.WARNING, "erro": messages.ERROR}


def _auditar_gabarito(request, pesquisa, item, acao):
    """Registra mudança de gabarito de item-ouro.

    O gabarito não cabe no snapshot do protocolo — ele é por item, não da
    pesquisa —, e por isso alterá-lo no meio da coleta não aparece em diff
    nenhum. Mudar o gabarito depois de a coleta abrir muda retroativamente a
    nota de atenção de quem já respondeu, então precisa de rastro próprio.
    """
    from . import auditoria

    auditoria.registrar(pesquisa, "gabarito_alterado", {
        "item": item.pk,
        "chave_externa": item.chave_externa,
        "acao": acao,
        "com_coleta_aberta": pesquisa.estado == Pesquisa.Estado.COLETA,
    }, request.user)


def _relatar(request, pesquisa, resultado):
    for nivel, texto in resultado:
        prefixo = f"'{pesquisa.nome}': " if pesquisa else ""
        messages.add_message(request, NIVEIS[nivel], prefixo + texto)
    return not any(nivel == "erro" for nivel, _ in resultado)
from .models import (
    Atribuicao, ChecagemCegamento, Item, Participacao, Pergunta, Pesquisa,
    Populacao, RascunhoPesquisa, Resposta, RespostaPergunta, RespostaRotulo, Rotulo,
)


class RestritoAoDonoAdminMixin:
    """Escopa o queryset do admin a `dono == request.user`.

    Pesquisas órfãs (`dono=None` — criadas antes deste controle existir, ou
    por linha de comando sem `--dono`) ficam visíveis a qualquer pesquisador:
    não são exceção especial, é a regra de sempre não escondendo histórico.

    `CAMINHO_DONO` é o caminho de lookup até `Pesquisa.dono` a partir DESTE
    model (`"dono"` para a própria Pesquisa, `"pesquisa__dono"`,
    `"populacao__pesquisa__dono"`, etc.). Isso basta para changelist e
    changeform padrão do Django: `ModelAdmin.get_object` busca através de
    `get_queryset`, então o pk de outro dono já cai em 404 sozinho — não é
    preciso reimplementar `has_view/change/delete_permission` objeto a objeto.
    """

    CAMINHO_DONO = "dono"

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(
            Q(**{self.CAMINHO_DONO: request.user}) | Q(**{f"{self.CAMINHO_DONO}__isnull": True})
        )


class PopulacaoInline(admin.TabularInline):
    model = Populacao
    extra = 0
    # Sem `codigo`: ele é sorteado na criação e não deve circular pela gestão.
    fields = ["nome", "tamanho_total", "descricao"]


class RoteiroTravavelInline(admin.TabularInline):
    """Inline que fecha junto com o protocolo.

    Travar só os campos da pesquisa deixaria a porta dos fundos aberta: o
    roteiro é o que mais importa manter fixo durante a coleta, e ele vive aqui.
    """

    extra = 0

    def _travado(self, obj):
        return bool(obj) and protocolo_travado(obj)

    def has_add_permission(self, request, obj=None):
        return not self._travado(obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return not self._travado(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not self._travado(obj) and super().has_delete_permission(request, obj)


class PerguntaInline(RoteiroTravavelInline):
    model = Pergunta


class RotuloInline(RoteiroTravavelInline):
    model = Rotulo


class ParticipacaoInline(admin.TabularInline):
    model = Participacao
    extra = 0
    fields = ["avaliador", "ativa", "e_especialista", "excluida", "motivo_exclusao"]
    autocomplete_fields = ["avaliador"]


@admin.register(Pesquisa)
class PesquisaAdmin(RestritoAoDonoAdminMixin, admin.ModelAdmin):
    CAMINHO_DONO = "dono"
    list_display = ["nome", "estado", "cega_dupla", "modo_treino", "total_itens", "avaliadores", "acoes"]
    change_list_template = "admin/avaliacoes/lista_pesquisas.html"
    list_filter = ["estado", "cega_dupla", "modo_treino"]
    prepopulated_fields = {"slug": ("nome",)}
    inlines = [PopulacaoInline, PerguntaInline, RotuloInline, ParticipacaoInline]
    actions = ["acao_sortear", "acao_abrir", "acao_encerrar"]
    fieldsets = [
        (None, {"fields": ["nome", "slug", "descricao", "instrucoes", "estado", "dono"]}),
        ("Exibição dos itens", {"fields": ["campos_exibicao"]}),
        ("Sorteio e controles de viés", {
            "fields": ["itens_por_avaliador", "fracao_sobreposicao", "fracao_reteste",
                       "itens_ouro_por_avaliador", "semente"],
        }),
        ("Desfecho", {"fields": ["pergunta_primaria"]}),
        ("Consentimento e checagens", {
            "fields": ["termo_consentimento", "checagem_cegamento"],
            "description": "O termo é exibido antes do primeiro item e a fila não abre sem "
                           "o aceite, que fica registrado com data e com o hash deste texto. "
                           "Vazio desliga a exigência.",
        }),
        ("Cegamento", {"fields": ["cega_dupla", "conclusoes_cegas", "desbloqueada_em",
                                  "semente_compromisso", "semente_revelada_em"]}),
        ("Encadeamento", {"fields": ["modo_treino", "treino", "requer"]}),
    ]
    readonly_fields = ["desbloqueada_em", "semente_compromisso", "semente_revelada_em"]

    # Campos que definem o estudo: editáveis enquanto ele é rascunho, fechados
    # depois que a coleta abre. Alterá-los no meio da coleta muda o que está
    # sendo medido sem deixar rastro, e é o furo que o registro de protocolo
    # existe para fechar.
    CAMPOS_TRAVAVEIS = [
        "campos_exibicao", "itens_por_avaliador", "fracao_sobreposicao",
        "fracao_reteste", "itens_ouro_por_avaliador", "semente", "cega_dupla",
        "modo_treino", "estado", "pergunta_primaria",
        # Mudar o texto do termo durante a coleta significa que pessoas
        # diferentes consentiram a coisas diferentes. É admissível, mas é
        # alteração de protocolo, com justificativa e versão nova.
        "termo_consentimento", "checagem_cegamento",
    ]

    def get_readonly_fields(self, request, obj=None):
        campos = list(super().get_readonly_fields(request, obj))
        if obj and protocolo_travado(obj):
            campos += self.CAMPOS_TRAVAVEIS
        # As conclusões cegas são o registro do que se concluiu ANTES de saber
        # quem é quem. Reescrevê-las depois do desbloqueio destruiria o único
        # antídoto contra a reinterpretação retrospectiva.
        if obj and obj.desbloqueada_em is not None:
            campos.append("conclusoes_cegas")
        # Só superusuário reatribui posse — um pesquisador não pode tomar para
        # si (ou entregar a outro) uma pesquisa órfã editando o campo.
        if not request.user.is_superuser:
            campos.append("dono")
        return campos

    def save_model(self, request, obj, form, change):
        if not change and not obj.dono_id:
            obj.dono = request.user
        super().save_model(request, obj, form, change)

    def get_fieldsets(self, request, obj=None):
        """Some com a semente enquanto ela está selada.

        Mostrá-la no formulário derrubaria o selo para quem conduz o estudo, que
        é exatamente de quem ele protege — o compromisso existe para impedir a
        escolha de semente que produz o resultado desejado.
        """
        fieldsets = [(titulo, dict(opcoes)) for titulo, opcoes in super().get_fieldsets(request, obj)]
        if obj and obj.semente_selada:
            for _titulo, opcoes in fieldsets:
                opcoes["fields"] = [c for c in opcoes["fields"] if c != "semente"]
        return fieldsets

    @admin.display(description="itens")
    def total_itens(self, obj):
        return Item.objects.filter(populacao__pesquisa=obj).count()

    @admin.display(description="avaliadores")
    def avaliadores(self, obj):
        return obj.participacoes.filter(ativa=True).count()

    @admin.display(description="ações")
    def acoes(self, obj):
        return format_html(
            '<a class="button" href="{}">Painel</a>&nbsp;'
            '<a class="button" href="{}">Análise</a>',
            reverse("admin:avaliacoes_pesquisa_painel", args=[obj.pk]),
            reverse("analise", args=[obj.slug]),
        )

    # ------------------------------------------------------------- ações

    # As ações em lote e os botões do painel chamam os mesmos serviços, e os dois
    # caminhos precisam passar o usuário: um evento de auditoria sem ator
    # registra que algo aconteceu sem registrar quem decidiu, que é metade do
    # valor do registro.

    @admin.action(description="Sortear filas dos avaliadores")
    def acao_sortear(self, request, queryset):
        for pesquisa in queryset:
            _relatar(request, pesquisa, sortear_filas(pesquisa, request.user))

    @admin.action(description="Abrir coleta")
    def acao_abrir(self, request, queryset):
        for pesquisa in queryset:
            _relatar(request, pesquisa, abrir_coleta(pesquisa, request.user))

    @admin.action(description="Encerrar coleta")
    def acao_encerrar(self, request, queryset):
        for pesquisa in queryset:
            _relatar(request, pesquisa, encerrar_coleta(pesquisa, request.user))

    # ------------------------------------------------------- telas próprias

    def get_urls(self):
        proprias = [
            path("assistente/", self.admin_site.admin_view(
                lambda r: assistente.iniciar(r, self.admin_site)),
                 name="avaliacoes_assistente"),
            path("assistente/<int:pk>/exibicao/", self.admin_site.admin_view(
                lambda r, pk: assistente.exibicao(r, pk, self.admin_site)),
                 name="avaliacoes_assistente_exibicao"),
            path("assistente/<int:pk>/roteiro/", self.admin_site.admin_view(
                lambda r, pk: assistente.roteiro(r, pk, self.admin_site)),
                 name="avaliacoes_assistente_roteiro"),
            path("assistente/<int:pk>/parametros/", self.admin_site.admin_view(
                lambda r, pk: assistente.parametros(r, pk, self.admin_site)),
                 name="avaliacoes_assistente_parametros"),
            path("assistente/<int:pk>/revisao/", self.admin_site.admin_view(
                lambda r, pk: assistente.revisao(r, pk, self.admin_site)),
                 name="avaliacoes_assistente_revisao"),
            path("nova-por-definicao/", self.admin_site.admin_view(self.view_definicao),
                 name="avaliacoes_pesquisa_definicao"),
            path("<int:pk>/painel/", self.admin_site.admin_view(self.view_painel),
                 name="avaliacoes_pesquisa_painel"),
            path("<int:pk>/avaliadores/", self.admin_site.admin_view(self.view_avaliadores),
                 name="avaliacoes_pesquisa_avaliadores"),
            path("<int:pk>/visualizadores/", self.admin_site.admin_view(self.view_visualizadores),
                 name="avaliacoes_pesquisa_visualizadores"),
            path("<int:pk>/previa/", self.admin_site.admin_view(self.view_previa),
                 name="avaliacoes_pesquisa_previa"),
            path("<int:pk>/itens-ouro/", self.admin_site.admin_view(self.view_itens_ouro),
                 name="avaliacoes_pesquisa_itens_ouro"),
        ]
        return proprias + super().get_urls()

    def view_painel(self, request, pk):
        """Reúne num lugar só o que o pesquisador precisa fazer e conferir.

        A lista de verificação existe porque as falhas mais caras deste tipo de
        estudo são omissões silenciosas — abrir a coleta sem itens-ouro, ou com
        um campo de exibição que não resolve em item nenhum, só é descoberto
        quando os dados já estão contaminados.
        """
        pesquisa = _pesquisa_gerenciavel_ou_404(request, pk)

        operacoes = {
            "sortear": lambda p: sortear_filas(p, request.user),
            "abrir": lambda p: abrir_coleta(p, request.user),
            "encerrar": lambda p: encerrar_coleta(p, request.user),
            "reabrir": lambda p: reabrir_coleta(p, request.user),
            "destravar": lambda p: destravar_protocolo(
                p, request.POST.get("justificativa", ""), request.user),
            "retravar": lambda p: retravar_protocolo(p, request.user),
            "ancorar": lambda p: auditoria.ancorar(p, request.user),
        }
        if request.method == "POST" and request.POST.get("acao") in operacoes:
            _relatar(request, None, operacoes[request.POST["acao"]](pesquisa))
            return redirect("admin:avaliacoes_pesquisa_painel", pk)

        populacoes = list(pesquisa.populacoes.annotate(n=Count("itens")))
        n_itens = sum(p.n for p in populacoes)
        n_ouro = Item.objects.filter(populacao__pesquisa=pesquisa, e_ouro=True).count()
        n_avaliadores = pesquisa.participacoes.filter(ativa=True).count()
        n_atribuicoes = Atribuicao.objects.filter(participacao__pesquisa=pesquisa).count()
        n_respostas = Resposta.objects.filter(
            atribuicao__participacao__pesquisa=pesquisa, enviada_em__isnull=False).count()
        diagnostico = diagnosticar_exibicao(pesquisa)
        campos_mortos = [c for c in diagnostico["campos"] if c["presentes"] == 0]

        # Poder do desenho com os números reais desta pesquisa. Aqui, e não só
        # no assistente, porque é aqui que o número de avaliadores já é
        # conhecido — e é ele que decide quantos julgamentos cada população
        # recebe.
        n_populacoes = len(populacoes) or 1
        julgamentos_por_populacao = (
            pesquisa.itens_por_avaliador * n_avaliadores // n_populacoes
        )
        tabela_poder = estatistica.tabela_de_poder(julgamentos_por_populacao)
        custo_comparacoes = estatistica.custo_das_comparacoes(len(populacoes))

        # Cada pendência aponta para onde se resolve: uma lista que diz o que
        # falta sem dizer aonde ir obriga o pesquisador a caçar a tela certa.
        editar = reverse("admin:avaliacoes_pesquisa_change", args=[pesquisa.pk])
        verificacoes = [
            {"titulo": "Roteiro definido", "ok": pesquisa.perguntas.exists(),
             "dica": "Adicione ao menos uma pergunta.",
             "url": editar, "onde": "Editar pesquisa", "aplicavel": True},
            {"titulo": "Populações com itens",
             "ok": bool(populacoes) and all(p.n for p in populacoes),
             "dica": "Importe itens em todas as populações.",
             "url": (reverse("admin:avaliacoes_populacao_importar", args=[populacoes[0].pk])
                     if populacoes else editar),
             "onde": "Enviar dados", "aplicavel": True},
            {"titulo": "Campos de exibição resolvem",
             "ok": not diagnostico["sem_campos"] and not campos_mortos,
             "dica": "Há campos que não aparecem em item algum.",
             "url": reverse("admin:avaliacoes_pesquisa_previa", args=[pesquisa.pk]),
             "onde": "Ver prévia", "aplicavel": True},
            {"titulo": "Itens-ouro cadastrados",
             "ok": n_ouro > 0 or pesquisa.itens_ouro_por_avaliador == 0,
             "dica": "Sem itens-ouro não há controle de atenção dos avaliadores.",
             "url": reverse("admin:avaliacoes_pesquisa_itens_ouro", args=[pesquisa.pk]),
             "onde": "Curar itens-ouro", "aplicavel": True},
            {"titulo": "Avaliadores incluídos", "ok": n_avaliadores > 0,
             "dica": "Inclua avaliadores antes de sortear.",
             "url": reverse("admin:avaliacoes_pesquisa_avaliadores", args=[pesquisa.pk]),
             "onde": "Incluir avaliadores", "aplicavel": True},
            {"titulo": "Filas sorteadas", "ok": n_atribuicoes > 0,
             "dica": "Sorteie as filas antes de abrir a coleta.",
             "url": "", "onde": "", "aplicavel": True},
            {"titulo": "Duas ou mais populações", "ok": len(populacoes) >= 2,
             "dica": "Com uma população não há comparação — válido apenas para calibração.",
             "url": editar, "onde": "Editar pesquisa", "aplicavel": not pesquisa.modo_treino},
            {"titulo": "Termo de consentimento definido",
             "ok": bool(pesquisa.termo_consentimento.strip()),
             "dica": "Sem termo, o aceite do avaliador não fica registrado — exigência "
                     "usual de comitê de ética.",
             "url": editar, "onde": "Editar pesquisa", "aplicavel": not pesquisa.modo_treino},
        ]
        return render(request, "admin/avaliacoes/painel.html", {
            **self.admin_site.each_context(request),
            "title": f"Painel — {pesquisa.nome}",
            "pesquisa": pesquisa,
            "populacoes": populacoes,
            "n_itens": n_itens, "n_ouro": n_ouro,
            "n_avaliadores": n_avaliadores, "n_atribuicoes": n_atribuicoes,
            "diagnostico": diagnostico,
            "verificacoes": [v for v in verificacoes if v["aplicavel"]],
            "pronta": all(v["ok"] for v in verificacoes if v["aplicavel"]),
            "protocolo_travado": protocolo_travado(pesquisa),
            "protocolo_versoes": pesquisa.protocolo_versoes or [],
            "protocolo_diferencas": diferencas_protocolo(pesquisa),
            "tabela_poder": tabela_poder,
            "custo_comparacoes": custo_comparacoes,
            "julgamentos_por_populacao": julgamentos_por_populacao,
            # A simulação de poder roda no navegador; estes são os valores de partida.
            "itens_por_avaliador": pesquisa.itens_por_avaliador,
            "n_populacoes": n_populacoes,
            "n_respostas": n_respostas,
            "progresso": round(100 * n_respostas / n_atribuicoes) if n_atribuicoes else 0,
            "cadeia": auditoria.verificar_cadeia(pesquisa),
            "ancoras": list(pesquisa.ancoras.all()[:3]),
        })

    def view_itens_ouro(self, request, pk):
        """Sessão guiada de curadoria dos itens-ouro.

        Um item por vez, renderizado como o avaliador o verá, com o roteiro
        servindo de gabarito. A alternativa — caçar itens na listagem e editar
        JSON — é onde se erra o código da pergunta ou o formato da faixa, e um
        gabarito errado calibra todos os avaliadores na direção errada.
        """
        pesquisa = _pesquisa_gerenciavel_ou_404(request, pk)
        perguntas = list(pesquisa.perguntas.all())
        candidatos = Item.objects.filter(populacao__pesquisa=pesquisa, e_ouro=False)

        if request.method == "POST" and request.POST.get("acao") == "remover":
            alvo = get_object_or_404(Item, pk=request.POST.get("item"),
                                     populacao__pesquisa=pesquisa)
            _auditar_gabarito(request, pesquisa, alvo, "removido")
            alvo.e_ouro, alvo.gabarito, alvo.explicacao = False, {}, ""
            alvo.save(update_fields=["e_ouro", "gabarito", "explicacao"])
            messages.info(request, f"'{alvo.chave_externa}' deixou de ser item-ouro.")
            return redirect("admin:avaliacoes_pesquisa_itens_ouro", pk)

        item_id = request.GET.get("item") or request.POST.get("item_atual")
        item = (Item.objects.filter(pk=item_id, populacao__pesquisa=pesquisa).first()
                if item_id else candidatos.order_by("?").first())

        formulario = GabaritoForm(
            request.POST if request.method == "POST" and request.POST.get("acao") == "salvar" else None,
            perguntas=perguntas, item=item,
        )
        if request.method == "POST" and request.POST.get("acao") == "salvar":
            if item is None:
                messages.error(request, "Item não encontrado.")
            elif formulario.is_valid():
                gabarito = formulario.gabarito()
                if not gabarito:
                    messages.error(
                        request, "Nenhuma resposta esperada foi informada — o item continua comum.")
                else:
                    item.gabarito = gabarito
                    item.explicacao = formulario.cleaned_data["explicacao"]
                    item.e_ouro = True
                    item.save(update_fields=["gabarito", "explicacao", "e_ouro"])
                    _auditar_gabarito(request, pesquisa, item, "definido")
                    messages.success(request, f"'{item.chave_externa}' virou item-ouro.")
                    return redirect("admin:avaliacoes_pesquisa_itens_ouro", pk)

        return render(request, "admin/avaliacoes/itens_ouro.html", {
            **self.admin_site.each_context(request),
            "title": f"Itens-ouro — {pesquisa.nome}",
            "pesquisa": pesquisa,
            "item": item,
            "campos": campos_para_exibir(pesquisa, item) if item else [],
            "form": formulario,
            "resumo": resumo_itens_ouro(pesquisa),
            "restantes": candidatos.count(),
            "sem_roteiro": not perguntas,
        })

    def view_previa(self, request, pk):
        """Mostra um item exatamente como o avaliador o verá, com o diagnóstico
        dos campos ao lado. É a forma de validar a interface definida sem abrir
        a coleta nem entrar como avaliador."""
        pesquisa = _pesquisa_gerenciavel_ou_404(request, pk)
        itens = Item.objects.filter(populacao__pesquisa=pesquisa)
        item_id = request.GET.get("item")
        item = itens.filter(pk=item_id).first() if item_id else itens.order_by("?").first()
        return render(request, "admin/avaliacoes/previa.html", {
            **self.admin_site.each_context(request),
            "title": f"Prévia — {pesquisa.nome}",
            "pesquisa": pesquisa,
            "item": item,
            "campos": campos_para_exibir(pesquisa, item) if item else [],
            "perguntas": pesquisa.perguntas.all(),
            "rotulos": pesquisa.rotulos.all(),
            "diagnostico": diagnosticar_exibicao(pesquisa),
            "total_itens": itens.count(),
        })

    def view_definicao(self, request):
        """Cria uma pesquisa inteira a partir do mesmo JSON aceito pela linha de
        comando — útil para replicar um desenho já validado."""
        from .servicos import criar_pesquisa_de_definicao

        formulario = DefinicaoPesquisaForm(request.POST or None)
        if request.method == "POST" and formulario.is_valid():
            try:
                pesquisa = criar_pesquisa_de_definicao(
                    formulario.cleaned_data["definicao"], dono=request.user)
            except ValueError as erro:
                messages.error(request, str(erro))
            else:
                messages.success(
                    request,
                    f"Pesquisa '{pesquisa.nome}' criada. Os códigos das populações foram "
                    f"sorteados e não são exibidos.")
                return redirect("admin:avaliacoes_pesquisa_change", pesquisa.pk)
        return render(request, "admin/avaliacoes/definicao.html", {
            **self.admin_site.each_context(request),
            "title": "Nova pesquisa a partir de definição JSON",
            "form": formulario,
        })

    def view_avaliadores(self, request, pk):
        pesquisa = _pesquisa_gerenciavel_ou_404(request, pk)
        formulario = CriarAvaliadoresForm(request.POST or None)
        senhas = []
        if request.method == "POST" and formulario.is_valid():
            Usuario = get_user_model()
            for nome in formulario.nomes():
                usuario, criado = Usuario.objects.get_or_create(username=nome)
                if criado:
                    senha = secrets.token_urlsafe(9)
                    usuario.set_password(senha)
                    usuario.save()
                    senhas.append((nome, senha))
                Participacao.objects.get_or_create(
                    pesquisa=pesquisa, avaliador=usuario,
                    defaults={"e_especialista": formulario.cleaned_data["e_especialista"]},
                )
            messages.success(request, f"{len(formulario.nomes())} avaliador(es) incluído(s).")
        return render(request, "admin/avaliacoes/avaliadores.html", {
            **self.admin_site.each_context(request),
            "title": f"Avaliadores — {pesquisa.nome}",
            "pesquisa": pesquisa,
            "form": formulario,
            "senhas": senhas,
            "participacoes": pesquisa.participacoes.select_related("avaliador"),
        })

    def view_visualizadores(self, request, pk):
        """Concede acesso só-leitura (análise, auditoria, exportações) a uma
        pesquisa — sem `is_staff`, sem gestão, nunca desbloqueio.

        Espelha `view_avaliadores`: contas novas ganham senha aleatória
        mostrada uma única vez; contas existentes só recebem a concessão.
        """
        pesquisa = _pesquisa_gerenciavel_ou_404(request, pk)

        if request.method == "POST" and request.POST.get("acao") == "remover":
            usuario = get_object_or_404(get_user_model(), pk=request.POST.get("usuario"))
            remover_visualizador(pesquisa, usuario, request.user)
            messages.info(request, f"'{usuario}' deixou de visualizar esta pesquisa.")
            return redirect("admin:avaliacoes_pesquisa_visualizadores", pk)

        formulario = CriarVisualizadoresForm(request.POST or None)
        senhas = []
        if request.method == "POST" and formulario.is_valid():
            Usuario = get_user_model()
            for nome in formulario.nomes():
                usuario, criado = Usuario.objects.get_or_create(username=nome)
                if criado:
                    senha = secrets.token_urlsafe(9)
                    usuario.set_password(senha)
                    usuario.save()
                    senhas.append((nome, senha))
                registrar_visualizador(pesquisa, usuario, request.user)
            messages.success(request, f"{len(formulario.nomes())} visualizador(es) concedido(s).")
        return render(request, "admin/avaliacoes/visualizadores.html", {
            **self.admin_site.each_context(request),
            "title": f"Visualizadores — {pesquisa.nome}",
            "pesquisa": pesquisa,
            "form": formulario,
            "senhas": senhas,
            "visualizadores": pesquisa.visualizadores.select_related("usuario"),
        })


@admin.register(Populacao)
class PopulacaoAdmin(RestritoAoDonoAdminMixin, admin.ModelAdmin):
    CAMINHO_DONO = "pesquisa__dono"
    list_display = ["nome", "pesquisa", "total_itens", "tamanho_total", "acoes"]
    list_filter = ["pesquisa"]

    @admin.display(description="itens importados")
    def total_itens(self, obj):
        return obj.itens.count()

    @admin.display(description="ações")
    def acoes(self, obj):
        return format_html(
            '<a class="button" href="{}">Importar itens</a>',
            reverse("admin:avaliacoes_populacao_importar", args=[obj.pk]),
        )

    def get_urls(self):
        return [
            path("<int:pk>/importar/", self.admin_site.admin_view(self.view_importar),
                 name="avaliacoes_populacao_importar"),
        ] + super().get_urls()

    def view_importar(self, request, pk):
        from .servicos import importar_registros

        populacao = get_object_or_404(Populacao.objects.select_related("pesquisa"), pk=pk)
        if not pode_gerenciar(request.user, populacao.pesquisa):
            raise Http404()
        formulario = ImportarItensForm(request.POST or None, request.FILES or None)
        if request.method == "POST" and formulario.is_valid():
            try:
                resumo = importar_registros(
                    populacao, formulario.registros(),
                    chave_externa=formulario.cleaned_data["chave_externa"] or None,
                    chave_equivalencia=formulario.cleaned_data["chave_equivalencia"] or None,
                    campo_gabarito=formulario.cleaned_data["campo_gabarito"] or None,
                    campo_explicacao=formulario.cleaned_data["campo_explicacao"] or None,
                    amostra=formulario.cleaned_data["amostra"] or 0,
                )
            except ValueError as erro:
                messages.error(request, str(erro))
            else:
                messages.success(
                    request,
                    f"{resumo['criados']} itens importados (universo de {resumo['universo']}; "
                    f"itens-ouro: {resumo['ouro']}).")
                if not formulario.cleaned_data["chave_equivalencia"] and \
                        populacao.pesquisa.populacoes.count() > 1:
                    messages.warning(
                        request,
                        "Sem campo de equivalência: se o mesmo objeto existe em mais de uma "
                        "população, um avaliador pode receber as duas versões.")
                return redirect("admin:avaliacoes_populacao_changelist")
        return render(request, "admin/avaliacoes/importar.html", {
            **self.admin_site.each_context(request),
            "title": f"Importar itens — {populacao.nome}",
            "populacao": populacao,
            "form": formulario,
        })


class ExclusaoAuditadaMixin:
    """Registra exclusões na cadeia de auditoria.

    Exclusão de avaliador e de item são editáveis direto na listagem
    (`list_editable`) e não passam por serviço algum, então `save_model` é o
    único ponto por onde dá para interceptá-las. O critério deveria ser fixado
    antes da coleta; registrar *quando* cada exclusão foi decidida é o que
    permite conferir depois se ela veio antes ou depois de ver os resultados.
    """

    campo_exclusao = None
    campo_motivo = "motivo_exclusao"

    def pesquisa_do_objeto(self, obj):
        raise NotImplementedError

    def save_model(self, request, obj, form, change):
        anterior = None
        if change and obj.pk:
            anterior = type(obj).objects.filter(pk=obj.pk).values_list(
                self.campo_exclusao, flat=True).first()
        super().save_model(request, obj, form, change)

        atual = getattr(obj, self.campo_exclusao)
        if anterior is not None and bool(anterior) == bool(atual):
            return
        from . import auditoria

        pesquisa = self.pesquisa_do_objeto(obj)
        if pesquisa is None:
            return
        auditoria.registrar(pesquisa, "exclusao_alterada", {
            "alvo": type(obj).__name__.lower(),
            "id": obj.pk,
            "identificacao": str(obj),
            "excluido": bool(atual),
            "motivo": getattr(obj, self.campo_motivo, ""),
            "desbloqueada": pesquisa.desbloqueada_em is not None,
        }, request.user)


@admin.register(Item)
class ItemAdmin(RestritoAoDonoAdminMixin, ExclusaoAuditadaMixin, admin.ModelAdmin):
    CAMINHO_DONO = "populacao__pesquisa__dono"
    campo_exclusao = "excluido"

    def pesquisa_do_objeto(self, obj):
        return obj.populacao.pesquisa

    list_display = ["chave_externa", "populacao", "e_ouro", "tem_explicacao",
                    "excluido", "motivo_exclusao", "acoes"]
    list_filter = ["populacao__pesquisa", "populacao", "e_ouro", "excluido"]
    list_editable = ["excluido", "motivo_exclusao"]
    search_fields = ["chave_externa", "chave_equivalencia"]

    @admin.display(boolean=True, description="explicação")
    def tem_explicacao(self, obj):
        return bool(obj.explicacao)

    @admin.display(description="ações")
    def acoes(self, obj):
        return format_html(
            '<a class="button" href="{}">{}</a>',
            reverse("admin:avaliacoes_item_gabarito", args=[obj.pk]),
            "Editar gabarito" if obj.e_ouro else "Tornar item-ouro",
        )

    def get_urls(self):
        return [
            path("<int:pk>/gabarito/", self.admin_site.admin_view(self.view_gabarito),
                 name="avaliacoes_item_gabarito"),
        ] + super().get_urls()

    def view_gabarito(self, request, pk):
        """Define o gabarito respondendo ao próprio roteiro, não editando JSON.

        Escrever `{"classe_correta": {"minimo": 4}}` à mão é onde se erra o
        código da pergunta ou o formato da faixa — e um item-ouro com gabarito
        errado calibra todos os avaliadores na direção errada.
        """
        item = get_object_or_404(Item.objects.select_related("populacao__pesquisa"), pk=pk)
        pesquisa = item.populacao.pesquisa
        if not pode_gerenciar(request.user, pesquisa):
            raise Http404()
        perguntas = list(pesquisa.perguntas.all())
        formulario = GabaritoForm(request.POST or None, perguntas=perguntas, item=item)
        if request.method == "POST" and formulario.is_valid():
            item.gabarito = formulario.gabarito()
            item.explicacao = formulario.cleaned_data["explicacao"]
            item.e_ouro = bool(item.gabarito)
            item.save(update_fields=["gabarito", "explicacao", "e_ouro"])
            _auditar_gabarito(request, pesquisa, item,
                              "definido" if item.gabarito else "removido")
            messages.success(
                request,
                f"Gabarito salvo com {len(item.gabarito)} pergunta(s)." if item.gabarito
                else "Gabarito vazio — o item deixou de ser item-ouro.")
            return redirect("admin:avaliacoes_item_changelist")
        return render(request, "admin/avaliacoes/gabarito.html", {
            **self.admin_site.each_context(request),
            "title": f"Gabarito — {item.chave_externa}",
            "item": item, "pesquisa": pesquisa, "form": formulario,
            "campos": campos_para_exibir(pesquisa, item),
        })


@admin.register(ChecagemCegamento)
class ChecagemCegamentoAdmin(RestritoAoDonoAdminMixin, admin.ModelAdmin):
    CAMINHO_DONO = "participacao__pesquisa__dono"
    list_display = ["participacao", "percebeu", "confianca", "respondida_em"]
    list_filter = ["percebeu", "participacao__pesquisa"]
    readonly_fields = ["participacao", "percebeu", "descricao", "confianca", "respondida_em"]


@admin.register(Participacao)
class ParticipacaoAdmin(RestritoAoDonoAdminMixin, ExclusaoAuditadaMixin, admin.ModelAdmin):
    CAMINHO_DONO = "pesquisa__dono"
    campo_exclusao = "excluida"

    def pesquisa_do_objeto(self, obj):
        return obj.pesquisa

    list_display = ["avaliador", "pesquisa", "ativa", "e_especialista", "excluida",
                    "consentiu", "progresso_texto"]
    list_filter = ["pesquisa", "ativa", "e_especialista", "excluida"]
    list_editable = ["excluida"]

    @admin.display(boolean=True, description="consentiu")
    def consentiu(self, obj):
        return obj.consentimento_em is not None

    @admin.display(description="progresso")
    def progresso_texto(self, obj):
        feitas, total = obj.progresso()
        return f"{feitas}/{total}"


@admin.register(Atribuicao)
class AtribuicaoAdmin(RestritoAoDonoAdminMixin, admin.ModelAdmin):
    CAMINHO_DONO = "participacao__pesquisa__dono"
    list_display = ["participacao", "ordem", "item", "tipo"]
    list_filter = ["tipo", "participacao__pesquisa"]


@admin.register(Resposta)
class RespostaAdmin(RestritoAoDonoAdminMixin, admin.ModelAdmin):
    CAMINHO_DONO = "atribuicao__participacao__pesquisa__dono"
    list_display = ["atribuicao", "enviada_em", "segundos_gastos"]
    list_filter = ["atribuicao__participacao__pesquisa"]


@admin.register(RascunhoPesquisa)
class RascunhoPesquisaAdmin(admin.ModelAdmin):
    """Rascunhos existem para serem retomados pelo assistente; a edição direta
    aqui serve só para inspecionar ou descartar."""

    list_display = ["nome", "etapa", "total_registros", "pesquisa", "atualizada_em"]
    list_filter = ["etapa"]
    readonly_fields = ["definicao", "pesquisa", "criada_em", "atualizada_em"]

    def get_queryset(self, request):
        # Rascunho tem dono próprio (`criado_por`), não passa por `Pesquisa`
        # — ainda não virou uma. Órfão (criado antes deste controle) fica
        # visível a qualquer pesquisador, mesma regra do resto do app.
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(Q(criado_por=request.user) | Q(criado_por__isnull=True))


@admin.register(Pergunta)
class PerguntaAdmin(RestritoAoDonoAdminMixin, admin.ModelAdmin):
    CAMINHO_DONO = "pesquisa__dono"
    list_display = ["texto", "pesquisa", "tipo", "codigo"]
    list_filter = ["pesquisa", "tipo"]


@admin.register(Rotulo)
class RotuloAdmin(RestritoAoDonoAdminMixin, admin.ModelAdmin):
    CAMINHO_DONO = "pesquisa__dono"
    list_display = ["nome", "pesquisa", "gravidade", "codigo"]
    list_filter = ["pesquisa", "gravidade"]


@admin.register(RespostaPergunta)
class RespostaPerguntaAdmin(RestritoAoDonoAdminMixin, admin.ModelAdmin):
    CAMINHO_DONO = "resposta__atribuicao__participacao__pesquisa__dono"
    list_display = ["resposta", "pergunta", "valor"]
    list_filter = ["pergunta__pesquisa"]


@admin.register(RespostaRotulo)
class RespostaRotuloAdmin(RestritoAoDonoAdminMixin, admin.ModelAdmin):
    CAMINHO_DONO = "resposta__atribuicao__participacao__pesquisa__dono"
    list_display = ["resposta", "rotulo"]
    list_filter = ["rotulo__pesquisa"]
admin.site.site_header = "Plataforma de validação por especialistas"
admin.site.site_title = "Validação"
admin.site.index_title = "Gestão de pesquisas"
