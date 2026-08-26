# Manual da plataforma de validação por especialistas

Plataforma para submeter saídas de sistemas ao julgamento humano em desenho
duplo-cego, com controles de viés embutidos e análise estatística apropriada a
dados ordinais.

O núcleo é **agnóstico ao domínio**: o conteúdo de cada item é um JSON livre e a
pesquisa declara como exibi-lo. Foi construída para avaliar extração de
instâncias de ontologia, mas serve a qualquer comparação entre saídas de
sistemas — respostas de modelos de linguagem, resultados de busca, traduções,
sumarizações, recomendações.

---

## 1. Conceitos

| Conceito | O que é |
| --- | --- |
| **Pesquisa** | Um estudo comparativo. Define o roteiro, a exibição e os parâmetros de sorteio. |
| **População** | Um dos conjuntos comparados (um sistema, um modelo, uma configuração). Recebe um código opaco — A, B, C — sorteado e não exibido. |
| **Item** | A unidade que o avaliador julga. Conteúdo em JSON livre. |
| **Pergunta** | Um campo do roteiro: escala ordinal, binária, escolha única, número ou texto. |
| **Rótulo** | Um problema catalogado, marcável por múltipla escolha, com gravidade. |
| **Participação** | Vínculo de um avaliador com uma pesquisa. |
| **Atribuição** | Um item na fila de um avaliador, numa posição sorteada. |
| **Resposta** | O julgamento de uma atribuição. |

Três tipos de atribuição convivem na mesma fila, indistinguíveis para o avaliador:

- **normal** — entra na análise;
- **item-ouro** — tem gabarito conhecido; mede atenção e competência, não entra na análise das populações;
- **reteste** — repetição de um item já mostrado ao mesmo avaliador, mais adiante na fila; mede consistência interna e também não entra na análise.

---

## 2. Instalação

Requer Docker. A imagem usa **mise + uv**.

A análise depende de `scipy`, `statsmodels` e `krippendorff`, instalados
automaticamente. Não são opcionais: toda a estatística vem delas, e nenhuma
rotina é implementada na plataforma.

```bash
cd avaliador
mise run subir            # docker compose up --build -d
```

Disponível em `http://localhost:8001`. A conta de coordenação é criada na
primeira subida a partir das variáveis do `compose.yaml`.

```bash
mise run parar            # derruba
mise run migrar           # aplica migrações
mise run testes           # roda a suíte (SQLite, sem Docker)
```

### Antes de qualquer uso real

```bash
docker compose exec web python manage.py changepassword coordenacao
```

E defina em um `.env` fora do controle de versão:

```
DJANGO_SECRET_KEY=<chave longa e aleatória>
DJANGO_SUPERUSER_PASSWORD=<senha forte>
DJANGO_ALLOWED_HOSTS=seu.dominio
DJANGO_CSRF_ORIGINS=https://seu.dominio
```

Para dados de entrada, monte o diretório como somente-leitura no `compose.yaml`
— a plataforma importa, nunca altera a fonte.

### Publicar atrás de um Traefik já existente

Se o host já roda um Traefik noutra stack, `compose.override.example.yaml` é o
modelo para publicar a plataforma nele em vez de expor a porta diretamente.
Copie para `compose.override.yaml` (não versionado — é específico da máquina:
domínio e rede do seu Traefik) e ajuste host, rede externa e certresolver.

`docker compose up` funde os dois arquivos automaticamente, sem precisar de
`-f`. Dois pontos que o modelo já resolve e que são fáceis de errar à mão:
uma lista de redes no override *substitui* a da base em vez de somar — omitir
`default` ali cortaria a conexão com o `db` —, e sem `DJANGO_ALLOWED_HOSTS` /
`DJANGO_CSRF_ORIGINS` incluindo o novo domínio o Django rejeita as requisições
que chegam pelo Traefik.

---

## 3. Papéis de acesso

| Papel | Como criar | Pode |
| --- | --- | --- |
| **Coordenação** (superusuário) | `createsuperuser` ou variáveis do compose | tudo, inclusive gerir contas e ver toda pesquisa de qualquer pesquisador |
| **Pesquisador** | `criar_pesquisador <nome>` | conduzir estudos pela interface: criar pesquisas, importar itens, incluir avaliadores, sortear filas, abrir/encerrar coleta e ler a análise — só das próprias pesquisas (veja abaixo) |
| **Visualizador** | pela interface, em *Visualizadores* na gestão de uma pesquisa | só ler análise, auditoria e exportações de uma pesquisa específica — nunca desbloquear nem gerir |
| **Avaliador** | pela interface, em *Avaliadores* | apenas responder sua própria fila |

```bash
docker compose exec web python manage.py criar_pesquisador maria.pesquisadora
```

O pesquisador **não é superusuário** e não pode editar respostas — resultado de
avaliação não deve ser alterável por quem conduz o estudo.

**Cada pesquisa tem um dono** — quem a criou (via assistente, `criar_pesquisa
--dono` ou o formulário de definição no admin) — e só ele, além da
coordenação, vê e gerencia essa pesquisa: outro pesquisador não a enxerga em
lugar nenhum do admin, nem alcança suas telas de gestão pela URL. Uma pesquisa
sem dono registrado (criada antes deste controle existir, ou por linha de
comando sem `--dono`) fica **órfã**: visível a qualquer pesquisador, para não
esconder histórico por uma migração que ninguém pediu.

Um **visualizador** não precisa ser pesquisador nem ter acesso de staff — é só
uma conta com concessão de leitura a uma pesquisa específica, criada na tela
*Visualizadores* do painel de gestão (mesma mecânica de *Avaliadores*: um
nome por linha, senha gerada e mostrada uma única vez). Ele vê análise,
auditoria e exportações da pesquisa concedida, aparece no seu próprio painel
com o selo "visualizador", e nunca alcança o desbloqueio de populações nem
qualquer outra pesquisa. Cada concessão fica registrada na cadeia de
auditoria.

---

## 4. Criando uma pesquisa

Três caminhos, do mais guiado ao mais direto.

### Assistente (recomendado)

`/admin/avaliacoes/pesquisa/assistente/` — ou **Nova pesquisa (assistente)** na
listagem. Cinco etapas, partindo apenas dos arquivos de dados:

| Etapa | O que se decide |
| --- | --- |
| **1. Dados** | Um arquivo por população: JSON, CSV ou Parquet. Lidos na hora e guardados como rascunho |
| **2. Exibição** | Quais campos o avaliador vê, com que rótulo, formato e em que ordem — com sugestões inferidas do conteúdo |
| **3. Roteiro** | Perguntas e rótulos de problema, a partir de um modelo pronto ou do zero |
| **4. Parâmetros** | Amostragem, sobreposição, reteste, itens-ouro, semente e cegamento |
| **5. Revisão** | Prévia da tela do avaliador com um item real, e criação |

O rascunho é salvo a cada etapa e aparece em *Rascunhos em andamento* na primeira
tela. Montar um estudo é trabalho que se interrompe e retoma — nada vira pesquisa
antes da última etapa, então abandonar um rascunho não deixa estudo pela metade.

**Sobre as sugestões da etapa 2:** texto longo vira citação em bloco, listas viram
lista, o primeiro campo curto ganha destaque. Campos de identificação (`id`, `uuid`,
`chave`) e campos presentes em menos de 10% dos itens já vêm desmarcados — um campo
raro apareceria em uns itens e não em outros, sugerindo diferença entre populações
onde há apenas lacuna de dados.

**Modelos de roteiro** disponíveis na etapa 3: *Qualidade e utilidade* (duas escalas
e três rótulos), *Aceitação binária com problemas*, e *Começar do zero*. Partir de um
modelo evita o erro mais comum — perguntas que misturam dois construtos.

### Pela interface, campo a campo

Em `/admin/avaliacoes/pesquisa/`:

Em `/admin/avaliacoes/pesquisa/`, **Adicionar pesquisa** abre o formulário completo,
com blocos para populações, perguntas, rótulos e avaliadores na mesma tela. Serve
quando o estudo já existe e você quer ajustá-lo, ou quando os dados entram depois.

Na listagem, as ações em lote:

| Ação | O que faz |
| --- | --- |
| **Sortear filas** | Monta as filas. Não altera quem já tem fila |
| **Abrir coleta** | Recusa se não houver filas; avisa se não houver itens-ouro |
| **Encerrar coleta** | Fecha para novas respostas |

E os botões por pesquisa: **Avaliadores** (incluir contas, com senhas exibidas uma
única vez) e **Análise**.

### Painel da pesquisa

Cada pesquisa tem um painel (`.../pesquisa/<id>/painel/`) com contadores, os botões de
cada ação e uma **lista de verificação antes de abrir a coleta**: roteiro definido,
populações com itens, campos de exibição que resolvem, itens-ouro cadastrados,
avaliadores incluídos e filas sorteadas.

Ela existe porque as falhas mais caras deste tipo de estudo são omissões silenciosas
— abrir a coleta sem itens-ouro, ou com um campo que não aparece em item algum, só se
descobre quando os dados já estão contaminados.

Dali saem também:

- **Enviar dados** por população — upload de JSON, CSV ou Parquet
- **Ver prévia do item** — renderiza um item como o avaliador o verá, com diagnóstico
  de cada campo (presença, tipo, e quais campos dos dados não estão sendo exibidos)
- **Curar itens-ouro** — sessão guiada, descrita abaixo

### Por JSON

**Nova por JSON** (`/admin/avaliacoes/pesquisa/nova-por-definicao/`) aceita a mesma
definição do comando `criar_pesquisa`, descrita abaixo. Útil para replicar um desenho
já validado.

### Pela linha de comando

Toda a definição vive num JSON. Nada precisa ser programado.

```json
{
  "nome": "Qualidade de respostas com fonte",
  "descricao": "Comparação cega entre dois sistemas de resposta.",
  "instrucoes": "Leia a resposta e julgue segundo os critérios abaixo. As respostas vêm de sistemas diferentes, em ordem sorteada, e você não saberá qual é qual.",

  "campos_exibicao": [
    {"chave": "pergunta", "rotulo": "Pergunta do usuário", "tipo": "destaque"},
    {"chave": "resposta", "rotulo": "Resposta gerada", "tipo": "citacao"},
    {"chave": "fonte", "rotulo": "Fonte citada", "tipo": "texto"}
  ],

  "itens_por_avaliador": 60,
  "fracao_sobreposicao": 0.2,
  "fracao_reteste": 0.1,
  "itens_ouro_por_avaliador": 5,
  "semente": 20260819,

  "perguntas": [
    {"codigo": "correcao", "texto": "A resposta está correta?", "tipo": "escala",
     "opcoes": {"minimo": 1, "maximo": 5,
                "ancoras": {"1": "errada", "3": "parcial", "5": "correta"}},
     "ajuda": "Considere apenas a fonte citada, não seu conhecimento prévio."},
    {"codigo": "fundamentada", "texto": "A resposta é sustentada pela fonte?",
     "tipo": "binaria"}
  ],

  "rotulos": [
    {"codigo": "alucinacao", "nome": "Informação inventada", "gravidade": 3,
     "descricao": "Afirma algo que a fonte não sustenta."},
    {"codigo": "incompleta", "nome": "Resposta incompleta", "gravidade": 2}
  ],

  "populacoes": [
    {"nome": "sistema-atual", "tamanho_total": 5000},
    {"nome": "sistema-novo", "tamanho_total": 4200}
  ]
}
```

```bash
docker compose exec web python manage.py criar_pesquisa /dados/config.json
```

O mesmo JSON é aceito em *Nova por definição JSON* na interface — os dois caminhos
usam a mesma camada de regras (`servicos.py`), então não podem divergir.

### Tipos de campo de exibição

| Tipo | Uso |
| --- | --- |
| `destaque` | Texto grande, para o objeto principal |
| `texto` | Texto normal |
| `citacao` | Bloco citado, com fundo próprio — aceita `<mark>` para destacar trechos |
| `lista` | Lista a partir de um array |
| `codigo` / `json` | Monoespaçado, com rolagem |
| `html` | HTML renderizado — use apenas com conteúdo que você mesmo gerou |

Chaves aninhadas funcionam com ponto: `"chave": "metadados.autor"`. Campos
ausentes são **omitidos em silêncio**: mostrar "None" entregaria que aquela
população não tem o campo.

### Tipos de pergunta

| Tipo | `opcoes` | Análise cabível |
| --- | --- | --- |
| `escala` | `{"minimo":1,"maximo":5,"ancoras":{...}}` | ordinal — mediana, IC, Mann-Whitney, δ de Cliff, α |
| `binaria` | — | proporção, α nominal |
| `categorica` | `{"escolhas":[["cod","Rótulo"]]}` | distribuição, α nominal |
| `numero` | — | descritivas |
| `texto` | — | leitura qualitativa |

O **desfecho primário deve ser uma escala ordinal**: é o único tipo que a
plataforma compara com teste e tamanho de efeito.

---

## 5. Importando itens

Cada registro do arquivo vira o `dados` de um item. Aceita JSON (lista de
objetos, ou `{"itens": [...]}`) e CSV com cabeçalho.

```bash
docker compose exec web python manage.py importar_itens minha-pesquisa \
  --populacao "sistema-atual" \
  --arquivo /dados/saidas_atual.json \
  --chave-externa id \
  --chave-equivalencia pergunta_normalizada \
  --amostra 150
```

| Opção | Para que serve |
| --- | --- |
| `--chave-externa` | Campo que identifica o registro na fonte, para rastrear de volta |
| `--chave-equivalencia` | **Importante.** Campo que identifica o *mesmo objeto do mundo* em populações diferentes. O sorteio nunca entrega dois equivalentes ao mesmo avaliador — julgar a versão B logo após a A ancoraria a segunda nota na primeira |
| `--campo-gabarito` | Campo com as respostas esperadas; marca o item como item-ouro |
| `--campo-explicacao` | Justificativa do gabarito, exibida em sessões de treino |
| `--amostra` | Sorteia N registros com a semente da pesquisa (0 = tudo) |

O comando grava o **universo** (total do arquivo) em `tamanho_total`, não o
tamanho da amostra — é dele que sai o rendimento estimado.

### Itens-ouro pela interface

**Curar itens-ouro**, no painel da pesquisa, abre uma sessão guiada: um candidato por
vez renderizado como o avaliador o verá, o roteiro servindo de formulário de resposta
esperada, e a lista do que já foi definido ao lado, com edição e remoção.

O placar acompanha o que o protocolo pede enquanto o conjunto é montado, em vez de
depois:

```
Itens-ouro 3/8     Casos bons 2     Casos ruins 1     Candidatos 147
```

E avisa sobre os três problemas que só aparecem no conjunto inteiro:

- **abaixo do mínimo** de 8 itens;
- **desequilíbrio** entre casos bons e ruins — só com casos ruins, o gabarito
  recompensa quem responde sempre negativo;
- **itens sem explicação** — na calibração eles informam acerto e erro, mas não
  ensinam o critério.

A classificação em "bom" ou "ruim" sai do próprio gabarito: resposta esperada acima do
meio da escala (ou `Sim` numa binária) é caso bom; abaixo, caso ruim.

### Itens-ouro pela importação

Alternativamente, um registro com gabarito já no arquivo:

```json
{
  "id": "q42",
  "pergunta": "Qual a capital?",
  "resposta": "A capital é Brasília.",
  "gabarito": {"correcao": {"minimo": 4, "maximo": 5}, "fundamentada": true},
  "porque": "Resposta correta e diretamente sustentada pela fonte citada."
}
```

```bash
--campo-gabarito gabarito --campo-explicacao porque
```

Gabarito de escala aceita **faixa** (`{"minimo":4,"maximo":5}`) ou valor exato.
Prefira faixa: punir quem escolhe 4 em vez de 5 mede obediência, não competência.

---

## 6. Avaliadores

```bash
docker compose exec web python manage.py criar_avaliadores minha-pesquisa \
  ana bruno carla diego
```

Senhas aleatórias são impressas **uma única vez**. Para painel não especialista,
acrescente `--nao-especialista` — a marcação precisa ser feita antes da coleta, e
nunca revista depois.

---

## 7. Calibração (opcional, recomendada)

Sessão de treino onde o avaliador vê o gabarito e a justificativa após cada
resposta. É a única tela da plataforma que faz isso.

```bash
docker compose exec web python manage.py criar_pesquisa /dados/treino.json
# no JSON: "modo_treino": true, "cega_dupla": false
docker compose exec web python manage.py importar_itens meu-treino \
  --populacao "exemplos" --arquivo /dados/treino_itens.json \
  --campo-gabarito gabarito --campo-explicacao porque
```

Vincule pelo admin (campo **treino** da pesquisa principal) ou por shell. A
partir daí o estudo principal fica bloqueado até o treino ser concluído.

**Use itens de fora do estudo.** Treinar com itens da própria amostra
contamina os dados com julgamentos feitos antes da calibração.

---

## 8. Sorteio das filas

```bash
docker compose exec web python manage.py sortear_filas minha-pesquisa
```

Garantias verificadas por teste automatizado:

1. **Balanceamento** — diferença máxima de 1 item entre populações, por avaliador
2. **Ordem sorteada e registrada** — permite testar fadiga depois
3. **Sobreposição** — parte dos itens vai a todos, viabilizando concordância
4. **Reteste** — repetições distantes na fila, para consistência interna
5. **Itens-ouro** — espalhados por toda a extensão, não agrupados no início
6. **Sem equivalentes** — nenhum avaliador recebe duas versões do mesmo objeto

O sorteio é reprodutível pela semente. `--substituir` refaz filas **apenas de
quem ainda não respondeu nada**; nunca descarta trabalho feito.

Depois, mude o estado para **coleta** no admin.

---

## 8.1 Registro e travamento do protocolo

Ao abrir a coleta, a plataforma grava o **roteiro e os parâmetros** vigentes como
versão 1 do protocolo e trava a edição desses campos. É o que impede a falha mais
silenciosa deste tipo de estudo: alterar uma pergunta no meio da coleta faz com que
quem respondeu antes e quem respondeu depois tenham medido coisas diferentes, sem
que nada no resultado final denuncie isso.

Ficam travados: perguntas, rótulos, campos de exibição, itens por avaliador, frações
de sobreposição e reteste, itens-ouro por fila, semente, cegamento e modo treino.

**Para alterar o protocolo durante a coleta**, no painel da pesquisa:

1. **Destravar protocolo** — exige justificativa escrita, sem a qual a ação é recusada;
2. fazer as alterações pelo formulário normal da pesquisa;
3. **Travar protocolo** — grava a versão nova, com a justificativa e a data.

As versões anteriores **não são apagadas**. O relatório final deve apresentar a análise
segundo o protocolo original **e** segundo o alterado — é exatamente para viabilizar
isso que o histórico existe. O painel mostra as versões registradas e, quando há
edições ainda não travadas, o diff do que mudou.

Travar de volta sem nenhuma alteração não cria versão nova.

---

## 8.2 Termo de consentimento

Preencha **Termo de consentimento**, no bloco *Consentimento e checagens* do
formulário da pesquisa (ou na etapa 4 do assistente), para exigir aceite antes do
primeiro item. O avaliador lê o termo junto das instruções, marca o aceite, e
ficam gravados a data **e o hash do texto que ele leu** — o registro responde a
quê, não só quando. Enquanto não aceitar, a fila não abre.

Cada aceite entra na cadeia de auditoria. O texto do termo faz parte do
protocolo: durante a coleta ele fica travado, e alterá-lo exige justificativa e
gera versão nova, como qualquer mudança de protocolo. A regra R13 acusa quando
avaliadores consentiram a textos diferentes — não invalida o estudo, mas precisa
constar do relatório.

Vazio desliga a exigência. Para qualquer estudo que vá a comitê de ética, porém, o
registro do aceite costuma ser condição — e aceite não registrado equivale a aceite
inexistente.

---

## 9. Acompanhamento

Durante a coleta, olhe **apenas**: progresso, acerto em itens-ouro e tempo por
item. Não olhe diferenças entre populações — a leitura precoce de resultados
parciais é uma das formas mais comuns de contaminar a interpretação.

Se um avaliador estiver abaixo do limiar de itens-ouro, é preferível
interrompê-lo e recalibrar a descartá-lo depois.

---

## 10. Análise

`/p/<slug>/analise/`, acessível a contas *staff*.

**Descritivas** — mediana, IQR e IC de 95% por bootstrap. A média aparece como
referência secundária: escalas Likert não são intervalares.

**Comparação** — Kruskal-Wallis global e Mann-Whitney par a par com correção de
Holm. Leia **apenas o p ajustado**: são várias comparações sobre os mesmos dados.

**Tamanho de efeito** — δ de Cliff com IC. Quando o teste não é significante, o
intervalo é a informação útil: `[-0,05; 0,08]` sustenta equivalência prática;
`[-0,45; 0,10]` significa apenas que faltou poder.

**Rendimento estimado** — precisão × tamanho da população, com IC propagado. É o
número comparável quando as populações têm tamanhos diferentes: 60% sobre 3.000
itens rende o dobro de 90% sobre 1.000. Fica **oculto na fase cega**, porque
expõe o tamanho da população e assim identifica a execução.

**α de Krippendorff** — concordância entre avaliadores. É pré-requisito de
interpretação, não desfecho: abaixo de 0,667, as comparações não devem ser lidas
como qualidade, e sim como sinal de que o instrumento precisa de revisão.

### Verificações obrigatórias antes de concluir

| Verificação | O que fazer se falhar |
| --- | --- |
| **Efeito de ordem** (ρ de Spearman) | Incluir posição como covariável e reportar as duas versões |
| **Consistência entre avaliadores** | Sinais divergentes: o agregado **não** é efeito da população |
| **Especialistas × não-especialistas** | Divergência: a conclusão vale a subamostra de especialistas |
| **Análise sem exclusões** | Conclusões divergentes: **essa divergência é o resultado principal** |

### Exclusão de avaliadores

Marque `excluida` e o motivo no admin. Os critérios devem ser **numéricos e
fixados antes da coleta** — por exemplo: acerto em ouro < 60%, tempo mediano
< 10 s, menos de 80% da fila concluída. Excluir depois de ver os resultados
seleciona quem concorda com o desfecho esperado.

A análise sem exclusão alguma passa a ser exibida automaticamente ao lado.

### Exclusão de itens

O mesmo vale para itens individuais: marque **excluído** e o motivo na listagem de
itens do admin. Serve para registro mal importado, conteúdo corrompido, ou item-ouro
que se revelou ambíguo depois da coleta. O item permanece no banco — apagá-lo
destruiria o rastro de por que saiu — e a análise sem exclusão alguma passa a rodar
em paralelo, exatamente como acontece com avaliadores excluídos.

O critério para excluir item obedece à mesma regra: declarado antes, não escolhido
depois de ver o resultado.

### Checagem de cegamento

Com **checagem de cegamento** ligada na pesquisa, o avaliador responde ao fim da fila
se percebeu agrupamentos entre os itens, qual pista o levou a isso e quanta confiança
tem nessa percepção. O resultado aparece na análise como taxa de percepção declarada,
com os relatos em texto.

A pergunta só aparece no fim — feita antes, ensinaria o avaliador a procurar
agrupamentos que ele não procuraria sozinho, criando a percepção que pretendia medir.

É percepção autodeclarada, não um índice formal de cegamento: mede se alguém achou
que notou padrões, não se acertaria a origem. Reporte-a junto dos resultados.

### Auditoria

Cada decisão do estudo — sorteio, abertura, alteração de protocolo, exclusão,
gabarito, exportação, desbloqueio — vira um evento numa cadeia em que cada elo
carrega o hash do anterior. Alterar um registro antigo invalida todos os
posteriores, e a verificação aponta o elo exato.

A tela `/p/<slug>/auditoria/` mostra a integridade da cadeia, as âncoras, o
resultado de treze verificações automáticas e o log completo. Dali saem:

- **Exportar JSON** — registro completo, suficiente para conferência independente
- **Registro para inspeção** — texto com as regras no topo, depois o resultado
  automático, o log e o algoritmo para refazer a conta sem a plataforma

Cada evento registra **qual versão do código o gerou** — a versão do
`pyproject.toml` mais a descrição do git quando disponível, incluindo a marca
`dirty` se havia alteração não commitada rodando. É a informação que responde à
primeira pergunta de quem audita depois, e ela entra no hash: não dá para
reescrever qual versão produziu um registro sem quebrar a cadeia.

**A semente do sorteio fica selada** por um compromisso `H(semente‖sal)`
registrado na cadeia, e é revelada no desbloqueio. Isso impede sortear, olhar o
resultado e sortear de novo até a alocação agradar.

**A ancoragem é automática.** O `compose.yaml` sobe um serviço próprio,
`ancoragem`, que carimba a ponta de toda pesquisa com eventos ainda não
ancorados e promove as pendentes assim que o Bitcoin as atesta — por padrão a
cada 30 minutos (`AUDITORIA_INTERVALO_ANCORAGEM`, no `.env`). Nenhuma ação do
pesquisador é necessária, e carimbar depende de rede, então isso não acontece
atrás de uma requisição HTTP: falhar não pode custar tempo de resposta nem
travar o painel.

```bash
mise run auditoria-logs                 # acompanhar o que o serviço está fazendo
mise run ancorar minha-pesquisa         # forçar o carimbo agora, sem esperar a rodada
```

O carimbo nasce pendente e só vira atestação no Bitcoin algumas horas depois —
por isso a rodada automática também confere as pendentes, não só cria novas.
Anote também o hash da ponta no caderno do experimento: custa nada e não
depende de rede.

**Sem âncora, o registro é de boa-fé, não prova.** A cadeia vive no mesmo banco
que os dados: quem tem acesso de escrita reescreve um evento e recalcula tudo.
É a âncora externa — que você não controla — que fixa o estado no tempo. Se o
serviço `ancoragem` estiver fora do ar por muito tempo (sem rede, por exemplo),
a tela de auditoria mostra isso e continua funcionando — só a ancoragem fica
pendente até a próxima rodada com sucesso.

### Desbloqueio

O botão exige **as conclusões da leitura cega por escrito**, em termos de A, B,
C. Sem esse campo preenchido, o desbloqueio é recusado. Escrever as conclusões
antes de saber quem é quem é o que impede a reinterpretação retrospectiva.

A ação é irreversível e registra data.

### Exportação

`Exportar CSV` produz formato longo — uma linha por julgamento, com avaliador,
posição na fila, tipo de atribuição, pergunta, valor e rótulos.

É a porta para a **análise confirmatória**, que deve ser feita fora daqui: os
testes da plataforma tratam observações como independentes, e elas não são (cada
avaliador julga dezenas de itens). O modelo apropriado é ordinal misto, com
interceptos aleatórios para avaliador e item — em R, `ordinal::clmm`.

O botão **Script de análise (R)**, ao lado de *Exportar CSV*, baixa esse script já
parametrizado com as perguntas do estudo e com o filtro correto de retestes,
itens-ouro e exclusões. Escrever esse filtro à mão é onde se erra — e o erro não
aparece na saída do modelo. O script gerado equivale a:

```r
library(ordinal)
d <- read.csv("respostas.csv")
d <- subset(d, pergunta == "correcao" & tipo_atribuicao == "normal" & item_ouro == 0)
m <- clmm(ordered(valor) ~ populacao_codigo + (1|avaliador) + (1|item), data = d)
summary(m)
```

Durante a fase cega o CSV omite os nomes reais das populações.

---

## 11. Metodologia recomendada

### Dimensionamento

Com ~100 julgamentos por população e α = 0,05 bilateral:

| Efeito (δ de Cliff) | Poder aproximado |
| --- | --- |
| grande (0,50) | > 0,99 |
| médio (0,35) | ~0,97 |
| pequeno (0,20) | ~0,75 |
| desprezível (0,10) | ~0,28 |

Adequado para detectar efeitos pequenos ou maiores. **Um resultado não
significante não é evidência de equivalência** — reporte o IC do δ.

A plataforma calcula esses números para o seu desenho: a etapa 4 do assistente mostra
a tabela de poder a partir dos itens por avaliador e do número de avaliadores
previstos, e o painel da pesquisa a recalcula com os números reais depois que os
avaliadores estão incluídos.

### Número de populações

| Populações | Comparações | Efeito |
| --- | --- | --- |
| 2 | 1 | referência |
| 3 | 3 | perda moderada |
| 4 | 6 | perda substancial |
| 5 | 10 | provavelmente inconclusivo |

Com 6 pares, um p bruto de 0,01 vira 0,06 após Holm. **Limite a três.** Com
muitas configurações candidatas, eleja uma referência e compare as demais só
contra ela.

### Escrevendo o roteiro

- **Âncoras explícitas em cada ponto** relevante da escala. O ponto do meio é o
  que mais varia entre avaliadores — defina-o no texto de ajuda.
- **Uma pergunta, um construto.** "A resposta está correta e completa?" produz
  dados ininterpretáveis.
- **Separe existência de adequação.** No estudo original, "a menção existe no
  texto?" e "a classe está certa?" precisaram ser perguntas distintas: um nome de
  autor existe no texto e não pertence ao domínio.
- **Considere uma pergunta de utilidade**, não só de correção. Um acerto trivial
  ajuda pouco; um erro plausível custa mais caro ao revisor que um erro óbvio.

### Itens-ouro

- 8 a 12 por estudo, dos quais 5 vão a cada fila
- **Inequívocos** — dois especialistas concordariam sem discussão. Um item-ouro ambíguo mede desacordo legítimo e pune o avaliador cuidadoso
- Metade claramente boa, metade claramente ruim. Só com itens ruins, o gabarito recompensa quem responde sempre negativo
- Indistinguíveis dos demais em formato e origem

### Carga

40–60 segundos por item é uma estimativa realista para julgamento com leitura de
contexto. Sessenta itens dão 40 a 60 minutos. **Divida em duas sessões de 30**:
a plataforma mede tempo por item e torna a fadiga visível depois, mas prevenir é
melhor que constatar.

### O que o desenho não responde

Sem uma referência dourada, as conclusões são **comparativas entre populações**
ou **descritivas da população** — nunca "o sistema acerta X%" em sentido
absoluto, e sim "especialistas julgam adequados X% dos itens amostrados desta
população".

### Cegamento tem limite

Um avaliador atento pode inferir a origem por estilo — um sistema gera respostas
visivelmente mais longas, por exemplo. **Meça, não presuma ausente**: ao final,
pergunte a cada avaliador se percebeu agrupamentos e quais, e reporte a taxa de
acerto dessa percepção junto dos resultados.

---

## 12. Ordem de operações

```
1. criar_pesquisa            definição do estudo
2. importar_itens            uma vez por população
3. curar itens-ouro          no admin — nenhum estudo abre sem eles
4. criar_avaliadores         contas e participações
5. calibração                treino com itens de fora do estudo
6. sortear_filas             registre a semente no caderno do experimento
7. estado → coleta           abre para os avaliadores
8. acompanhar                progresso, ouro e tempo — nada de resultados
9. encerrar                  estado → encerrada
10. aplicar exclusões        critérios fixados antes, ainda cego
11. analisar cego            e registrar as conclusões por escrito
12. desbloquear              revela as populações, irreversível
13. exportar CSV             análise confirmatória fora da plataforma
```

### Arquivar junto dos resultados

Versão do protocolo vigente no início da coleta; semente; identificadores das
fontes de cada população; filas sorteadas; CSV completo; data e responsável pelo
desbloqueio; conclusões escritas na fase cega.

Alterações no protocolo depois de iniciada a coleta são admissíveis se
documentadas com data e justificativa — e o relatório final deve apresentar a
análise segundo o protocolo original **e** segundo o alterado.

---

## 13. Referência de comandos

| Comando | Função |
| --- | --- |
| `criar_pesquisa <config.json>` | Cria pesquisa, roteiro e populações |
| `importar_itens <slug> --populacao N --arquivo F` | Carrega itens (JSON/CSV) |
| `criar_avaliadores <slug> nome...` | Cria contas e participações |
| `criar_pesquisador <nome>...` | Cria conta com acesso à gestão |
| `sortear_filas <slug> [--substituir]` | Monta as filas |
| `ancoragem_automatica [--intervalo N]` | Roda em loop: ancora toda pesquisa pendente e promove confirmações. É o serviço `ancoragem` do compose — normalmente não se chama à mão |
| `ancorar_auditoria <slug>` | Carimba a ponta de UMA pesquisa agora, sem esperar a rodada automática |
| `atualizar_ancoras [slug]` | Promove âncoras pendentes a confirmadas, para uma pesquisa ou para todas |
| `analisar_pesquisa <slug>` | Análise no terminal |
| `importar_extracao` | Integração de ontologia (aplicação opcional) |
| `criar_treino <slug> --execucao ...` | Idem, para calibração |

## 14. Estrutura do código

A plataforma é dividida em um **núcleo genérico** e **integrações opcionais de
domínio**. O núcleo não conhece nenhum domínio: nenhum de seus módulos importa
código externo nem menciona o problema específico que originou o projeto.

```
avaliacoes/              núcleo — genérico, obrigatório
integracao_ontologia/    integração opcional (INTEGRACAO_ONTOLOGIA=0 desliga)
```

Rodar com `INTEGRACAO_ONTOLOGIA=0` remove os comandos de domínio e deixa a
plataforma inteiramente funcional — os 39 testes passam sem a integração.

### Escrevendo uma integração para outro domínio

Crie uma aplicação Django com um comando de importação. Ele precisa apenas
montar um dicionário JSON por item e chamar
`avaliacoes.servicos.importar_registros` — ou gerar um arquivo e usar o comando
genérico `importar_itens`. **Nada no núcleo precisa mudar.**

| Arquivo | Responsabilidade |
| --- | --- |
| `models.py` | Estrutura de dados e controles de viés |
| `amostragem.py` | Sorteio das filas |
| `estatistica.py` | Adaptação para scipy/statsmodels/krippendorff — testes, efeito, concordância |
| `analise.py` | Montagem do relatório analítico |
| `views.py` | Telas do avaliador e da análise |
| `admin.py` | Área de gestão do pesquisador |
| `servicos.py` | Regras de criação e importação, compartilhadas por CLI e interface |
| `forms.py` | Formulários da gestão |
| `exportacao.py` | CSV em formato longo e script de análise confirmatória |
| `graficos.py` | Barras divergentes em SVG, para a análise |
| `auditoria.py` | Cadeia de hashes, compromisso da semente, regras e ancoragem |
| `tests.py` | Garantias do desenho, verificadas |

Para adaptar a outro domínio, escreva um comando de importação que gere o JSON
de cada item — nada mais precisa mudar.
