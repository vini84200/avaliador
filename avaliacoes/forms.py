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
