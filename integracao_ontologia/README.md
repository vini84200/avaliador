# Integração: extração de instâncias de ontologia

Aplicação **opcional** que traduz as saídas do pipeline `relation_extract` em
pesquisas da plataforma. É o único lugar do projeto que conhece esse domínio —
entidades, classes, hierarquia OWL, blocos de texto de um paper.

O núcleo (`avaliacoes`) não depende dela: remover esta aplicação de
`INSTALLED_APPS` deixa a plataforma inteiramente funcional, apenas sem os dois
comandos abaixo. A dependência é de mão única.

| Comando | Função |
|---|---|
| `importar_extracao` | Cria pesquisa de precisão (por entidade) ou de cobertura (por bloco) a partir de pastas de execução |
| `criar_treino` | Monta a sessão de calibração de uma dessas pesquisas |

Ligada por `INTEGRACAO_ONTOLOGIA=1` (padrão) e desligada com `INTEGRACAO_ONTOLOGIA=0`.

## Como escrever outra integração

Copie a estrutura desta aplicação. Um importador de domínio precisa apenas
montar, para cada item, um dicionário JSON e chamar
`avaliacoes.servicos.importar_registros` — ou gerar um arquivo e usar o comando
genérico `importar_itens`. Nada no núcleo precisa mudar.
