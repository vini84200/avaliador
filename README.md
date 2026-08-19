# Plataforma de validação por especialistas

Submete saídas de sistemas ao julgamento humano em desenho **duplo-cego**, com
controles de viés embutidos no modelo de dados e análise estatística apropriada
a dados ordinais.

O núcleo é agnóstico ao domínio: o conteúdo de cada item é um JSON livre e a
pesquisa declara como exibi-lo. Serve a qualquer comparação entre saídas de
sistemas — respostas de modelos de linguagem, resultados de busca, traduções,
sumarizações, extração de informação.

## Começando

```bash
cp exemplo.env .env      # ajuste as senhas e a chave
mise run subir           # http://localhost:8001
```

O **[MANUAL.md](MANUAL.md)** cobre o uso completo: papéis de acesso, criação de
pesquisas pela interface ou por JSON, importação de itens, calibração de
avaliadores, sorteio das filas, análise e desbloqueio — além da metodologia
recomendada.

## O que a plataforma garante

- **Duplo-cego** em dois níveis: o avaliador nunca vê a origem do item; quem
  analisa vê códigos opacos até registrar por escrito as conclusões da leitura
  cega, o que é condição para revelar.
- **Sorteio balanceado e reprodutível**, com sobreposição para concordância
  entre juízes, reteste para consistência interna, itens-ouro para controle de
  atenção, e a garantia de que nenhum avaliador recebe duas versões do mesmo
  objeto.
- **Estatística conservadora**: mediana com IC por bootstrap, Kruskal-Wallis e
  Mann-Whitney com correção de Holm, δ de Cliff com intervalo, α de Krippendorff
  como pré-requisito de interpretação, e rendimento estimado para comparar
  populações de tamanhos diferentes.
- **Verificações obrigatórias** antes de concluir: efeito de ordem, consistência
  entre avaliadores, especialistas contra não-especialistas, e a análise sem
  exclusão alguma rodando em paralelo.

## Arquitetura

```
avaliacoes/              núcleo — genérico, obrigatório
integracao_ontologia/    integração de domínio, opcional
```

O núcleo não importa código externo nem conhece domínio algum. Integrações são
aplicações Django separadas, ligadas por variável de ambiente. Para atender
outro domínio, escreva um comando que monte um dicionário JSON por item e chame
`avaliacoes.servicos.importar_registros` — nada no núcleo muda.

## Testes

```bash
mise run testes
```

Cobrem o que sustenta a validade do estudo: a estatística calcula o que diz
calcular, o sorteio é balanceado e reprodutível, o cegamento não vaza para a
tela nem para a exportação, e o desbloqueio exige as conclusões registradas.
