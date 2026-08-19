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
from django.db.models import Count
from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.text import slugify

from . import assistente
from .amostragem import sortear
from .forms import CriarAvaliadoresForm, DefinicaoPesquisaForm, GabaritoForm, ImportarItensForm
from .servicos import campos_para_exibir, diagnosticar_exibicao, resumo_itens_ouro
from .models import (
    Atribuicao, Item, Participacao, Pergunta, Pesquisa, Populacao,
    RascunhoPesquisa, Resposta, RespostaPergunta, RespostaRotulo, Rotulo,
)


class PopulacaoInline(admin.TabularInline):
    model = Populacao
    extra = 0
    # Sem `codigo`: ele é sorteado na criação e não deve circular pela gestão.
    fields = ["nome", "tamanho_total", "descricao"]


class PerguntaInline(admin.TabularInline):
    model = Pergunta
    extra = 0


class RotuloInline(admin.TabularInline):
    model = Rotulo
    extra = 0


class ParticipacaoInline(admin.TabularInline):
    model = Participacao
    extra = 0
    fields = ["avaliador", "ativa", "e_especialista", "excluida", "motivo_exclusao"]
    autocomplete_fields = ["avaliador"]


@admin.register(Pesquisa)
class PesquisaAdmin(admin.ModelAdmin):
    list_display = ["nome", "estado", "cega_dupla", "modo_treino", "total_itens", "avaliadores", "acoes"]
    change_list_template = "admin/avaliacoes/lista_pesquisas.html"
    list_filter = ["estado", "cega_dupla", "modo_treino"]
    prepopulated_fields = {"slug": ("nome",)}
    inlines = [PopulacaoInline, PerguntaInline, RotuloInline, ParticipacaoInline]
    actions = ["acao_sortear", "acao_abrir", "acao_encerrar"]
    fieldsets = [
        (None, {"fields": ["nome", "slug", "descricao", "instrucoes", "estado"]}),
        ("Exibição dos itens", {"fields": ["campos_exibicao"]}),
        ("Sorteio e controles de viés", {
            "fields": ["itens_por_avaliador", "fracao_sobreposicao", "fracao_reteste",
                       "itens_ouro_por_avaliador", "semente"],
        }),
        ("Cegamento", {"fields": ["cega_dupla", "conclusoes_cegas", "desbloqueada_em"]}),
        ("Encadeamento", {"fields": ["modo_treino", "treino", "requer"]}),
    ]
    readonly_fields = ["desbloqueada_em"]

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

    @admin.action(description="Sortear filas dos avaliadores")
    def acao_sortear(self, request, queryset):
        for pesquisa in queryset:
            if not pesquisa.participacoes.filter(ativa=True).exists():
                self.message_user(
                    request, f"'{pesquisa.nome}': nenhum avaliador ativo.", messages.WARNING)
                continue
            criadas = sortear(pesquisa)
            self.message_user(
                request,
                f"'{pesquisa.nome}': {criadas} atribuições criadas (semente {pesquisa.semente}). "
                f"Quem já tinha fila não foi alterado.",
                messages.SUCCESS if criadas else messages.WARNING,
            )

    @admin.action(description="Abrir coleta")
    def acao_abrir(self, request, queryset):
        for pesquisa in queryset:
            if not Atribuicao.objects.filter(participacao__pesquisa=pesquisa).exists():
                self.message_user(
                    request,
                    f"'{pesquisa.nome}': sorteie as filas antes de abrir.", messages.ERROR)
                continue
            faltam_ouro = (
                pesquisa.itens_ouro_por_avaliador
                and not Item.objects.filter(populacao__pesquisa=pesquisa, e_ouro=True).exists()
            )
            if faltam_ouro:
                self.message_user(
                    request,
                    f"'{pesquisa.nome}': aberta, mas SEM itens-ouro — não haverá controle de "
                    f"atenção dos avaliadores.", messages.WARNING)
            pesquisa.estado = Pesquisa.Estado.COLETA
            pesquisa.save(update_fields=["estado"])
            self.message_user(request, f"'{pesquisa.nome}' aberta para coleta.", messages.SUCCESS)

    @admin.action(description="Encerrar coleta")
    def acao_encerrar(self, request, queryset):
        atualizadas = queryset.update(estado=Pesquisa.Estado.ENCERRADA)
        self.message_user(request, f"{atualizadas} pesquisa(s) encerrada(s).", messages.SUCCESS)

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
        pesquisa = get_object_or_404(Pesquisa, pk=pk)
        populacoes = list(pesquisa.populacoes.annotate(n=Count("itens")))
        n_itens = sum(p.n for p in populacoes)
        n_ouro = Item.objects.filter(populacao__pesquisa=pesquisa, e_ouro=True).count()
        n_avaliadores = pesquisa.participacoes.filter(ativa=True).count()
        n_atribuicoes = Atribuicao.objects.filter(participacao__pesquisa=pesquisa).count()
        diagnostico = diagnosticar_exibicao(pesquisa)
        campos_mortos = [c for c in diagnostico["campos"] if c["presentes"] == 0]

        verificacoes = [
            ("Roteiro definido", pesquisa.perguntas.exists(),
             "Adicione ao menos uma pergunta.", True),
            ("Populações com itens", bool(populacoes) and all(p.n for p in populacoes),
             "Importe itens em todas as populações.", True),
            ("Campos de exibição resolvem", not diagnostico["sem_campos"] and not campos_mortos,
             "Há campos que não aparecem em item algum — confira na prévia.", True),
            ("Itens-ouro cadastrados",
             n_ouro > 0 or pesquisa.itens_ouro_por_avaliador == 0,
             "Sem itens-ouro não há controle de atenção dos avaliadores.", True),
            ("Avaliadores incluídos", n_avaliadores > 0,
             "Inclua avaliadores antes de sortear.", True),
            ("Filas sorteadas", n_atribuicoes > 0,
             "Sorteie as filas antes de abrir a coleta.", True),
            ("Duas ou mais populações", len(populacoes) >= 2,
             "Com uma população não há comparação — válido apenas para calibração.",
             not pesquisa.modo_treino),
        ]
        return render(request, "admin/avaliacoes/painel.html", {
            **self.admin_site.each_context(request),
            "title": f"Painel — {pesquisa.nome}",
            "pesquisa": pesquisa,
            "populacoes": populacoes,
            "n_itens": n_itens, "n_ouro": n_ouro,
            "n_avaliadores": n_avaliadores, "n_atribuicoes": n_atribuicoes,
            "diagnostico": diagnostico,
            "verificacoes": [v for v in verificacoes if v[3]],
            "pronta": all(ok for _, ok, _, aplicavel in verificacoes if aplicavel),
        })

    def view_itens_ouro(self, request, pk):
        """Sessão guiada de curadoria dos itens-ouro.

        Um item por vez, renderizado como o avaliador o verá, com o roteiro
        servindo de gabarito. A alternativa — caçar itens na listagem e editar
        JSON — é onde se erra o código da pergunta ou o formato da faixa, e um
        gabarito errado calibra todos os avaliadores na direção errada.
        """
        pesquisa = get_object_or_404(Pesquisa, pk=pk)
        perguntas = list(pesquisa.perguntas.all())
        candidatos = Item.objects.filter(populacao__pesquisa=pesquisa, e_ouro=False)

        if request.method == "POST" and request.POST.get("acao") == "remover":
            alvo = get_object_or_404(Item, pk=request.POST.get("item"),
                                     populacao__pesquisa=pesquisa)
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
        pesquisa = get_object_or_404(Pesquisa, pk=pk)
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
                pesquisa = criar_pesquisa_de_definicao(formulario.cleaned_data["definicao"])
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
        pesquisa = get_object_or_404(Pesquisa, pk=pk)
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


@admin.register(Populacao)
class PopulacaoAdmin(admin.ModelAdmin):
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

        populacao = get_object_or_404(Populacao, pk=pk)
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


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ["chave_externa", "populacao", "e_ouro", "tem_explicacao", "acoes"]
    list_filter = ["populacao__pesquisa", "populacao", "e_ouro"]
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
        perguntas = list(pesquisa.perguntas.all())
        formulario = GabaritoForm(request.POST or None, perguntas=perguntas, item=item)
        if request.method == "POST" and formulario.is_valid():
            item.gabarito = formulario.gabarito()
            item.explicacao = formulario.cleaned_data["explicacao"]
            item.e_ouro = bool(item.gabarito)
            item.save(update_fields=["gabarito", "explicacao", "e_ouro"])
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


@admin.register(Participacao)
class ParticipacaoAdmin(admin.ModelAdmin):
    list_display = ["avaliador", "pesquisa", "ativa", "e_especialista", "excluida", "progresso_texto"]
    list_filter = ["pesquisa", "ativa", "e_especialista", "excluida"]
    list_editable = ["excluida"]

    @admin.display(description="progresso")
    def progresso_texto(self, obj):
        feitas, total = obj.progresso()
        return f"{feitas}/{total}"


@admin.register(Atribuicao)
class AtribuicaoAdmin(admin.ModelAdmin):
    list_display = ["participacao", "ordem", "item", "tipo"]
    list_filter = ["tipo", "participacao__pesquisa"]


@admin.register(Resposta)
class RespostaAdmin(admin.ModelAdmin):
    list_display = ["atribuicao", "enviada_em", "segundos_gastos"]
    list_filter = ["atribuicao__participacao__pesquisa"]


@admin.register(RascunhoPesquisa)
class RascunhoPesquisaAdmin(admin.ModelAdmin):
    """Rascunhos existem para serem retomados pelo assistente; a edição direta
    aqui serve só para inspecionar ou descartar."""

    list_display = ["nome", "etapa", "total_registros", "pesquisa", "atualizada_em"]
    list_filter = ["etapa"]
    readonly_fields = ["definicao", "pesquisa", "criada_em", "atualizada_em"]


admin.site.register([Pergunta, Rotulo, RespostaPergunta, RespostaRotulo])
admin.site.site_header = "Plataforma de validação por especialistas"
admin.site.site_title = "Validação"
admin.site.index_title = "Gestão de pesquisas"
