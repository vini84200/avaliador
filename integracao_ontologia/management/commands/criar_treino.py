"""Cria a sessão de calibração de uma pesquisa, a partir de outra execução.

Copia o roteiro (perguntas e rótulos) da pesquisa principal, para que o
avaliador calibre exatamente os critérios que vai usar, e importa itens de uma
execução EXTERNA ao estudo. Essa separação é o ponto: treinar com itens
da própria amostra contaminaria os dados com julgamentos feitos antes da
calibração, que não são comparáveis aos feitos depois.

Os itens entram sem gabarito. Preenchê-los (resposta esperada e explicação) é
trabalho de quem conhece o domínio, e o comando avisa quantos faltam — uma
sessão de treino sem gabarito não ensina nada.

Uso:
    python manage.py criar_treino <slug-da-pesquisa> --execucao "Nome=/caminho" --itens 10
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify

from avaliacoes.models import Item, Participacao, Pergunta, Pesquisa, Populacao, Rotulo

from .importar_extracao import Command as ComandoImportar  # mesma aplicação de integração


class Command(BaseCommand):
    help = "Cria a pesquisa de treino (calibração) vinculada a uma pesquisa principal."

    def add_arguments(self, parser):
        parser.add_argument("slug", help="slug da pesquisa principal")
        parser.add_argument("--execucao", required=True, help='"Nome=/caminho" — não pode ser população do estudo')
        parser.add_argument("--itens", type=int, default=10)

    def handle(self, *args, **opcoes):
        try:
            principal = Pesquisa.objects.get(slug=opcoes["slug"])
        except Pesquisa.DoesNotExist:
            raise CommandError(f"Pesquisa '{opcoes['slug']}' não existe.")
        if principal.treino:
            raise CommandError(f"'{principal.nome}' já tem treino: {principal.treino.nome}")

        if "=" not in opcoes["execucao"]:
            raise CommandError('Formato esperado: "Nome=/caminho".')
        nome_pop, caminho = opcoes["execucao"].split("=", 1)
        caminho = Path(caminho.strip())

        # A execução de treino não pode ser nenhuma das populações do estudo.
        pastas_do_estudo = {
            str((p.metadados or {}).get("pasta", "")).rstrip("/")
            for p in principal.populacoes.all()
        }
        if str(caminho).rstrip("/") in pastas_do_estudo:
            raise CommandError(
                f"{caminho} é população de '{principal.nome}'. Use uma execução de fora do estudo — "
                f"treinar com itens da própria amostra contamina os dados."
            )

        treino = Pesquisa.objects.create(
            nome=f"Calibração — {principal.nome}",
            slug=slugify(f"calibracao-{principal.slug}")[:50],
            descricao="Sessão de calibração. Os julgamentos aqui não entram em nenhuma análise.",
            instrucoes=(
                "Você verá alguns itens de exemplo, do mesmo tipo dos que avaliará em seguida. "
                "Depois de cada resposta, a referência é mostrada com a justificativa.\n\n"
                "Divergir da referência não é erro: se o critério não lhe parecer correto, anote "
                "e leve à discussão de calibração. Um critério que os avaliadores não aceitam "
                "precisa ser reescrito, não decorado."
            ),
            campos_exibicao=principal.campos_exibicao,
            itens_por_avaliador=opcoes["itens"],
            fracao_sobreposicao=0.0,   # todos veem os mesmos itens de treino
            fracao_reteste=0.0,        # reteste não faz sentido em calibração
            itens_ouro_por_avaliador=0,
            semente=principal.semente,
            cega_dupla=False,          # não há comparação entre populações a cegar
            modo_treino=True,
            estado=Pesquisa.Estado.COLETA,
        )
        for pergunta in principal.perguntas.all():
            Pergunta.objects.create(
                pesquisa=treino, codigo=pergunta.codigo, texto=pergunta.texto,
                ajuda=pergunta.ajuda, tipo=pergunta.tipo, opcoes=pergunta.opcoes,
                obrigatoria=pergunta.obrigatoria, ordem=pergunta.ordem,
            )
        for rotulo in principal.rotulos.all():
            Rotulo.objects.create(
                pesquisa=treino, codigo=rotulo.codigo, nome=rotulo.nome,
                descricao=rotulo.descricao, gravidade=rotulo.gravidade, ordem=rotulo.ordem,
            )

        populacao = Populacao.objects.create(
            pesquisa=treino, codigo="T", nome=nome_pop.strip(),
            descricao="Execução usada apenas para calibração.",
            metadados={"pasta": str(caminho)},
        )
        import random

        tipo = "recall" if any(c.get("chave") == "texto" for c in principal.campos_exibicao) else "precisao"
        importador = ComandoImportar()
        importador.stdout = self.stdout
        importador.style = self.style
        metodo = importador._itens_recall if tipo == "recall" else importador._itens_precisao
        criados = metodo(populacao, caminho, opcoes["itens"], random.Random(principal.semente))

        principal.treino = treino
        principal.save(update_fields=["treino"])

        # Todo avaliador da principal precisa existir no treino, senão o bloqueio
        # viraria um beco sem saída.
        for participacao in principal.participacoes.all():
            Participacao.objects.get_or_create(
                pesquisa=treino, avaliador=participacao.avaliador,
                defaults={"e_especialista": participacao.e_especialista},
            )

        sem_gabarito = Item.objects.filter(populacao=populacao, gabarito={}).count()
        self.stdout.write(self.style.SUCCESS(
            f"Treino '{treino.nome}' criado (slug: {treino.slug}) com {criados} itens, "
            f"vinculado a '{principal.nome}'."
        ))
        if sem_gabarito:
            self.stdout.write(self.style.WARNING(
                f"ATENÇÃO: {sem_gabarito} itens sem gabarito. Preencha `gabarito` e `explicacao` "
                f"de cada um no admin — sem isso a calibração não ensina nada. Depois rode "
                f"'sortear_filas {treino.slug}'."
            ))
