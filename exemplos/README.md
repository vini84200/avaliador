# Exemplos para validar a plataforma

Um estudo completo e funcional, para experimentar a plataforma de ponta a ponta
sem precisar montar dados próprios — e para conferir, depois de mexer no código,
que o fluxo inteiro continua de pé.

```
qualidade-de-respostas/
  pesquisa.json        definição do estudo: roteiro, exibição, parâmetros, termo
  sistema-alfa.json    população que responde bem (traz também os itens-ouro)
  sistema-beta.json    população que responde mal
  sistema-gama.csv     população intermediária, em CSV
  treino.json          definição da sessão de calibração
  treino-itens.json    itens de calibração, de fora da amostra
  carregar.sh          carrega tudo, na ordem que o protocolo exige
gerar_dados.py         regenera os arquivos de dados
```

## Carregar

```bash
# Local, sem Docker (usa SQLite)
./exemplos/qualidade-de-respostas/carregar.sh

# No Docker
MANAGE="docker compose exec web python manage.py" \
  ./exemplos/qualidade-de-respostas/carregar.sh
```

O script para antes de abrir a coleta, de propósito: abrir é o passo que trava o
protocolo e sela a semente, e vale conferir a lista de verificação do painel
antes. As senhas dos avaliadores são impressas uma única vez.

Depois, no painel (`/admin/avaliacoes/pesquisa/<id>/painel/`): **Abrir coleta**.
Entre como `ana` para responder, e veja a análise em
`/p/qualidade-respostas/analise/`.

## O que este exemplo exercita

| Recurso | Como |
|---|---|
| Importação JSON e CSV | duas populações em JSON, uma em CSV |
| Tipos de exibição | `destaque`, `citacao`, `texto` e `lista` |
| Tipos de pergunta | escala, binária e texto livre |
| Rótulos de problema | quatro, com gravidades diferentes |
| Chave de equivalência | `pergunta_normalizada`, compartilhada entre as populações |
| Itens-ouro | 8, metade claramente boa e metade claramente ruim |
| Calibração | estudo de treino com itens de fora da amostra |
| Consentimento | termo preenchido, exigido antes da fila |
| Checagem de cegamento | ligada, perguntada ao fim da fila |
| Auditoria | selo da semente e cadeia de eventos desde o sorteio |

## Por que os sistemas são desiguais de propósito

Alfa responde bem, beta responde mal, gama fica no meio. Um conjunto em que os
três fossem equivalentes validaria as telas, mas não a estatística: a diferença
plantada é o que permite conferir se a análise **detecta** o que se sabe existir.

Com este conjunto, a comparação sai significante com efeito grande em todos os
pares — se algum dia parar de sair, alguma coisa quebrou.

## Regenerar os dados

Os arquivos são versionados; não é preciso rodar nada para usá-los. O gerador
existe para torná-los reprodutíveis e para documentar de onde vêm:

```bash
uv run python exemplos/gerar_dados.py
```

## Duas coisas que este exemplo encontrou

Vale registrar, porque é para isso que a pasta serve:

1. **Toda calibração ficava sem fila.** A importação marca como item-ouro tudo
   que tem gabarito, e numa calibração *todo* item tem gabarito — o sorteio
   ficava sem base e devolvia zero filas, em silêncio. O caminho documentado no
   `MANUAL.md` §7 produzia um treino inutilizável.
2. **O sorteio por linha de comando pulava a camada de serviço**, e com ela o
   selo da semente e o registro na cadeia de auditoria. Um estudo montado
   inteiramente por CLI — o fluxo do `MANUAL.md` §12 — ficava sem nenhuma das
   duas garantias.

Ambos corrigidos, com teste de regressão.
