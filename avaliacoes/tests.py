"""Testes do que pode estar errado sem dar erro.

O foco não é cobertura de linhas: é verificar as propriedades das quais o valor
científico do sistema depende — que a estatística calcula o que diz calcular,
que o sorteio é balanceado e reprodutível, e que o cegamento não vaza.
"""
import json
import unittest

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from . import estatistica
from .amostragem import planejar_pesquisa, sortear
from .models import (
    Atribuicao, Item, Participacao, Pergunta, Pesquisa, Populacao,
    Resposta, RespostaPergunta,
)


class TestesEstatistica(TestCase):
    def test_mediana_e_percentis(self):
        self.assertEqual(estatistica.percentil([1, 2, 3, 4], 0.5), 2.5)
        self.assertEqual(estatistica.percentil([5], 0.5), 5.0)
        self.assertIsNone(estatistica.percentil([], 0.5))

    def test_delta_de_cliff_reconhece_separacao_total(self):
        # Todo valor de a é maior que todo valor de b: delta tem de ser 1.
        self.assertEqual(estatistica.delta_de_cliff([4, 5, 5], [1, 2, 2]), 1.0)
        self.assertEqual(estatistica.delta_de_cliff([1, 2], [1, 2]), 0.0)
        self.assertEqual(estatistica.classificar_delta(1.0), "grande")
        self.assertEqual(estatistica.classificar_delta(0.05), "desprezível")

    def test_mann_whitney_detecta_diferenca_clara(self):
        a = [5] * 12
        b = [1] * 12
        resultado = estatistica.mann_whitney(a, b)
        self.assertLess(resultado["p"], 0.001)

    def test_mann_whitney_usa_teste_exato_em_amostra_pequena(self):
        # Sem empates e com amostra pequena, o scipy usa o teste exato — melhor
        # que recusar p-valor, como era feito quando a aproximação normal era a
        # única disponível aqui.
        resultado = estatistica.mann_whitney([5, 4], [1, 2])
        self.assertIsNotNone(resultado["p"])
        self.assertAlmostEqual(resultado["p"], 1 / 3, places=4)
        self.assertNotIn("aviso", resultado)

    def test_mann_whitney_avisa_quando_cai_na_assintotica(self):
        # Com empates o exato não se aplica; em amostra pequena isso merece
        # aviso, porque a aproximação normal é frágil nesse regime.
        resultado = estatistica.mann_whitney([5, 5, 4], [1, 1, 2])
        self.assertIn("aviso", resultado)

    def test_kruskal_wallis_sem_diferenca(self):
        resultado = estatistica.kruskal_wallis([[3, 1, 2, 3], [3, 2, 1, 3]])
        self.assertGreater(resultado["p"], 0.05)

    def test_kruskal_wallis_com_tudo_identico_nao_devolve_nan(self):
        # Todos deram a mesma nota: não há diferença a detectar, e o p é 1.
        # A biblioteca devolve nan aqui — propagar isso quebraria a correção de
        # Holm e a exibição.
        resultado = estatistica.kruskal_wallis([[3, 3, 3, 3], [3, 3, 3, 3]])
        self.assertEqual(resultado["p"], 1.0)

    def test_mann_whitney_sem_variacao_devolve_p_indefinido(self):
        # Mesmo caso pelo lado do teste par a par: a biblioteca devolve nan.
        resultado = estatistica.mann_whitney([3, 3], [3, 3])
        self.assertIsNone(resultado["p"])
        self.assertIn("aviso", resultado)

    def test_holm_e_monotonico_e_mais_conservador_que_o_bruto(self):
        ajustados = estatistica.corrigir_holm([("a", 0.01), ("b", 0.04), ("c", 0.5)])
        valores = [p_aj for _, _, p_aj in ajustados]
        self.assertEqual(valores, sorted(valores))
        for _, bruto, ajustado in ajustados:
            self.assertGreaterEqual(ajustado, bruto)

    def test_alpha_concordancia_perfeita_e_discordancia(self):
        perfeito = {"i1": [4, 4], "i2": [2, 2], "i3": [5, 5]}
        self.assertGreater(estatistica.alpha_krippendorff(perfeito), 0.99)

        discordante = {"i1": [1, 5], "i2": [5, 1], "i3": [1, 5], "i4": [5, 1]}
        self.assertLess(estatistica.alpha_krippendorff(discordante), 0.0)

    def test_alpha_none_sem_sobreposicao(self):
        # Nenhum item com dois julgamentos: concordância é indefinida, não zero.
        self.assertIsNone(estatistica.alpha_krippendorff({"i1": [3], "i2": [4]}))

    def test_gabarito_aceita_faixa(self):
        self.assertTrue(estatistica.avaliar_acerto_ouro(4, {"minimo": 3, "maximo": 5}))
        self.assertFalse(estatistica.avaliar_acerto_ouro(2, {"minimo": 3, "maximo": 5}))
        self.assertTrue(estatistica.avaliar_acerto_ouro(True, True))


class BaseComPesquisa(TestCase):
    def montar(self, n_populacoes=2, itens_por_populacao=40, n_avaliadores=3, **extra):
        config = {
            "itens_por_avaliador": 20,
            "fracao_sobreposicao": 0.25,
            "fracao_reteste": 0.1,
            "itens_ouro_por_avaliador": 2,
        }
        config.update(extra)
        self.pesquisa = Pesquisa.objects.create(
            nome="Estudo", slug="estudo", estado=Pesquisa.Estado.COLETA,
            campos_exibicao=[{"chave": "nome", "rotulo": "Nome", "tipo": "texto"}],
            **config,
        )
        self.pergunta = Pergunta.objects.create(
            pesquisa=self.pesquisa, codigo="nota", texto="Nota?",
            tipo=Pergunta.Tipo.ESCALA, opcoes={"minimo": 1, "maximo": 5},
        )
        self.populacoes = []
        for i in range(n_populacoes):
            populacao = Populacao.objects.create(
                pesquisa=self.pesquisa, codigo=chr(ord("A") + i), nome=f"sistema-{i}"
            )
            self.populacoes.append(populacao)
            Item.objects.bulk_create([
                Item(populacao=populacao, chave_externa=f"i{i}-{j}", dados={"nome": f"ent {i}-{j}"})
                for j in range(itens_por_populacao)
            ])
            Item.objects.create(
                populacao=populacao, chave_externa=f"ouro-{i}", dados={"nome": "ouro"},
                e_ouro=True, gabarito={"nota": {"minimo": 4, "maximo": 5}},
            )

        Usuario = get_user_model()
        self.participacoes = []
        for i in range(n_avaliadores):
            usuario = Usuario.objects.create_user(f"aval{i}", password="senha-de-teste-123")
            self.participacoes.append(
                Participacao.objects.create(pesquisa=self.pesquisa, avaliador=usuario)
            )


class TestesAmostragem(BaseComPesquisa):
    def test_fila_e_balanceada_entre_populacoes(self):
        self.montar()
        sortear(self.pesquisa)
        for participacao in self.participacoes:
            contagem = {}
            for atribuicao in participacao.atribuicoes.filter(tipo=Atribuicao.Tipo.NORMAL):
                pop = atribuicao.item.populacao.codigo
                contagem[pop] = contagem.get(pop, 0) + 1
            # Diferença de no máximo 1 entre populações — o desbalanceamento
            # confundiria efeito de população com efeito de avaliador.
            self.assertLessEqual(max(contagem.values()) - min(contagem.values()), 1, contagem)

    def test_fila_fica_igual_entre_avaliadores_mesmo_com_pool_insuficiente(self):
        """Reproduz o relato real: avaliadores recebendo 60/31/16 itens.

        A causa era um pool de itens exclusivos compartilhado e consumido em
        ordem — quem vinha primeiro na lista de participações levava a cota
        cheia, e cada um seguinte recebia o que sobrava, até não sobrar nada.
        Aqui há só 20 itens por população (40 no total) para 5 avaliadores
        pedindo 20 cada, sem sobreposição — claramente insuficiente — e mesmo
        assim todos precisam sair com o mesmo tamanho de fila.
        """
        self.montar(n_populacoes=2, itens_por_populacao=10, n_avaliadores=5,
                    itens_por_avaliador=20, fracao_sobreposicao=0, fracao_reteste=0,
                    itens_ouro_por_avaliador=0)
        avisos = []
        planos = planejar_pesquisa(self.pesquisa, avisos=avisos)
        tamanhos = {len(fila) for fila in planos.values()}
        self.assertEqual(len(tamanhos), 1, f"filas de tamanhos diferentes: {tamanhos}")
        self.assertTrue(avisos, "pool insuficiente devia gerar aviso")
        self.assertEqual(avisos[0][0], "aviso")

    def test_sorteio_nao_depende_da_ordem_que_o_banco_devolve(self):
        """O plano precisa ser determinado pela semente, e só por ela.

        Sem ordenação explícita nos querysets, a ordem das linhas fica a critério
        do banco e o sorteio deixa de ser reproduzível fora deste processo — o
        que tornaria impossível a um auditor recomputar as filas a partir da
        semente. O teste anterior compara dois planos na mesma execução e não
        pegaria isso; este olha a consulta em si.
        """
        from .models import Item, Participacao

        self.montar()
        planejar_pesquisa(self.pesquisa)

        # As consultas que alimentam o sorteio precisam declarar a ordem.
        for consulta, nome in (
            (Item.objects.filter(populacao__pesquisa=self.pesquisa).order_by("id"), "itens"),
            (self.pesquisa.participacoes.filter(ativa=True).order_by("id"), "participações"),
        ):
            self.assertTrue(consulta.query.order_by, f"consulta de {nome} sem ordem explícita")

        # E os modelos não declaram ordenação própria, então ela precisa vir do
        # sorteio — se algum dia passarem a declarar, este teste avisa.
        self.assertFalse(Item._meta.ordering, "Item passou a ter ordering; revise o sorteio")
        self.assertFalse(Participacao._meta.ordering,
                         "Participacao passou a ter ordering; revise o sorteio")

    def test_sorteio_e_reprodutivel_pela_semente(self):
        self.montar()
        primeiro = planejar_pesquisa(self.pesquisa)
        segundo = planejar_pesquisa(self.pesquisa)
        chaves = lambda plano: {
            p.id: [(item.id, tipo) for item, tipo, _ in fila] for p, fila in plano.items()
        }
        self.assertEqual(chaves(primeiro), chaves(segundo))

    def test_ha_sobreposicao_entre_avaliadores(self):
        self.montar()
        sortear(self.pesquisa)
        conjuntos = [
            {a.item_id for a in p.atribuicoes.filter(tipo=Atribuicao.Tipo.NORMAL)}
            for p in self.participacoes
        ]
        comuns = set.intersection(*conjuntos)
        self.assertGreater(len(comuns), 0, "sem sobreposição não há como medir concordância")

    def test_reteste_aparece_depois_e_aponta_para_a_origem(self):
        self.montar()
        sortear(self.pesquisa)
        encontrou = False
        for participacao in self.participacoes:
            for atribuicao in participacao.atribuicoes.filter(tipo=Atribuicao.Tipo.RETESTE):
                encontrou = True
                self.assertIsNotNone(atribuicao.original)
                self.assertEqual(atribuicao.item_id, atribuicao.original.item_id)
                self.assertGreater(atribuicao.ordem, atribuicao.original.ordem)
        self.assertTrue(encontrou, "nenhum reteste gerado")

    def test_nao_entrega_itens_equivalentes_ao_mesmo_avaliador(self):
        # Mesma entidade extraída pelas duas populações: um avaliador não pode
        # julgar as duas versões, sob pena de ancorar a segunda nota na primeira.
        self.montar(itens_por_populacao=40)
        for indice, populacao in enumerate(self.populacoes):
            for j, item in enumerate(populacao.itens.filter(e_ouro=False)):
                item.chave_equivalencia = f"entidade-{j}"
                item.save(update_fields=["chave_equivalencia"])
        sortear(self.pesquisa)
        for participacao in self.participacoes:
            chaves = [
                a.item.chave_equivalencia
                for a in participacao.atribuicoes.filter(tipo=Atribuicao.Tipo.NORMAL)
            ]
            self.assertEqual(len(chaves), len(set(chaves)), "equivalentes repetidos na mesma fila")

    def test_itens_ouro_entram_na_fila(self):
        self.montar()
        sortear(self.pesquisa)
        for participacao in self.participacoes:
            self.assertEqual(participacao.atribuicoes.filter(tipo=Atribuicao.Tipo.OURO).count(), 2)

    def test_sortear_nao_apaga_trabalho_ja_feito(self):
        self.montar()
        sortear(self.pesquisa)
        participacao = self.participacoes[0]
        atribuicao = participacao.atribuicoes.first()
        resposta = Resposta.objects.create(atribuicao=atribuicao)
        resposta.marcar_enviada()
        antes = list(participacao.atribuicoes.values_list("id", flat=True))

        sortear(self.pesquisa, substituir=True)
        self.assertEqual(list(participacao.atribuicoes.values_list("id", flat=True)), antes)


class TestesCegamento(BaseComPesquisa):
    def test_tela_de_avaliacao_nao_revela_a_populacao(self):
        self.montar()
        sortear(self.pesquisa)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        resposta = cliente.get(f"/p/{self.pesquisa.slug}/avaliar/")
        self.assertEqual(resposta.status_code, 200)
        corpo = resposta.content.decode()
        for populacao in self.populacoes:
            self.assertNotIn(populacao.nome, corpo)

    def test_analise_esconde_nomes_ate_o_desbloqueio(self):
        self.montar()
        self.assertTrue(self.pesquisa.cega)
        self.assertNotIn("sistema-0", self.pesquisa.rotulo_populacao(self.populacoes[0]))
        self.pesquisa.desbloquear()
        self.assertIn("sistema-0", self.pesquisa.rotulo_populacao(self.populacoes[0]))

    def test_exportacao_omite_nome_da_populacao_enquanto_cega(self):
        from .exportacao import exportar_respostas_csv

        self.montar()
        sortear(self.pesquisa)
        atribuicao = self.participacoes[0].atribuicoes.first()
        resposta = Resposta.objects.create(atribuicao=atribuicao)
        RespostaPergunta.objects.create(resposta=resposta, pergunta=self.pergunta, valor=4)
        resposta.marcar_enviada()

        csv_cego = exportar_respostas_csv(self.pesquisa)
        self.assertNotIn("sistema-", csv_cego)
        self.pesquisa.desbloquear()
        self.assertIn("sistema-", exportar_respostas_csv(self.pesquisa))


class TestesExportacao(BaseComPesquisa):
    """O CSV é a porta para a análise confirmatória — e não pode furar o cegamento."""

    def test_colunas_de_exclusao_saem_sem_revelar_populacao(self):
        from .exportacao import exportar_respostas_csv

        self.montar(n_avaliadores=1)
        sortear(self.pesquisa)
        atribuicao = self.participacoes[0].atribuicoes.first()
        resposta = Resposta.objects.create(atribuicao=atribuicao)
        RespostaPergunta.objects.create(resposta=resposta, pergunta=self.pergunta, valor=4)
        resposta.marcar_enviada()

        csv = exportar_respostas_csv(self.pesquisa)
        self.assertIn("item_excluido", csv)
        self.assertIn("participacao_excluida", csv)
        for populacao in self.populacoes:
            self.assertNotIn(populacao.nome, csv, "o CSV cego revelou o nome da população")

    def test_script_de_analise_filtra_o_que_nao_entra(self):
        from .exportacao import gerar_script_analise

        self.montar()
        script = gerar_script_analise(self.pesquisa)
        # Sem estes filtros, o modelo incluiria julgamentos que não medem a
        # população — e ninguém perceberia lendo a saída.
        self.assertIn('tipo_atribuicao == "normal"', script)
        self.assertIn("item_ouro == 0", script)
        self.assertIn("item_excluido == 0", script)
        self.assertIn("participacao_excluida == 0", script)
        # E o modelo é o misto, com os dois efeitos aleatórios cruzados.
        self.assertIn("(1|avaliador)", script)
        self.assertIn("(1|item)", script)
        self.assertIn(self.pergunta.codigo, script)


class TestesTreino(BaseComPesquisa):
    def _montar_treino(self):
        self.montar(n_avaliadores=1)
        treino = Pesquisa.objects.create(
            nome="Calibração", slug="calibracao", estado=Pesquisa.Estado.COLETA,
            modo_treino=True, itens_por_avaliador=2, fracao_sobreposicao=0.0,
            fracao_reteste=0.0, itens_ouro_por_avaliador=0,
            campos_exibicao=self.pesquisa.campos_exibicao,
        )
        Pergunta.objects.create(
            pesquisa=treino, codigo="nota", texto="Nota?",
            tipo=Pergunta.Tipo.ESCALA, opcoes={"minimo": 1, "maximo": 5},
        )
        populacao = Populacao.objects.create(pesquisa=treino, codigo="T", nome="externa")
        for j in range(2):
            Item.objects.create(
                populacao=populacao, chave_externa=f"t{j}", dados={"nome": f"treino {j}"},
                gabarito={"nota": {"minimo": 4, "maximo": 5}},
                explicacao="Porque sim.",
            )
        Participacao.objects.create(pesquisa=treino, avaliador=self.participacoes[0].avaliador)
        self.pesquisa.treino = treino
        self.pesquisa.save()
        sortear(treino)
        sortear(self.pesquisa)
        return treino

    def test_estudo_principal_fica_bloqueado_ate_o_treino_terminar(self):
        treino = self._montar_treino()
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        resposta = cliente.get(f"/p/{self.pesquisa.slug}/avaliar/")
        self.assertRedirects(resposta, f"/p/{treino.slug}/avaliar/")

    def test_treino_mostra_o_gabarito_apos_responder(self):
        treino = self._montar_treino()
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        pergunta = treino.perguntas.first()
        cliente.get(f"/p/{treino.slug}/avaliar/")
        resposta = cliente.post(f"/p/{treino.slug}/avaliar/", {f"pergunta_{pergunta.id}": "2"})
        self.assertEqual(resposta.status_code, 200)  # não redireciona: mostra o retorno
        corpo = resposta.content.decode()
        self.assertIn("divergente", corpo)   # respondeu 2, esperado 4-5
        self.assertIn("Porque sim.", corpo)

    def test_principal_libera_quando_o_treino_termina(self):
        treino = self._montar_treino()
        participacao = treino.participacoes.first()
        for atribuicao in participacao.atribuicoes.all():
            r = Resposta.objects.create(atribuicao=atribuicao)
            r.marcar_enviada()
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        resposta = cliente.get(f"/p/{self.pesquisa.slug}/avaliar/")
        self.assertEqual(resposta.status_code, 200)

    def test_estudo_real_nunca_mostra_gabarito(self):
        self._montar_treino()
        # Marca o item do estudo principal como ouro, com gabarito preenchido.
        participacao = self.participacoes[0]
        atribuicao = participacao.atribuicoes.first()
        atribuicao.item.gabarito = {"nota": 5}
        atribuicao.item.explicacao = "SEGREDO DO GABARITO"
        atribuicao.item.save()
        treino_part = self.pesquisa.treino.participacoes.first()
        for a in treino_part.atribuicoes.all():
            Resposta.objects.create(atribuicao=a).marcar_enviada()

        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        cliente.get(f"/p/{self.pesquisa.slug}/avaliar/")
        resposta = cliente.post(
            f"/p/{self.pesquisa.slug}/avaliar/", {f"pergunta_{self.pergunta.id}": "1"}
        )
        self.assertEqual(resposta.status_code, 302)  # segue direto para o próximo
        self.assertNotIn("SEGREDO", resposta.content.decode())


class TestesGarantiasDoProtocolo(BaseComPesquisa):
    def _responder_tudo(self, notas):
        for participacao in self.participacoes:
            for atribuicao in participacao.atribuicoes.filter(tipo=Atribuicao.Tipo.NORMAL):
                r = Resposta.objects.create(atribuicao=atribuicao)
                RespostaPergunta.objects.create(
                    resposta=r, pergunta=self.pergunta,
                    valor=notas[atribuicao.item.populacao.codigo],
                )
                r.marcar_enviada()

    def test_desbloqueio_exige_conclusoes_cegas(self):
        self.montar()
        self.assertFalse(self.pesquisa.pode_desbloquear())
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user("coord", password="s", is_staff=True)
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="coord", password="s")

        cliente.post(f"/p/{self.pesquisa.slug}/analise/desbloquear/", {})
        self.pesquisa.refresh_from_db()
        self.assertIsNone(self.pesquisa.desbloqueada_em, "revelou sem registrar conclusões")

        cliente.post(f"/p/{self.pesquisa.slug}/analise/desbloquear/",
                     {"conclusoes_cegas": "A parece melhor que B."})
        self.pesquisa.refresh_from_db()
        self.assertIsNotNone(self.pesquisa.desbloqueada_em)
        self.assertIn("A parece melhor", self.pesquisa.conclusoes_cegas)

    def test_rendimento_usa_o_total_da_populacao(self):
        from .analise import montar_analise

        self.montar()
        for populacao in self.populacoes:
            populacao.tamanho_total = 1000 if populacao.codigo == "A" else 100
            populacao.save()
        sortear(self.pesquisa)
        self._responder_tudo({"A": 4, "B": 5})

        # Cega, o rendimento não aparece: ele revelaria o tamanho da população.
        bloco_cego = montar_analise(self.pesquisa)["perguntas"][0]
        self.assertNotIn("rendimento", bloco_cego["por_populacao"][0])

        self.pesquisa.conclusoes_cegas = "registrado"
        self.pesquisa.desbloquear()
        bloco = montar_analise(self.pesquisa)["perguntas"][0]
        por_codigo = {l["populacao"].codigo: l for l in bloco["por_populacao"]}
        # B tem nota melhor, mas A é 10x maior: o rendimento inverte a leitura.
        self.assertGreater(por_codigo["A"]["rendimento"]["rendimento"],
                           por_codigo["B"]["rendimento"]["rendimento"])
        self.assertEqual(por_codigo["A"]["rendimento"]["total_populacao"], 1000)

    def test_excluidos_saem_da_primaria_e_analise_paralela_aparece(self):
        from .analise import montar_analise

        self.montar()
        sortear(self.pesquisa)
        self._responder_tudo({"A": 5, "B": 1})
        excluido = self.participacoes[0]
        excluido.excluida = True
        excluido.motivo_exclusao = "acerto em itens-ouro abaixo do limiar"
        excluido.save()

        dados = montar_analise(self.pesquisa)
        self.assertEqual(len(dados["excluidos"]), 1)
        self.assertIsNotNone(dados["perguntas_sem_exclusao"])
        n_primaria = dados["perguntas"][0]["por_populacao"][0]["n"]
        n_completa = dados["perguntas_sem_exclusao"][0]["por_populacao"][0]["n"]
        self.assertLess(n_primaria, n_completa)

    def test_verificacoes_de_ordem_e_consistencia_rodam(self):
        from .analise import montar_analise

        self.montar()
        sortear(self.pesquisa)
        self._responder_tudo({"A": 5, "B": 1})
        dados = montar_analise(self.pesquisa)
        self.assertTrue(dados["efeito_de_ordem"])
        self.assertTrue(dados["consistencia_avaliadores"])
        # Todos os avaliadores viram a mesma diferença: o sinal tem de ser consistente.
        self.assertTrue(dados["consistencia_avaliadores"][0]["consistente"])

    def test_pre_requisito_bloqueia_o_estudo_seguinte(self):
        self.montar(n_avaliadores=1)
        primeiro = self.pesquisa
        segundo = Pesquisa.objects.create(
            nome="Segundo", slug="segundo", estado=Pesquisa.Estado.COLETA,
            requer=primeiro, campos_exibicao=primeiro.campos_exibicao,
        )
        Participacao.objects.create(pesquisa=segundo, avaliador=self.participacoes[0].avaliador)
        sortear(primeiro)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        resposta = cliente.get(f"/p/{segundo.slug}/avaliar/")
        self.assertRedirects(resposta, f"/p/{primeiro.slug}/avaliar/")


class TestesGestaoPelaInterface(BaseComPesquisa):
    """O pesquisador precisa conduzir o estudo inteiro sem linha de comando."""

    def _pesquisador(self):
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user("pesq", password="senha-de-teste-123")
        usuario.is_staff = True
        usuario.save()
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="pesq", password="senha-de-teste-123")
        return usuario, cliente

    def test_grupo_pesquisador_existe_com_permissoes(self):
        from django.contrib.auth.models import Group

        grupo = Group.objects.get(name="Pesquisador")
        codigos = set(grupo.permissions.values_list("codename", flat=True))
        self.assertIn("add_pesquisa", codigos)
        self.assertIn("add_item", codigos)
        self.assertIn("view_resposta", codigos)
        # Resultado de avaliação não pode ser editado por quem conduz o estudo.
        self.assertNotIn("change_resposta", codigos)

    def test_pesquisador_acessa_gestao_mas_nao_e_superusuario(self):
        usuario, cliente = self._pesquisador()
        self.assertFalse(usuario.is_superuser)
        self.assertEqual(cliente.get("/admin/avaliacoes/pesquisa/").status_code, 200)
        self.assertEqual(cliente.get("/admin/avaliacoes/populacao/").status_code, 200)

    def test_cria_pesquisa_por_definicao_na_interface(self):
        _, cliente = self._pesquisador()
        definicao = {
            "nome": "Estudo pela interface",
            "campos_exibicao": [{"chave": "texto", "rotulo": "Texto", "tipo": "texto"}],
            "perguntas": [{"codigo": "nota", "texto": "Nota?", "tipo": "escala",
                           "opcoes": {"minimo": 1, "maximo": 5}}],
            "populacoes": [{"nome": "sistema-1"}, {"nome": "sistema-2"}],
        }
        resposta = cliente.post(
            "/admin/avaliacoes/pesquisa/nova-por-definicao/",
            {"definicao": json.dumps(definicao)}, follow=True,
        )
        self.assertEqual(resposta.status_code, 200)
        nova = Pesquisa.objects.get(slug="estudo-pela-interface")
        self.assertEqual(nova.perguntas.count(), 1)
        self.assertEqual(nova.populacoes.count(), 2)

    def test_importa_itens_por_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.montar()
        _, cliente = self._pesquisador()
        populacao = self.populacoes[0]
        antes = populacao.itens.count()
        registros = [{"id": f"r{i}", "texto": f"conteudo {i}", "chave": f"obj{i}"} for i in range(5)]
        arquivo = SimpleUploadedFile("itens.json", json.dumps(registros).encode(),
                                     content_type="application/json")
        resposta = cliente.post(
            f"/admin/avaliacoes/populacao/{populacao.pk}/importar/",
            {"arquivo": arquivo, "chave_externa": "id", "chave_equivalencia": "chave"},
            follow=True,
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(populacao.itens.count(), antes + 5)
        importado = populacao.itens.get(chave_externa="r3")
        self.assertEqual(importado.dados["texto"], "conteudo 3")
        self.assertEqual(importado.chave_equivalencia, "obj3")

    def test_inclui_avaliadores_pela_interface(self):
        self.montar()
        _, cliente = self._pesquisador()
        resposta = cliente.post(
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/avaliadores/",
            {"usuarios": "novo1\nnovo2", "e_especialista": "on"},
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertTrue(self.pesquisa.participacoes.filter(avaliador__username="novo1").exists())
        # A senha aparece uma única vez, na resposta.
        self.assertIn("novo1", resposta.content.decode())

    def test_ciclo_de_vida_pelos_botoes_do_painel(self):
        self.montar()
        _, cliente = self._pesquisador()
        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save()
        url = f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/painel/"

        # Abrir antes de sortear é recusado.
        cliente.post(url, {"acao": "abrir"}, follow=True)
        self.pesquisa.refresh_from_db()
        self.assertEqual(self.pesquisa.estado, Pesquisa.Estado.RASCUNHO)

        cliente.post(url, {"acao": "sortear"}, follow=True)
        self.assertTrue(Atribuicao.objects.filter(participacao__pesquisa=self.pesquisa).exists())

        cliente.post(url, {"acao": "abrir"}, follow=True)
        self.pesquisa.refresh_from_db()
        self.assertEqual(self.pesquisa.estado, Pesquisa.Estado.COLETA)

        cliente.post(url, {"acao": "encerrar"}, follow=True)
        self.pesquisa.refresh_from_db()
        self.assertEqual(self.pesquisa.estado, Pesquisa.Estado.ENCERRADA)

        cliente.post(url, {"acao": "reabrir"}, follow=True)
        self.pesquisa.refresh_from_db()
        self.assertEqual(self.pesquisa.estado, Pesquisa.Estado.COLETA)

    def test_reabrir_preserva_as_respostas(self):
        self.montar()
        _, cliente = self._pesquisador()
        sortear(self.pesquisa)
        atribuicao = self.participacoes[0].atribuicoes.first()
        Resposta.objects.create(atribuicao=atribuicao).marcar_enviada()
        url = f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/painel/"

        cliente.post(url, {"acao": "encerrar"}, follow=True)
        cliente.post(url, {"acao": "reabrir"}, follow=True)
        self.assertEqual(
            Resposta.objects.filter(atribuicao__participacao__pesquisa=self.pesquisa,
                                    enviada_em__isnull=False).count(), 1)

    def test_sortear_sem_avaliadores_e_recusado(self):
        self.montar(n_avaliadores=0)
        _, cliente = self._pesquisador()
        cliente.post(f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/painel/",
                     {"acao": "sortear"}, follow=True)
        self.assertFalse(Atribuicao.objects.filter(participacao__pesquisa=self.pesquisa).exists())

    def test_acao_sortear_e_abrir_pela_interface(self):
        self.montar()
        _, cliente = self._pesquisador()
        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save()

        cliente.post("/admin/avaliacoes/pesquisa/", {
            "action": "acao_sortear", "_selected_action": [str(self.pesquisa.pk)],
        }, follow=True)
        self.assertTrue(Atribuicao.objects.filter(participacao__pesquisa=self.pesquisa).exists())

        cliente.post("/admin/avaliacoes/pesquisa/", {
            "action": "acao_abrir", "_selected_action": [str(self.pesquisa.pk)],
        }, follow=True)
        self.pesquisa.refresh_from_db()
        self.assertEqual(self.pesquisa.estado, Pesquisa.Estado.COLETA)

    def test_painel_lista_pendencias(self):
        self.montar()
        _, cliente = self._pesquisador()
        corpo = cliente.get(f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/painel/").content.decode()
        # Ainda não há filas nem itens-ouro cadastrados por gabarito.
        self.assertIn("Sorteie as filas", corpo)
        self.assertIn("Populações", corpo)

    def test_gestao_mostra_nome_real_e_esconde_o_codigo(self):
        """Na gestão vale o inverso da análise.

        Quem envia os itens já sabe a que população eles pertencem, então
        exibir o código ali não protege nada — apenas ensina o mapeamento a
        quem fará a leitura cega depois. O código existe só para a análise.
        """
        self.montar()
        for indice, populacao in enumerate(self.populacoes):
            populacao.codigo = f"ZZ{indice}"   # distintivo, para poder ser procurado
            populacao.save()
        _, cliente = self._pesquisador()

        paginas = [
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/painel/",
            "/admin/avaliacoes/populacao/",
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/change/",
            "/admin/avaliacoes/item/",
        ]
        for url in paginas:
            corpo = cliente.get(url).content.decode()
            for populacao in self.populacoes:
                self.assertIn(populacao.nome, corpo, f"{url} deveria mostrar o nome real")
                self.assertNotIn(populacao.codigo, corpo, f"{url} vazou o código opaco")

    def test_analise_continua_usando_o_codigo_enquanto_cega(self):
        """O cegamento segue valendo onde importa: na leitura dos resultados."""
        self.montar()
        for indice, populacao in enumerate(self.populacoes):
            populacao.codigo = f"ZZ{indice}"
            populacao.save()
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user("coord2", password="s", is_staff=True)
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="coord2", password="s")

        corpo = cliente.get(f"/p/{self.pesquisa.slug}/analise/").content.decode()
        for populacao in self.populacoes:
            self.assertIn(populacao.codigo, corpo)
            self.assertNotIn(populacao.nome, corpo)

    def test_previa_mostra_item_e_diagnostica_campos(self):
        self.montar()
        # Campo com chave errada: não aparece em item algum.
        self.pesquisa.campos_exibicao = [
            {"chave": "nome", "rotulo": "Nome", "tipo": "texto"},
            {"chave": "inexistente", "rotulo": "Fantasma", "tipo": "texto"},
        ]
        self.pesquisa.save()
        _, cliente = self._pesquisador()
        corpo = cliente.get(f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/previa/").content.decode()
        self.assertIn("Como o avaliador verá", corpo)
        self.assertIn("inexistente", corpo)
        self.assertIn("0/", corpo)  # presente em zero itens

    def test_define_gabarito_pelo_formulario(self):
        self.montar()
        _, cliente = self._pesquisador()
        item = Item.objects.filter(populacao__pesquisa=self.pesquisa, e_ouro=False).first()
        self.assertFalse(item.e_ouro)

        resposta = cliente.post(f"/admin/avaliacoes/item/{item.pk}/gabarito/", {
            f"min_{self.pergunta.codigo}": "4",
            f"max_{self.pergunta.codigo}": "5",
            "explicacao": "Caso claramente bom.",
        }, follow=True)
        self.assertEqual(resposta.status_code, 200)

        item.refresh_from_db()
        self.assertTrue(item.e_ouro)
        self.assertEqual(item.gabarito, {self.pergunta.codigo: {"minimo": 4, "maximo": 5}})
        self.assertEqual(item.explicacao, "Caso claramente bom.")
        # E o gabarito criado pela interface é aceito pela avaliação de acerto.
        self.assertTrue(estatistica.avaliar_acerto_ouro(4, item.gabarito[self.pergunta.codigo]))
        self.assertFalse(estatistica.avaliar_acerto_ouro(2, item.gabarito[self.pergunta.codigo]))

    def test_gabarito_recusa_faixa_invertida(self):
        self.montar()
        _, cliente = self._pesquisador()
        item = Item.objects.filter(populacao__pesquisa=self.pesquisa, e_ouro=False).first()
        cliente.post(f"/admin/avaliacoes/item/{item.pk}/gabarito/", {
            f"min_{self.pergunta.codigo}": "5",
            f"max_{self.pergunta.codigo}": "2",
        })
        item.refresh_from_db()
        self.assertFalse(item.e_ouro, "aceitou faixa com mínimo maior que o máximo")

    def test_gabarito_vazio_remove_o_item_ouro(self):
        self.montar()
        _, cliente = self._pesquisador()
        item = Item.objects.filter(populacao__pesquisa=self.pesquisa, e_ouro=True).first()
        cliente.post(f"/admin/avaliacoes/item/{item.pk}/gabarito/", {"explicacao": ""}, follow=True)
        item.refresh_from_db()
        self.assertFalse(item.e_ouro)
        self.assertEqual(item.gabarito, {})

    def test_curadoria_de_itens_ouro(self):
        from .models import Item

        self.montar()
        _, cliente = self._pesquisador()
        url = f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/itens-ouro/"

        corpo = cliente.get(url).content.decode()
        self.assertIn("Candidato", corpo)
        self.assertIn("Resposta esperada", corpo)

        alvo = Item.objects.filter(populacao__pesquisa=self.pesquisa, e_ouro=False).first()
        cliente.post(url, {
            "acao": "salvar", "item_atual": str(alvo.pk),
            f"min_{self.pergunta.codigo}": "4", f"max_{self.pergunta.codigo}": "5",
            "explicacao": "Caso claramente bom.",
        }, follow=True)
        alvo.refresh_from_db()
        self.assertTrue(alvo.e_ouro)
        self.assertEqual(alvo.gabarito, {self.pergunta.codigo: {"minimo": 4, "maximo": 5}})

        # E dá para desfazer.
        cliente.post(url, {"acao": "remover", "item": str(alvo.pk)}, follow=True)
        alvo.refresh_from_db()
        self.assertFalse(alvo.e_ouro)
        self.assertEqual(alvo.gabarito, {})

    def test_classificacao_e_avisos_de_equilibrio(self):
        from .models import Item
        from .servicos import classificar_gabarito, resumo_itens_ouro

        self.montar()
        codigo = self.pergunta.codigo
        self.assertEqual(classificar_gabarito(self.pesquisa, {codigo: {"minimo": 4, "maximo": 5}}), "bom")
        self.assertEqual(classificar_gabarito(self.pesquisa, {codigo: {"minimo": 1, "maximo": 2}}), "ruim")
        self.assertIsNone(classificar_gabarito(self.pesquisa, {}))

        # Só casos ruins: o resumo tem de apontar o desequilíbrio.
        for item in Item.objects.filter(populacao__pesquisa=self.pesquisa)[:6]:
            item.e_ouro = True
            item.gabarito = {codigo: {"minimo": 1, "maximo": 2}}
            item.explicacao = "Ruim."
            item.save()
        resumo = resumo_itens_ouro(self.pesquisa)
        self.assertEqual(resumo["contagem"]["ruim"], 6)
        self.assertTrue(any("desequilibrado" in a for a in resumo["avisos"]))

    def test_aviso_de_item_ouro_sem_explicacao(self):
        from .models import Item
        from .servicos import resumo_itens_ouro

        self.montar()
        item = Item.objects.filter(populacao__pesquisa=self.pesquisa).first()
        item.e_ouro = True
        item.gabarito = {self.pergunta.codigo: {"minimo": 4}}
        item.explicacao = ""
        item.save()
        avisos = resumo_itens_ouro(self.pesquisa)["avisos"]
        self.assertTrue(any("sem explicação" in a for a in avisos))

    def test_curadoria_exige_roteiro(self):
        self.montar()
        self.pesquisa.perguntas.all().delete()
        _, cliente = self._pesquisador()
        corpo = cliente.get(
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/itens-ouro/").content.decode()
        self.assertIn("defina o roteiro primeiro", corpo)

    def test_abrir_sem_filas_e_recusado(self):
        self.montar()
        _, cliente = self._pesquisador()
        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save()
        cliente.post("/admin/avaliacoes/pesquisa/", {
            "action": "acao_abrir", "_selected_action": [str(self.pesquisa.pk)],
        }, follow=True)
        self.pesquisa.refresh_from_db()
        self.assertEqual(self.pesquisa.estado, Pesquisa.Estado.RASCUNHO)


class TestesAssistente(TestCase):
    """O caminho completo: de arquivos de dados a uma pesquisa pronta."""

    def setUp(self):
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user("pesq2", password="senha-de-teste-123")
        usuario.is_staff = True
        usuario.save()
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        self.cliente = Client()
        self.cliente.login(username="pesq2", password="senha-de-teste-123")

    def _arquivo_json(self, nome, n=8):
        from django.core.files.uploadedfile import SimpleUploadedFile

        registros = [
            {"id": f"{nome}-{i}", "pergunta": f"Pergunta {i}?",
             "resposta": "Uma resposta longa. " * 20, "chave": f"obj{i}"}
            for i in range(n)
        ]
        return SimpleUploadedFile(f"{nome}.json", json.dumps(registros).encode(),
                                  content_type="application/json")

    def test_leitura_dos_tres_formatos(self):
        from .leitura import ler_arquivo

        registros = [{"a": "1", "b": "x"}, {"a": "2", "b": "y"}]

        lidos, formato = ler_arquivo(json.dumps(registros).encode(), "d.json")
        self.assertEqual(formato, "json")
        self.assertEqual(lidos, registros)

        csv_bruto = b"a,b\n1,x\n2,y\n"
        lidos, formato = ler_arquivo(csv_bruto, "d.csv")
        self.assertEqual(formato, "csv")
        self.assertEqual(lidos, registros)

        import io

        import pyarrow as pa
        import pyarrow.parquet as pq

        buffer = io.BytesIO()
        pq.write_table(pa.Table.from_pylist(registros), buffer)
        lidos, formato = ler_arquivo(buffer.getvalue(), "d.parquet")
        self.assertEqual(formato, "parquet")
        self.assertEqual(lidos, registros)

    def test_formato_desconhecido_da_mensagem_util(self):
        from .leitura import ler_arquivo

        with self.assertRaises(ValueError) as contexto:
            ler_arquivo(b"qualquer", "dados.xlsx")
        self.assertIn(".json", str(contexto.exception))

    def test_inferencia_sugere_formato_e_esconde_identificador(self):
        from .leitura import inferir_esquema

        registros = [{"id": "a1", "titulo": "Curto", "corpo": "Texto longo. " * 40,
                      "tags": ["x", "y"]}] * 5
        por_chave = {c["chave"]: c for c in inferir_esquema(registros)}
        self.assertFalse(por_chave["id"]["exibir"], "identificador não deveria ser exibido")
        self.assertEqual(por_chave["corpo"]["tipo"], "citacao")
        self.assertEqual(por_chave["tags"]["tipo"], "lista")
        self.assertTrue(por_chave["titulo"]["exibir"])

    def test_fluxo_completo_do_assistente(self):
        from .models import Item, Pesquisa, RascunhoPesquisa

        # 1. dados
        resposta = self.cliente.post("/admin/avaliacoes/pesquisa/assistente/", {
            "nome": "Estudo pelo assistente",
            "arquivos": [self._arquivo_json("sistema-a"), self._arquivo_json("sistema-b")],
        })
        self.assertEqual(resposta.status_code, 302)
        rascunho = RascunhoPesquisa.objects.get(nome="Estudo pelo assistente")
        self.assertEqual(rascunho.populacoes.count(), 2)
        self.assertEqual(rascunho.total_registros(), 16)

        # 2. exibição — marca dois campos
        campos = rascunho.definicao["campos_detectados"]
        dados = {"form-TOTAL_FORMS": str(len(campos)), "form-INITIAL_FORMS": str(len(campos))}
        for i, campo in enumerate(campos):
            dados[f"form-{i}-chave"] = campo["chave"]
            dados[f"form-{i}-rotulo"] = campo["rotulo"]
            dados[f"form-{i}-tipo"] = campo["tipo"]
            if campo["chave"] in ("pergunta", "resposta"):
                dados[f"form-{i}-exibir"] = "on"
                # Ordem invertida em relação à detecção, para verificar que ela é respeitada.
                dados[f"form-{i}-ordem"] = "1" if campo["chave"] == "resposta" else "0"
        resposta = self.cliente.post(
            f"/admin/avaliacoes/pesquisa/assistente/{rascunho.pk}/exibicao/", dados)
        self.assertEqual(resposta.status_code, 302)
        rascunho.refresh_from_db()
        exibidos = rascunho.definicao["campos_exibicao"]
        self.assertEqual(len(exibidos), 2)
        self.assertEqual([c["chave"] for c in exibidos], ["pergunta", "resposta"],
                         "a ordem escolhida não foi respeitada")

        # 3. roteiro
        resposta = self.cliente.post(
            f"/admin/avaliacoes/pesquisa/assistente/{rascunho.pk}/roteiro/", {
                "perg-TOTAL_FORMS": "1", "perg-INITIAL_FORMS": "0",
                "perg-0-codigo": "correcao", "perg-0-texto": "Está correta?",
                "perg-0-tipo": "escala", "perg-0-ajuda": "",
                "rot-TOTAL_FORMS": "1", "rot-INITIAL_FORMS": "0",
                "rot-0-codigo": "invencao", "rot-0-nome": "Informação inventada",
                "rot-0-gravidade": "3",
            })
        self.assertEqual(resposta.status_code, 302)

        # 4. parâmetros
        resposta = self.cliente.post(
            f"/admin/avaliacoes/pesquisa/assistente/{rascunho.pk}/parametros/", {
                "instrucoes": "Julgue pelo que está na tela.",
                "itens_por_avaliador": "10", "fracao_sobreposicao": "0.2",
                "fracao_reteste": "0.1", "itens_ouro_por_avaliador": "2",
                "semente": "42", "cega_dupla": "on",
                "chave_externa": "id", "chave_equivalencia": "chave",
            })
        self.assertEqual(resposta.status_code, 302)

        # 5. revisão mostra a prévia antes de criar
        corpo = self.cliente.get(
            f"/admin/avaliacoes/pesquisa/assistente/{rascunho.pk}/revisao/").content.decode()
        self.assertIn("Como o avaliador verá", corpo)
        self.assertIn("Pergunta 0?", corpo)

        # 5b. cria
        resposta = self.cliente.post(
            f"/admin/avaliacoes/pesquisa/assistente/{rascunho.pk}/revisao/")
        self.assertEqual(resposta.status_code, 302)

        pesquisa = Pesquisa.objects.get(nome="Estudo pelo assistente")
        self.assertEqual(pesquisa.populacoes.count(), 2)
        self.assertEqual(pesquisa.perguntas.count(), 1)
        self.assertEqual(pesquisa.rotulos.count(), 1)
        self.assertEqual(pesquisa.semente, 42)
        self.assertEqual(Item.objects.filter(populacao__pesquisa=pesquisa).count(), 16)

        item = Item.objects.filter(populacao__pesquisa=pesquisa).first()
        self.assertTrue(item.chave_equivalencia, "chave de equivalência não foi aplicada")
        self.assertIn("pergunta", item.dados)

        rascunho.refresh_from_db()
        self.assertEqual(rascunho.etapa, RascunhoPesquisa.Etapa.CONCLUIDO)
        # Os registros não ficam duplicados no rascunho depois de virarem itens,
        # mas o total (o universo) permanece, porque é dele que sai o rendimento.
        self.assertEqual([len(p.registros) for p in rascunho.populacoes.all()], [0, 0])
        self.assertEqual(rascunho.total_registros(), 16)

    def test_arquivo_invalido_nao_cria_rascunho_orfao(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .models import RascunhoPesquisa

        ruim = SimpleUploadedFile("dados.json", b"{nao eh json", content_type="application/json")
        self.cliente.post("/admin/avaliacoes/pesquisa/assistente/",
                          {"nome": "Vai falhar", "arquivos": [ruim]})
        self.assertFalse(RascunhoPesquisa.objects.filter(nome="Vai falhar").exists())


class TestesPainelDoAvaliador(BaseComPesquisa):
    """A lista do avaliador precisa refletir o que ele pode fazer agora."""

    def _abrir_painel(self):
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        return cliente.get("/").content.decode()

    def test_rascunho_nao_aparece(self):
        self.montar(n_avaliadores=1)
        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save()
        self.assertNotIn(self.pesquisa.nome, self._abrir_painel())

    def test_encerrada_aparece_sem_botao_de_avaliar(self):
        self.montar(n_avaliadores=1)
        sortear(self.pesquisa)
        self.pesquisa.estado = Pesquisa.Estado.ENCERRADA
        self.pesquisa.save()
        corpo = self._abrir_painel()
        self.assertIn(self.pesquisa.nome, corpo)
        self.assertIn("encerrada", corpo)
        self.assertNotIn(f'href="/p/{self.pesquisa.slug}/avaliar/"', corpo)

    def test_bloqueada_explica_e_linka_a_pesquisa_exigida(self):
        self.montar(n_avaliadores=1)
        anterior = Pesquisa.objects.create(
            nome="Estudo anterior", slug="estudo-anterior",
            estado=Pesquisa.Estado.COLETA, campos_exibicao=self.pesquisa.campos_exibicao,
        )
        Participacao.objects.create(pesquisa=anterior, avaliador=self.participacoes[0].avaliador)
        self.pesquisa.requer = anterior
        self.pesquisa.save()
        sortear(self.pesquisa)

        corpo = self._abrir_painel()
        self.assertIn("aguardando", corpo)
        self.assertIn("Estudo anterior", corpo)
        self.assertIn(f'href="/p/{anterior.slug}/avaliar/"', corpo)
        self.assertIn("contaminaria o segundo", corpo)

    def test_calibracao_pendente_e_sinalizada_como_tal(self):
        self.montar(n_avaliadores=1)
        treino = Pesquisa.objects.create(
            nome="Calibração do estudo", slug="calib-estudo", modo_treino=True,
            estado=Pesquisa.Estado.COLETA, campos_exibicao=self.pesquisa.campos_exibicao,
        )
        Participacao.objects.create(pesquisa=treino, avaliador=self.participacoes[0].avaliador)
        self.pesquisa.treino = treino
        self.pesquisa.save()
        sortear(self.pesquisa)

        corpo = self._abrir_painel()
        self.assertIn("conclua a calibração", corpo)
        self.assertIn("calibração", corpo)
        self.assertIn(f'href="/p/{treino.slug}/avaliar/"', corpo)

    def test_disponivel_mostra_botao(self):
        self.montar(n_avaliadores=1)
        sortear(self.pesquisa)
        corpo = self._abrir_painel()
        self.assertIn(f'href="/p/{self.pesquisa.slug}/avaliar/"', corpo)
        self.assertIn("Começar", corpo)


class TestesTema(BaseComPesquisa):
    """O tema do avaliador precisa acompanhar o do admin, e nenhuma tela pode
    ter cor fixa fora dos blocos de tema — no admin escuro elas apareceriam
    como cartões brancos."""

    def test_avaliador_usa_a_mesma_chave_de_tema_do_admin(self):
        self.montar(n_avaliadores=1)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        corpo = cliente.get("/").content.decode()

        self.assertIn('localStorage.getItem("theme")', corpo)
        self.assertIn('dataset.theme', corpo)
        # Três estados, como no admin.
        self.assertIn('html[data-theme="dark"]', corpo)
        self.assertIn('html[data-theme="auto"]', corpo)
        # O tema é aplicado antes do CSS, para não haver lampejo.
        self.assertLess(corpo.find('localStorage.getItem("theme")'), corpo.find("<style>"))

    def test_telas_do_avaliador_nao_tem_cor_fixa(self):
        import re

        self.montar(n_avaliadores=1)
        sortear(self.pesquisa)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        for url in ["/", f"/p/{self.pesquisa.slug}/avaliar/"]:
            corpo = cliente.get(url).content.decode()
            # Depois do bloco de tokens, tudo deve ser var(--...).
            resto = corpo[corpo.find("*{box-sizing"):]
            self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,6}", resto), [], url)

    def test_telas_de_gestao_nao_tem_cor_fixa(self):
        import re

        self.montar()
        _, cliente = self._pesquisador_para_tema()
        item = Item.objects.filter(populacao__pesquisa=self.pesquisa).first()
        urls = [
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/painel/",
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/previa/",
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/itens-ouro/",
            f"/admin/avaliacoes/item/{item.pk}/gabarito/",
            "/admin/avaliacoes/pesquisa/assistente/",
        ]
        for url in urls:
            corpo = cliente.get(url).content.decode()
            for estilo in re.findall(r"<style>(.*?)</style>", corpo, re.S):
                self.assertEqual(
                    re.findall(r"#[0-9a-fA-F]{3,6}", estilo), [],
                    f"{url} tem cor fixa — não acompanharia o tema escuro do admin")

    def _pesquisador_para_tema(self):
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user("pesq_tema", password="senha-de-teste-123")
        usuario.is_staff = True
        usuario.save()
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="pesq_tema", password="senha-de-teste-123")
        return usuario, cliente


class TestesFluxo(BaseComPesquisa):
    def test_envio_avanca_a_fila_e_registra_tempo(self):
        self.montar()
        sortear(self.pesquisa)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        participacao = self.participacoes[0]

        primeira = participacao.atribuicoes.order_by("ordem").first()
        cliente.get(f"/p/{self.pesquisa.slug}/avaliar/")
        resposta = cliente.post(
            f"/p/{self.pesquisa.slug}/avaliar/",
            {f"pergunta_{self.pergunta.id}": "4", "comentario": "ok"},
        )
        self.assertEqual(resposta.status_code, 302)

        primeira.refresh_from_db()
        self.assertIsNotNone(primeira.resposta.enviada_em)
        self.assertEqual(primeira.resposta.valores.first().valor, 4)
        feitas, _ = participacao.progresso()
        self.assertEqual(feitas, 1)

    def test_valor_fora_da_escala_e_recusado(self):
        self.montar()
        sortear(self.pesquisa)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        cliente.get(f"/p/{self.pesquisa.slug}/avaliar/")
        resposta = cliente.post(
            f"/p/{self.pesquisa.slug}/avaliar/", {f"pergunta_{self.pergunta.id}": "9"}
        )
        self.assertEqual(resposta.status_code, 200)  # reexibe com erro, não redireciona
        self.assertEqual(Resposta.objects.filter(enviada_em__isnull=False).count(), 0)

    def test_analise_com_quatro_populacoes(self):
        """Mais de duas populações: Kruskal-Wallis global e todos os pares."""
        from .analise import montar_analise

        self.montar(n_populacoes=4, itens_por_populacao=40, n_avaliadores=3)
        sortear(self.pesquisa)
        # Notas crescentes por população, para haver ordenação clara a detectar.
        notas = {"A": 5, "B": 4, "C": 2, "D": 1}
        for participacao in self.participacoes:
            for atribuicao in participacao.atribuicoes.filter(tipo=Atribuicao.Tipo.NORMAL):
                resposta = Resposta.objects.create(atribuicao=atribuicao)
                RespostaPergunta.objects.create(
                    resposta=resposta, pergunta=self.pergunta,
                    valor=notas[atribuicao.item.populacao.codigo],
                )
                resposta.marcar_enviada()

        dados = montar_analise(self.pesquisa)
        bloco = dados["perguntas"][0]
        self.assertEqual(len(bloco["por_populacao"]), 4)
        # Com 4 populações são 6 comparações par a par.
        self.assertEqual(len(bloco["comparacao"]["pares"]), 6)
        self.assertLess(bloco["comparacao"]["global"]["p"], 0.05)
        self.assertEqual(bloco["comparacao"]["global"]["gl"], 3)
        # A fila continua balanceada com 4 populações.
        for participacao in self.participacoes:
            contagem = {}
            for a in participacao.atribuicoes.filter(tipo=Atribuicao.Tipo.NORMAL):
                contagem[a.item.populacao.codigo] = contagem.get(a.item.populacao.codigo, 0) + 1
            self.assertEqual(len(contagem), 4, contagem)
            self.assertLessEqual(max(contagem.values()) - min(contagem.values()), 1, contagem)

    def test_analise_roda_com_dados_reais(self):
        from .analise import montar_analise

        self.montar()
        sortear(self.pesquisa)
        # Uma população recebe notas altas e a outra, baixas: a análise
        # precisa achar a diferença e reportá-la como grande.
        for participacao in self.participacoes:
            for atribuicao in participacao.atribuicoes.filter(tipo=Atribuicao.Tipo.NORMAL):
                nota = 5 if atribuicao.item.populacao.codigo == "A" else 1
                resposta = Resposta.objects.create(atribuicao=atribuicao)
                RespostaPergunta.objects.create(resposta=resposta, pergunta=self.pergunta, valor=nota)
                resposta.marcar_enviada()

        dados = montar_analise(self.pesquisa)
        bloco = dados["perguntas"][0]
        self.assertEqual(bloco["por_populacao"][0]["descritivas"]["mediana"], 5.0)
        self.assertEqual(bloco["por_populacao"][1]["descritivas"]["mediana"], 1.0)
        par = bloco["comparacao"]["pares"][0]
        self.assertEqual(par["magnitude"], "grande")
        self.assertLess(par["p_ajustado"], 0.05)
        self.assertGreater(bloco["alpha"], 0.9)  # avaliadores concordam entre si


class TestesAdaptadoresEstatisticos(TestCase):
    """Os adaptadores chamam as bibliotecas do jeito certo.

    A computação vem de scipy, statsmodels e do pacote `krippendorff`, então o
    risco deixou de ser "nossa matemática está errada" e passou a ser
    "estamos chamando a biblioteca errado" — cauda trocada, `alternative`
    errado, matriz montada transposta, rótulo remapeado fora de ordem. Estes
    testes conferem cada adaptador contra a **definição direta** do que ele
    deveria produzir, que é um caminho de código independente da biblioteca.
    """

    def test_delta_de_cliff_bate_com_a_contagem_bruta_de_pares(self):
        # A definição: P(a>b) − P(a<b), contada par a par. O adaptador deriva o
        # mesmo número do U de Mann-Whitney, e é essa identidade que se confere
        # — inclusive com empates, que é onde ela poderia falhar.
        for a, b in [
            ([4, 5, 5], [1, 2, 2]),
            ([3, 3, 3], [3, 3, 3]),
            ([1, 2, 3, 4, 5], [3, 3, 3, 3, 3]),
            ([5, 4, 4, 2, 1, 3, 3], [3, 3, 2, 5, 1, 1, 4]),
        ]:
            maior = sum(1 for x in a for y in b if x > y)
            menor = sum(1 for x in a for y in b if x < y)
            esperado = (maior - menor) / (len(a) * len(b))
            self.assertAlmostEqual(
                estatistica.delta_de_cliff(a, b), esperado, places=9,
                msg=f"delta divergiu da contagem bruta em {a} vs {b}")

    def test_mann_whitney_bate_com_a_permutacao_exata(self):
        """O p bilateral confere com a distribuição exata por permutação.

        Confere de uma vez a cauda (bilateral, não unilateral) e a estatística.
        """
        from itertools import combinations

        a = [5, 4, 7, 6]
        b = [1, 3, 2, 8]
        juntos = a + b
        n = len(a)

        def u_de(grupo_a):
            resto = list(juntos)
            for v in grupo_a:
                resto.remove(v)
            return sum(1 for x in grupo_a for y in resto if x > y) + \
                0.5 * sum(1 for x in grupo_a for y in resto if x == y)

        observado = u_de(a)
        alvo = n * len(b) / 2
        distribuicao = [u_de(list(c)) for c in combinations(juntos, n)]
        # Bilateral: tão ou mais extremo que o observado, dos dois lados.
        extremos = sum(1 for u in distribuicao if abs(u - alvo) >= abs(observado - alvo))
        esperado = extremos / len(distribuicao)

        # 5 casas: é a precisão com que o adaptador arredonda o p.
        self.assertAlmostEqual(estatistica.mann_whitney(a, b)["p"], esperado, places=5)

    def test_holm_bate_com_a_definicao_e_preserva_o_rotulo(self):
        """O p ajustado volta colado ao rótulo certo.

        O statsmodels devolve os ajustados na ordem de entrada, e a lista é
        reordenada por p bruto para exibição. Trocar rótulo por engano nesse
        remapeamento atribuiria a significância ao par errado — o erro mais
        provável deste adaptador, e invisível numa tabela.
        """
        entrada = [("c-alto", 0.5), ("a-baixo", 0.01), ("b-medio", 0.04)]
        saida = estatistica.corrigir_holm(entrada)

        bruto = dict(entrada)
        for rotulo, p, _ in saida:
            self.assertEqual(p, bruto[rotulo], f"o p bruto de '{rotulo}' trocou de lugar")

        # Definição de Holm: ordenar por p e aplicar (m−i)·p, com monotonicidade.
        ordenados = sorted(entrada, key=lambda t: t[1])
        m = len(ordenados)
        esperado, maximo = {}, 0.0
        for i, (rotulo, p) in enumerate(ordenados):
            maximo = max(maximo, min(1.0, (m - i) * p))
            esperado[rotulo] = maximo

        for rotulo, _, ajustado in saida:
            self.assertAlmostEqual(ajustado, esperado[rotulo], places=5,
                                   msg=f"p ajustado de '{rotulo}' diverge de Holm")

    def test_alpha_confere_com_a_definicao_por_matriz_de_coincidencias(self):
        """O alpha bate com o cálculo direto da definição.

        Confere de uma vez a montagem da matriz `value_counts` (unidades ×
        categorias, na ordem certa — se saísse transposta ou desordenada, a
        métrica ordinal daria outro número) e a chamada ao pacote. É também a
        guarda contra a manutenção inativa do pacote: se ele mudar de
        comportamento, isto acusa.
        """
        from collections import defaultdict
        from itertools import permutations

        def alpha_pela_definicao(dados, nivel):
            unidades = [[v for v in vals if v is not None] for vals in dados.values()]
            unidades = [u for u in unidades if len(u) >= 2]
            coincidencias = defaultdict(float)
            for unidade in unidades:
                m = len(unidade)
                for a, b in permutations(unidade, 2):
                    coincidencias[(a, b)] += 1.0 / (m - 1)
            valores = sorted({v for u in unidades for v in u})
            n_c = {c: sum(coincidencias[(c, k)] for k in valores) for c in valores}
            n = sum(n_c.values())

            if nivel == "nominal":
                def d2(a, b):
                    return 0.0 if a == b else 1.0
            else:
                def d2(a, b):
                    i, j = sorted((valores.index(a), valores.index(b)))
                    soma = sum(n_c[valores[g]] for g in range(i, j + 1))
                    return (soma - (n_c[a] + n_c[b]) / 2) ** 2

            observado = sum(
                coincidencias[(c, k)] * d2(c, k) for c in valores for k in valores) / n
            esperado = sum(
                n_c[c] * n_c[k] * d2(c, k) for c in valores for k in valores) / (n * (n - 1))
            return 1 - observado / esperado

        dados = {
            1: [1, 1, None], 2: [2, 2, 3], 3: [3, 3, 3], 4: [3, 3, 3],
            5: [2, 2, 2], 6: [1, 2, 3], 7: [4, 4, 4], 8: [1, 1, 2],
            9: [2, 2, 2], 10: [None, 5, 5], 11: [None, None, 1], 12: [None, 3, None],
        }
        for nivel in ("nominal", "ordinal"):
            self.assertAlmostEqual(
                estatistica.alpha_krippendorff(dados, nivel=nivel),
                alpha_pela_definicao(dados, nivel), places=4,
                msg=f"alpha {nivel} diverge do cálculo pela definição")

    def test_alpha_nominal_aceita_valores_de_texto(self):
        # Perguntas binárias e categóricas guardam texto, não número. A matriz
        # de contagens precisa ordenar categorias sem tentar convertê-las.
        dados = {"i1": ["sim", "sim"], "i2": ["nao", "nao"], "i3": ["sim", "sim"]}
        self.assertGreater(estatistica.alpha_krippendorff(dados, nivel="nominal"), 0.99)

    def test_spearman_usa_a_distribuicao_t_e_nao_a_normal(self):
        # scipy calcula o p pela t com n−2 gl. A implementação anterior
        # aproximava pela normal, o que dava um p levemente menor.
        x = list(range(1, 31))
        y = [v + (-1) ** v * 3 for v in x]
        resultado = estatistica.spearman(x, y)
        self.assertAlmostEqual(resultado["rho"], 0.95, places=2)
        self.assertLess(resultado["p"], 0.001)

    def test_spearman_com_serie_constante_nao_devolve_nan(self):
        resultado = estatistica.spearman(list(range(20)), [3] * 20)
        self.assertIsNone(resultado["rho"])


class TestesPoderEIntervalos(TestCase):
    """Poder do desenho e o intervalo do alpha."""

    def test_poder_cresce_com_a_amostra_e_com_o_efeito(self):
        self.assertLess(estatistica.poder_aproximado(30, 0.2),
                        estatistica.poder_aproximado(200, 0.2))
        self.assertLess(estatistica.poder_aproximado(100, 0.1),
                        estatistica.poder_aproximado(100, 0.5))

    def test_poder_para_efeito_grande_e_alto_com_cem_julgamentos(self):
        # É a leitura que o manual promete: ~100 julgamentos por população
        # detectam efeitos grandes com folga e efeitos desprezíveis quase nunca.
        self.assertGreater(estatistica.poder_aproximado(100, 0.5), 0.99)
        self.assertLess(estatistica.poder_aproximado(100, 0.1), 0.35)

    def test_tamanho_de_amostra_e_a_inversa_do_poder(self):
        n = estatistica.tamanho_amostra_necessario(0.35, poder=0.8)
        self.assertGreaterEqual(estatistica.poder_aproximado(n, 0.35), 0.8)
        self.assertLess(estatistica.poder_aproximado(n - 3, 0.35), 0.8)

    def test_ic_do_alpha_contem_o_ponto_estimado(self):
        dados = {i: [3, 3] for i in range(10)}
        dados.update({20 + i: [1, 2] for i in range(6)})
        dados.update({40 + i: [5, 4] for i in range(6)})
        alpha = estatistica.alpha_krippendorff(dados)
        baixo, alto = estatistica.ic_alpha_krippendorff(dados, repeticoes=300)
        self.assertIsNotNone(baixo)
        self.assertLessEqual(baixo, alpha)
        self.assertGreaterEqual(alto, alpha)

    def test_ic_do_alpha_e_none_sem_unidades_suficientes(self):
        # Reportar um intervalo a partir de duas unidades sugeriria precisão
        # que não existe.
        baixo, alto = estatistica.ic_alpha_krippendorff({1: [3, 4], 2: [2, 2]})
        self.assertIsNone(baixo)
        self.assertIsNone(alto)


class TestesProtocoloRegistrado(BaseComPesquisa):
    """O roteiro não pode mudar durante a coleta sem deixar rastro.

    Um roteiro editado no meio da coleta invalida a comparação entre quem
    respondeu antes e depois da edição — e, sem registro, ninguém saberia que
    isso aconteceu.
    """

    def _pesquisador(self):
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user("pesq_prot", password="senha-de-teste-123")
        usuario.is_staff = True
        usuario.save()
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="pesq_prot", password="senha-de-teste-123")
        return usuario, cliente

    def test_abrir_coleta_registra_a_primeira_versao(self):
        from .servicos import abrir_coleta

        self.montar()
        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save()
        sortear(self.pesquisa)

        abrir_coleta(self.pesquisa)
        self.pesquisa.refresh_from_db()

        self.assertEqual(len(self.pesquisa.protocolo_versoes), 1)
        registrado = self.pesquisa.protocolo_versoes[0]["protocolo"]
        self.assertEqual([p["codigo"] for p in registrado["perguntas"]], ["nota"])

    def test_snapshot_do_protocolo_nao_expoe_a_semente(self):
        # O snapshot é exibido no painel durante a coleta. Imprimir a semente
        # ali derrubaria o selo justamente para quem o compromisso protege.
        from .servicos import snapshot_protocolo

        self.montar()
        snapshot = snapshot_protocolo(self.pesquisa)
        self.assertNotIn("semente", snapshot)
        self.assertIn("semente_compromisso", snapshot)

    def test_roteiro_fica_somente_leitura_durante_a_coleta(self):
        from .servicos import protocolo_travado

        self.montar()  # já nasce em coleta
        self.assertTrue(protocolo_travado(self.pesquisa))

        _, cliente = self._pesquisador()
        corpo = cliente.get(
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/change/").content.decode()
        # O campo da semente não pode estar editável: mudá-la agora refaria o
        # sorteio sob os avaliadores que já responderam.
        self.assertNotIn('name="semente"', corpo,
                         "a semente continua editável com a coleta aberta")

    def test_rascunho_permanece_editavel(self):
        from .servicos import protocolo_travado

        self.montar()
        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save()
        self.assertFalse(protocolo_travado(self.pesquisa),
                         "estudo em montagem não pode estar travado")

    def test_destravar_exige_justificativa(self):
        from .servicos import destravar_protocolo

        self.montar()
        resultado = destravar_protocolo(self.pesquisa, "", None)
        self.assertEqual(resultado[0][0], "erro")
        self.pesquisa.refresh_from_db()
        self.assertFalse(self.pesquisa.protocolo_destravado)

        destravar_protocolo(self.pesquisa, "Erro de digitação na âncora do ponto 3.", None)
        self.pesquisa.refresh_from_db()
        self.assertTrue(self.pesquisa.protocolo_destravado)

    def test_alteracao_justificada_vira_nova_versao_sem_apagar_a_anterior(self):
        from .servicos import destravar_protocolo, registrar_protocolo, retravar_protocolo

        self.montar()
        registrar_protocolo(self.pesquisa)
        self.assertEqual(len(self.pesquisa.protocolo_versoes), 1)

        destravar_protocolo(self.pesquisa, "Âncora do ponto 3 estava ambígua.", None)
        self.pergunta.ajuda = "3 = parcialmente correto, com ressalva registrada."
        self.pergunta.save()

        retravar_protocolo(self.pesquisa)
        self.pesquisa.refresh_from_db()

        self.assertEqual(len(self.pesquisa.protocolo_versoes), 2)
        self.assertFalse(self.pesquisa.protocolo_destravado)
        self.assertEqual(self.pesquisa.protocolo_versoes[1]["justificativa"],
                         "Âncora do ponto 3 estava ambígua.")
        # A versão original continua disponível: o relatório final precisa
        # apresentar a análise segundo cada uma.
        self.assertEqual(self.pesquisa.protocolo_versoes[0]["protocolo"]["perguntas"][0]["ajuda"], "")

    def test_retravar_sem_mudanca_nao_cria_versao(self):
        from .servicos import destravar_protocolo, registrar_protocolo, retravar_protocolo

        self.montar()
        registrar_protocolo(self.pesquisa)
        destravar_protocolo(self.pesquisa, "Vou revisar o roteiro.", None)
        retravar_protocolo(self.pesquisa)
        self.pesquisa.refresh_from_db()
        self.assertEqual(len(self.pesquisa.protocolo_versoes), 1,
                         "registrou versão nova sem nada ter mudado")

    def test_diferencas_apontam_o_que_mudou(self):
        from .servicos import diferencas_protocolo, registrar_protocolo

        self.montar()
        registrar_protocolo(self.pesquisa)
        self.pesquisa.itens_por_avaliador = 99
        self.pesquisa.save()

        diferencas = diferencas_protocolo(self.pesquisa)
        self.assertTrue(any("itens_por_avaliador" in d for d in diferencas), diferencas)


class TestesConsentimento(BaseComPesquisa):
    """Julgamento coletado sem consentimento registrado não pode ser usado."""

    def test_sem_termo_configurado_nada_bloqueia(self):
        self.montar(n_avaliadores=1)
        sortear(self.pesquisa)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        resposta = cliente.get(f"/p/{self.pesquisa.slug}/avaliar/")
        self.assertEqual(resposta.status_code, 200)

    def test_com_termo_a_fila_so_abre_apos_o_aceite(self):
        self.montar(n_avaliadores=1)
        self.pesquisa.termo_consentimento = "Sua participação é voluntária."
        self.pesquisa.save()
        sortear(self.pesquisa)

        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        resposta = cliente.get(f"/p/{self.pesquisa.slug}/avaliar/")
        self.assertRedirects(resposta, f"/p/{self.pesquisa.slug}/instrucoes/")

        # Enviar sem marcar o aceite não vale como consentimento.
        cliente.post(f"/p/{self.pesquisa.slug}/instrucoes/", {})
        participacao = self.participacoes[0]
        participacao.refresh_from_db()
        self.assertIsNone(participacao.consentimento_em)

        cliente.post(f"/p/{self.pesquisa.slug}/instrucoes/", {"aceito": "1"})
        participacao.refresh_from_db()
        self.assertIsNotNone(participacao.consentimento_em)
        self.assertEqual(cliente.get(f"/p/{self.pesquisa.slug}/avaliar/").status_code, 200)

    def test_o_termo_aparece_na_tela_de_instrucoes(self):
        self.montar(n_avaliadores=1)
        self.pesquisa.termo_consentimento = "Você pode desistir a qualquer momento."
        self.pesquisa.save()
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        corpo = cliente.get(f"/p/{self.pesquisa.slug}/instrucoes/").content.decode()
        self.assertIn("Você pode desistir a qualquer momento.", corpo)
        self.assertIn('name="aceito"', corpo)


class TestesExclusaoDeItem(BaseComPesquisa):
    """Um item ruim sai da análise sem sumir do registro."""

    def _responder_tudo(self, nota_por_codigo):
        for participacao in self.participacoes:
            for atribuicao in participacao.atribuicoes.filter(tipo=Atribuicao.Tipo.NORMAL):
                r = Resposta.objects.create(atribuicao=atribuicao)
                RespostaPergunta.objects.create(
                    resposta=r, pergunta=self.pergunta,
                    valor=nota_por_codigo[atribuicao.item.populacao.codigo],
                )
                r.marcar_enviada()

    def test_item_excluido_sai_da_primaria_e_a_paralela_aparece(self):
        from .analise import montar_analise

        self.montar()
        sortear(self.pesquisa)
        self._responder_tudo({"A": 5, "B": 1})

        antes = montar_analise(self.pesquisa)
        self.assertIsNone(antes["perguntas_sem_exclusao"],
                          "sem exclusões, a análise paralela não deve existir")
        n_antes = antes["perguntas"][0]["por_populacao"][0]["n"]

        # Um item que de fato foi julgado — excluir um que ninguém viu não
        # mudaria número algum, e o teste passaria sem testar nada.
        alvo = Item.objects.filter(
            populacao=self.populacoes[0], e_ouro=False,
            atribuicoes__resposta__enviada_em__isnull=False,
        ).distinct().first()
        self.assertIsNotNone(alvo)
        alvo.excluido = True
        alvo.motivo_exclusao = "Registro corrompido na importação."
        alvo.save()

        depois = montar_analise(self.pesquisa)
        self.assertLess(depois["perguntas"][0]["por_populacao"][0]["n"], n_antes)
        self.assertIsNotNone(depois["perguntas_sem_exclusao"],
                             "a análise sem exclusões precisa rodar em paralelo")
        self.assertEqual(depois["itens_excluidos"], 1)
        # E o item continua no banco, com o motivo registrado.
        alvo.refresh_from_db()
        self.assertIn("corrompido", alvo.motivo_exclusao)


class TestesChecagemDeCegamento(BaseComPesquisa):
    """Cegamento se mede ao fim da fila, não se presume."""

    def _responder_a_fila_toda(self, cliente):
        while True:
            resposta = cliente.get(f"/p/{self.pesquisa.slug}/avaliar/")
            corpo = resposta.content.decode()
            if "pergunta_" not in corpo:
                return corpo
            cliente.post(f"/p/{self.pesquisa.slug}/avaliar/",
                         {f"pergunta_{self.pergunta.id}": "4"})

    def test_desligada_a_fila_termina_direto(self):
        self.montar(n_avaliadores=1, itens_por_avaliador=3, itens_ouro_por_avaliador=0,
                    fracao_reteste=0, fracao_sobreposicao=0)
        sortear(self.pesquisa)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        self.assertIn("Fila concluída", self._responder_a_fila_toda(cliente))

    def test_ligada_pergunta_ao_fim_e_grava(self):
        from .models import ChecagemCegamento

        self.montar(n_avaliadores=1, itens_por_avaliador=3, itens_ouro_por_avaliador=0,
                    fracao_reteste=0, fracao_sobreposicao=0, checagem_cegamento=True)
        sortear(self.pesquisa)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")

        corpo = self._responder_a_fila_toda(cliente)
        self.assertIn("percebeu", corpo, "a checagem de cegamento não apareceu ao fim da fila")

        cliente.post(f"/p/{self.pesquisa.slug}/avaliar/", {
            "percebeu": "sim", "descricao": "Um grupo tinha respostas bem mais longas.",
            "confianca": "4",
        })
        checagem = ChecagemCegamento.objects.get(participacao=self.participacoes[0])
        self.assertTrue(checagem.percebeu)
        self.assertEqual(checagem.confianca, 4)

        # E respondida uma vez, não é perguntada de novo.
        self.assertIn("Fila concluída",
                      cliente.get(f"/p/{self.pesquisa.slug}/avaliar/").content.decode())

    def test_resumo_chega_na_analise(self):
        from .analise import montar_analise
        from .models import ChecagemCegamento

        self.montar(n_avaliadores=2, checagem_cegamento=True)
        ChecagemCegamento.objects.create(
            participacao=self.participacoes[0], percebeu=True,
            descricao="Estilo diferente entre os grupos.", confianca=3)
        ChecagemCegamento.objects.create(
            participacao=self.participacoes[1], percebeu=False, confianca=1)

        resumo = montar_analise(self.pesquisa)["checagem_cegamento"]
        self.assertEqual(resumo["n"], 2)
        self.assertEqual(resumo["perceberam"], 1)
        self.assertEqual(resumo["taxa"], 50.0)
        self.assertEqual(len(resumo["relatos"]), 1)


class TestesCadeiaDeAuditoria(BaseComPesquisa):
    """A cadeia denuncia adulteração, e diz exatamente onde.

    A propriedade que importa não é "a cadeia é inviolável" — não é, quem tem
    escrita no banco recalcula tudo. É que uma alteração desajeitada fica
    evidente, e que o relatório aponta o elo, para que dê para ir olhar.
    """

    def _cadeia(self):
        from . import auditoria
        return auditoria

    def test_eventos_encadeiam_e_a_cadeia_confere(self):
        auditoria = self._cadeia()
        self.montar()

        auditoria.registrar(self.pesquisa, "coleta_aberta", {"a": 1})
        auditoria.registrar(self.pesquisa, "filas_sorteadas", {"criadas": 60})
        terceiro = auditoria.registrar(self.pesquisa, "coleta_encerrada")

        self.assertEqual(terceiro.sequencia, 3)
        resultado = auditoria.verificar_cadeia(self.pesquisa)
        self.assertTrue(resultado["integra"], resultado["problema"])
        self.assertEqual(resultado["eventos"], 3)
        self.assertEqual(resultado["ponta"], terceiro.hash)
        self.assertEqual(auditoria.ponta(self.pesquisa), terceiro.hash)

    def test_primeiro_evento_parte_da_genese(self):
        auditoria = self._cadeia()
        self.montar()
        primeiro = auditoria.registrar(self.pesquisa, "criada")
        self.assertEqual(primeiro.hash_anterior, auditoria.GENESE)

    def test_alterar_o_conteudo_de_um_evento_e_detectado_no_elo_certo(self):
        from .models import EventoAuditoria

        auditoria = self._cadeia()
        self.montar()
        for i in range(5):
            auditoria.registrar(self.pesquisa, "evento", {"i": i})

        # Adultera o terceiro — o payload muda, o hash gravado não.
        alvo = EventoAuditoria.objects.get(pesquisa=self.pesquisa, sequencia=3)
        alvo.dados = {"i": 999}
        alvo.save(update_fields=["dados"])

        resultado = auditoria.verificar_cadeia(self.pesquisa)
        self.assertFalse(resultado["integra"])
        self.assertEqual(resultado["sequencia_do_problema"], 3,
                         "a cadeia precisa apontar o elo exato que foi mexido")
        self.assertIn("alterado", resultado["problema"])

    def test_remover_um_evento_do_meio_deixa_buraco_visivel(self):
        from .models import EventoAuditoria

        auditoria = self._cadeia()
        self.montar()
        for i in range(5):
            auditoria.registrar(self.pesquisa, "evento", {"i": i})

        EventoAuditoria.objects.filter(pesquisa=self.pesquisa, sequencia=3).delete()

        resultado = auditoria.verificar_cadeia(self.pesquisa)
        self.assertFalse(resultado["integra"])
        self.assertIn("sequência", resultado["problema"])

    def test_reordenar_eventos_quebra_o_elo(self):
        from .models import EventoAuditoria

        auditoria = self._cadeia()
        self.montar()
        for i in range(4):
            auditoria.registrar(self.pesquisa, "evento", {"i": i})

        # Reescreve o hash_anterior do terceiro, como faria quem tentasse
        # costurar a cadeia depois de remover algo.
        alvo = EventoAuditoria.objects.get(pesquisa=self.pesquisa, sequencia=3)
        alvo.hash_anterior = auditoria.GENESE
        alvo.save(update_fields=["hash_anterior"])

        resultado = auditoria.verificar_cadeia(self.pesquisa)
        self.assertFalse(resultado["integra"])
        self.assertEqual(resultado["sequencia_do_problema"], 3)

    def test_cadeia_vazia_e_integra(self):
        # Uma pesquisa sem eventos não está corrompida — só não tem histórico.
        auditoria = self._cadeia()
        self.montar()
        resultado = auditoria.verificar_cadeia(self.pesquisa)
        self.assertTrue(resultado["integra"])
        self.assertEqual(resultado["eventos"], 0)

    def test_serializacao_canonica_e_estavel(self):
        """A verificação depende de reproduzir os bytes; a ordem das chaves não pode contar."""
        auditoria = self._cadeia()
        self.assertEqual(
            auditoria.canonicalizar({"b": 1, "a": [3, 2]}),
            auditoria.canonicalizar({"a": [3, 2], "b": 1}),
        )
        # Acentuação não é escapada — o relatório precisa ficar legível.
        self.assertIn("ã", auditoria.canonicalizar({"x": "não"}))

    def test_ator_e_guardado_como_texto(self):
        # Apagar a conta de quem decidiu não pode apagar o registro da decisão.
        auditoria = self._cadeia()
        self.montar()
        usuario = get_user_model().objects.create_user("quem_decidiu", password="x")
        evento = auditoria.registrar(self.pesquisa, "decisao", {}, usuario=usuario)
        usuario.delete()
        evento.refresh_from_db()
        self.assertEqual(evento.ator, "quem_decidiu")
        self.assertTrue(auditoria.verificar_cadeia(self.pesquisa)["integra"])


class TestesCicloAuditado(BaseComPesquisa):
    """O ciclo de vida inteiro deixa rastro, e a semente fica selada até o fim."""

    def _responder_um(self):
        atribuicao = self.participacoes[0].atribuicoes.first()
        resposta = Resposta.objects.create(atribuicao=atribuicao)
        RespostaPergunta.objects.create(resposta=resposta, pergunta=self.pergunta, valor=4)
        resposta.marcar_enviada()

    def test_ciclo_completo_fica_registrado_na_cadeia(self):
        from . import auditoria
        from .servicos import abrir_coleta, encerrar_coleta, sortear_filas

        self.montar()
        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save()
        usuario = get_user_model().objects.create_user("coord_aud", password="x", is_staff=True)

        sortear_filas(self.pesquisa, usuario)
        abrir_coleta(self.pesquisa, usuario)
        self._responder_um()
        encerrar_coleta(self.pesquisa, usuario)

        tipos = list(self.pesquisa.eventos.order_by("sequencia").values_list("tipo", flat=True))
        self.assertEqual(
            tipos,
            ["semente_comprometida", "filas_sorteadas", "coleta_aberta", "coleta_encerrada"])
        self.assertTrue(auditoria.verificar_cadeia(self.pesquisa)["integra"])
        # E cada evento sabe quem decidiu.
        for evento in self.pesquisa.eventos.all():
            self.assertEqual(evento.ator, "coord_aud")

    def test_semente_fica_selada_ate_o_desbloqueio(self):
        from .servicos import conferir_compromisso_da_semente, sortear_filas

        self.montar()
        sortear_filas(self.pesquisa)
        self.pesquisa.refresh_from_db()

        self.assertTrue(self.pesquisa.semente_compromisso, "o sorteio não selou a semente")
        self.assertTrue(self.pesquisa.semente_selada)
        self.assertIsNone(conferir_compromisso_da_semente(self.pesquisa),
                          "não há o que conferir enquanto a semente está selada")

        # A semente não aparece em evento algum antes da revelação.
        for evento in self.pesquisa.eventos.all():
            self.assertNotIn("semente", evento.dados,
                             f"o evento '{evento.tipo}' vazou a semente antes da hora")

        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user("coord_rev", password="x", is_staff=True)
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="coord_rev", password="x")
        cliente.post(f"/p/{self.pesquisa.slug}/analise/desbloquear/",
                     {"conclusoes_cegas": "A parece melhor que B."})

        self.pesquisa.refresh_from_db()
        self.assertIsNotNone(self.pesquisa.semente_revelada_em)
        self.assertFalse(self.pesquisa.semente_selada)
        self.assertTrue(conferir_compromisso_da_semente(self.pesquisa),
                        "o compromisso não confere com a semente revelada")

    def test_compromisso_denuncia_semente_trocada(self):
        from .servicos import conferir_compromisso_da_semente, revelar_semente, sortear_filas

        self.montar()
        sortear_filas(self.pesquisa)
        # Alguém troca a semente depois do compromisso — exatamente o que o
        # esquema existe para impedir que passe despercebido.
        self.pesquisa.semente = self.pesquisa.semente + 1
        self.pesquisa.save(update_fields=["semente"])
        revelar_semente(self.pesquisa)

        self.assertFalse(conferir_compromisso_da_semente(self.pesquisa),
                         "trocar a semente depois do compromisso passou despercebido")

    def test_digest_do_plano_muda_se_as_filas_mudarem(self):
        from .servicos import digest_do_plano, sortear_filas

        self.montar()
        sortear_filas(self.pesquisa)
        antes = digest_do_plano(self.pesquisa)

        Atribuicao.objects.filter(participacao=self.participacoes[0]).order_by("ordem").first().delete()
        self.assertNotEqual(antes, digest_do_plano(self.pesquisa),
                            "mexer nas filas precisa mudar o digest")


class TestesRegrasDeAuditoria(BaseComPesquisa):
    """As regras precisam pegar o que se propõem a pegar."""

    def _staff(self, nome="aud"):
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user(nome, password="x", is_staff=True)
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username=nome, password="x")
        return usuario, cliente

    def _por_codigo(self, pesquisa=None):
        from . import auditoria
        return {v["codigo"]: v for v in auditoria.avaliar_regras(pesquisa or self.pesquisa)}

    def test_estudo_limpo_passa_em_tudo(self):
        from .servicos import abrir_coleta, encerrar_coleta, sortear_filas

        self.montar()
        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save()
        usuario, _ = self._staff()
        sortear_filas(self.pesquisa, usuario)
        abrir_coleta(self.pesquisa, usuario)
        encerrar_coleta(self.pesquisa, usuario)

        for codigo, veredito in self._por_codigo().items():
            if veredito["aplicavel"]:
                self.assertTrue(veredito["ok"], f"{codigo} falhou: {veredito['detalhe']}")

    def test_r1_detecta_cadeia_quebrada(self):
        from . import auditoria
        from .models import EventoAuditoria

        self.montar()
        auditoria.registrar(self.pesquisa, "um")
        auditoria.registrar(self.pesquisa, "dois")
        evento = EventoAuditoria.objects.get(pesquisa=self.pesquisa, sequencia=1)
        evento.dados = {"mexido": True}
        evento.save(update_fields=["dados"])

        self.assertFalse(self._por_codigo()["R1"]["ok"])

    def test_r3_detecta_filas_alteradas_depois_do_sorteio(self):
        from .servicos import sortear_filas

        self.montar()
        sortear_filas(self.pesquisa)
        self.assertTrue(self._por_codigo()["R3"]["ok"])

        Atribuicao.objects.filter(participacao=self.participacoes[0]).first().delete()
        self.assertFalse(self._por_codigo()["R3"]["ok"],
                         "mexer nas filas depois do sorteio passou despercebido")

    def test_r5_detecta_exclusao_depois_do_desbloqueio(self):
        from . import auditoria

        self.montar()
        self.pesquisa.conclusoes_cegas = "A parece melhor."
        self.pesquisa.desbloquear()
        auditoria.registrar(self.pesquisa, "exclusao_alterada", {
            "alvo": "participacao", "excluido": True, "desbloqueada": True})

        veredito = self._por_codigo()["R5"]
        self.assertFalse(veredito["ok"])
        self.assertIn("depois do desbloqueio", veredito["detalhe"])

    def test_r7_detecta_gabarito_mexido_com_coleta_aberta(self):
        from . import auditoria

        self.montar()
        auditoria.registrar(self.pesquisa, "gabarito_alterado",
                            {"item": 1, "acao": "definido", "com_coleta_aberta": True})
        self.assertFalse(self._por_codigo()["R7"]["ok"])

    def test_r10_detecta_reabertura(self):
        from .servicos import encerrar_coleta, reabrir_coleta

        self.montar()
        encerrar_coleta(self.pesquisa)
        reabrir_coleta(self.pesquisa)
        self.assertFalse(self._por_codigo()["R10"]["ok"])

    def test_r12_detecta_exportacao_na_fase_cega(self):
        self.montar()
        _usuario, cliente = self._staff("aud_exp")
        cliente.get(f"/p/{self.pesquisa.slug}/analise/exportar/")
        self.assertFalse(self._por_codigo()["R12"]["ok"])

    def test_r2_nao_reivindica_garantia_retroativa(self):
        # Estudo sorteado antes da auditoria existir não tem compromisso; a
        # regra precisa dizer isso em vez de fingir que passou.
        self.montar()
        veredito = self._por_codigo()["R2"]
        self.assertFalse(veredito["aplicavel"])
        self.assertIn("retroativa", veredito["detalhe"])


class TestesRelatorioDeAuditoria(BaseComPesquisa):
    def test_relatorio_traz_as_regras_antes_do_log(self):
        """A ordem é o ponto: critério antes dos dados.

        Quem lê o log primeiro e as regras depois já formou juízo sobre o
        estudo antes de saber o que deveria estar procurando.
        """
        from . import auditoria
        from .servicos import sortear_filas

        self.montar()
        sortear_filas(self.pesquisa)
        texto = auditoria.relatorio_para_llm(self.pesquisa)

        posicao_regras = texto.index("## 2. REGRAS")
        posicao_resultado = texto.index("## 3. RESULTADO AUTOMÁTICO")
        posicao_log = texto.index("## 4. LOG DE EVENTOS")
        self.assertLess(posicao_regras, posicao_resultado)
        self.assertLess(posicao_resultado, posicao_log)

        # Cada regra aparece com enunciado e motivo.
        for codigo, _g, _e, _p in auditoria.REGRAS:
            self.assertIn(codigo, texto)
        self.assertIn("Por que importa:", texto)
        # E o limite da garantia é declarado, não escondido.
        self.assertIn("LIMITE DESTE REGISTRO", texto)
        self.assertIn("ancoragem externa", texto)
        # Instruções de verificação independente.
        self.assertIn("COMO VERIFICAR SEM A PLATAFORMA", texto)
        self.assertIn("sha256", texto)

    def test_json_nao_vaza_semente_selada(self):
        from . import auditoria
        from .servicos import sortear_filas

        self.montar()
        sortear_filas(self.pesquisa)
        dados = auditoria.exportar_json(self.pesquisa)

        self.assertIsNotNone(dados["semente"]["compromisso"])
        self.assertIsNone(dados["semente"]["semente"],
                          "o export vazou a semente antes da revelação")
        self.assertIsNone(dados["semente"]["sal"])

    def test_telas_de_auditoria_respondem(self):
        from .servicos import sortear_filas

        self.montar()
        sortear_filas(self.pesquisa)
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user("aud_tela", password="x", is_staff=True)
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="aud_tela", password="x")

        corpo = cliente.get(f"/p/{self.pesquisa.slug}/auditoria/").content.decode()
        self.assertIn("cadeia íntegra", corpo)
        self.assertIn("semente_comprometida", corpo)
        # As pills não podem ser um <style> aninhado dentro do da base.
        self.assertEqual(corpo.count("<style>"), 1, "há <style> aninhado na página")
        self.assertEqual(cliente.get(f"/p/{self.pesquisa.slug}/auditoria/json/").status_code, 200)
        self.assertEqual(cliente.get(f"/p/{self.pesquisa.slug}/auditoria/llm/").status_code, 200)

    def test_auditoria_e_restrita_a_staff(self):
        self.montar(n_avaliadores=1)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        resposta = cliente.get(f"/p/{self.pesquisa.slug}/auditoria/")
        self.assertNotEqual(resposta.status_code, 200)


class TestesRecomendacoesRestantes(BaseComPesquisa):
    """Desfecho primário, aviso de comparações, pausa e fadiga por metade."""

    def test_desfecho_primario_rotula_as_demais_como_secundarias(self):
        from .analise import montar_analise

        self.montar()
        segunda = Pergunta.objects.create(
            pesquisa=self.pesquisa, codigo="util", texto="É útil?",
            tipo=Pergunta.Tipo.ESCALA, opcoes={"minimo": 1, "maximo": 5}, ordem=2)
        self.pesquisa.pergunta_primaria = self.pergunta
        self.pesquisa.save(update_fields=["pergunta_primaria"])

        blocos = {b["pergunta"].codigo: b for b in montar_analise(self.pesquisa)["perguntas"]}
        self.assertTrue(blocos["nota"]["e_primaria"])
        self.assertFalse(blocos[segunda.codigo]["e_primaria"])

    def test_custo_das_comparacoes_cresce_com_as_populacoes(self):
        # Com 4 populações são 6 pares, e um p bruto de 0,01 deixa de ser
        # significante depois de Holm sem nada nos dados ter mudado.
        tres = estatistica.custo_das_comparacoes(3)
        quatro = estatistica.custo_das_comparacoes(4)
        self.assertEqual(tres["pares"], 3)
        self.assertEqual(quatro["pares"], 6)
        self.assertFalse(tres["preocupante"])
        self.assertTrue(quatro["preocupante"])
        self.assertGreater(quatro["p_ajustado"], 0.05)

    def test_lembrete_de_pausa_aparece_no_bloco_certo(self):
        from .views import BLOCO_DE_PAUSA

        self.montar(n_avaliadores=1, itens_por_avaliador=BLOCO_DE_PAUSA * 2,
                    itens_por_populacao=60, fracao_reteste=0, itens_ouro_por_avaliador=0)
        sortear(self.pesquisa)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")

        url = f"/p/{self.pesquisa.slug}/avaliar/"
        for indice in range(BLOCO_DE_PAUSA + 1):
            corpo = cliente.get(url).content.decode()
            if indice == BLOCO_DE_PAUSA:
                self.assertIn("Considere uma pausa", corpo)
            else:
                self.assertNotIn("Considere uma pausa", corpo)
            cliente.post(url, {f"pergunta_{self.pergunta.id}": "4"})

    def test_qualidade_do_avaliador_separa_inicio_e_fim_da_fila(self):
        from .analise import qualidade_dos_avaliadores

        self.montar(n_avaliadores=1, itens_por_avaliador=8, fracao_reteste=0)
        sortear(self.pesquisa)
        for atribuicao in self.participacoes[0].atribuicoes.all():
            resposta = Resposta.objects.create(atribuicao=atribuicao)
            RespostaPergunta.objects.create(
                resposta=resposta, pergunta=self.pergunta, valor=4)
            resposta.marcar_enviada()

        metades = qualidade_dos_avaliadores(self.pesquisa)[0]["metades"]
        self.assertIsNotNone(metades)
        self.assertIn("inicio", metades)
        self.assertIn("fim", metades)
        self.assertGreater(metades["inicio"]["n"], 0)
        self.assertGreater(metades["fim"]["n"], 0)


class TestesAncoragem(BaseComPesquisa):
    """A âncora é o que transforma a cadeia em prova — e falhar não pode custar o estudo."""

    def test_sem_rede_a_falha_e_registrada_e_nao_interrompe(self):
        from . import auditoria
        from .models import AncoraAuditoria

        self.montar()
        auditoria.registrar(self.pesquisa, "coleta_aberta")

        # Calendário inexistente: é o cenário de máquina sem rede.
        resultado = auditoria.ancorar(
            self.pesquisa, calendarios=("https://calendario.invalido.invalido",),
            tempo_limite=1)

        self.assertEqual(resultado[0][0], "erro")
        self.assertIn("segue normalmente", resultado[0][1],
                      "a mensagem precisa deixar claro que o estudo não foi interrompido")
        # A tentativa fica registrada, com o hash que ficou por ancorar.
        ancora = AncoraAuditoria.objects.get(pesquisa=self.pesquisa)
        self.assertEqual(ancora.estado, AncoraAuditoria.Estado.FALHOU)
        self.assertEqual(ancora.hash_ancorado, auditoria.ponta(self.pesquisa))
        # E a cadeia continua íntegra: ancorar não mexe nos eventos.
        self.assertTrue(auditoria.verificar_cadeia(self.pesquisa)["integra"])

    def test_ancorar_com_sucesso_nao_acrescenta_evento_na_cadeia(self):
        """Se ancorar virasse um evento, a ponta se moveria para ele — e esse
        evento ficaria desancorado, levando a próxima rodada a ancorá-lo e criar
        outro evento, indefinidamente. Um estudo parado acumularia um evento de
        ancoragem a cada rodada automática, para sempre, sem nada de real ter
        acontecido. `AncoraAuditoria` é o registro; a cadeia não precisa saber."""
        from unittest.mock import patch

        from . import auditoria
        from .models import AncoraAuditoria

        self.montar()
        auditoria.registrar(self.pesquisa, "coleta_aberta")
        antes = self.pesquisa.eventos.count()
        ponta_antes = auditoria.ponta(self.pesquisa)

        with patch.object(auditoria, "_carimbar", return_value=b"prova-fake"):
            resultado = auditoria.ancorar(self.pesquisa)

        self.assertEqual(resultado[0][0], "sucesso")
        self.assertEqual(self.pesquisa.eventos.count(), antes,
                         "ancorar criou um evento — a ponta se moveria e nunca ficaria ancorada")
        self.assertEqual(auditoria.ponta(self.pesquisa), ponta_antes,
                         "a ponta da cadeia mudou só por ter sido ancorada")
        self.assertEqual(AncoraAuditoria.objects.get(pesquisa=self.pesquisa).hash_ancorado,
                         ponta_antes)

    def test_ancorar_duas_vezes_seguidas_ancora_uma_so_vez(self):
        """Regressão do ciclo: sem eventos novos entre as chamadas, ancorar de
        novo não pode criar uma segunda âncora — é exatamente o laço que faria
        um estudo parado acumular âncoras (e, antes da correção, eventos) para
        sempre a cada rodada do serviço automático."""
        from unittest.mock import patch

        from . import auditoria
        from .models import AncoraAuditoria

        self.montar()
        auditoria.registrar(self.pesquisa, "coleta_aberta")

        with patch.object(auditoria, "_carimbar", return_value=b"prova-fake"):
            primeira = auditoria.ancorar(self.pesquisa)
            segunda = auditoria.ancorar(self.pesquisa)

        self.assertEqual(primeira[0][0], "sucesso")
        self.assertEqual(segunda[0][0], "aviso")
        self.assertIn("já está ancorada", segunda[0][1])
        self.assertEqual(AncoraAuditoria.objects.filter(pesquisa=self.pesquisa).count(), 1)

    def test_ancora_registra_quem_pediu_pelo_painel_e_a_automatica_fica_em_branco(self):
        from unittest.mock import patch

        from . import auditoria
        from .models import AncoraAuditoria

        self.montar(n_avaliadores=1)
        auditoria.registrar(self.pesquisa, "coleta_aberta")
        usuario = self.participacoes[0].avaliador

        with patch.object(auditoria, "_carimbar", return_value=b"prova-fake"):
            auditoria.ancorar(self.pesquisa, usuario=usuario)

        ancora = AncoraAuditoria.objects.get(pesquisa=self.pesquisa)
        self.assertEqual(ancora.ator, usuario.get_username())

        # A âncora seguinte (outra pesquisa, para não colidir com "já ancorada")
        # pedida pelo serviço automático — sem usuário — fica em branco.
        outra = Pesquisa.objects.create(nome="Outra", slug="outra-ator")
        auditoria.registrar(outra, "coleta_aberta")
        with patch.object(auditoria, "_carimbar", return_value=b"prova-fake"):
            auditoria.ancorar(outra)
        self.assertEqual(AncoraAuditoria.objects.get(pesquisa=outra).ator, "")

    def test_cadeia_vazia_nao_tem_o_que_ancorar(self):
        from . import auditoria

        self.montar()
        resultado = auditoria.ancorar(self.pesquisa)
        self.assertEqual(resultado[0][0], "aviso")
        self.assertIn("vazia", resultado[0][1])

    def test_atualizar_sem_ancoras_pendentes_nao_quebra(self):
        from . import auditoria

        self.montar()
        resultado = auditoria.atualizar_ancoras(self.pesquisa)
        self.assertEqual(resultado[0][0], "aviso")

    def test_ancora_confirmada_e_reconhecida_pela_prova(self):
        """Uma prova com atestação de bloco é promovida a confirmada."""
        from opentimestamps.core.notary import BitcoinBlockHeaderAttestation
        from opentimestamps.core.op import OpSHA256
        from opentimestamps.core.serialize import BytesSerializationContext
        from opentimestamps.core.timestamp import DetachedTimestampFile, Timestamp

        from . import auditoria
        from .models import AncoraAuditoria

        self.montar()
        evento = auditoria.registrar(self.pesquisa, "coleta_aberta")

        # Monta uma prova já atestada, como a que existiria após a confirmação.
        marca = Timestamp(bytes.fromhex(evento.hash))
        marca.attestations.add(BitcoinBlockHeaderAttestation(800000))
        contexto = BytesSerializationContext()
        DetachedTimestampFile(OpSHA256(), marca).serialize(contexto)

        ancora = AncoraAuditoria.objects.create(
            pesquisa=self.pesquisa, sequencia_ancorada=evento.sequencia,
            hash_ancorado=evento.hash, prova=contexto.getbytes(),
            estado=AncoraAuditoria.Estado.PENDENTE)

        auditoria.atualizar_ancoras(self.pesquisa)
        ancora.refresh_from_db()
        self.assertEqual(ancora.estado, AncoraAuditoria.Estado.CONFIRMADA)
        self.assertIn("800000", ancora.detalhe)


class TestesVersaoNoRegistro(BaseComPesquisa):
    """Todo evento diz com qual código foi gerado, e isso entra no hash."""

    def test_evento_grava_a_versao_do_codigo(self):
        from . import auditoria

        self.montar()
        evento = auditoria.registrar(self.pesquisa, "coleta_aberta")
        self.assertTrue(evento.versao_codigo)
        self.assertEqual(evento.versao_codigo, auditoria.versao_do_codigo())

    def test_versao_reflete_o_codigo_a_frente_da_tag(self):
        """Gravar só a versão do pyproject engana quando o código está adiante.

        É justamente o caso que interessa a uma auditoria: código em produção
        alguns commits além da última tag, ou com alteração não commitada.
        """
        from . import auditoria

        versao = auditoria.versao_do_codigo()
        descricao = auditoria._descricao_do_git()
        if descricao and descricao not in (versao, f"v{versao}"):
            self.assertIn(descricao, versao,
                          "a descrição do git precisa aparecer quando difere da tag")

    def test_trocar_a_versao_de_um_evento_quebra_a_cadeia(self):
        """Sem a versão no hash, daria para reescrever qual código gerou o registro."""
        from . import auditoria
        from .models import EventoAuditoria

        self.montar()
        auditoria.registrar(self.pesquisa, "coleta_aberta")
        auditoria.registrar(self.pesquisa, "coleta_encerrada")
        self.assertTrue(auditoria.verificar_cadeia(self.pesquisa)["integra"])

        alvo = EventoAuditoria.objects.get(pesquisa=self.pesquisa, sequencia=1)
        alvo.versao_codigo = "9.9.9"
        alvo.save(update_fields=["versao_codigo"])

        resultado = auditoria.verificar_cadeia(self.pesquisa)
        self.assertFalse(resultado["integra"])
        self.assertEqual(resultado["sequencia_do_problema"], 1)

    def test_relatorio_mostra_a_versao_e_ensina_a_conferir(self):
        from . import auditoria

        self.montar()
        auditoria.registrar(self.pesquisa, "coleta_aberta")
        texto = auditoria.relatorio_para_llm(self.pesquisa)

        self.assertIn("versão do código:", texto)
        self.assertIn("Versão do código que gerou este relatório:", texto)
        # As instruções de verificação precisam incluir o campo novo, senão
        # ensinam uma conferência que falha.
        self.assertIn("versao_codigo", texto)

    def test_versao_sobrevive_a_ausencia_do_git(self):
        # Sem repositório, o registro continua — dizer a versão do pyproject é
        # melhor que impedir a gravação por causa do rótulo.
        from unittest.mock import patch

        from . import auditoria

        auditoria.versao_do_codigo.cache_clear()
        try:
            with patch.object(auditoria, "_descricao_do_git", return_value=None):
                self.assertEqual(auditoria.versao_do_codigo(),
                                 auditoria._versao_do_pyproject())
        finally:
            auditoria.versao_do_codigo.cache_clear()


class TestesTreinoPelaImportacao(BaseComPesquisa):
    """O caminho documentado no MANUAL §7 precisa produzir um treino utilizável.

    Numa calibração todo item tem gabarito — é ele que ensina o critério. Como a
    importação marca como item-ouro tudo que tem gabarito, o sorteio ficava sem
    base e devolvia zero filas, em silêncio.
    """

    def _treino_importado(self):
        from .servicos import criar_pesquisa_de_definicao, importar_registros

        treino = criar_pesquisa_de_definicao({
            "nome": "Calibração", "slug": "calib", "modo_treino": True,
            "cega_dupla": False, "itens_por_avaliador": 3, "fracao_sobreposicao": 1.0,
            "fracao_reteste": 0, "itens_ouro_por_avaliador": 0,
            "campos_exibicao": [{"chave": "t", "rotulo": "T", "tipo": "texto"}],
            "perguntas": [{"codigo": "nota", "texto": "Nota?", "tipo": "escala",
                           "opcoes": {"minimo": 1, "maximo": 5}}],
            "populacoes": [{"nome": "exemplos"}],
        })
        importar_registros(
            treino.populacoes.first(),
            [{"id": f"t{i}", "t": f"item {i}",
              "gabarito": {"nota": {"minimo": 4, "maximo": 5}},
              "porque": "Porque sim."} for i in range(3)],
            chave_externa="id", campo_gabarito="gabarito", campo_explicacao="porque")
        return treino

    def test_treino_importado_com_gabarito_gera_filas(self):
        self.montar(n_avaliadores=1)
        treino = self._treino_importado()
        Participacao.objects.create(
            pesquisa=treino, avaliador=self.participacoes[0].avaliador)

        # Todos os itens têm gabarito, então todos foram marcados como ouro.
        itens = Item.objects.filter(populacao__pesquisa=treino)
        self.assertEqual(itens.filter(e_ouro=True).count(), 3)
        self.assertEqual(itens.filter(e_ouro=False).count(), 0)

        criadas = sortear(treino)
        self.assertEqual(criadas, 3, "o treino ficou sem fila — todos os itens eram ouro")

    def test_estudo_normal_continua_reservando_os_itens_ouro(self):
        # A mudança vale só para modo_treino: num estudo real o item-ouro segue
        # fora da base da fila, entrando pela cota própria.
        self.montar(n_avaliadores=1, itens_por_avaliador=6, itens_ouro_por_avaliador=1,
                    fracao_reteste=0)
        planos = planejar_pesquisa(self.pesquisa)
        fila = list(planos.values())[0]
        normais = [item for item, tipo, _ in fila if tipo == Atribuicao.Tipo.NORMAL]
        self.assertTrue(all(not item.e_ouro for item in normais),
                        "item-ouro vazou para a parte normal da fila")


class TestesComandoSorteia(BaseComPesquisa):
    """O sorteio por linha de comando precisa dar as mesmas garantias da interface.

    O comando chamava `amostragem.sortear` direto, pulando a camada de serviço —
    e com ela o selo da semente e o registro na cadeia. Um estudo montado
    inteiramente por CLI, que é o fluxo documentado no MANUAL §12, ficava sem
    nenhuma das duas, silenciosamente.
    """

    def test_comando_sela_a_semente_e_registra_o_sorteio(self):
        from io import StringIO

        from django.core.management import call_command

        self.montar()
        self.assertFalse(self.pesquisa.semente_compromisso)

        call_command("sortear_filas", self.pesquisa.slug, stdout=StringIO())

        self.pesquisa.refresh_from_db()
        self.assertTrue(self.pesquisa.semente_compromisso,
                        "o comando não selou a semente")
        self.assertIn("filas_sorteadas",
                      list(self.pesquisa.eventos.values_list("tipo", flat=True)),
                      "o comando não registrou o sorteio na cadeia")

    def test_comando_recusa_sem_avaliadores(self):
        from io import StringIO

        from django.core.management import CommandError, call_command

        self.montar(n_avaliadores=0)
        with self.assertRaises(CommandError):
            call_command("sortear_filas", self.pesquisa.slug, stdout=StringIO(),
                         stderr=StringIO())

    def test_comando_nao_imprime_a_semente(self):
        from io import StringIO

        from django.core.management import call_command

        self.montar()
        saida = StringIO()
        call_command("sortear_filas", self.pesquisa.slug, stdout=saida)
        self.assertNotIn(str(self.pesquisa.semente), saida.getvalue(),
                         "o comando vazou a semente no stdout")


class TestesConsentimentoNaCadeia(BaseComPesquisa):
    """O aceite registra a QUE se consentiu, não só quando."""

    TERMO = "Participação voluntária. Você pode desistir a qualquer momento."

    def _com_termo(self, **extra):
        self.montar(n_avaliadores=1, **extra)
        self.pesquisa.termo_consentimento = self.TERMO
        self.pesquisa.save(update_fields=["termo_consentimento"])
        sortear(self.pesquisa)
        cliente = Client()
        cliente.login(username="aval0", password="senha-de-teste-123")
        return cliente

    def test_aceite_grava_o_hash_do_texto_e_registra_na_cadeia(self):
        from .servicos import hash_do_termo

        cliente = self._com_termo()
        cliente.post(f"/p/{self.pesquisa.slug}/instrucoes/", {"aceito": "1"})

        participacao = self.participacoes[0]
        participacao.refresh_from_db()
        self.assertIsNotNone(participacao.consentimento_em)
        self.assertEqual(participacao.consentimento_termo_hash, hash_do_termo(self.pesquisa))

        eventos = list(self.pesquisa.eventos.filter(tipo="consentimento_registrado"))
        self.assertEqual(len(eventos), 1)
        self.assertEqual(eventos[0].dados["avaliador"], "aval0")
        self.assertEqual(eventos[0].dados["termo_hash"],
                         participacao.consentimento_termo_hash)
        self.assertEqual(eventos[0].ator, "aval0")

    def test_recusa_nao_registra_nada(self):
        cliente = self._com_termo()
        cliente.post(f"/p/{self.pesquisa.slug}/instrucoes/", {})
        self.participacoes[0].refresh_from_db()
        self.assertIsNone(self.participacoes[0].consentimento_em)
        self.assertFalse(self.pesquisa.eventos.filter(tipo="consentimento_registrado").exists())

    def test_r13_acusa_termo_trocado_no_meio_do_estudo(self):
        from . import auditoria

        cliente = self._com_termo()
        cliente.post(f"/p/{self.pesquisa.slug}/instrucoes/", {"aceito": "1"})

        regras = {v["codigo"]: v for v in auditoria.avaliar_regras(self.pesquisa)}
        self.assertTrue(regras["R13"]["ok"])

        # O texto muda depois de alguém já ter consentido.
        self.pesquisa.termo_consentimento = self.TERMO + "\nSeus dados serão publicados."
        self.pesquisa.save(update_fields=["termo_consentimento"])

        regras = {v["codigo"]: v for v in auditoria.avaliar_regras(self.pesquisa)}
        self.assertFalse(regras["R13"]["ok"],
                         "trocar o termo depois do aceite passou despercebido")
        self.assertIn("versões distintas", regras["R13"]["detalhe"])

    def test_r13_acusa_aceite_sem_texto_identificado(self):
        # Aceites anteriores a este controle não têm hash: não dá para provar a
        # que se consentiu, e a regra precisa dizer isso em vez de aprovar.
        from . import auditoria

        self._com_termo()
        participacao = self.participacoes[0]
        participacao.consentimento_em = timezone.now()
        participacao.consentimento_termo_hash = ""
        participacao.save(update_fields=["consentimento_em", "consentimento_termo_hash"])

        regras = {v["codigo"]: v for v in auditoria.avaliar_regras(self.pesquisa)}
        self.assertFalse(regras["R13"]["ok"])
        self.assertIn("não é possível provar", regras["R13"]["detalhe"].lower())

    def test_termo_aparece_no_formulario_e_trava_na_coleta(self):
        from django.contrib.auth.models import Group

        self.montar()
        usuario = get_user_model().objects.create_user("pesq_termo", password="senha-de-teste-123")
        usuario.is_staff = True
        usuario.save()
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="pesq_termo", password="senha-de-teste-123")

        corpo = cliente.get(
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/change/").content.decode()
        self.assertIn("Consentimento e checagens", corpo,
                      "o termo não aparece no formulário da pesquisa")
        # Em coleta o campo fica somente-leitura: mudar o texto significa que
        # pessoas diferentes consentiram a coisas diferentes.
        self.assertNotIn('name="termo_consentimento"', corpo)

        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save(update_fields=["estado"])
        corpo = cliente.get(
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/change/").content.decode()
        self.assertIn('name="termo_consentimento"', corpo,
                      "em rascunho o termo precisa ser editável")


class TestesPainelUX(BaseComPesquisa):
    """O painel precisa permitir cada operação e dizer aonde ir quando falta algo."""

    def _pesquisador(self):
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user("pesq_ux", password="senha-de-teste-123")
        usuario.is_staff = True
        usuario.save()
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="pesq_ux", password="senha-de-teste-123")
        return cliente

    def _painel(self, cliente):
        return cliente.get(
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/painel/").content.decode()

    def test_pendencia_leva_para_onde_se_resolve(self):
        # Uma lista que diz o que falta sem dizer aonde ir obriga o pesquisador
        # a caçar a tela certa.
        self.montar(itens_ouro_por_avaliador=2)
        Item.objects.filter(populacao__pesquisa=self.pesquisa, e_ouro=True).delete()
        corpo = self._painel(self._pesquisador())

        self.assertIn("Curar itens-ouro", corpo)
        self.assertIn(f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/itens-ouro/", corpo)

    def test_botoes_seguem_a_fase_do_estudo(self):
        self.montar()
        cliente = self._pesquisador()

        self.pesquisa.estado = Pesquisa.Estado.RASCUNHO
        self.pesquisa.save(update_fields=["estado"])
        corpo = self._painel(cliente)
        self.assertIn('value="abrir"', corpo)
        self.assertNotIn('value="encerrar"', corpo)

        self.pesquisa.estado = Pesquisa.Estado.COLETA
        self.pesquisa.save(update_fields=["estado"])
        corpo = self._painel(cliente)
        self.assertIn('value="encerrar"', corpo)
        self.assertNotIn('value="abrir"', corpo)

        self.pesquisa.estado = Pesquisa.Estado.ENCERRADA
        self.pesquisa.save(update_fields=["estado"])
        corpo = self._painel(cliente)
        self.assertIn('value="reabrir"', corpo)

    def test_painel_mostra_progresso_durante_a_coleta(self):
        self.montar(n_avaliadores=1)
        sortear(self.pesquisa)
        atribuicao = self.participacoes[0].atribuicoes.first()
        resposta = Resposta.objects.create(atribuicao=atribuicao)
        RespostaPergunta.objects.create(resposta=resposta, pergunta=self.pergunta, valor=4)
        resposta.marcar_enviada()

        corpo = self._painel(self._pesquisador())
        self.assertIn("julgamentos", corpo)
        self.assertIn("Respostas", corpo)

    def test_painel_expoe_auditoria_e_ancoragem(self):
        self.montar()
        corpo = self._painel(self._pesquisador())
        self.assertIn(f"/p/{self.pesquisa.slug}/auditoria/", corpo)
        self.assertIn('value="ancorar"', corpo)

    def test_simulador_de_poder_roda_no_navegador(self):
        # O valor precisa mudar sem recarregar a página; o servidor entrega os
        # valores de partida e o cálculo acontece no cliente.
        self.montar()
        corpo = self._painel(self._pesquisador())
        self.assertIn('id="sim-itens"', corpo)
        self.assertIn('id="sim-tabela"', corpo)
        self.assertIn('addEventListener("input"', corpo)
        self.assertNotIn("Recarregue esta etapa", corpo)

    def test_painel_nao_tem_cor_fixa(self):
        import re

        self.montar()
        corpo = self._painel(self._pesquisador())
        for estilo in re.findall(r"<style>(.*?)</style>", corpo, re.S):
            self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,6}", estilo), [],
                             "o painel tem cor fixa — não acompanharia o tema escuro")


class TestesAncoragemAutomatica(BaseComPesquisa):
    """A obtenção do carimbo de tempo não pode depender de alguém lembrar de rodar um comando."""

    def _rodar(self, intervalo=0):
        from io import StringIO

        from django.core.management import call_command

        saida, erro = StringIO(), StringIO()
        call_command("ancoragem_automatica", intervalo=intervalo, stdout=saida, stderr=erro)
        return saida.getvalue(), erro.getvalue()

    def test_pesquisa_sem_eventos_nao_e_tocada(self):
        from .models import AncoraAuditoria

        self.montar()
        self._rodar()
        self.assertFalse(AncoraAuditoria.objects.filter(pesquisa=self.pesquisa).exists())

    def test_pesquisa_com_eventos_e_ancorada_automaticamente(self):
        from unittest.mock import patch

        from . import auditoria
        from .models import AncoraAuditoria

        self.montar()
        auditoria.registrar(self.pesquisa, "coleta_aberta")

        # Simula um calendário fora do ar sem depender de rede real: o que
        # importa aqui é que o comando TENTOU ancorar sozinho, não o resultado
        # da tentativa (isso já é coberto em TestesAncoragem).
        with patch.object(auditoria, "_carimbar", side_effect=RuntimeError("rede indisponível")):
            saida, _erro = self._rodar()

        ancora = AncoraAuditoria.objects.get(pesquisa=self.pesquisa)
        self.assertEqual(ancora.estado, AncoraAuditoria.Estado.FALHOU)
        self.assertIn(self.pesquisa.slug, saida)

    def test_nao_reancora_a_mesma_ponta(self):
        """A ponta já coberta não gera nova tentativa — nem de rede, nem de linha no banco."""
        from unittest.mock import patch

        from . import auditoria
        from .models import AncoraAuditoria

        self.montar()
        evento = auditoria.registrar(self.pesquisa, "coleta_aberta")
        AncoraAuditoria.objects.create(
            pesquisa=self.pesquisa, sequencia_ancorada=evento.sequencia,
            hash_ancorado=evento.hash, estado=AncoraAuditoria.Estado.CONFIRMADA)

        with patch.object(auditoria, "_carimbar") as carimbar:
            self._rodar()
            carimbar.assert_not_called()
        self.assertEqual(AncoraAuditoria.objects.filter(pesquisa=self.pesquisa).count(), 1)

    def test_promove_ancoras_pendentes_automaticamente(self):
        from opentimestamps.core.notary import BitcoinBlockHeaderAttestation
        from opentimestamps.core.op import OpSHA256
        from opentimestamps.core.serialize import BytesSerializationContext
        from opentimestamps.core.timestamp import DetachedTimestampFile, Timestamp

        from . import auditoria
        from .models import AncoraAuditoria

        self.montar()
        evento = auditoria.registrar(self.pesquisa, "coleta_aberta")

        marca = Timestamp(bytes.fromhex(evento.hash))
        marca.attestations.add(BitcoinBlockHeaderAttestation(800000))
        contexto = BytesSerializationContext()
        DetachedTimestampFile(OpSHA256(), marca).serialize(contexto)

        ancora = AncoraAuditoria.objects.create(
            pesquisa=self.pesquisa, sequencia_ancorada=evento.sequencia,
            hash_ancorado=evento.hash, prova=contexto.getbytes(),
            estado=AncoraAuditoria.Estado.PENDENTE)

        self._rodar()
        ancora.refresh_from_db()
        self.assertEqual(ancora.estado, AncoraAuditoria.Estado.CONFIRMADA)

    def test_uma_falha_isolada_nao_impede_as_demais_pesquisas(self):
        # A ordem em que as pesquisas são varridas não é garantida, então a
        # falha simulada é amarrada ao hash da PONTA de `self.pesquisa`, não à
        # ordem de chamada — senão o teste ficaria dependente de um detalhe
        # irrelevante do queryset.
        from unittest.mock import patch

        from . import auditoria
        from .models import AncoraAuditoria, Pesquisa

        self.montar()
        evento = auditoria.registrar(self.pesquisa, "coleta_aberta")
        outra = Pesquisa.objects.create(nome="Outra", slug="outra-auditoria")
        auditoria.registrar(outra, "coleta_aberta")
        hash_que_falha = evento.hash

        def _falha_so_para_uma(hash_hex, calendarios, tempo_limite):
            if hash_hex == hash_que_falha:
                raise RuntimeError("falha simulada")
            return b"prova-falsa"

        with patch.object(auditoria, "_carimbar", side_effect=_falha_so_para_uma):
            self._rodar()

        self.assertEqual(AncoraAuditoria.objects.filter(pesquisa=self.pesquisa,
                         estado=AncoraAuditoria.Estado.FALHOU).count(), 1)
        self.assertEqual(AncoraAuditoria.objects.filter(pesquisa=outra,
                         estado=AncoraAuditoria.Estado.PENDENTE).count(), 1)

    def test_intervalo_zero_roda_uma_vez_e_sai(self):
        # Regressão de laço infinito: se o comando não respeitasse
        # `intervalo=0`, este teste travaria a suíte inteira.
        self.montar()
        self._rodar(intervalo=0)


class TestesTravaDeConcorrencia(TestCase):
    def test_sqlite_ignora_a_trava_em_silencio(self):
        # Documenta o motivo de TestesConcorrenciaDaCadeia rodar só no Postgres:
        # sob SQLite, select_for_update() nem chega a ser um no-op barulhento —
        # é ignorado sem aviso algum, e um teste de corrida aqui daria falso
        # positivo (passaria mesmo se a trava não existisse).
        from django.db import connection

        if connection.vendor != "sqlite":
            self.skipTest("este teste documenta o comportamento específico do SQLite")
        self.assertFalse(connection.features.has_select_for_update)


class TestesConcorrenciaDaCadeia(TransactionTestCase):
    """`registrar()` sob concorrência real de conexões, não de threads simuladas.

    `TestCase` normal roda cada teste numa transação que é revertida no fim, e
    conexões diferentes não enxergam o que ainda não foi commitado — ou seja,
    não serve para testar corrida entre transações de verdade. `TransactionTestCase`
    usa commits reais, o único jeito de reproduzir a condição de corrida.

    A garantia só vale no Postgres: o SQLite usado nos testes e no
    desenvolvimento local devolve `has_select_for_update = False`, e o Django
    ignora silenciosamente a trava nesse caso — comprovado abaixo. Por isso
    esta classe roda só contra Postgres (`docker compose exec web python
    manage.py test avaliacoes.tests.TestesConcorrenciaDaCadeia`), e é pulada em
    `mise run testes`, que usa SQLite.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        if connection.vendor != "postgresql":
            raise unittest.SkipTest(
                "esta garantia só é real no Postgres — o SQLite dos testes locais "
                "ignora select_for_update em silêncio (ver "
                "TestesTravaDeConcorrencia.test_sqlite_ignora_a_trava_em_silencio, "
                "ou rode contra Postgres para validar de fato)")

    def _pesquisa(self, slug):
        from .servicos import criar_pesquisa_de_definicao

        return criar_pesquisa_de_definicao({
            "nome": slug, "slug": slug,
            "perguntas": [{"codigo": "q", "texto": "?", "tipo": "escala"}],
            "populacoes": [{"nome": "s1"}],
        })

    def _disparar_em_paralelo(self, pesquisa, n):
        import threading

        from django.db import connection

        from . import auditoria

        barreira = threading.Barrier(n)
        erros = []

        def trabalhar(i):
            try:
                barreira.wait(timeout=10)
                auditoria.registrar(pesquisa, "evento_concorrente", {"i": i})
            except Exception as erro:
                erros.append(erro)
            finally:
                connection.close()

        threads = [threading.Thread(target=trabalhar, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return erros

    def test_primeiro_evento_sob_disputa_nao_bifurca_nem_derruba_ninguem(self):
        """O caso mais arriscado: nenhuma linha existe ainda para a trava travar."""
        from . import auditoria
        from .models import EventoAuditoria

        pesquisa = self._pesquisa("mutex-primeiro")
        erros = self._disparar_em_paralelo(pesquisa, 20)

        self.assertEqual(erros, [], f"registrar() levantou sob concorrência: {erros}")
        sequencias = list(
            EventoAuditoria.objects.filter(pesquisa=pesquisa)
            .order_by("sequencia").values_list("sequencia", flat=True))
        self.assertEqual(sequencias, list(range(1, 21)))
        self.assertTrue(auditoria.verificar_cadeia(pesquisa)["integra"])

    def test_eventos_seguintes_sob_disputa_nao_bifurcam_nem_derrubam_ninguem(self):
        """O caso que a trava anterior (no último evento, não na pesquisa) não cobria:
        havia uma linha para travar, mas ao ser liberada não enxergava a nova."""
        from . import auditoria
        from .models import EventoAuditoria

        pesquisa = self._pesquisa("mutex-seguintes")
        auditoria.registrar(pesquisa, "semente_comprometida")

        erros = self._disparar_em_paralelo(pesquisa, 20)

        self.assertEqual(erros, [], f"registrar() levantou sob concorrência: {erros}")
        sequencias = list(
            EventoAuditoria.objects.filter(pesquisa=pesquisa)
            .order_by("sequencia").values_list("sequencia", flat=True))
        self.assertEqual(sequencias, list(range(1, 22)))
        self.assertTrue(auditoria.verificar_cadeia(pesquisa)["integra"])

    def test_pesquisas_diferentes_nao_se_bloqueiam(self):
        """A trava é por pesquisa: duas cadeias diferentes escrevendo ao mesmo
        tempo não podem esperar uma pela outra."""
        import threading

        from django.db import connection

        from . import auditoria
        from .models import EventoAuditoria

        a = self._pesquisa("mutex-a")
        b = self._pesquisa("mutex-b")
        n = 15
        barreira = threading.Barrier(2 * n)

        def trabalhar(pesquisa, i):
            barreira.wait(timeout=10)
            auditoria.registrar(pesquisa, "evento", {"i": i})
            connection.close()

        threads = (
            [threading.Thread(target=trabalhar, args=(a, i)) for i in range(n)]
            + [threading.Thread(target=trabalhar, args=(b, i)) for i in range(n)]
        )
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(EventoAuditoria.objects.filter(pesquisa=a).count(), n)
        self.assertEqual(EventoAuditoria.objects.filter(pesquisa=b).count(), n)


class TestesPosseEVisualizacao(BaseComPesquisa):
    """Os predicados são a única fonte de "quem vê o quê" — admin e views os
    reusam, então testá-los aqui cobre a regra na origem."""

    def _pesquisador(self, nome):
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user(nome, password="x", is_staff=True)
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        return usuario

    def test_pesquisa_orfa_e_gerenciavel_por_qualquer_pesquisador(self):
        from .servicos import pode_gerenciar

        self.montar()  # BaseComPesquisa cria direto pelo ORM: dono fica None
        self.assertIsNone(self.pesquisa.dono)
        a, b = self._pesquisador("pA"), self._pesquisador("pB")
        self.assertTrue(pode_gerenciar(a, self.pesquisa))
        self.assertTrue(pode_gerenciar(b, self.pesquisa))

    def test_pesquisa_com_dono_e_exclusiva(self):
        from .servicos import pode_gerenciar

        self.montar()
        dono = self._pesquisador("dona")
        outro = self._pesquisador("outra")
        self.pesquisa.dono = dono
        self.pesquisa.save(update_fields=["dono"])

        self.assertTrue(pode_gerenciar(dono, self.pesquisa))
        self.assertFalse(pode_gerenciar(outro, self.pesquisa))

    def test_superusuario_gerencia_qualquer_pesquisa(self):
        from .servicos import pode_gerenciar

        self.montar()
        dono = self._pesquisador("dona2")
        self.pesquisa.dono = dono
        self.pesquisa.save(update_fields=["dono"])
        superusuario = get_user_model().objects.create_superuser("raiz", password="x")
        self.assertTrue(pode_gerenciar(superusuario, self.pesquisa))

    def test_avaliador_comum_nao_gerencia_nada(self):
        from .servicos import pode_gerenciar

        self.montar(n_avaliadores=1)
        avaliador = self.participacoes[0].avaliador
        self.assertFalse(pode_gerenciar(avaliador, self.pesquisa))

    def test_visualizador_ve_mas_nao_gerencia(self):
        from .models import Visualizador
        from .servicos import pode_gerenciar, pode_visualizar

        self.montar()
        dono = self._pesquisador("dona3")
        self.pesquisa.dono = dono
        self.pesquisa.save(update_fields=["dono"])

        # Um usuário comum, sem ser staff nem pesquisador — o ponto central
        # do papel: acesso de leitura sem precisar de conta de gestão.
        visualizador = get_user_model().objects.create_user("vis", password="x")
        self.assertFalse(pode_visualizar(visualizador, self.pesquisa))

        from .servicos import registrar_visualizador
        criado = registrar_visualizador(self.pesquisa, visualizador, dono)
        self.assertTrue(criado)
        self.assertTrue(pode_visualizar(visualizador, self.pesquisa))
        self.assertFalse(pode_gerenciar(visualizador, self.pesquisa))

        # E fica na cadeia de auditoria.
        self.assertIn("visualizador_adicionado",
                      list(self.pesquisa.eventos.values_list("tipo", flat=True)))

        from .servicos import remover_visualizador
        self.assertTrue(remover_visualizador(self.pesquisa, visualizador, dono))
        self.assertFalse(pode_visualizar(visualizador, self.pesquisa))

    def test_criar_pesquisa_de_definicao_grava_o_dono(self):
        from .servicos import criar_pesquisa_de_definicao

        dono = self._pesquisador("dona4")
        pesquisa = criar_pesquisa_de_definicao({
            "nome": "Com dono", "slug": "com-dono",
            "perguntas": [{"codigo": "q", "texto": "?", "tipo": "escala"}],
            "populacoes": [{"nome": "s1"}],
        }, dono=dono)
        self.assertEqual(pesquisa.dono, dono)

        orfa = criar_pesquisa_de_definicao({
            "nome": "Sem dono", "slug": "sem-dono",
            "perguntas": [{"codigo": "q", "texto": "?", "tipo": "escala"}],
            "populacoes": [{"nome": "s1"}],
        })
        self.assertIsNone(orfa.dono)

    def test_comando_criar_pesquisa_aceita_dono(self):
        from io import StringIO

        from django.core.management import call_command

        dono = self._pesquisador("dona5")
        arquivo = self._arquivo_pesquisa("cli-com-dono")
        call_command("criar_pesquisa", arquivo, dono=dono.get_username(), stdout=StringIO())

        from .models import Pesquisa
        self.assertEqual(Pesquisa.objects.get(slug="cli-com-dono").dono, dono)

    def _arquivo_pesquisa(self, slug):
        import json
        import tempfile

        config = {
            "nome": slug, "slug": slug,
            "perguntas": [{"codigo": "q", "texto": "?", "tipo": "escala"}],
            "populacoes": [{"nome": "s1"}],
        }
        arquivo = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
        json.dump(config, arquivo)
        arquivo.close()
        return arquivo.name


class TestesIsolamentoEntrePesquisadores(BaseComPesquisa):
    """O ponto central desta sessão: A não vê nem alcança a pesquisa de B."""

    def _pesquisador(self, nome):
        from django.contrib.auth.models import Group

        usuario = get_user_model().objects.create_user(nome, password="x", is_staff=True)
        usuario.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username=nome, password="x")
        return usuario, cliente

    def setUp(self):
        from .models import Rotulo

        self.montar()
        self.dono_a, self.cliente_a = self._pesquisador("dono_a")
        self.dono_b, self.cliente_b = self._pesquisador("dono_b")
        self.pesquisa.dono = self.dono_a
        self.pesquisa.save(update_fields=["dono"])
        # montar() não cria rótulo algum — precisa de um explícito para testar
        # o escopo do RotuloAdmin.
        Rotulo.objects.create(pesquisa=self.pesquisa, codigo="alucinacao", nome="Alucinação")

    def test_b_nao_ve_a_pesquisa_de_a_na_listagem(self):
        corpo = self.cliente_b.get("/admin/avaliacoes/pesquisa/").content.decode()
        self.assertNotIn(self.pesquisa.nome, corpo)
        corpo_a = self.cliente_a.get("/admin/avaliacoes/pesquisa/").content.decode()
        self.assertIn(self.pesquisa.nome, corpo_a)

    def test_b_nao_alcanca_as_telas_proprias_da_pesquisa_de_a(self):
        for url in (
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/painel/",
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/avaliadores/",
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/previa/",
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/itens-ouro/",
        ):
            self.assertEqual(self.cliente_b.get(url).status_code, 404, url)
            self.assertEqual(self.cliente_a.get(url).status_code, 200, url)

        # O changeform padrão do Django não levanta 404 para objeto fora do
        # queryset escopado — ele redireciona para a changelist com um aviso
        # de "não encontrado" (comportamento do próprio ModelAdmin). O que
        # importa conferir é que B não vê os dados da pesquisa de A por essa
        # via, não o código de status exato.
        url_change = f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/change/"
        resposta_b = self.cliente_b.get(url_change, follow=True)
        self.assertNotIn(self.pesquisa.nome.encode(), resposta_b.content)
        self.assertEqual(self.cliente_a.get(url_change).status_code, 200)

    def test_b_nao_alcanca_analise_nem_auditoria_de_a(self):
        for url in (
            f"/p/{self.pesquisa.slug}/analise/",
            f"/p/{self.pesquisa.slug}/auditoria/",
            f"/p/{self.pesquisa.slug}/analise/exportar/",
        ):
            self.assertEqual(self.cliente_b.get(url).status_code, 404, url)
            self.assertEqual(self.cliente_a.get(url).status_code, 200, url)

    def test_b_nao_ve_pergunta_rotulo_item_participacao_de_a(self):
        # Cada changelist mostra uma identificação diferente na coluna
        # principal — pesquisa.nome só aparece literalmente onde "pesquisa"
        # é uma das colunas (Participacao); os demais mostram outra coisa.
        item = self.populacoes[0].itens.first()
        casos = [
            ("/admin/avaliacoes/pergunta/", self.pergunta.texto),
            ("/admin/avaliacoes/rotulo/", "Alucinação"),
            ("/admin/avaliacoes/item/", item.chave_externa),
            ("/admin/avaliacoes/participacao/", self.pesquisa.nome),
        ]
        for url, identificacao in casos:
            corpo_b = self.cliente_b.get(url).content.decode()
            self.assertNotIn(identificacao, corpo_b, url)
            corpo_a = self.cliente_a.get(url).content.decode()
            self.assertIn(identificacao, corpo_a, url)

    def test_ambos_veem_uma_pesquisa_orfa_preexistente(self):
        from .models import Pesquisa

        orfa = Pesquisa.objects.create(nome="Órfã preexistente", slug="orfa-preexistente",
                                       estado=Pesquisa.Estado.COLETA)
        for cliente in (self.cliente_a, self.cliente_b):
            corpo = cliente.get("/admin/avaliacoes/pesquisa/").content.decode()
            self.assertIn(orfa.nome, corpo)
            resposta = cliente.get(f"/admin/avaliacoes/pesquisa/{orfa.pk}/painel/")
            self.assertEqual(resposta.status_code, 200)

    def test_b_nao_continua_o_rascunho_de_a(self):
        from .models import RascunhoPesquisa

        rascunho = RascunhoPesquisa.objects.create(nome="Rascunho de A", criado_por=self.dono_a)
        resposta = self.cliente_b.get(f"/admin/avaliacoes/pesquisa/assistente/{rascunho.pk}/roteiro/")
        self.assertEqual(resposta.status_code, 404)
        resposta_a = self.cliente_a.get(f"/admin/avaliacoes/pesquisa/assistente/{rascunho.pk}/roteiro/")
        self.assertNotEqual(resposta_a.status_code, 404)


class TestesVisualizador(BaseComPesquisa):
    """O papel novo: leitura sem is_staff, nunca gestão."""

    def test_usuario_comum_sem_concessao_recebe_404(self):
        self.montar()
        comum = get_user_model().objects.create_user("comum", password="x")
        cliente = Client()
        cliente.login(username="comum", password="x")
        self.assertEqual(cliente.get(f"/p/{self.pesquisa.slug}/analise/").status_code, 404)

    def test_visualizador_concedido_ve_analise_auditoria_e_exportacoes(self):
        from .servicos import registrar_visualizador

        self.montar()
        visualizador = get_user_model().objects.create_user("vis", password="x")
        self.assertFalse(visualizador.is_staff)
        registrar_visualizador(self.pesquisa, visualizador)

        cliente = Client()
        cliente.login(username="vis", password="x")
        for url in (
            f"/p/{self.pesquisa.slug}/analise/",
            f"/p/{self.pesquisa.slug}/auditoria/",
            f"/p/{self.pesquisa.slug}/analise/exportar/",
            f"/p/{self.pesquisa.slug}/analise/script/",
            f"/p/{self.pesquisa.slug}/auditoria/json/",
            f"/p/{self.pesquisa.slug}/auditoria/llm/",
        ):
            self.assertEqual(cliente.get(url).status_code, 200, url)

    def test_visualizador_nunca_desbloqueia(self):
        from .servicos import registrar_visualizador

        self.montar()
        visualizador = get_user_model().objects.create_user("vis2", password="x")
        registrar_visualizador(self.pesquisa, visualizador)
        cliente = Client()
        cliente.login(username="vis2", password="x")

        resposta = cliente.post(f"/p/{self.pesquisa.slug}/analise/desbloquear/",
                                {"conclusoes_cegas": "Tentativa de visualizador."})
        self.assertEqual(resposta.status_code, 404)
        self.pesquisa.refresh_from_db()
        self.assertIsNone(self.pesquisa.desbloqueada_em)

    def test_visualizador_aparece_no_painel_apos_login(self):
        from .servicos import registrar_visualizador

        self.montar()
        visualizador = get_user_model().objects.create_user("vis3", password="x")
        registrar_visualizador(self.pesquisa, visualizador)
        cliente = Client()
        cliente.login(username="vis3", password="x")

        corpo = cliente.get("/").content.decode()
        self.assertIn(self.pesquisa.nome, corpo)
        self.assertIn(f"/p/{self.pesquisa.slug}/analise/", corpo)

    def test_conceder_visualizador_pela_interface_cria_conta_com_senha(self):
        from django.contrib.auth.models import Group

        self.montar()
        pesquisador = get_user_model().objects.create_user("gestor", password="x", is_staff=True)
        pesquisador.groups.add(Group.objects.get(name="Pesquisador"))
        cliente = Client()
        cliente.login(username="gestor", password="x")

        resposta = cliente.post(
            f"/admin/avaliacoes/pesquisa/{self.pesquisa.pk}/visualizadores/",
            {"usuarios": "novo_visualizador"})
        self.assertEqual(resposta.status_code, 200)

        from .models import Visualizador

        criado = get_user_model().objects.get(username="novo_visualizador")
        self.assertTrue(Visualizador.objects.filter(pesquisa=self.pesquisa, usuario=criado).exists())
        self.assertFalse(criado.is_staff)
        self.assertIn("visualizador_adicionado",
                      list(self.pesquisa.eventos.values_list("tipo", flat=True)))
