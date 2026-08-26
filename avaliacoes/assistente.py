"""Assistente guiado: de arquivos de dados a uma pesquisa pronta.

Cinco etapas, cada uma decidindo o mínimo necessário para a seguinte:

1. **Dados** — envio de um arquivo por população (JSON, CSV ou Parquet)
2. **Exibição** — quais campos o avaliador vê, com que rótulo e formato
3. **Roteiro** — perguntas e rótulos de problema
4. **Parâmetros** — amostragem e controles de viés
5. **Revisão** — prévia da tela do avaliador e criação

O rascunho é persistido a cada etapa: montar um estudo é trabalho que se
interrompe e retoma, e perder tudo ao fechar a aba seria o comportamento
errado. Nada vira pesquisa antes da última etapa.
"""
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from .forms import (
    CampoExibicaoFormSet, EnvioDadosForm, ParametrosForm, PerguntaFormSet, RotuloFormSet,
)
from .leitura import inferir_esquema, ler_arquivo
from .models import RascunhoPesquisa, RascunhoPopulacao
from .servicos import campos_para_exibir, criar_pesquisa_de_definicao, importar_registros

ETAPAS = [
    ("dados", "Dados"),
    ("exibicao", "Exibição"),
    ("roteiro", "Roteiro"),
    ("parametros", "Parâmetros"),
    ("revisao", "Revisão"),
]

# Roteiros prontos: a maioria das comparações entre saídas de sistemas cai em
# um destes formatos, e partir de um modelo evita o erro mais comum — perguntas
# que misturam dois construtos ("está correto e completo?").
MODELOS_DE_ROTEIRO = {
    "qualidade": {
        "nome": "Qualidade e utilidade",
        "perguntas": [
            {"codigo": "correcao", "texto": "A saída está correta?", "tipo": "escala",
             "ajuda": "Julgue apenas pelo que está na tela, não por conhecimento prévio."},
            {"codigo": "utilidade", "texto": "A saída é útil para quem vai usá-la?", "tipo": "escala",
             "ajuda": "Um acerto trivial ajuda pouco; um erro plausível atrapalha mais que um óbvio."},
        ],
        "rotulos": [
            {"codigo": "invencao", "nome": "Informação inventada", "gravidade": 3},
            {"codigo": "incompleta", "nome": "Incompleta", "gravidade": 2},
            {"codigo": "irrelevante", "nome": "Fora do que foi pedido", "gravidade": 2},
        ],
    },
    "aceitacao": {
        "nome": "Aceitação binária com problemas",
        "perguntas": [
            {"codigo": "aceitavel", "texto": "Esta saída é aceitável?", "tipo": "binaria",
             "ajuda": "Aceitável = usaria sem correção."},
            {"codigo": "confianca", "texto": "Quão seguro você está desse julgamento?",
             "tipo": "escala", "ajuda": "Baixa confiança sinaliza item que precisa de segunda opinião."},
        ],
        "rotulos": [
            {"codigo": "erro_factual", "nome": "Erro factual", "gravidade": 3},
            {"codigo": "erro_forma", "nome": "Problema de forma", "gravidade": 1},
        ],
    },
    "vazio": {"nome": "Começar do zero", "perguntas": [], "rotulos": []},
}

ESCALA_PADRAO = {"minimo": 1, "maximo": 5,
                 "ancoras": {"1": "muito ruim", "3": "aceitável", "5": "muito bom"}}


def _rascunho_gerenciavel_ou_404(request, pk):
    """Busca o rascunho e barra quem não pode continuá-lo.

    404, não 403 — mesmo raciocínio de `_pesquisa_gerenciavel_ou_404` no admin:
    não revelar que o rascunho existe a quem não tem acesso a ele. Rascunho
    sem `criado_por` (anterior a este controle) fica acessível a qualquer
    pesquisador, como toda pesquisa órfã.
    """
    rascunho = get_object_or_404(RascunhoPesquisa, pk=pk)
    dono = rascunho.criado_por
    if not request.user.is_superuser and dono is not None and dono != request.user:
        raise Http404()
    return rascunho


def _contexto(rascunho, etapa_atual, **extra):
    return {
        "rascunho": rascunho,
        "etapas": [(chave, rotulo, chave == etapa_atual) for chave, rotulo in ETAPAS],
        "etapa_atual": etapa_atual,
        **extra,
    }


def iniciar(request, admin_site):
    """Etapa 1 — envio dos arquivos."""
    formulario = EnvioDadosForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and formulario.is_valid():
        arquivos = request.FILES.getlist("arquivos")
        if not arquivos:
            messages.error(request, "Envie ao menos um arquivo.")
        else:
            rascunho = RascunhoPesquisa.objects.create(
                nome=formulario.cleaned_data["nome"],
                criado_por=request.user if request.user.is_authenticated else None,
                etapa=RascunhoPesquisa.Etapa.EXIBICAO,
            )
            problemas = []
            for arquivo in arquivos:
                try:
                    registros, formato = ler_arquivo(arquivo.read(), arquivo.name)
                except ValueError as erro:
                    problemas.append(str(erro))
                    continue
                RascunhoPopulacao.objects.create(
                    rascunho=rascunho,
                    nome=arquivo.name.rsplit(".", 1)[0],
                    arquivo_original=arquivo.name,
                    formato=formato,
                    registros=registros,
                    total=len(registros),
                )
            for problema in problemas:
                messages.error(request, problema)
            if rascunho.populacoes.exists():
                # O esquema é propriedade dos dados, então é inferido assim que
                # eles chegam: o rascunho passa a se descrever sozinho, e a
                # etapa seguinte não precisa ser aberta para que ele exista.
                rascunho.definicao["campos_detectados"] = _detectar_campos(rascunho)
                rascunho.save(update_fields=["definicao"])
                return redirect("admin:avaliacoes_assistente_exibicao", rascunho.pk)
            rascunho.delete()

    return render(request, "admin/avaliacoes/assistente/dados.html", {
        **admin_site.each_context(request),
        "title": "Nova pesquisa — assistente",
        **_contexto(None, "dados"),
        "form": formulario,
        "rascunhos": RascunhoPesquisa.objects.exclude(
            etapa=RascunhoPesquisa.Etapa.CONCLUIDO)[:10],
    })


def _detectar_campos(rascunho):
    """Une os campos de todas as populações.

    Uma população pode ter atributo que a outra não tem; omitir isso esconderia
    justamente uma diferença entre elas.
    """
    vistos, campos = set(), []
    for populacao in rascunho.populacoes.all():
        for campo in inferir_esquema(populacao.registros):
            if campo["chave"] not in vistos:
                vistos.add(campo["chave"])
                campos.append(campo)
    return campos


def exibicao(request, pk, admin_site):
    """Etapa 2 — o que o avaliador vê."""
    rascunho = _rascunho_gerenciavel_ou_404(request, pk)
    primeira = rascunho.populacoes.first()
    campos_sugeridos = rascunho.definicao.get("campos_detectados")
    if not campos_sugeridos:
        campos_sugeridos = _detectar_campos(rascunho)
        rascunho.definicao["campos_detectados"] = campos_sugeridos
        rascunho.save(update_fields=["definicao"])

    inicial = [
        {"chave": c["chave"], "exibir": c["exibir"], "rotulo": c["rotulo"],
         "tipo": c["tipo"], "ordem": i}
        for i, c in enumerate(campos_sugeridos)
    ]
    formset = CampoExibicaoFormSet(request.POST or None, initial=inicial)
    if request.method == "POST" and formset.is_valid():
        escolhidos = [
            {"chave": f.cleaned_data["chave"],
             "rotulo": f.cleaned_data["rotulo"] or f.cleaned_data["chave"],
             "tipo": f.cleaned_data["tipo"],
             "_ordem": f.cleaned_data.get("ordem") if f.cleaned_data.get("ordem") is not None else 999}
            for f in formset if f.cleaned_data.get("exibir")
        ]
        escolhidos.sort(key=lambda c: c.pop("_ordem"))
        if not escolhidos:
            messages.error(request, "Escolha ao menos um campo — a tela do avaliador ficaria vazia.")
        else:
            rascunho.definicao["campos_exibicao"] = escolhidos
            rascunho.etapa = RascunhoPesquisa.Etapa.ROTEIRO
            rascunho.save(update_fields=["definicao", "etapa"])
            return redirect("admin:avaliacoes_assistente_roteiro", rascunho.pk)

    return render(request, "admin/avaliacoes/assistente/exibicao.html", {
        **admin_site.each_context(request),
        "title": f"{rascunho.nome} — campos exibidos",
        **_contexto(rascunho, "exibicao"),
        "formset": formset,
        "detectados": {c["chave"]: c for c in campos_sugeridos},
        "exemplo": primeira.registros[0] if primeira and primeira.registros else {},
    })


def roteiro(request, pk, admin_site):
    """Etapa 3 — perguntas e rótulos de problema."""
    rascunho = _rascunho_gerenciavel_ou_404(request, pk)

    if request.method == "POST" and request.POST.get("modelo"):
        modelo = MODELOS_DE_ROTEIRO.get(request.POST["modelo"])
        if modelo:
            rascunho.definicao["perguntas"] = [dict(p) for p in modelo["perguntas"]]
            rascunho.definicao["rotulos"] = [dict(r) for r in modelo["rotulos"]]
            rascunho.save(update_fields=["definicao"])
            messages.info(request, f"Roteiro '{modelo['nome']}' carregado — ajuste como quiser.")
        return redirect("admin:avaliacoes_assistente_roteiro", rascunho.pk)

    perguntas = rascunho.definicao.get("perguntas") or []
    rotulos = rascunho.definicao.get("rotulos") or []
    formset_perguntas = PerguntaFormSet(
        request.POST or None, prefix="perg",
        initial=[{k: p.get(k, "") for k in ("codigo", "texto", "tipo", "ajuda")} for p in perguntas],
    )
    formset_rotulos = RotuloFormSet(
        request.POST or None, prefix="rot",
        initial=[{"codigo": r.get("codigo", ""), "nome": r.get("nome", ""),
                  "gravidade": str(r.get("gravidade", 2))} for r in rotulos],
    )

    if request.method == "POST" and formset_perguntas.is_valid() and formset_rotulos.is_valid():
        novas = [
            {"codigo": f.cleaned_data["codigo"], "texto": f.cleaned_data["texto"],
             "tipo": f.cleaned_data["tipo"] or "escala", "ajuda": f.cleaned_data["ajuda"],
             **({"opcoes": ESCALA_PADRAO} if (f.cleaned_data["tipo"] or "escala") == "escala" else {})}
            for f in formset_perguntas if f.cleaned_data.get("texto")
        ]
        if not novas:
            messages.error(request, "Defina ao menos uma pergunta.")
        elif len({p["codigo"] for p in novas}) != len(novas):
            messages.error(request, "Há códigos de pergunta repetidos.")
        else:
            rascunho.definicao["perguntas"] = novas
            rascunho.definicao["rotulos"] = [
                {"codigo": f.cleaned_data["codigo"], "nome": f.cleaned_data["nome"],
                 "gravidade": int(f.cleaned_data["gravidade"] or 2)}
                for f in formset_rotulos if f.cleaned_data.get("nome")
            ]
            rascunho.etapa = RascunhoPesquisa.Etapa.PARAMETROS
            rascunho.save(update_fields=["definicao", "etapa"])
            return redirect("admin:avaliacoes_assistente_parametros", rascunho.pk)

    return render(request, "admin/avaliacoes/assistente/roteiro.html", {
        **admin_site.each_context(request),
        "title": f"{rascunho.nome} — roteiro",
        **_contexto(rascunho, "roteiro"),
        "formset_perguntas": formset_perguntas,
        "formset_rotulos": formset_rotulos,
        "modelos": [(chave, m["nome"]) for chave, m in MODELOS_DE_ROTEIRO.items()],
    })


def parametros(request, pk, admin_site):
    """Etapa 4 — amostragem e controles de viés."""
    rascunho = _rascunho_gerenciavel_ou_404(request, pk)
    guardados = rascunho.definicao.get("parametros") or {}
    formulario = ParametrosForm(request.POST or None, initial=guardados or None)
    if request.method == "POST" and formulario.is_valid():
        rascunho.definicao["parametros"] = formulario.cleaned_data
        rascunho.etapa = RascunhoPesquisa.Etapa.REVISAO
        rascunho.save(update_fields=["definicao", "etapa"])
        return redirect("admin:avaliacoes_assistente_revisao", rascunho.pk)

    chaves = sorted({
        c["chave"] for c in (rascunho.definicao.get("campos_detectados") or [])
    })

    # O poder é calculado no navegador, a cada tecla: o dimensionamento só vira
    # decisão se o efeito de mudar um número aparecer na hora. O servidor só
    # informa quantas populações há.
    n_populacoes = rascunho.populacoes.count() or 1

    return render(request, "admin/avaliacoes/assistente/parametros.html", {
        **admin_site.each_context(request),
        "title": f"{rascunho.nome} — parâmetros",
        **_contexto(rascunho, "parametros"),
        "form": formulario,
        "chaves": chaves,
        "n_populacoes": n_populacoes,
    })


def revisao(request, pk, admin_site):
    """Etapa 5 — prévia e criação."""
    rascunho = _rascunho_gerenciavel_ou_404(request, pk)
    parametros_salvos = rascunho.definicao.get("parametros") or {}

    if request.method == "POST":
        try:
            pesquisa = _materializar(rascunho, request.user)
        except ValueError as erro:
            messages.error(request, str(erro))
        else:
            messages.success(
                request,
                f"Pesquisa '{pesquisa.nome}' criada com {sum(p.itens.count() for p in pesquisa.populacoes.all())} "
                f"itens. Próximo passo: cadastrar itens-ouro e incluir avaliadores.")
            return redirect("admin:avaliacoes_pesquisa_painel", pesquisa.pk)

    # Prévia com um item real, montada sem gravar nada.
    primeira = rascunho.populacoes.first()
    exemplo = primeira.registros[0] if primeira and primeira.registros else {}
    falso = type("ItemFalso", (), {"dados": exemplo})()
    pesquisa_falsa = type("PesquisaFalsa", (), {
        "campos_exibicao": rascunho.definicao.get("campos_exibicao", [])})()

    return render(request, "admin/avaliacoes/assistente/revisao.html", {
        **admin_site.each_context(request),
        "title": f"{rascunho.nome} — revisão",
        **_contexto(rascunho, "revisao"),
        "campos": campos_para_exibir(pesquisa_falsa, falso),
        "perguntas": rascunho.definicao.get("perguntas") or [],
        "rotulos": rascunho.definicao.get("rotulos") or [],
        "parametros": parametros_salvos,
        "populacoes": rascunho.populacoes.all(),
    })


def _materializar(rascunho, usuario=None):
    """Cria a pesquisa de verdade e importa os itens.

    O dono vem do usuário logado nesta etapa, e cai para `rascunho.criado_por`
    quando não informado — quem começou o rascunho é o dono natural se ninguém
    mais específico for passado.
    """
    parametros_salvos = rascunho.definicao.get("parametros") or {}
    definicao = {
        "nome": rascunho.nome,
        "instrucoes": parametros_salvos.get("instrucoes", ""),
        "campos_exibicao": rascunho.definicao.get("campos_exibicao", []),
        "perguntas": rascunho.definicao.get("perguntas", []),
        "rotulos": rascunho.definicao.get("rotulos", []),
        "populacoes": [
            {"nome": p.nome, "tamanho_total": p.total} for p in rascunho.populacoes.all()
        ],
        **{c: parametros_salvos[c] for c in (
            "itens_por_avaliador", "fracao_sobreposicao", "fracao_reteste",
            "itens_ouro_por_avaliador", "semente", "cega_dupla",
            "termo_consentimento", "checagem_cegamento") if c in parametros_salvos},
    }
    pesquisa = criar_pesquisa_de_definicao(definicao, dono=usuario or rascunho.criado_por)

    por_nome = {p.nome: p for p in pesquisa.populacoes.all()}
    for origem in rascunho.populacoes.all():
        importar_registros(
            por_nome[origem.nome], origem.registros,
            chave_externa=parametros_salvos.get("chave_externa") or None,
            chave_equivalencia=parametros_salvos.get("chave_equivalencia") or None,
            amostra=parametros_salvos.get("amostra") or 0,
        )

    rascunho.pesquisa = pesquisa
    rascunho.etapa = RascunhoPesquisa.Etapa.CONCLUIDO
    # Os registros já viraram itens; mantê-los duplicaria os dados no banco.
    rascunho.populacoes.update(registros=[])
    rascunho.save(update_fields=["pesquisa", "etapa"])
    return pesquisa
