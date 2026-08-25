---
title: Guia metodológico — avaliação cega por especialistas
bibliography: referencias.bib
link-citations: true
---

# Guia metodológico: avaliação cega por especialistas

Este guia documenta a metodologia embutida na plataforma (`avaliacoes/`), o
raciocínio por trás de cada controle de viés e a literatura que sustenta cada
escolha. Não é um manual de uso — isso é `MANUAL.md` — e sim a justificativa
teórica de por que o desenho é como é, para quem precisa defender o método
perante uma banca, um comitê de ética ou um revisor.

O documento segue a mesma ordem do ciclo de um estudo: desenho, vieses e suas
mitigações, análise estatística, dimensionamento, checagem de cegamento e
comunicação dos resultados.

---

## 1. Escopo do desenho

A plataforma implementa um **estudo comparativo entre populações com
avaliação humana cega**: um conjunto de sistemas (populações) produz saídas
sobre os mesmos objetos ou objetos comparáveis; especialistas julgam essas
saídas sem saber de qual sistema vieram; a análise compara as populações por
código opaco até que as conclusões da leitura cega estejam registradas por
escrito.

É, na essência, o mesmo desenho de um **ensaio clínico duplo-cego** adaptado
para avaliação de texto/dados gerados: unidade de julgamento no lugar de
paciente, população de sistema no lugar de braço de tratamento, item-ouro no
lugar de controle de qualidade da coleta. A literatura de avaliação humana de
sistemas de geração de linguagem natural (NLG) chega à mesma conclusão por um
caminho distinto — comparando o que funciona e o que falha em avaliações
publicadas — e converge no mesmo conjunto de práticas: relatar o instrumento
completo, cegar a origem, medir concordância, e não tratar avaliação humana
como automaticamente confiável só por ser humana [@vanderlee2019; @clark2021human].

---

## 2. Vieses considerados e a mitigação implementada

Cada controle do modelo de dados (`avaliacoes/models.py`) e do sorteio
(`avaliacoes/amostragem.py`) responde a uma ameaça específica à validade do
estudo. Esta seção nomeia a ameaça, explica o mecanismo e cita a fonte.

### 2.1 Viés de expectativa do avaliador (rater bias)

**Ameaça.** Se o avaliador sabe de qual sistema veio a saída, o julgamento
deixa de medir só a qualidade da saída — passa a medir também a opinião
prévia sobre o sistema. É o análogo do efeito placebo/expectativa em ensaios
clínicos e do "experimenter effect" em psicologia comportamental.

**Mitigação.** Cegamento de primeiro nível: `Populacao.codigo` nunca é
renderizado na tela do avaliador; a origem existe apenas no vínculo
`Item.populacao`, nunca exposto. Testado explicitamente em
`TestesCegamento.test_tela_de_avaliacao_nao_revela_a_populacao`.

### 2.2 Viés de expectativa de quem analisa e reinterpretação retrospectiva

**Ameaça.** Mesmo com o avaliador cego, quem analisa os resultados pode
enviesar a leitura sabendo (ou suspeitando) qual população é qual — inclusive
ajustando a narrativa depois de ver o resultado, um padrão próximo de
HARKing (hypothesizing after results are known) e da "flexibilidade
analítica não revelada" que infla falsos positivos em ciências
comportamentais [@simmons2011].

**Mitigação.** Cegamento de segundo nível: a tela de análise mostra apenas o
código opaco (`Pesquisa.rotulo_populacao`) enquanto `Pesquisa.cega` for
verdadeiro. O desbloqueio (`Pesquisa.desbloquear`) exige que
`conclusoes_cegas` já esteja preenchido — registrar a conclusão em termos de
A/B/C *antes* de saber quem é quem impede a reinterpretação depois do fato, e
é irreversível. Essa exigência é a versão operacional, dentro da plataforma,
do que o movimento de pré-registro recomenda para todo estudo confirmatório:
declarar a interpretação antes de ter acesso à informação que poderia
distorcê-la [@nosek2018].

### 2.3 Efeito de ordem: fadiga, aprendizado e posição na fila

**Ameaça.** Notas podem subir ou cair sistematicamente conforme a posição na
fila avança — por fadiga, por calibração implícita do avaliador ao longo da
sessão, ou por aprendizado do critério. Se a posição não for aleatória por
população, esse efeito se confunde com o efeito do sistema.

**Mitigação.** A ordem de cada fila é sorteada e gravada (`Atribuicao.ordem`)
a partir da semente da pesquisa. `estatistica.spearman` mede a correlação de
postos entre posição e nota (`analise.verificar_efeito_de_ordem`) e sinaliza
"preocupante" quando `|ρ| ≥ 0,2` e `p < 0,05` — nesse caso o protocolo exige
incluir a posição como covariável na reanálise. O uso de correlação de postos
em vez de Pearson é deliberado: a variável dependente é ordinal.

Esse é exatamente o tipo de viés de posição que a literatura recente sobre
avaliação comparativa por LLM-as-judge redescobriu de forma sistemática — a
ordem de apresentação altera o julgamento mesmo quando o conteúdo é idêntico
— o que reforça que o controle não é precaução teórica, é fenômeno
mensurável e recorrente em julgamento comparativo [@shi2025positionbias].

### 2.4 Ancoragem entre itens equivalentes

**Ameaça.** Se o mesmo avaliador julga duas versões do mesmo objeto do mundo
(a saída do sistema A e a do sistema B para a mesma entrada), a segunda nota
não é independente da primeira — o avaliador ancora no julgamento anterior,
por comparação implícita ou memória. Efeitos de ancoragem em julgamento
sequencial estão bem documentados na literatura de resposta a
questionários e pesquisas de opinião [@tourangeau2000].

**Mitigação.** `Item.chave_equivalencia` identifica o mesmo objeto entre
populações; `amostragem._sortear_por_populacao` nunca entrega dois itens com
a mesma chave ao mesmo avaliador (testado em
`test_nao_entrega_itens_equivalentes_ao_mesmo_avaliador`). A comparação entre
sistemas é sempre *between-subjects* por objeto, nunca pareada pelo mesmo
avaliador no mesmo objeto.

### 2.5 Satisficing e desatenção do avaliador

**Ameaça.** Em tarefas repetitivas de julgamento, avaliadores podem responder
sem ler o conteúdo (satisficing), especialmente sob fadiga ou baixo
engajamento — um problema bem descrito em pesquisas online e em
crowdsourcing [@oppenheimer2009; @kittur2008].

**Mitigação.** Itens-ouro (`Item.e_ouro`, gabarito conhecido) são
espalhados por toda a fila, não agrupados no início, para medir atenção ao
longo de toda a sessão. `estatistica.avaliar_acerto_ouro` calcula a taxa de
acerto por avaliador; o protocolo recomenda desqualificar quem fica abaixo de
um limiar fixado antes da coleta. Retestes (repetição do mesmo item mais
adiante) medem a mesma coisa por outro ângulo: consistência intra-avaliador,
via `estatistica.concordancia_reteste`.

### 2.6 Confusão entre efeito de avaliador e efeito de população (pseudorreplicação)

**Ameaça.** Cada avaliador julga muitas unidades, e cada item pode ser
julgado por vários avaliadores — as observações não são independentes entre
si. Tratar cada resposta como uma observação independente (o que os testes
não-paramétricos do módulo `estatistica.py` fazem, por construção) subestima
a variância real e infla a taxa de falso positivo. Esse é precisamente o
problema batizado de "language-as-fixed-effect fallacy": tratar itens (ou
sujeitos) como efeito fixo quando deveriam ser efeito aleatório distorce a
generalização da conclusão [@clarkfixedeffect1973; @baayen2008mixed].

**Mitigação em duas camadas:**

1. **Dentro da plataforma**, `analise.verificar_consistencia_entre_avaliadores`
   repete a comparação principal *dentro de cada avaliador* — cada um julga
   itens das duas populações, servindo como seu próprio controle. Se o sinal
   da diferença divergir entre avaliadores, o resultado agregado não deve ser
   lido como efeito da população.
2. **Fora da plataforma**, a exportação em formato longo
   (`avaliacoes/exportacao.py`) é desenhada para alimentar um modelo misto
   ordinal com interceptos aleatórios cruzados para avaliador e item — a
   solução padrão da literatura para este problema
   [@baayen2008mixed; @christensen2023ordinal], documentada com exemplo em R
   no `MANUAL.md` §10. Isto é declarado como limite, não escondido: os testes
   internos da plataforma são a leitura rápida e conservadora durante a
   coleta; a inferência confirmatória que sustenta a publicação deve rodar o
   modelo misto.

### 2.7 Amostra de avaliadores não representativa

**Ameaça.** Especialistas costumam ser recrutados por conveniência (colegas,
rede do laboratório), não por amostra aleatória de uma população de
especialistas. Além disso, avaliadores não especialistas (crowdworkers,
por exemplo) produzem julgamentos sistematicamente diferentes dos de
especialistas em tarefas de linguagem, o que é bem documentado tanto para
anotação geral [@snow2008] quanto para avaliação de tradução automática, onde
a escolha entre avaliadores especialistas e não especialistas muda a
conclusão do estudo [@freitag2021experts]. Crowdworkers de plataformas como
o Mechanical Turk, especificamente, mostram baixa confiabilidade em tarefas
de geração de texto aberto [@karpinska2021perils].

**Mitigação.** `Participacao.e_especialista` marca a condição, definida
**antes** da coleta e nunca revista depois. `analise.comparar_especialistas`
roda a comparação principal separadamente nos dois subgrupos; se a conclusão
divergir, o protocolo declara que ela vale apenas para a subamostra de
especialistas. Isto não elimina a ameaça à validade externa — só a torna
visível e reportável, que é o que a literatura recomenda quando o
recrutamento probabilístico não é viável.

### 2.8 Múltiplas comparações

**Ameaça.** Comparar mais de duas populações multiplica o número de testes
par a par, e cada teste adicional aumenta a chance de um falso positivo em
algum par por acaso. Com `k` populações, o número de pares cresce como
`k(k-1)/2` — 3 populações já geram 3 comparações, 5 geram 10.

**Mitigação.** `estatistica.corrigir_holm` aplica a correção
sequencial de Holm sobre os p-valores de Mann-Whitney de cada par
[@holm1979]. Holm foi escolhido em vez de Bonferroni puro por controlar o
mesmo erro familiar com mais poder, e em vez de FDR/Benjamini-Hochberg
[@benjaminihochberg1995] por ser mais conservador — apropriado para a leitura
primária de um estudo confirmatório, ao custo de poder estatístico quando há
muitos pares (ver §4).

### 2.9 Vieses de flexibilidade analítica pós-hoc

**Ameaça.** Decidir critérios de exclusão de avaliadores depois de ver os
resultados — por exemplo, excluir quem discorda da conclusão esperada —
é uma forma de viés de seleção que produz exatamente o resultado que se
queria encontrar. É um caso específico da "flexibilidade não revelada" que
[@simmons2011] mostra ser suficiente para transformar qualquer conjunto de
dados em um resultado "significante".

**Mitigação.** `Participacao.excluida` e `motivo_exclusao` documentam a
exclusão, mas o protocolo (`MANUAL.md` §10) exige que o critério seja
**numérico e fixado antes da coleta** (ex.: acerto em ouro < 60%). A análise
sem exclusão alguma (`montar_analise` → `perguntas_sem_exclusao`) roda
sempre em paralelo quando há excluídos: se as duas versões divergirem, essa
divergência — não o número final — é o resultado principal a ser
comunicado. O mesmo vale para exclusão de itens (`Item.excluido`), sujeita
à mesma regra e à mesma análise paralela.

**Mitigação adicional — registro auditável.** Todas as decisões do estudo são
gravadas numa cadeia em que cada evento carrega o hash do anterior
(`avaliacoes/auditoria.py`), e doze regras conferem mecanicamente as
invariantes do protocolo — entre elas que nenhuma exclusão foi decidida depois
do desbloqueio e que as conclusões cegas precedem a revelação. A semente do
sorteio fica selada por um compromisso criptográfico até o desbloqueio, o que
impede escolher a aleatorização em vez de sorteá-la.

O limite precisa ser declarado junto: a cadeia vive no mesmo banco que os dados,
e quem tem acesso de escrita pode reescrevê-la inteira. O que a torna prova é a
ancoragem externa do hash da ponta num carimbo de tempo — sem ela, o registro é
de boa-fé. É a mesma lógica de um pré-registro: o valor não está em escrever a
hipótese, e sim em depositá-la onde não dá para mudar depois [@nosek2018].

**Mitigação adicional — registro de protocolo.** Uma variante silenciosa do
mesmo problema é alterar o roteiro depois que a coleta começou: as respostas
dadas antes e depois passam a medir coisas diferentes, sem que nada no
resultado denuncie isso. A plataforma grava o roteiro e os parâmetros em
`Pesquisa.protocolo_versoes` quando a coleta abre e trava sua edição.
Alterações continuam possíveis — são legítimas quando documentadas — mas
exigem justificativa escrita e produzem uma versão nova, preservando a
anterior. O relatório final deve apresentar a análise segundo cada versão
vigente.

---

## 3. Análise estatística

Nenhum dos cálculos abaixo é implementado na plataforma: `avaliacoes/estatistica.py`
é uma camada de adaptação sobre **scipy** (testes de postos, bootstrap,
distribuições), **statsmodels** (correção de Holm) e o pacote **krippendorff**
(concordância). A escolha dos métodos — e a justificativa de cada um, que é o
assunto desta seção — continua sendo do projeto; a aritmética, não.

### 3.1 Por que não média e teste-t

Uma escala Likert é uma sequência ordenada de categorias, não um intervalo
métrico: a distância entre "discordo" e "discordo parcialmente" não é
necessariamente igual à distância entre "concordo parcialmente" e "concordo".
Tratar esses dados como intervalares (média, desvio-padrão, teste-t) é uma
prática comum mas questionável, e a literatura de metodologia em educação e
saúde tem um debate longo e não totalmente resolvido sobre o tema
[@jamieson2004; @norman2010; @sullivan2013]. A postura da plataforma é
conservadora: reporta mediana e IQR como estatística primária, mostra a
média apenas como referência secundária, e usa testes de postos (que só
assumem ordem, não distância) para toda inferência.

### 3.2 Tendência central e intervalo de confiança

`estatistica.descritivas` reporta mediana, quartis e um IC de 95% para a
mediana via *bootstrap* percentílico (2000 reamostras por padrão), que não
assume normalidade nem forma conhecida da distribuição — apropriado para
dados ordinais em amostras pequenas a moderadas [@efron1993bootstrap].

### 3.3 Comparação entre populações

- **Global:** Kruskal-Wallis [@kruskalwallis1952], com correção de empates,
  testa se pelo menos uma população difere das demais.
- **Par a par:** Mann-Whitney U [@mannwhitney1947]. Em amostra pequena sem
  empates é usado o **teste exato**; no resto, a aproximação normal com
  correção de continuidade e de empates. Quando não há variação alguma entre as
  amostras o p é indefinido, e a plataforma reporta isso em vez de um número.
- **Correção familiar:** Holm sobre os p-valores pareados (§2.8). O
  protocolo instrui ler **apenas o p ajustado**.

### 3.4 Tamanho de efeito

O δ de Cliff [@cliff1993] — P(A > B) − P(A < B) — é reportado sempre junto do
teste de hipótese, com IC de 95% por bootstrap
(`estatistica.ic_delta_de_cliff`). A razão é metodológica, não estilística:
significância estatística não informa magnitude, e um resultado não
significante não é evidência de equivalência — só o intervalo do δ permite
essa leitura. As faixas de magnitude usadas
(desprezível/pequeno/médio/grande) seguem a proposta de Cliff, refinada por
[@vargha2000] para a estatística de efeito de tamanho comum (CL/A).

### 3.5 Concordância entre avaliadores

O α de Krippendorff [@krippendorff2011alpha] mede a concordância nos itens
sobrepostos, com duas vantagens sobre o κ de Cohen/Fleiss para este desenho:
aceita número variável de avaliadores por item (a sobreposição não é
uniforme) e aceita métrica de distância diferente por tipo de dado — ordinal
para escalas, nominal para rótulos categóricos
(`estatistica.alpha_krippendorff`, parâmetro `nivel`). Os limiares de
leitura (`classificar_alpha`: ≥0,80 confiável; 0,667–0,80 tolerável só para
conclusões preliminares; abaixo, instrumento a revisar) seguem a
recomendação do próprio Krippendorff. Para κ como alternativa histórica de
referência e sua tabela de interpretação, ver [@landiskoch1977]; para uma
discussão específica de concordância entre anotadores em tarefas de PLN, ver
[@artsteinpoesio2008].

O α é tratado como **pré-requisito de interpretação, não desfecho**: abaixo
do limiar tolerável, uma diferença "significante" entre populações pode
refletir instrumento mal calibrado, não sistemas diferentes.

### 3.6 Rendimento estimado

Proporção de itens aprovados × tamanho total da população, com IC
propagado por bootstrap (`estatistica.rendimento_estimado`). É a métrica que
torna comparáveis populações de tamanhos muito diferentes — 60% de precisão
sobre 3.000 itens rende mais itens aproveitáveis que 90% sobre 1.000. Fica
oculta durante a fase cega porque o tamanho da população é conhecido por
quem montou o estudo e identificaria a execução.

### 3.7 O limite da independência

Voltando ao ponto de §2.6: todos os testes acima tratam cada resposta como
uma observação independente. Isso é uma simplificação deliberadamente
conservadora para leitura rápida durante a coleta — não para a conclusão
final de um estudo publicável. A análise confirmatória correta é um modelo
ordinal misto com interceptos aleatórios cruzados para avaliador e item
[@clarkfixedeffect1973; @baayen2008mixed], implementável em R com
`ordinal::clmm` [@christensen2023ordinal]. A tela de análise gera esse script
já parametrizado com o estudo (`exportacao.gerar_script_analise`), com o
filtro correto de retestes, itens-ouro e exclusões — escrever esse filtro à
mão é onde se erra, e o erro não aparece na saída do modelo.

---

## 4. Dimensionamento e número de populações

Com ~100 julgamentos por população e α = 0,05 bilateral, o poder aproximado
para detectar um δ de Cliff varia de ~0,28 (efeito desprezível, 0,10) a
>0,99 (efeito grande, 0,50) — suficiente para efeitos pequenos ou maiores,
insuficiente para diferenças sutis. Essas faixas de poder seguem as
convenções de tamanho de efeito de [@cohen1988], adaptadas à métrica
ordinal por [@vargha2000].

Esses números são calculados na própria plataforma
(`estatistica.poder_aproximado`, pela fórmula de Noether para o teste de
postos) e exibidos na etapa de parâmetros do assistente e no painel da
pesquisa, para que o dimensionamento seja parte da decisão de montagem — e
não uma tabela de manual, fácil demais de pular.

O número de populações comparadas tem custo direto em poder após a correção
de Holm: com 6 pares (4 populações), um p bruto de 0,01 vira ~0,06 ajustado.
**Limitar a três populações por estudo**, ou eleger uma referência e comparar
as demais só contra ela, é a recomendação prática decorrente direta de
§2.8 — não uma convenção arbitrária.

---

## 5. Checagem de cegamento

Nenhum desenho cego é cego por completo: um avaliador atento pode inferir a
origem por estilo (comprimento, vocabulário, formatação), mesmo sem ver o
código da população. A prática recomendada em ensaios clínicos para esta
situação é **medir, não presumir**: perguntar ao próprio sujeito, ao final,
se ele percebeu a que grupo pertencia cada observação, e reportar a taxa de
acerto dessa percepção junto dos resultados — o que a literatura formaliza
como índice de cegamento [@bang2004blinding].

A plataforma implementa essa checagem: com `Pesquisa.checagem_cegamento`
ligado, o avaliador responde ao **fim da fila** se percebeu agrupamentos
entre os itens, qual pista o levou a isso, e quanta confiança tem nessa
percepção (`ChecagemCegamento`). O resultado aparece na tela de análise como
taxa de percepção declarada, com os relatos em texto.

A pergunta só aparece no fim, e isso é deliberado: feita antes, ensinaria o
avaliador a procurar agrupamentos que ele não procuraria sozinho — passaria a
**criar** a percepção que pretendia medir.

**Limitação a declarar no relatório.** O que se mede aqui é *percepção
autodeclarada*, não o índice formal de cegamento de [@bang2004blinding]. O
índice exige coletar palpites sobre a origem e conferi-los contra a
população real, o que demandaria um desenho de coleta próprio — o avaliador
nunca vê rótulo de população algum contra o qual palpitar. Na prática, a
percepção declarada responde à pergunta operacional (houve quem dissesse ter
notado padrões, e por qual pista?), mas não quantifica se esse alguém
acertaria a origem.

---

## 6. Comunicação dos resultados

Dados ordinais Likert se comunicam mal em gráfico de barras simples ou de
médias com erro-padrão (que reintroduz a suposição intervalar que a análise
evitou). A prática recomendada para relatar distribuições de resposta em
escala é o gráfico de barras empilhadas divergentes, com a categoria neutra
dividida ao meio e as extremidades em cores opostas [@heiberger2014diverging].
A tela de análise desenha esse gráfico por pergunta ordinal
(`avaliacoes/graficos.py`), com o eixo zero alinhado entre populações — é o
que torna a comparação visual legítima: duas populações podem ter a mesma
mediana e distribuições de discordância bem diferentes.

Ao relatar significância, reportar **sempre** o IC do δ de Cliff junto do
p ajustado (§3.4): é o que permite distinguir "não há diferença" de "não
houve poder para detectar diferença", uma confusão comum na leitura de
resultados não significantes.

---

## 7. Por que avaliação humana cega, não um LLM como juiz

Uma alternativa cada vez mais comum para comparar saídas de sistemas de
linguagem é usar outro LLM como avaliador ("LLM-as-a-judge") em vez de
especialistas humanos — mais barato e mais rápido. A literatura recente
mostra que essa alternativa tem valor, mas não é substituto direto: juízes
automáticos concordam razoavelmente bem com humanos em casos claros, mas
carregam vieses próprios e sistemáticos — preferência pela própria saída,
sensibilidade à ordem de apresentação (o mesmo viés de posição discutido em
§2.3 aparece de forma ainda mais pronunciada em juízes automáticos)
[@zheng2023judging; @shi2025positionbias], e desempenho que não generaliza
igualmente bem entre tarefas [@chianglee2023]. Mais fundamental: otimizar um
sistema para agradar um juiz automático (ou mesmo para agradar avaliadores
humanos não especialistas, coletados sem controle de qualidade) tende a
produzir respostas que *parecem* melhores sem *serem* melhores — o próprio
sinal de "feedback humano" deixa de ser padrão-ouro quando não é coletado com
os controles que este guia descreve [@hosking2024feedback]. Essa lacuna entre
avaliação automática e humana motiva, historicamente, a prática de reportar
as duas em paralelo sempre que possível [@belzreiter2006].

A escolha de arquitetura da plataforma decorre diretamente disso: ela existe
porque avaliação humana especializada, cega e com controles de viés
explícitos continua sendo a referência contra a qual qualquer atalho
automatizado precisa ser calibrado — não porque avaliação automática seja
inválida, mas porque validar um juiz automático exige primeiro ter, em algum
lugar, um julgamento humano confiável para comparar.

---

## 8. Checklist operacional

Resumo da ordem de operações completa, com a seção deste guia que justifica
cada etapa:

| Etapa | Controle de viés envolvido |
|---|---|
| Definir roteiro e populações | §2.9 (nada pode ser decidido depois de ver dados) |
| Curar itens-ouro, balanceados entre casos bons e ruins | §2.5 |
| Calibrar avaliadores com itens fora da amostra | §2.5, evita contaminação da coleta real |
| Sortear filas pela semente | §2.3, §2.4 |
| Coletar sem olhar diferenças entre populações | §2.2 |
| Aplicar critérios de exclusão fixados antes | §2.9 |
| Analisar cego e registrar conclusões por escrito | §2.2 |
| Verificar efeito de ordem, consistência entre avaliadores, especialistas × não | §2.3, §2.6, §2.7 |
| Desbloquear (irreversível) | §2.2 |
| Exportar para análise confirmatória com modelo misto | §2.6, §3.7 |

Para o passo a passo operacional (comandos, telas, formatos de arquivo), ver
`MANUAL.md`. Para lacunas nesta metodologia e funcionalidades que ainda
faltam para fechá-las, ver `RECOMENDACOES.md`.

---

## Referências

<div id="refs"></div>
