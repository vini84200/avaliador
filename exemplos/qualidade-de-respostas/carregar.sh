#!/bin/sh
# Carrega o estudo de exemplo inteiro, na ordem que o protocolo exige.
#
# A ordem não é arbitrária: itens antes de avaliadores, avaliadores antes do
# sorteio, e o sorteio antes de abrir a coleta. Sortear sem itens ou abrir sem
# filas são os erros que o painel avisa, e que este script evita por construção.
#
#   ./carregar.sh                        # local, com uv
#   MANAGE="docker compose exec web python manage.py" ./carregar.sh
set -e

MANAGE="${MANAGE:-uv run python manage.py}"
AQUI="$(cd "$(dirname "$0")" && pwd)"
cd "$AQUI/../.."

echo "==> 1/6  criando a pesquisa e o roteiro"
$MANAGE criar_pesquisa "$AQUI/pesquisa.json"

echo "==> 2/6  importando itens de cada população"
# --chave-equivalencia é o que impede um mesmo avaliador receber a resposta de
# dois sistemas para a MESMA pergunta, o que ancoraria o segundo julgamento.
$MANAGE importar_itens qualidade-respostas \
    --populacao "sistema-alfa" --arquivo "$AQUI/sistema-alfa.json" \
    --chave-externa id --chave-equivalencia pergunta_normalizada \
    --campo-gabarito gabarito --campo-explicacao porque
$MANAGE importar_itens qualidade-respostas \
    --populacao "sistema-beta" --arquivo "$AQUI/sistema-beta.json" \
    --chave-externa id --chave-equivalencia pergunta_normalizada
$MANAGE importar_itens qualidade-respostas \
    --populacao "sistema-gama" --arquivo "$AQUI/sistema-gama.csv" \
    --chave-externa id --chave-equivalencia pergunta_normalizada

echo "==> 3/6  criando a sessão de calibração"
$MANAGE criar_pesquisa "$AQUI/treino.json"
$MANAGE importar_itens qualidade-respostas-treino \
    --populacao "exemplos-de-calibracao" --arquivo "$AQUI/treino-itens.json" \
    --chave-externa id --campo-gabarito gabarito --campo-explicacao porque

echo "==> 4/6  criando avaliadores (as senhas aparecem UMA vez)"
$MANAGE criar_avaliadores qualidade-respostas ana bruno carla diego
$MANAGE criar_avaliadores qualidade-respostas-treino ana bruno carla diego

echo "==> 5/6  sorteando as filas"
$MANAGE sortear_filas qualidade-respostas
$MANAGE sortear_filas qualidade-respostas-treino

echo "==> 6/6  pronto"
cat <<'FIM'

Falta abrir a coleta — de propósito. O painel tem uma lista de verificação que
vale conferir antes, e abrir é o passo que trava o protocolo e sela a semente:

    /admin/avaliacoes/pesquisa/<id>/painel/

Para ligar a calibração ao estudo principal, defina o campo "treino" da pesquisa
principal como a de calibração, no admin.

Contas: as senhas dos avaliadores foram impressas acima e não são recuperáveis.
FIM
