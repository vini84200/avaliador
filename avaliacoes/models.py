"""Modelo de dados da plataforma de validação por especialistas.

A estrutura é genérica de propósito: uma **pesquisa** compara **populações**
de **itens** semelhantes, avaliados por **avaliadores** segundo um roteiro
(perguntas em escala e rótulos de problema) definido na própria pesquisa. Nada
aqui conhece extração de ontologia — o conteúdo de cada item é um JSON livre, e
a pesquisa declara como exibi-lo.

Os controles de viés estão embutidos no modelo, não deixados a critério de quem
configura:

- **Duplo-cego.** O avaliador nunca vê de qual população veio o item (a origem
  só existe no vínculo `Item.populacao`, jamais renderizado). Quem analisa vê
  as populações por um código opaco até a pesquisa ser explicitamente aberta
  (`desbloqueada_em`), o que evita que a leitura dos resultados parciais seja
  contaminada por expectativa sobre qual sistema é qual.
- **Ordem aleatória e balanceada.** Cada avaliador recebe itens de todas as
  populações em proporções iguais, em ordem sorteada por uma semente guardada
  na pesquisa (reprodutível).
- **Sobreposição.** Uma fração dos itens vai para mais de um avaliador, o que
  permite medir concordância entre juízes.
- **Reteste.** Uma fração é repetida para o mesmo avaliador, mais adiante na
  fila, medindo consistência intra-avaliador.
- **Itens-ouro.** Itens com gabarito conhecido, misturados à fila, medem a
  atenção e a competência do avaliador — necessário quando parte do painel não
  é especialista.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone


class Pesquisa(models.Model):
    """Um estudo comparativo: várias populações semelhantes, um roteiro comum."""

    class Estado(models.TextChoices):
        RASCUNHO = "rascunho", "Rascunho"
        COLETA = "coleta", "Em coleta"
        ENCERRADA = "encerrada", "Encerrada"

    nome = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    descricao = models.TextField(blank=True)
    instrucoes = models.TextField(
        blank=True,
        help_text="Mostrado ao avaliador antes de começar. Deve definir os critérios "
                  "de cada escala, para que a interpretação não varie entre avaliadores.",
    )
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.RASCUNHO)

    campos_exibicao = models.JSONField(
        default=list,
        help_text='Como renderizar o JSON de cada item. Lista de objetos: '
                  '{"chave": "mencao", "rotulo": "Menção no texto", "tipo": "citacao"}. '
                  'Tipos: texto, citacao, lista, codigo, json, html.',
    )

    itens_por_avaliador = models.PositiveIntegerField(default=60)
    fracao_sobreposicao = models.FloatField(
        default=0.2,
        help_text="Fração dos itens de cada avaliador que também vai para outro, "
                  "para medir concordância entre juízes.",
    )
    fracao_reteste = models.FloatField(
        default=0.1,
        help_text="Fração repetida para o mesmo avaliador, medindo consistência interna.",
    )
    itens_ouro_por_avaliador = models.PositiveIntegerField(
        default=5, help_text="Itens com gabarito misturados à fila, para controle de qualidade."
    )
    semente = models.PositiveIntegerField(
        default=20260819, help_text="Semente do sorteio — mantém a randomização reprodutível."
    )

    modo_treino = models.BooleanField(
        default=False,
        help_text="Sessão de calibração: após cada resposta o avaliador vê o gabarito e a "
                  "justificativa. Serve para alinhar a interpretação das escalas antes da "
                  "coleta real — e por isso os julgamentos aqui NUNCA entram na análise.",
    )
    requer = models.ForeignKey(
        "self", null=True, blank=True, related_name="estudos_seguintes",
        on_delete=models.SET_NULL,
        help_text="Outra pesquisa que precisa estar concluída antes desta. Usado quando dois "
                  "estudos sobre o mesmo material não podem correr em paralelo — avaliar "
                  "cobertura por trecho revelaria o que foi extraído dele, contaminando um "
                  "estudo de precisão feito depois.",
    )
    conclusoes_cegas = models.TextField(
        blank=True,
        help_text="Conclusões escritas AINDA na fase cega, em termos de A, B, C. Registrá-las "
                  "antes de revelar as populações é o que impede a reinterpretação "
                  "retrospectiva; por isso o desbloqueio exige este campo preenchido.",
    )
    treino = models.ForeignKey(
        "self", null=True, blank=True, related_name="estudos_dependentes",
        on_delete=models.SET_NULL,
        help_text="Pesquisa de treino que o avaliador precisa concluir antes de começar esta. "
                  "Deve usar itens de uma execução que não seja população deste estudo: treinar "
                  "com itens da própria amostra contaminaria os dados com julgamentos feitos "
                  "antes da calibração.",
    )

    pergunta_primaria = models.ForeignKey(
        "Pergunta", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="primaria_de",
        help_text="O desfecho principal do estudo. A correção de Holm ajusta as comparações "
                  "entre populações DENTRO de cada pergunta, não entre perguntas — um estudo "
                  "com quatro perguntas ordinais faz doze testes lidos como três famílias "
                  "separadas. Declarar qual é a principal, antes de ver os dados, é o que "
                  "permite ler as demais como exploratórias em vez de fingir que todas eram "
                  "confirmatórias.",
    )

    cega_dupla = models.BooleanField(default=True)
    desbloqueada_em = models.DateTimeField(
        null=True, blank=True,
        help_text="Enquanto vazio, a análise mostra as populações por código opaco.",
    )

    termo_consentimento = models.TextField(
        blank=True,
        help_text="Termo de consentimento informado, exibido antes do primeiro item. Enquanto "
                  "não for aceito, a fila não abre. Vazio desliga a exigência — mas um estudo "
                  "com sujeitos humanos que vá a comitê de ética precisa registrar o aceite, e "
                  "aceite não registrado é o mesmo que aceite inexistente.",
    )
    checagem_cegamento = models.BooleanField(
        default=False,
        help_text="Pergunta ao avaliador, ao fim da fila, se percebeu agrupamentos entre os "
                  "itens. Nenhum cegamento é perfeito — o avaliador pode inferir a origem pelo "
                  "estilo. Medir essa percepção é o que permite reportá-la junto dos resultados, "
                  "em vez de presumir que ela não existiu.",
    )

    # Compromisso criptográfico sobre a semente do sorteio.
    #
    # A plataforma guarda a semente o tempo todo — precisa dela para sortear.
    # O selo é da interface, não do banco, e prometer o contrário seria falso.
    # A garantia real é outra: `H(semente‖sal)` entra na cadeia de auditoria no
    # momento do sorteio, então a semente não pode ser TROCADA depois sem
    # quebrar a cadeia. É isso que impede escolher a semente que dá o resultado
    # desejado e alegar que era a de sempre.
    semente_sal = models.CharField(
        max_length=64, blank=True,
        help_text="Sal aleatório do compromisso. Revelado junto da semente, permite "
                  "a qualquer um recomputar o hash e conferir.",
    )
    semente_compromisso = models.CharField(
        max_length=64, blank=True,
        help_text="H(semente‖sal), registrado na cadeia de auditoria no sorteio.",
    )
    semente_revelada_em = models.DateTimeField(
        null=True, blank=True,
        help_text="Quando a semente foi revelada. Acontece no desbloqueio da análise, "
                  "que já é irreversível e já exige as conclusões cegas por escrito.",
    )

    protocolo_versoes = models.JSONField(
        default=list, blank=True,
        help_text="Histórico do roteiro e dos parâmetros, gravado quando a coleta abre e a cada "
                  "alteração justificada. Existe porque um roteiro que muda no meio da coleta "
                  "invalida silenciosamente a comparação entre quem respondeu antes e depois — "
                  "e o relatório final precisa poder apresentar as duas versões.",
    )
    protocolo_destravado = models.BooleanField(
        default=False,
        help_text="Enquanto falso e a pesquisa não está em rascunho, roteiro e parâmetros ficam "
                  "somente-leitura. Destravar exige justificativa escrita e fica registrado.",
    )
    protocolo_justificativa_pendente = models.CharField(
        max_length=500, blank=True,
        help_text="Justificativa do destravamento em curso, anexada à próxima versão do "
                  "protocolo quando ele for retravado.",
    )

    dono = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="pesquisas_como_dono",
        help_text="Quem criou o estudo — só ele (e superusuários) o vê e gerencia. Vazio "
                  "identifica uma pesquisa anterior a este controle, ou criada por linha de "
                  "comando sem `--dono`: fica visível a qualquer pesquisador, para não "
                  "esconder histórico por uma migração que ninguém pediu.",
    )

    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "pesquisa"
        verbose_name_plural = "pesquisas"
        ordering = ["-criada_em"]

    def __str__(self):
        return self.nome

    @property
    def cega(self):
        """A análise ainda está cega? Depende de configuração e de não ter sido aberta."""
        return self.cega_dupla and self.desbloqueada_em is None

    def rotulo_populacao(self, populacao):
        return populacao.codigo if self.cega else f"{populacao.codigo} — {populacao.nome}"

    @property
    def semente_selada(self):
        """Há compromisso registrado e a semente ainda não foi revelada."""
        return bool(self.semente_compromisso) and self.semente_revelada_em is None

    def pode_desbloquear(self):
        """O desbloqueio exige as conclusões cegas registradas — é a única
        salvaguarda possível contra ler os resultados já sabendo quem é quem."""
        return bool(self.conclusoes_cegas.strip())

    def desbloquear(self):
        self.desbloqueada_em = timezone.now()
        self.save(update_fields=["desbloqueada_em"])


class Populacao(models.Model):
    """Um dos conjuntos comparados (um sistema, um modelo, uma configuração)."""

    pesquisa = models.ForeignKey(Pesquisa, related_name="populacoes", on_delete=models.CASCADE)
    codigo = models.CharField(
        max_length=8,
        help_text="Rótulo opaco usado APENAS na análise, enquanto ela estiver cega. A área de "
                  "gestão não o exibe: quem envia os dados já sabe a que população eles "
                  "pertencem, então mostrar o código ali não protege nada — só ensina o "
                  "mapeamento a quem vai fazer a leitura cega depois.",
    )
    nome = models.CharField(max_length=200, help_text="Identificação real — nunca exibida ao avaliador.")
    descricao = models.TextField(blank=True)
    tamanho_total = models.PositiveIntegerField(
        default=0,
        help_text="Quantos itens a população tem no total, não só na amostra. Necessário para "
                  "o rendimento estimado (precisão × total): entre populações de tamanhos muito "
                  "diferentes, precisão sozinha é enganosa — a menos precisa pode entregar mais "
                  "itens corretos por produzir muito mais.",
    )
    metadados = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "população"
        verbose_name_plural = "populações"
        unique_together = [("pesquisa", "codigo"), ("pesquisa", "nome")]
        ordering = ["codigo"]

    def __str__(self):
        # Só o nome real: este texto aparece em listagens e seletores da gestão,
        # e o código não pode circular por ali (ver help_text de `codigo`).
        return self.nome


class Item(models.Model):
    """Uma unidade de julgamento. `dados` é livre; a pesquisa define a exibição."""

    populacao = models.ForeignKey(Populacao, related_name="itens", on_delete=models.CASCADE)
    chave_externa = models.CharField(max_length=200, help_text="Identificador na fonte, para rastrear de volta.")
    dados = models.JSONField(default=dict)

    chave_equivalencia = models.CharField(
        max_length=200, blank=True, db_index=True,
        help_text="Itens de populações diferentes que tratam do MESMO objeto do mundo "
                  "(a mesma entidade extraída por dois sistemas, o mesmo trecho de texto). "
                  "O sorteio evita entregar dois equivalentes ao mesmo avaliador: julgar o "
                  "segundo depois do primeiro ancoraria a nota e quebraria a independência "
                  "entre as observações usadas na comparação.",
    )

    explicacao = models.TextField(
        blank=True,
        help_text="Por que o gabarito é esse. Exibida ao avaliador apenas em pesquisa de "
                  "treino, junto do resultado — é o texto que efetivamente calibra o critério.",
    )

    excluido = models.BooleanField(
        default=False,
        help_text="Fora da análise primária por critério declarado — registro mal importado, "
                  "item-ouro que se revelou ambíguo, conteúdo corrompido. A análise é sempre "
                  "reportada também sem exclusão alguma; apagar o item destruiria o rastro de "
                  "por que ele saiu.",
    )
    motivo_exclusao = models.CharField(max_length=300, blank=True)

    e_ouro = models.BooleanField(default=False)
    gabarito = models.JSONField(
        default=dict, blank=True,
        help_text='Respostas esperadas em itens-ouro: {"codigo_da_pergunta": valor}. '
                  'Para escalas, aceita {"minimo": x, "maximo": y} como faixa tolerada.',
    )

    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "item"
        verbose_name_plural = "itens"
        unique_together = [("populacao", "chave_externa")]

    def __str__(self):
        return f"{self.populacao.nome}: {self.chave_externa}"


class Pergunta(models.Model):
    """Uma pergunta do roteiro. O tipo determina o widget e a análise cabível."""

    class Tipo(models.TextChoices):
        ESCALA = "escala", "Escala ordinal (Likert)"
        BINARIA = "binaria", "Sim / Não"
        CATEGORICA = "categorica", "Escolha única"
        NUMERO = "numero", "Número"
        TEXTO = "texto", "Texto livre"

    pesquisa = models.ForeignKey(Pesquisa, related_name="perguntas", on_delete=models.CASCADE)
    codigo = models.SlugField(help_text="Chave estável usada na análise e nos gabaritos.")
    texto = models.CharField(max_length=300)
    ajuda = models.TextField(blank=True, help_text="Critério explícito, para reduzir variação entre avaliadores.")
    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.ESCALA)
    opcoes = models.JSONField(
        default=dict, blank=True,
        help_text='Escala: {"minimo":1,"maximo":5,"ancoras":{"1":"Errado","5":"Correto"}}. '
                  'Categórica: {"escolhas":[["cod","Rótulo"]]}.',
    )
    obrigatoria = models.BooleanField(default=True)
    ordem = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "pergunta"
        verbose_name_plural = "perguntas"
        unique_together = [("pesquisa", "codigo")]
        ordering = ["ordem", "id"]

    def __str__(self):
        return self.texto

    @property
    def e_ordinal(self):
        return self.tipo == self.Tipo.ESCALA

    def faixa(self):
        return int(self.opcoes.get("minimo", 1)), int(self.opcoes.get("maximo", 5))

    def valores_escala(self):
        minimo, maximo = self.faixa()
        ancoras = {str(k): v for k, v in (self.opcoes.get("ancoras") or {}).items()}
        return [(v, ancoras.get(str(v), "")) for v in range(minimo, maximo + 1)]

    def escolhas(self):
        return [tuple(par) for par in (self.opcoes.get("escolhas") or [])]


class Rotulo(models.Model):
    """Um problema catalogado que o avaliador pode marcar no item."""

    pesquisa = models.ForeignKey(Pesquisa, related_name="rotulos", on_delete=models.CASCADE)
    codigo = models.SlugField()
    nome = models.CharField(max_length=200)
    descricao = models.TextField(blank=True)
    gravidade = models.PositiveSmallIntegerField(default=1, help_text="1 = leve, 3 = grave.")
    ordem = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "rótulo de problema"
        verbose_name_plural = "rótulos de problema"
        unique_together = [("pesquisa", "codigo")]
        ordering = ["ordem", "id"]

    def __str__(self):
        return self.nome


class Participacao(models.Model):
    """Vínculo de um avaliador com uma pesquisa."""

    pesquisa = models.ForeignKey(Pesquisa, related_name="participacoes", on_delete=models.CASCADE)
    avaliador = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="participacoes", on_delete=models.CASCADE)
    ativa = models.BooleanField(default=True)
    e_especialista = models.BooleanField(default=True)
    excluida = models.BooleanField(
        default=False,
        help_text="Excluída da análise primária por critério fixado ANTES da coleta. A análise "
                  "é sempre reportada também sem exclusão alguma: se as conclusões divergirem "
                  "entre as duas versões, isso é o resultado principal a comunicar.",
    )
    motivo_exclusao = models.CharField(max_length=300, blank=True)
    observacoes = models.TextField(blank=True)
    consentimento_em = models.DateTimeField(
        null=True, blank=True,
        help_text="Quando o avaliador aceitou o termo de consentimento. Vazio significa que ele "
                  "ainda não aceitou — ou que a pesquisa não exige termo.",
    )
    consentimento_termo_hash = models.CharField(
        max_length=64, blank=True,
        help_text="Hash do texto do termo que este avaliador de fato leu. Guardar só a data "
                  "responderia 'quando', não 'a quê' — e se o texto mudasse depois, o registro "
                  "apontaria para um termo que não existe mais.",
    )
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "participação"
        verbose_name_plural = "participações"
        unique_together = [("pesquisa", "avaliador")]

    def __str__(self):
        return f"{self.avaliador} em {self.pesquisa}"

    def progresso(self):
        total = self.atribuicoes.count()
        feitas = self.atribuicoes.filter(resposta__enviada_em__isnull=False).count()
        return feitas, total

    def concluida(self):
        feitas, total = self.progresso()
        return total > 0 and feitas >= total

    def pesquisa_pendente(self):
        """Pesquisa pré-requisito ainda não concluída por este avaliador."""
        exigida = self.pesquisa.requer
        if not exigida:
            return None
        participacao = exigida.participacoes.filter(avaliador=self.avaliador, ativa=True).first()
        if participacao is None or participacao.concluida():
            return None
        return participacao

    def treino_pendente(self):
        """A pesquisa de treino exigida por esta, se ainda não foi concluída.

        Devolve None quando não há treino exigido, quando ele já foi concluído,
        ou quando o avaliador sequer foi incluído nele — neste último caso o
        bloqueio seria um beco sem saída, e cabe à coordenação incluí-lo.
        """
        exigido = self.pesquisa.treino
        if not exigido:
            return None
        participacao = exigido.participacoes.filter(avaliador=self.avaliador, ativa=True).first()
        if participacao is None or participacao.concluida():
            return None
        return participacao


class Visualizador(models.Model):
    """Acesso só-leitura de um usuário a UMA pesquisa: análise, auditoria e
    exportações — nunca gestão, nunca desbloqueio.

    Não exige `is_staff`: é o que permite conceder a um coautor ou orientador,
    sem conta de conduzir estudo nenhum, o direito de conferir os resultados e
    o registro de auditoria de um estudo específico.
    """

    pesquisa = models.ForeignKey(Pesquisa, related_name="visualizadores", on_delete=models.CASCADE)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="pesquisas_visualizaveis",
        on_delete=models.CASCADE,
    )
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "visualizador"
        verbose_name_plural = "visualizadores"
        unique_together = [("pesquisa", "usuario")]

    def __str__(self):
        return f"{self.usuario} vê {self.pesquisa}"


class Atribuicao(models.Model):
    """Um item na fila de um avaliador, numa posição sorteada."""

    class Tipo(models.TextChoices):
        NORMAL = "normal", "Normal"
        OURO = "ouro", "Item-ouro"
        RETESTE = "reteste", "Reteste"

    participacao = models.ForeignKey(Participacao, related_name="atribuicoes", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, related_name="atribuicoes", on_delete=models.CASCADE)
    ordem = models.PositiveIntegerField()
    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.NORMAL)
    original = models.ForeignKey(
        "self", null=True, blank=True, related_name="repeticoes", on_delete=models.SET_NULL,
        help_text="Quando é reteste, aponta para a primeira apresentação do mesmo item.",
    )
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "atribuição"
        verbose_name_plural = "atribuições"
        unique_together = [("participacao", "ordem")]
        ordering = ["ordem"]

    def __str__(self):
        return f"{self.participacao.avaliador} #{self.ordem}"


class Resposta(models.Model):
    """O julgamento de um avaliador sobre uma atribuição."""

    atribuicao = models.OneToOneField(Atribuicao, related_name="resposta", on_delete=models.CASCADE)
    aberta_em = models.DateTimeField(default=timezone.now)
    enviada_em = models.DateTimeField(null=True, blank=True)
    segundos_gastos = models.PositiveIntegerField(null=True, blank=True)
    comentario = models.TextField(blank=True)

    class Meta:
        verbose_name = "resposta"
        verbose_name_plural = "respostas"

    def __str__(self):
        return f"resposta de {self.atribuicao}"

    def marcar_enviada(self):
        agora = timezone.now()
        self.enviada_em = agora
        self.segundos_gastos = max(0, int((agora - self.aberta_em).total_seconds()))
        self.save(update_fields=["enviada_em", "segundos_gastos"])


class RespostaPergunta(models.Model):
    """Valor dado a uma pergunta. Guardado como JSON para servir a qualquer tipo."""

    resposta = models.ForeignKey(Resposta, related_name="valores", on_delete=models.CASCADE)
    pergunta = models.ForeignKey(Pergunta, related_name="valores", on_delete=models.CASCADE)
    valor = models.JSONField(null=True, blank=True)

    class Meta:
        unique_together = [("resposta", "pergunta")]

    def __str__(self):
        return f"{self.pergunta.codigo}={self.valor}"


class RespostaRotulo(models.Model):
    """Um problema marcado pelo avaliador, com observação opcional."""

    resposta = models.ForeignKey(Resposta, related_name="rotulos_marcados", on_delete=models.CASCADE)
    rotulo = models.ForeignKey(Rotulo, related_name="marcacoes", on_delete=models.CASCADE)
    observacao = models.CharField(max_length=500, blank=True)

    class Meta:
        unique_together = [("resposta", "rotulo")]

    def __str__(self):
        return self.rotulo.nome


class ChecagemCegamento(models.Model):
    """O que o avaliador percebeu sobre a origem dos itens, perguntado ao fim da fila.

    Cegamento tem limite: um avaliador atento infere a origem pelo estilo — um
    sistema gera respostas visivelmente mais longas, outro erra sempre do mesmo
    jeito. A prática correta não é presumir que isso não aconteceu, e sim medir
    e reportar junto dos resultados. Perguntar só no fim é essencial: perguntar
    antes ensinaria o avaliador a procurar agrupamentos que ele não procuraria
    sozinho, criando a percepção que a pergunta pretendia medir.
    """

    participacao = models.OneToOneField(
        Participacao, related_name="checagem_cegamento", on_delete=models.CASCADE
    )
    percebeu = models.BooleanField(
        default=False, help_text="O avaliador declarou perceber agrupamentos entre os itens."
    )
    descricao = models.TextField(
        blank=True, help_text="Quais agrupamentos percebeu e por quê. É o dado qualitativo útil: "
                              "diz por qual pista o cegamento vazou, e portanto o que corrigir.",
    )
    confianca = models.PositiveSmallIntegerField(
        default=1, help_text="Quanta confiança o avaliador tem na própria percepção, de 1 a 5.",
    )
    respondida_em = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "checagem de cegamento"
        verbose_name_plural = "checagens de cegamento"

    def __str__(self):
        return f"checagem de {self.participacao.avaliador}"


class EventoAuditoria(models.Model):
    """Um elo da cadeia de auditoria de uma pesquisa.

    Cada evento carrega o hash do anterior, então alterar um registro antigo
    invalida todos os posteriores. Ver `avaliacoes/auditoria.py` para o que essa
    propriedade garante — e, principalmente, para o que ela não garante sem
    ancoragem externa.

    O ator é guardado como texto, e não como chave estrangeira: apagar a conta
    de quem tomou a decisão não pode apagar o registro de que ela foi tomada.
    """

    pesquisa = models.ForeignKey("Pesquisa", related_name="eventos", on_delete=models.CASCADE)
    sequencia = models.PositiveIntegerField()
    momento = models.DateTimeField()
    ator = models.CharField(max_length=150, blank=True)
    tipo = models.CharField(max_length=50)
    dados = models.JSONField(default=dict, blank=True)
    versao_codigo = models.CharField(
        max_length=100, blank=True,
        help_text="Versão do código que gerou o evento. Entra no hash: fora dele, daria "
                  "para reescrever qual versão produziu um registro sem quebrar a cadeia.",
    )
    hash_anterior = models.CharField(max_length=64)
    hash = models.CharField(max_length=64)

    class Meta:
        verbose_name = "evento de auditoria"
        verbose_name_plural = "eventos de auditoria"
        unique_together = [("pesquisa", "sequencia")]
        ordering = ["pesquisa", "sequencia"]

    def __str__(self):
        return f"#{self.sequencia} {self.tipo}"


class AncoraAuditoria(models.Model):
    """Carimbo de tempo externo sobre a ponta da cadeia.

    É o que transforma a cadeia de "registro de boa-fé" em prova: a cadeia liga
    os eventos entre si, mas vive no mesmo banco que os dados — quem tem escrita
    reescreve tudo e recalcula. Ancorar o hash da ponta num terceiro que o
    pesquisador não controla fixa aquele estado no tempo. A partir daí, alterar
    qualquer evento anterior passa a ser detectável por quem tiver a âncora.

    Com OpenTimestamps a prova nasce PENDENTE — o servidor de calendário
    confirma na hora, mas a atestação no Bitcoin só existe algumas horas depois.
    São dois passos, e a interface precisa dizer isso, senão a âncora parece
    pronta antes de estar.
    """

    class Estado(models.TextChoices):
        PENDENTE = "pendente", "Pendente (aguardando confirmação)"
        CONFIRMADA = "confirmada", "Confirmada"
        FALHOU = "falhou", "Falhou"

    pesquisa = models.ForeignKey("Pesquisa", related_name="ancoras", on_delete=models.CASCADE)
    momento = models.DateTimeField(default=timezone.now)
    sequencia_ancorada = models.PositiveIntegerField(
        help_text="Até qual evento da cadeia esta âncora cobre.")
    hash_ancorado = models.CharField(max_length=64)
    prova = models.BinaryField(
        blank=True, null=True,
        help_text="Prova OpenTimestamps (.ots). Guardada aqui para poder ser exportada "
                  "junto do registro.")
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.PENDENTE)
    detalhe = models.CharField(max_length=300, blank=True)
    ator = models.CharField(
        max_length=150, blank=True,
        help_text="Quem pediu esta ancoragem pelo painel. Vazio quando foi o serviço "
                  "automático — que é o caso comum, e não precisa de um humano por trás.",
    )

    class Meta:
        verbose_name = "âncora de auditoria"
        verbose_name_plural = "âncoras de auditoria"
        ordering = ["-momento"]

    def __str__(self):
        return f"âncora até #{self.sequencia_ancorada} ({self.estado})"


class RascunhoPesquisa(models.Model):
    """Estudo em construção pelo assistente, antes de virar uma `Pesquisa`.

    Existe como registro no banco, e não como estado de sessão, por dois
    motivos: os dados importados podem ter milhares de itens (grandes demais
    para uma sessão), e montar um estudo é um trabalho que se interrompe e
    retoma — perder tudo ao fechar a aba seria o comportamento errado.

    Nada aqui vira pesquisa até a última etapa, então abandonar um rascunho não
    deixa estudo pela metade.
    """

    class Etapa(models.TextChoices):
        DADOS = "dados", "Dados das populações"
        EXIBICAO = "exibicao", "Campos exibidos"
        ROTEIRO = "roteiro", "Roteiro de avaliação"
        PARAMETROS = "parametros", "Amostragem e controles"
        REVISAO = "revisao", "Revisão"
        CONCLUIDO = "concluido", "Concluído"

    nome = models.CharField(max_length=200, blank=True)
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="rascunhos"
    )
    etapa = models.CharField(max_length=20, choices=Etapa.choices, default=Etapa.DADOS)
    definicao = models.JSONField(default=dict, blank=True)
    pesquisa = models.ForeignKey(
        Pesquisa, null=True, blank=True, on_delete=models.SET_NULL, related_name="rascunhos"
    )
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "rascunho de pesquisa"
        verbose_name_plural = "rascunhos de pesquisa"
        ordering = ["-atualizada_em"]

    def __str__(self):
        return self.nome or f"rascunho {self.pk}"

    def total_registros(self):
        return sum(p.total for p in self.populacoes.all())


class RascunhoPopulacao(models.Model):
    """Os registros de uma população, já lidos do arquivo enviado.

    Guardar os registros aqui — e não o arquivo — é o que permite que as etapas
    seguintes (inferir campos, prever a tela, sugerir tipos) funcionem sem
    reabrir nem reprocessar nada, e independentemente do formato de origem.
    """

    rascunho = models.ForeignKey(RascunhoPesquisa, related_name="populacoes", on_delete=models.CASCADE)
    nome = models.CharField(max_length=200)
    arquivo_original = models.CharField(max_length=300, blank=True)
    formato = models.CharField(max_length=20, blank=True)
    registros = models.JSONField(default=list)
    total = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "população do rascunho"
        verbose_name_plural = "populações do rascunho"
        ordering = ["id"]

    def __str__(self):
        return self.nome
