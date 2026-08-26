"""Formulários da área de gestão (admin), para que o pesquisador conduza o
estudo inteiro pela interface, sem linha de comando."""
import csv
import io
import json

from django import forms


class ImportarItensForm(forms.Form):
    arquivo = forms.FileField(
        label="Arquivo",
        help_text="JSON (lista de objetos, ou {\"itens\": [...]}) ou CSV com cabeçalho.",
    )
    chave_externa = forms.CharField(
        required=False, label="Campo identificador",
        help_text="Campo do registro que identifica o item na fonte. Vazio: usa a posição.",
    )
    chave_equivalencia = forms.CharField(
        required=False, label="Campo de equivalência",
        help_text="Campo que identifica o MESMO objeto em populações diferentes. Sem ele, um "
                  "avaliador pode receber as duas versões e ancorar o segundo julgamento no primeiro.",
    )
    campo_gabarito = forms.CharField(
        required=False, label="Campo do gabarito",
        help_text="Se informado, itens com esse campo preenchido viram itens-ouro.",
    )
    campo_explicacao = forms.CharField(
        required=False, label="Campo da explicação",
        help_text="Justificativa do gabarito, exibida em sessões de calibração.",
    )
    amostra = forms.IntegerField(
        required=False, min_value=0, label="Amostra",
        help_text="Quantos itens sortear do arquivo. Vazio ou 0 importa tudo.",
    )

    def registros(self):
        """Lê o arquivo enviado e devolve a lista de registros."""
        arquivo = self.cleaned_data["arquivo"]
        bruto = arquivo.read()
        try:
            texto = bruto.decode("utf-8")
        except UnicodeDecodeError:
            raise forms.ValidationError("Arquivo não está em UTF-8.")

        if arquivo.name.lower().endswith(".csv"):
            return list(csv.DictReader(io.StringIO(texto)))
        try:
            dados = json.loads(texto)
        except json.JSONDecodeError as erro:
            raise forms.ValidationError(f"JSON inválido: {erro}")
        if isinstance(dados, dict):
            dados = dados.get("itens") or dados.get("items") or []
        if not isinstance(dados, list):
            raise forms.ValidationError('O JSON precisa ser uma lista, ou {"itens": [...]}.')
        return dados


class CriarAvaliadoresForm(forms.Form):
    usuarios = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 6}),
        label="Nomes de usuário",
        help_text="Um por linha. Contas existentes são apenas incluídas na pesquisa, "
                  "sem alteração de senha.",
    )
    e_especialista = forms.BooleanField(
        required=False, initial=True, label="São especialistas",
        help_text="A marcação precisa ser feita agora, antes da coleta — revê-la depois, "
                  "à luz dos resultados, seria viés de seleção.",
    )

    def nomes(self):
        return [n.strip() for n in self.cleaned_data["usuarios"].splitlines() if n.strip()]


class CriarVisualizadoresForm(forms.Form):
    usuarios = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 6}),
        label="Nomes de usuário",
        help_text="Um por linha. Contas existentes são apenas concedidas, sem alteração de "
                  "senha. Não precisam ser avaliadores nem pesquisadores — é acesso só-leitura "
                  "à análise, auditoria e exportações desta pesquisa, nada mais.",
    )

    def nomes(self):
        return [n.strip() for n in self.cleaned_data["usuarios"].splitlines() if n.strip()]


class DefinicaoPesquisaForm(forms.Form):
    definicao = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 22, "style": "font-family:monospace"}),
        label="Definição em JSON",
        help_text="Mesmo formato do comando criar_pesquisa. Ver MANUAL.md, seção 4.",
    )

    def clean_definicao(self):
        try:
            config = json.loads(self.cleaned_data["definicao"])
        except json.JSONDecodeError as erro:
            raise forms.ValidationError(f"JSON inválido: {erro}")
        if not config.get("nome"):
            raise forms.ValidationError('A definição precisa de "nome".')
        if not config.get("perguntas"):
            raise forms.ValidationError('A definição precisa de ao menos uma pergunta.')
        if not config.get("populacoes"):
            raise forms.ValidationError('A definição precisa de ao menos uma população.')
        return config


class GabaritoForm(forms.Form):
    """Define o gabarito de um item-ouro respondendo ao próprio roteiro.

    Cada pergunta vira um campo opcional; as deixadas em branco não entram no
    gabarito, o que permite um item-ouro que cobra apenas parte do roteiro.
    Escalas aceitam faixa (mínimo e máximo), porque exigir valor exato mediria
    obediência em vez de competência.
    """

    explicacao = forms.CharField(
        required=False, widget=forms.Textarea(attrs={"rows": 4}),
        label="Por que este é o gabarito",
        help_text="Exibida ao avaliador em sessões de calibração. É o texto que de fato "
                  "alinha o critério — sem ele, a calibração só informa acerto e erro.",
    )

    def __init__(self, *args, perguntas=None, item=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.perguntas = perguntas or []
        gabarito = (item.gabarito if item else {}) or {}
        if item and not self.is_bound:
            self.fields["explicacao"].initial = item.explicacao

        for pergunta in self.perguntas:
            atual = gabarito.get(pergunta.codigo)
            if pergunta.tipo == "escala":
                minimo, maximo = pergunta.faixa()
                faixa = atual if isinstance(atual, dict) else {}
                self.fields[f"min_{pergunta.codigo}"] = forms.IntegerField(
                    required=False, min_value=minimo, max_value=maximo,
                    label=f"{pergunta.texto} — mínimo aceito",
                    initial=faixa.get("minimo", atual if isinstance(atual, int) else None),
                )
                self.fields[f"max_{pergunta.codigo}"] = forms.IntegerField(
                    required=False, min_value=minimo, max_value=maximo,
                    label=f"{pergunta.texto} — máximo aceito",
                    initial=faixa.get("maximo", atual if isinstance(atual, int) else None),
                )
            elif pergunta.tipo == "binaria":
                self.fields[f"val_{pergunta.codigo}"] = forms.ChoiceField(
                    required=False, label=pergunta.texto,
                    choices=[("", "— não cobrar —"), ("sim", "Sim"), ("nao", "Não")],
                    initial="sim" if atual is True else "nao" if atual is False else "",
                )
            elif pergunta.tipo == "categorica":
                self.fields[f"val_{pergunta.codigo}"] = forms.ChoiceField(
                    required=False, label=pergunta.texto,
                    choices=[("", "— não cobrar —")] + list(pergunta.escolhas()),
                    initial=atual or "",
                )
            # Texto e número livres não entram: não há resposta única a cobrar.

    def clean(self):
        limpos = super().clean()
        for pergunta in self.perguntas:
            if pergunta.tipo != "escala":
                continue
            minimo = limpos.get(f"min_{pergunta.codigo}")
            maximo = limpos.get(f"max_{pergunta.codigo}")
            if minimo is not None and maximo is not None and minimo > maximo:
                self.add_error(f"max_{pergunta.codigo}",
                               "O máximo não pode ser menor que o mínimo.")
        return limpos

    def gabarito(self):
        """Monta o dicionário de gabarito a partir do que foi preenchido."""
        saida = {}
        for pergunta in self.perguntas:
            if pergunta.tipo == "escala":
                minimo = self.cleaned_data.get(f"min_{pergunta.codigo}")
                maximo = self.cleaned_data.get(f"max_{pergunta.codigo}")
                if minimo is None and maximo is None:
                    continue
                faixa = {}
                if minimo is not None:
                    faixa["minimo"] = minimo
                if maximo is not None:
                    faixa["maximo"] = maximo
                saida[pergunta.codigo] = faixa
            elif pergunta.tipo in ("binaria", "categorica"):
                valor = self.cleaned_data.get(f"val_{pergunta.codigo}")
                if not valor:
                    continue
                saida[pergunta.codigo] = (
                    valor == "sim" if pergunta.tipo == "binaria" else valor
                )
        return saida


class EntradaMultiplosArquivos(forms.ClearableFileInput):
    allow_multiple_selected = True


class CampoMultiplosArquivos(forms.FileField):
    """O Django recusa `multiple` no widget padrão desde a 5.0, para evitar que
    um formulário aceite vários arquivos e valide só o último. O par
    widget + field acima trata a lista inteira."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", EntradaMultiplosArquivos())
        super().__init__(*args, **kwargs)

    def clean(self, dados, inicial=None):
        limpar = super().clean
        if isinstance(dados, (list, tuple)):
            return [limpar(d, inicial) for d in dados]
        return limpar(dados, inicial)


class EnvioDadosForm(forms.Form):
    """Primeira etapa: um arquivo por população."""

    nome = forms.CharField(label="Nome da pesquisa", max_length=200)
    arquivos = CampoMultiplosArquivos(
        label="Arquivos das populações",
        help_text="Um arquivo por população, em JSON, CSV ou Parquet. O nome do arquivo vira "
                  "o nome da população, e pode ser ajustado depois.",
    )


class CampoExibicaoForm(forms.Form):
    """Uma linha da etapa de exibição."""

    chave = forms.CharField(widget=forms.HiddenInput())
    exibir = forms.BooleanField(required=False)
    rotulo = forms.CharField(required=False)
    tipo = forms.ChoiceField(choices=[
        ("destaque", "Destaque"), ("texto", "Texto"), ("citacao", "Citação"),
        ("lista", "Lista"), ("codigo", "Código"), ("json", "JSON"), ("html", "HTML"),
    ])
    # Visível: a ordem de detecção não é a ordem em que faz sentido ler. Num
    # item de pergunta e resposta, por exemplo, a pergunta vem primeiro mesmo
    # que o arquivo traga a resposta antes.
    ordem = forms.IntegerField(required=False, widget=forms.NumberInput(
        attrs={"style": "width:4rem", "min": 0}))


CampoExibicaoFormSet = forms.formset_factory(CampoExibicaoForm, extra=0)


class PerguntaForm(forms.Form):
    codigo = forms.SlugField(required=False)
    texto = forms.CharField(required=False)
    tipo = forms.ChoiceField(required=False, choices=[
        ("escala", "Escala 1–5"), ("binaria", "Sim / Não"),
        ("numero", "Número"), ("texto", "Texto livre"),
    ])
    ajuda = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def clean(self):
        limpos = super().clean()
        if limpos.get("texto") and not limpos.get("codigo"):
            self.add_error("codigo", "Informe um código estável para usar na análise.")
        return limpos


PerguntaFormSet = forms.formset_factory(PerguntaForm, extra=1)


class RotuloForm(forms.Form):
    codigo = forms.SlugField(required=False)
    nome = forms.CharField(required=False)
    gravidade = forms.ChoiceField(required=False, initial="2", choices=[
        ("1", "leve"), ("2", "moderado"), ("3", "grave")])


RotuloFormSet = forms.formset_factory(RotuloForm, extra=1)


class ParametrosForm(forms.Form):
    instrucoes = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 5}), required=False,
        label="Instruções ao avaliador",
        help_text="Deve definir o critério de cada ponto das escalas — é o que impede que "
                  "avaliadores interpretem a mesma nota de formas diferentes.",
    )
    itens_por_avaliador = forms.IntegerField(min_value=1, initial=60)
    fracao_sobreposicao = forms.FloatField(
        min_value=0, max_value=1, initial=0.2, label="Fração de sobreposição",
        help_text="Itens entregues a mais de um avaliador. Sem sobreposição não há como medir "
                  "concordância entre juízes.")
    fracao_reteste = forms.FloatField(
        min_value=0, max_value=1, initial=0.1, label="Fração de reteste",
        help_text="Itens repetidos para o mesmo avaliador, medindo consistência interna.")
    itens_ouro_por_avaliador = forms.IntegerField(
        min_value=0, initial=5, label="Itens-ouro por fila",
        help_text="Cadastre os gabaritos depois, pelo painel. Sem eles não há controle de atenção.")
    semente = forms.IntegerField(initial=20260819, label="Semente do sorteio",
                                 help_text="Mantém a randomização reprodutível e auditável.")
    amostra = forms.IntegerField(
        required=False, min_value=0, label="Itens por população",
        help_text="Quantos sortear de cada arquivo. Vazio importa tudo.")
    cega_dupla = forms.BooleanField(required=False, initial=True, label="Análise cega")
    termo_consentimento = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 4}), required=False,
        label="Termo de consentimento",
        help_text="Exibido antes do primeiro item; a fila só abre depois do aceite, que fica "
                  "registrado com data. Vazio desliga a exigência — mas comitês de ética "
                  "costumam pedir esse registro.")
    checagem_cegamento = forms.BooleanField(
        required=False, initial=True, label="Perguntar sobre cegamento ao fim",
        help_text="Ao terminar a fila, o avaliador diz se percebeu agrupamentos entre os itens. "
                  "Cegamento se mede, não se presume.")
    avaliadores_previstos = forms.IntegerField(
        required=False, min_value=1, initial=4, label="Avaliadores previstos",
        help_text="Só para estimar o poder do desenho abaixo — não cria contas nem fica gravado "
                  "na pesquisa.")
    chave_equivalencia = forms.CharField(
        required=False, label="Campo de equivalência",
        help_text="Campo que identifica o MESMO objeto em populações diferentes. Impede que um "
                  "avaliador receba as duas versões e ancore o segundo julgamento no primeiro.")
    chave_externa = forms.CharField(
        required=False, label="Campo identificador",
        help_text="Campo que identifica o item na fonte, para rastrear de volta.")
