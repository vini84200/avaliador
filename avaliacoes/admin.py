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
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.text import slugify

from .amostragem import sortear
from .forms import CriarAvaliadoresForm, DefinicaoPesquisaForm, ImportarItensForm
from .models import (
    Atribuicao, Item, Participacao, Pergunta, Pesquisa, Populacao,
    Resposta, RespostaPergunta, RespostaRotulo, Rotulo,
)


class PopulacaoInline(admin.TabularInline):
    model = Populacao
    extra = 0
    fields = ["codigo", "nome", "tamanho_total", "descricao"]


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
            '<a class="button" href="{}">Avaliadores</a>&nbsp;'
            '<a class="button" href="{}">Análise</a>',
            reverse("admin:avaliacoes_pesquisa_avaliadores", args=[obj.pk]),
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
            path("nova-por-definicao/", self.admin_site.admin_view(self.view_definicao),
                 name="avaliacoes_pesquisa_definicao"),
            path("<int:pk>/avaliadores/", self.admin_site.admin_view(self.view_avaliadores),
                 name="avaliacoes_pesquisa_avaliadores"),
        ]
        return proprias + super().get_urls()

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
    list_display = ["codigo", "nome", "pesquisa", "total_itens", "tamanho_total", "acoes"]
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
    list_display = ["chave_externa", "populacao", "e_ouro", "tem_explicacao"]
    list_filter = ["populacao__pesquisa", "populacao", "e_ouro"]
    search_fields = ["chave_externa", "chave_equivalencia"]
    list_editable = ["e_ouro"]

    @admin.display(boolean=True, description="explicação")
    def tem_explicacao(self, obj):
        return bool(obj.explicacao)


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


admin.site.register([Pergunta, Rotulo, RespostaPergunta, RespostaRotulo])
admin.site.site_header = "Plataforma de validação por especialistas"
admin.site.site_title = "Validação"
admin.site.index_title = "Gestão de pesquisas"
