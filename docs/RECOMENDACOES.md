# Relatório de recomendações para o desenvolvimento da plataforma

Este relatório complementa `docs/METODOLOGIA.md`. Enquanto o guia
metodológico explica e justifica o que a plataforma **já faz**, este
documento lista o que ela **ainda não faz** — furos no desenho atual e
necessidades comuns a este tipo de estudo que não têm suporte hoje —, com
recomendações concretas de implementação. Baseado em leitura do código-fonte
atual (`avaliacoes/models.py`, `estatistica.py`, `amostragem.py`,
`analise.py`, `admin.py`) e do `MANUAL.md`, não em suposição sobre o que a
plataforma "deveria" ter.

Cada item indica prioridade (**alta** = ameaça à validade do estudo;
**média** = lacuna funcional comum; **baixa** = conveniência) e esforço
estimado de implementação, dado o padrão de código existente.

> **Estado em 25/08/2026:** os 9 itens de prioridade alta e média foram
> aplicados — marcados abaixo com ✅ **Aplicado**. Os de prioridade baixa
> seguem em aberto, salvo o 1.7, resolvido de carona pela migração descrita
> em §5.
>
> **Mudança de rumo posterior:** toda a estatística própria foi migrada para
> scipy, statsmodels e o pacote `krippendorff` — ver **§5. Migração para
> bibliotecas consolidadas**, que reverte a recomendação original do item 1.10
> e um dos pontos de §4.
>
> **Estado em 25/08/2026 (segunda rodada):** os itens de baixa prioridade
> restantes (1.5, 1.8, 1.9, 2.5) foram aplicados, e o 2.4 foi substituído por um
> sistema de auditoria bem maior que o originalmente proposto — ver
> **§6. Auditoria criptográfica**. Só o 2.6 (verificar texto livre na exportação)
> e o 2.7 (internacionalização, desaconselhado) seguem em aberto.

---

## 1. Furos metodológicos no desenho atual

### 1.1 Pré-registro não é tecnicamente reforçado

✅ **Aplicado.** `Pesquisa.protocolo_versoes` guarda o roteiro e os parâmetros a cada versão; `abrir_coleta` registra a versão 1 e trava a edição. Destravar exige justificativa escrita (`servicos.destravar_protocolo`), e retravar grava a versão nova sem apagar as anteriores. O painel mostra o histórico e o diff do que ainda não foi registrado.

**O problema.** Nada impede editar `perguntas`, `campos_exibicao` ou os
parâmetros de amostragem (`itens_por_avaliador`, `fracao_sobreposicao`,
`fracao_reteste`) depois que o estado da pesquisa já é `coleta`. Em
`PesquisaAdmin`, o único campo somente-leitura é `desbloqueada_em`
(`avaliacoes/admin.py:83`) — o roteiro inteiro permanece editável durante a
coleta. O `MANUAL.md` recomenda arquivar "a versão do protocolo vigente no
início da coleta" (§14), mas isso depende inteiramente de disciplina manual
do pesquisador: a plataforma não grava nem impõe esse instantâneo.

**Por que importa.** É exatamente o tipo de flexibilidade não revelada que a
literatura de integridade de pesquisa aponta como suficiente para produzir
falsos positivos mesmo sem má-fé — ver `METODOLOGIA.md` §2.9
[@simmons2011]. Um roteiro que muda no meio da coleta invalida a comparação
entre avaliadores que responderam antes e depois da mudança, silenciosamente.

**Recomendação (alta prioridade, esforço médio).** Ao transicionar
`Pesquisa.estado` para `coleta` (`servicos.abrir_coleta`), gravar um
instantâneo JSON do roteiro e dos parâmetros (reaproveitando o padrão já
usado em `RascunhoPesquisa.definicao`) num novo campo, por exemplo
`Pesquisa.protocolo_registrado`. Tornar `perguntas`, `rotulos`,
`campos_exibicao` e os parâmetros de amostragem somente-leitura no admin
enquanto `estado != "rascunho"`, e expor no painel um diff textual caso o
instantâneo divirja do estado atual (sinal de que algo foi alterado por
fora do fluxo normal).

### 1.2 Exclusão só existe no nível do avaliador, não do item

✅ **Aplicado.** `Item.excluido` / `Item.motivo_exclusao`, filtrados em `analise._base_respostas` sob a mesma bandeira das exclusões de avaliador — a análise sem exclusão alguma continua enxergando tudo.

**O problema.** `Participacao.excluida` (models.py:287) permite excluir um
avaliador com motivo documentado e reanálise em paralelo. Não existe
equivalente para um **item** — um registro mal importado, um item-ouro que se
revela ambíguo depois de coletado, ou um item cujo `dados` está corrompido
só pode ser removido apagando a linha do banco, o que destrói o rastro de
por que ele saiu da análise.

**Recomendação (média prioridade, esforço baixo).** Adicionar
`Item.excluido` / `Item.motivo_exclusao`, no mesmo padrão de
`Participacao`, e filtrar em `analise._base_respostas`. Reaproveita
exatamente o mecanismo de "análise sem exclusão alguma rodando em paralelo"
que já existe para avaliadores.

### 1.3 Ausência de checagem estruturada de cegamento

✅ **Aplicado (com escopo reduzido).** Modelo `ChecagemCegamento`, perguntado ao fim da fila quando `Pesquisa.checagem_cegamento` está ligado, e resumido na análise. Reporta percepção autodeclarada, **não** o índice de Bang — ver a limitação registrada em `METODOLOGIA.md` §5.

**O problema.** `METODOLOGIA.md` §5 descreve a prática recomendada — medir a
percepção do avaliador sobre agrupamentos, não presumir cegamento perfeito
[@bang2004blinding] — mas hoje isso depende de o pesquisador lembrar de
adicionar uma pergunta extra ao roteiro manualmente. Não há campo, tela ou
métrica dedicada.

**Recomendação (média prioridade, esforço médio).** Um tipo de pergunta
opcional "checagem de cegamento", exibido só ao final da fila (não item a
item), pedindo a suspeita de agrupamento por população. `analise.py` já tem
o padrão de comparar percepção declarada com a verdade conhecida
(`avaliar_acerto_ouro` faz isso para itens-ouro); o mesmo padrão se aplica
aqui — reportar a taxa de acerto da suspeita do avaliador, por avaliador e
agregada, ao lado do α de Krippendorff.

### 1.4 Não-independência das observações fica inteiramente fora da plataforma

✅ **Aplicado.** `exportacao.gerar_script_analise` gera o script R já parametrizado, com o filtro correto e um `clmm` por pergunta ordinal, baixável em `/p/<slug>/analise/script/`. O CSV ganhou as colunas `item_excluido` e `participacao_excluida` que o filtro exige.

**O problema.** Todo teste em `estatistica.py` (Mann-Whitney, Kruskal-Wallis,
δ de Cliff) trata cada resposta como independente, o que — como o próprio
docstring do módulo reconhece — não é verdade (`METODOLOGIA.md` §2.6, §3.7).
A mitigação hoje é textual: o `MANUAL.md` mostra um trecho de R
(`ordinal::clmm`) para ser copiado manualmente. Não há nada que gere esse
script a partir da pesquisa real, nem verificação de que ele foi rodado.

**Recomendação (média prioridade, esforço baixo).** Gerar, junto da
exportação CSV (`exportacao.py`), um script R (ou Python/`statsmodels`,
se preferível não depender de R) já parametrizado com o nome do arquivo, as
colunas corretas e o filtro `tipo_atribuicao == "normal" & item_ouro == 0`
— hoje escrito à mão pelo usuário a partir do exemplo do manual. Reduz a
chance de o filtro sair errado, que invalidaria a exclusão de retestes e
itens-ouro.

### 1.5 Correção de múltiplos testes não cobre múltiplos desfechos

**O problema.** `corrigir_holm` corrige os pares de populações **dentro de
uma pergunta** (`analise.analisar_pergunta`, chamado uma vez por pergunta em
`montar_analise`). Um estudo com várias perguntas ordinais testa cada uma
independentemente, sem correção cruzada entre desfechos. Com 4 perguntas ×
3 pares cada, são 12 testes lidos como se fossem 3 famílias separadas.

**Recomendação (baixa prioridade — depende de decisão metodológica, não só
de código).** Não implementar uma correção automática cega: a prática
correta é o pesquisador declarar um desfecho primário na etapa de definição
do roteiro (o assistente já pergunta qual pergunta é a "principal" para a
prévia — reaproveitar esse campo) e tratar as demais como secundárias,
reportadas sem correção formal, mas identificadas como tal no relatório de
análise. Isso é uma mudança de rotulagem no template de análise, não uma
mudança estatística.

### 1.6 α de Krippendorff sem intervalo de confiança

✅ **Aplicado.** `estatistica.ic_alpha_krippendorff` faz bootstrap por unidade (item), exibido ao lado do α na análise.

**O problema.** `alpha_krippendorff` devolve um ponto estimado
(`estatistica.py:338-398`); todo o resto do módulo (mediana, δ de Cliff,
rendimento) reporta IC por bootstrap. A inconsistência é notável porque α é
justamente o número usado como pré-requisito de interpretação — um α pontual
de 0,70 e um α com IC [0,55; 0,85] sustentam decisões muito diferentes sobre
se o instrumento está pronto.

**Recomendação (média prioridade, esforço baixo — o padrão de bootstrap já
existe em quatro outras funções do módulo).** Bootstrap por unidade (reamostrar
itens com reposição, recalcular α a cada reamostra), retornando percentil
2,5/97,5, seguindo o mesmo padrão de `ic_delta_de_cliff`.

### 1.7 Testes assintóticos falham silenciosamente em amostras pequenas

✅ **Resolvido pela migração (§5).** `scipy.stats.mannwhitneyu(method="auto")`
usa o teste exato em amostra pequena sem empates, e a plataforma passou a
reportar esse p em vez de recusá-lo. `kruskal_wallis` e `mann_whitney` ganharam
guarda para o caso sem variação alguma, em que a biblioteca devolve `nan`.
Nada de permutação precisou ser implementado aqui.

**O problema (registro original).** `mann_whitney` devolve `p=None` com aviso abaixo de 8 por
grupo (`estatistica.py:238`); `kruskal_wallis` não tem proteção equivalente
e devolve um p via aproximação qui-quadrado mesmo com grupos pequenos, onde
essa aproximação é conhecidamente ruim. Não há teste exato como alternativa
para os casos de piloto ou amostra reduzida — cenário comum em rodadas
piloto de calibração do instrumento.

**Recomendação (baixa prioridade, esforço médio — exige implementar
permutação exata ou de Monte Carlo sem depender de bibliotecas pesadas, dado
que o projeto evita `scipy` deliberadamente).** Para grupos pequenos (< 8),
oferecer um p-valor por teste de permutação exato (Mann-Whitney) ou Monte
Carlo com número fixo de reamostras — mais barato de implementar corretamente
que a correção da aproximação normal, e sem a limitação de tabela de
significância.

### 1.8 Ausência de aviso ao configurar muitas populações

**O problema.** `METODOLOGIA.md` §4 recomenda limitar a três populações por
estudo, pela perda de poder após Holm. Nada no assistente
(`avaliacoes/assistente.py`) ou no admin avisa quando uma pesquisa é
configurada com quatro ou mais.

**Recomendação (baixa prioridade, esforço baixo).** Aviso não-bloqueante na
etapa 4 do assistente ("Parâmetros") e no checklist do painel quando
`populacoes.count() > 3`, mostrando o número de pares resultante e o efeito
esperado da correção de Holm sobre o poder.

### 1.9 Ausência de suporte a sessões/pausas

**O problema.** O `MANUAL.md` recomenda dividir 60 itens em duas sessões de
30 para limitar fadiga, mas a fila é uma sequência única — não há conceito
de "sessão" no modelo, nem lembrete de pausa, nem análise de fadiga por
sessão (só por posição contínua, via `verificar_efeito_de_ordem`).

**Recomendação (baixa prioridade, esforço médio).** Não é necessário
modelar sessões formalmente: um lembrete simples na tela do avaliador
("você já respondeu N itens nesta sessão; considere uma pausa") a cada bloco
configurável já atende o propósito, sem exigir mudança no modelo de dados.

### 1.10 Rotinas estatísticas próprias sem validação cruzada contra referência

✅ **Aplicado, e depois superado pela migração (§5).** Numa primeira etapa, `scipy` entrou como
grupo `dev` e os testes conferiram Mann-Whitney, Kruskal-Wallis, Spearman, o quantil da normal e
o percentil contra scipy/numpy, além do α contra a matriz de coincidências. **Todas as rotinas
conferiram** — nenhum erro de implementação foi encontrado. Em seguida, porém, a decisão de fundo
mudou: em vez de validar código próprio, ele foi substituído por bibliotecas consolidadas.

**O problema.** `estatistica.py` implementa Mann-Whitney, Kruskal-Wallis, a
qui-quadrado (via função gama incompleta manual) e o α de Krippendorff do
zero, sem depender de `scipy`/`numpy` — escolha deliberada de manter o
projeto leve (`pyproject.toml` só traz `pyarrow` como dependência pesada,
e é opcional). Isso é razoável para reduzir superfície de dependência, mas
significa que um erro sutil de implementação (por exemplo, na fração
contínua de Lentz da qui-quadrado, `estatistica.py:296-317`) produziria
p-valores incorretos sem nenhum sinal de alerta — o tipo de erro mais caro
possível numa plataforma cujo produto final é justamente um p-valor.
`tests.py` cobre casos de sanidade (diferença clara, ausência de diferença),
mas não compara contra uma implementação de referência em valores
específicos.

**Recomendação (alta prioridade, esforço baixo — não requer adicionar
dependência de runtime, só de teste).** Adicionar `scipy` como dependência
**apenas de desenvolvimento/teste** (`[dependency-groups.dev]` ou
equivalente em `pyproject.toml`) e um teste que compara a saída de
`mann_whitney`, `kruskal_wallis` e `alpha_krippendorff` contra
`scipy.stats.mannwhitneyu`, `scipy.stats.kruskal` e `krippendorff.alpha`
(ou `statsmodels`) em vetores fixos, com tolerância numérica. Não muda a
implementação em produção — só dá confiança de que ela está correta.

---

## 2. Necessidades comuns a este tipo de estudo, ainda sem suporte

### 2.1 Calculadora de poder/tamanho de amostra na interface

✅ **Aplicado.** `estatistica.poder_aproximado` (fórmula de Noether) e `tamanho_amostra_necessario`, exibidos como tabela na etapa 4 do assistente (estimativa) e no painel da pesquisa (números reais).

Hoje o dimensionamento (`METODOLOGIA.md` §4) é uma tabela estática no
manual. Um cálculo interativo na etapa 4 do assistente — dado
`itens_por_avaliador` × número de avaliadores planejados, mostrar o poder
aproximado para detectar δ pequeno/médio/grande — tornaria a decisão de
tamanho de amostra parte do fluxo, não uma leitura à parte fácil de pular.
**Prioridade média, esforço médio.**

### 2.2 Visualização no relatório de análise

✅ **Aplicado.** `avaliacoes/graficos.py` desenha barras empilhadas divergentes em SVG no servidor, com o ponto neutro dividido ao meio. Sem dependência de JS e usando só tokens de tema, para acompanhar claro e escuro.

A análise hoje é só tabular. Gráficos de barras empilhadas divergentes por
pergunta ordinal (`METODOLOGIA.md` §6, [@heiberger2014diverging]) tornariam
o padrão de discordância entre populações legível de imediato — hoje isso
exige ler tabelas de distribuição percentual. **Prioridade média, esforço
médio** (SVG server-side simples resolveria sem adicionar dependência de
JS de gráficos).

### 2.3 Consentimento informado e conformidade com LGPD

✅ **Aplicado (parcialmente).** `Pesquisa.termo_consentimento` e `Participacao.consentimento_em`: a fila não abre antes do aceite, que fica registrado com data. Cobre a exigência usual de comitê de ética; **não** cobre política de retenção nem os demais deveres de LGPD, que seguem em aberto.

**O problema.** A plataforma coleta dados de desempenho e comportamento de
avaliadores humanos (tempo por item, respostas, taxa de acerto em ouro) sem
nenhum mecanismo de consentimento informado, termo de uso ou política de
retenção de dados. Não há menção a aprovação de comitê de ética, consentimento
ou LGPD em nenhum lugar do código ou da documentação — uma lacuna relevante
para uma plataforma de pesquisa com sujeitos humanos operando no Brasil.

**Recomendação (alta prioridade para uso em pesquisa formal com submissão a
comitê de ética; esforço baixo).** Um campo de aceite obrigatório na tela de
instruções antes do primeiro item (texto configurável por pesquisa,
análogo a `Pesquisa.instrucoes`), com timestamp gravado em `Participacao`.
Não é proteção jurídica completa, mas é o mínimo que qualquer submissão a
comitê de ética institucional vai exigir documentado no sistema.

### 2.4 Trilha de auditoria sobre a definição da pesquisa

O Django admin já registra todo `add`/`change`/`delete` feito pela interface
em `django.contrib.admin.models.LogEntry` (habilitado automaticamente por
`django.contrib.admin` estar em `INSTALLED_APPS`) — mas esse histórico não é
exposto em lugar algum específico da pesquisa, nem cruzado com o
instantâneo do protocolo (item 1.1). **Prioridade baixa, esforço baixo**:
um link no painel da pesquisa para o histórico de `LogEntry` filtrado pelos
objetos daquela pesquisa (`Pesquisa`, `Pergunta`, `Rotulo`, `Populacao`
relacionados) já aproveitaria o mecanismo existente sem construir nada novo.

### 2.5 Monitoramento de deriva do avaliador ao longo do tempo

`qualidade_dos_avaliadores` reporta taxa de acerto em ouro e consistência de
reteste **agregadas** ao fim. Não há decomposição temporal (a taxa de acerto
caiu na segunda metade da fila?) — que seria o sinal mais direto de fadiga
ou perda de engajamento, complementar ao efeito de ordem já medido sobre as
notas. **Prioridade baixa, esforço baixo**: já há os dados
(`Atribuicao.ordem`, `Resposta.enviada_em`); é questão de segmentar a mesma
consulta em metade inicial/final da fila.

### 2.6 Suporte a texto livre além de leitura qualitativa manual

`Pergunta.Tipo.TEXTO` existe no modelo mas a análise (`analise.py`) não faz
nada com respostas de texto livre além de armazená-las — nenhuma contagem de
palavras, nenhuma agregação, nenhuma exportação destacada. Não é
necessariamente um furo (leitura qualitativa manual é apropriada para texto
livre, e automatizar demais aqui seria over-engineering), mas vale garantir
que a exportação CSV as inclui de forma legível para leitura manual em
planilha. **Prioridade baixa** — verificar, não necessariamente construir.

### 2.7 Internacionalização da tela do avaliador

Toda a interface — inclusive a do avaliador — está fixa em português
(`LANGUAGE_CODE = "pt-br"`, `plataforma/settings.py:78`). Para um núcleo que
se declara "agnóstico ao domínio" e pensado para reuso, isso é uma
suposição implícita sobre quem vai usar a plataforma. **Prioridade baixa**
— só relevante se houver plano concreto de uso com avaliadores não
lusófonos; não recomendamos investir nisso sem essa necessidade declarada.

---

## 3. Recomendações priorizadas

| # | Item | Prioridade | Estado / esforço |
|---|---|---|---|
| 1.1 | Instantâneo do protocolo ao abrir coleta + campos somente-leitura | Alta | ✅ Aplicado |
| 1.10 | Validar rotinas estatísticas contra `scipy`/referência (dev-only) | Alta | ✅ Aplicado |
| 2.3 | Consentimento informado com timestamp | Alta | ✅ Aplicado |
| 1.2 | Exclusão de item com motivo documentado | Média | ✅ Aplicado |
| 1.3 | Checagem estruturada de cegamento | Média | ✅ Aplicado |
| 1.6 | IC por bootstrap para α de Krippendorff | Média | ✅ Aplicado |
| 2.1 | Calculadora de poder no assistente | Média | ✅ Aplicado |
| 2.2 | Gráfico de barras divergentes na análise | Média | ✅ Aplicado |
| 1.4 | Gerar script de análise confirmatória (R/Python) pronto | Média | ✅ Aplicado |
| 1.5 | Rotular desfecho primário vs. secundário no relatório | Baixa | Baixo |
| 1.7 | Teste exato/permutação para amostras pequenas | Baixa | Médio |
| 1.8 | Aviso de muitas populações no assistente | Baixa | Baixo |
| 1.9 | Lembrete de pausa na tela do avaliador | Baixa | Médio |
| 2.4 | Expor histórico de `LogEntry` no painel da pesquisa | Baixa | Baixo |
| 2.5 | Decompor qualidade do avaliador por metade da fila | Baixa | Baixo |
| 2.7 | Internacionalização | Baixa | — (não recomendado sem necessidade declarada) |

---

## 4. O que não recomendamos

Consistente com a filosofia do projeto (núcleo agnóstico ao domínio, sem
abstração além do necessário — ver `CLAUDE.md`), deliberadamente **não**
recomendamos:

- **Implementar modelos mistos (clmm) dentro da plataforma.** É a ferramenta
  errada para o núcleo: exige uma dependência estatística pesada para um
  caso de uso (análise confirmatória final) que já tem solução fora da
  plataforma e que se beneficia de rodar em ambiente auditável e citável
  separadamente (um script R versionado é mais defensável numa publicação
  que um botão "rodar modelo misto" numa interface web).
- **Correção automática de múltiplos desfechos sem declaração explícita do
  desfecho primário** (item 1.5) — a decisão de quais comparações são
  primárias é metodológica, não estatística; automatizar isso incorretamente
  seria pior que deixar em aberto.
- ~~**Trocar as implementações estatísticas manuais por `scipy` em
  produção.**~~ **Revertido em 25/08/2026** — ver §5. O argumento original era
  manter mínima a superfície de dependência; ele perdeu para o argumento de que
  o produto final da plataforma é um p-valor, e manter 450 linhas de numérica
  própria correta ao longo do tempo é um risco maior que o peso das
  dependências.

---

## 5. Migração para bibliotecas consolidadas (25/08/2026)

Decisão posterior ao relatório original, que **reverte** a recomendação de §4 e
supera o item 1.10: `avaliacoes/estatistica.py` não implementa mais estatística
alguma.

**Motivo.** A validação do item 1.10 não encontrou nenhum erro nas rotinas
próprias, mas ela só protege os casos que os testes cobrem — a manutenção
futura continuava sendo do projeto. Como o produto final da plataforma é um
p-valor, bibliotecas de amplo reconhecimento têm muito mais chance de já ter
encontrado os erros sutis, e de seguir corretas conforme casos de borda
apareçam.

**O que passou a ser usado**

| Antes (próprio) | Agora |
|---|---|
| Mann-Whitney, Kruskal-Wallis, Spearman, bootstrap, percentis | `scipy.stats` |
| Correção de Holm | `statsmodels.stats.multitest.multipletests` |
| α de Krippendorff | pacote `krippendorff` |
| δ de Cliff | derivado do U do scipy: `2U/(n₁n₂) − 1` |
| Poder (Noether) | fórmula mantida — nenhuma biblioteca faz poder de WMW — com os quantis vindo do scipy |

**Removidas** ~150 linhas de numérica manual: fração continuada de Lentz para a
cauda da qui-quadrado, aproximação de Acklam para a inversa da normal, cálculo
de postos com correção de empates.

**O que mudou nos resultados.** Numa comparação antes/depois sobre um estudo
completo, medianas, `n`, H e p de Kruskal-Wallis, todos os p ajustados de Holm,
todos os δ pontuais e o α pontual saíram **idênticos**. Divergiram apenas:
limites de IC por bootstrap (ruído de Monte Carlo, gerador diferente); o p de
Spearman, que agora usa a distribuição t em vez da aproximação normal (mais
correto); o p de amostra mínima, agora exato (item 1.7); e o campo `z` do
Mann-Whitney, que deixou de ser exposto — nunca foi consumido por tela alguma.

**O risco mudou de lugar,** e os testes acompanharam: deixou de ser "nossa
matemática está errada" e passou a ser "estamos chamando a biblioteca errado".
`TestesAdaptadoresEstatisticos` confere cada adaptador contra a definição direta
— contagem bruta de pares para o δ, permutação exata para o Mann-Whitney,
matriz de coincidências para o α, definição sequencial para o Holm (inclusive
que o rótulo volta colado ao p ajustado certo).

**Custo aceito.** `scipy`, `statsmodels` (que traz pandas e patsy) e
`krippendorff` são agora dependências obrigatórias de produção; a imagem Docker
cresce na casa de centenas de MB. A degradação graciosa que existia — a
plataforma rodava sem nenhuma dependência científica — deixou de existir para a
análise.

**Ponto de atenção para manutenção.** `scipy.stats.kruskal` e `mannwhitneyu`
devolvem `nan` (não levantam) quando todos os valores são idênticos — caso real
aqui, quando todos os avaliadores dão a mesma nota. Propagar esse `nan`
quebraria a correção de Holm e a exibição. Toda fronteira com biblioteca precisa
dessa guarda, e há teste para ela.

---

## 6. Auditoria criptográfica (25/08/2026)

O item 2.4 pedia apenas expor o `LogEntry` do Django no painel. Foi substituído
por um sistema próprio, bem mais ambicioso.

**Cadeia de hashes.** Cada decisão do estudo vira um evento que carrega o hash
do anterior (`avaliacoes/auditoria.py`, modelo `EventoAuditoria`). Alterar um
registro antigo invalida todos os posteriores, e a verificação aponta a
sequência exata do elo quebrado. A cadeia é por pesquisa, para que a exportação
de um estudo seja verificável isoladamente.

**Compromisso sobre a semente.** Antes do primeiro sorteio a plataforma sela a
semente por `H(semente‖sal)`, registrado na cadeia, e a revela no desbloqueio.
Impede sortear, olhar o resultado e sortear de novo até a alocação agradar —
escolha que hoje seria invisível no estudo final. Junto vão digests das entradas
e do plano, sem os quais a revelação provaria só que a semente não mudou, sem
permitir recomputar as filas.

**Doze regras automáticas** conferem as invariantes do protocolo (integridade,
compromisso, filas, protocolo estável, exclusões antes do desbloqueio,
conclusões cegas, gabarito, re-sorteio, consentimento, reabertura, versões,
exportação na fase cega). Cada uma carrega o enunciado e o porquê.

**Telas e saídas:** `/p/<slug>/auditoria/`, exportação JSON e um relatório em
texto para inspeção automatizada, com as regras **antes** do log — quem lê o log
primeiro já forma juízo antes de saber o que procurar.

**Ancoragem externa** por OpenTimestamps, **automática**: um serviço de fundo
(`ancoragem_automatica`, exposto no compose como o serviço `ancoragem`) carimba
periodicamente toda pesquisa com eventos pendentes e promove as âncoras
assim que confirmadas — nenhuma ação do pesquisador é necessária. Os comandos
`ancorar_auditoria` e `atualizar_ancoras` continuam disponíveis para forçar o
carimbo de uma pesquisa específica sem esperar a rodada automática.

### O limite, declarado

A cadeia vive no mesmo banco que os dados. **Quem tem acesso de escrita reescreve
um evento e recalcula tudo, e nada na plataforma detectaria.** O que transforma o
registro em prova é a âncora externa. Sem âncora, o documento é registro de
boa-fé, não prova de integridade — e o relatório diz isso ao leitor em vez de
deixá-lo supor o contrário.

O mesmo vale para o selo da semente: a plataforma guarda a semente o tempo todo,
porque precisa dela para sortear. O selo é da interface. A garantia
criptográfica é de **imutabilidade**, não de sigilo.

### Dois furos encontrados no caminho

- **O sorteio não era determinado só pela semente.** Os querysets de itens e
  participações não declaravam ordem, então a ordem vinha do banco. Revelar a
  semente não teria permitido a ninguém recomputar as filas. Corrigido antes da
  cadeia, porque sem isso ela certificaria algo que não se sustenta.
- **Vários pontos de mudança de estado não passavam por serviço algum**:
  exclusão de avaliador e de item eram `list_editable` puro; gabarito de
  item-ouro ficava fora do snapshot do protocolo; `destravar_protocolo` recebia
  o usuário e o descartava; e as ações em lote não passavam quem decidiu.
