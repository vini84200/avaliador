"""Sorteio das filas de avaliação — onde os controles de viés são aplicados.

Regras implementadas, e o motivo de cada uma:

**Balanceamento entre populações.** Cada avaliador recebe o mesmo número de
itens de cada população. Sem isso, uma população super-representada num
avaliador severo (ou generoso) confunde o efeito do sistema com o efeito do
avaliador.

**Ordem sorteada e registrada.** A posição na fila é guardada (`ordem`), o que
permite depois testar efeito de fadiga ou aprendizado — e a ordem é aleatória
para que esse efeito não recaia sistematicamente sobre uma população.

**Sobreposição controlada.** Uma fração dos itens é deliberadamente entregue a
mais de um avaliador. É o que torna possível medir concordância; sem
sobreposição planejada, ela seria acidental e provavelmente nula.

**Reteste embutido.** Uma fração dos itens do próprio avaliador reaparece mais
adiante na fila, com distância mínima, medindo consistência interna sem que ele
perceba a repetição.

**Itens-ouro distribuídos.** Espalhados pela fila (não agrupados no início),
para que a atenção seja medida ao longo de toda a sessão.

Tudo é derivado de uma semente guardada na pesquisa: o mesmo comando roda duas
vezes e produz a mesma fila, o que é requisito para auditoria do estudo.
"""
import random

from .models import Atribuicao, Item, Participacao

# Distância desejada entre a primeira apresentação e a repetição. Quanto maior,
# menos o avaliador reconhece o item — mas um valor fixo alto desativaria o
# reteste por completo em filas curtas (piloto, estudo pequeno), removendo em
# silêncio um controle que o desenho declara ter. Por isso a distância cede ao
# tamanho da fila, nunca o contrário.
DISTANCIA_MINIMA_RETESTE = 15
DISTANCIA_MINIMA_ABSOLUTA = 3


def _distancia_reteste(tamanho_fila):
    return max(DISTANCIA_MINIMA_ABSOLUTA, min(DISTANCIA_MINIMA_RETESTE, tamanho_fila // 3))


def _sortear_por_populacao(itens, quantidade, aleatorio, equivalentes_usadas=None):
    """Distribui `quantidade` itens o mais igualmente possível entre populações.

    `equivalentes_usadas` acumula as chaves de equivalência já entregues ao
    avaliador; itens que repetem uma delas são pulados, porque avaliar o mesmo
    objeto vindo de dois sistemas ancoraria a segunda nota na primeira.
    """
    por_populacao = {}
    for item in itens:
        por_populacao.setdefault(item.populacao_id, []).append(item)
    for lista in por_populacao.values():
        aleatorio.shuffle(lista)

    populacoes = sorted(por_populacao)
    escolhidos = []
    indice = 0
    while len(escolhidos) < quantidade and any(por_populacao[p] for p in populacoes):
        pop = populacoes[indice % len(populacoes)]
        indice += 1
        if not por_populacao[pop]:
            continue
        item = por_populacao[pop].pop()
        chave = (item.chave_equivalencia or "").strip().casefold()
        if chave and equivalentes_usadas is not None:
            if chave in equivalentes_usadas:
                continue
            equivalentes_usadas.add(chave)
        escolhidos.append(item)
    return escolhidos


def planejar_pesquisa(pesquisa, participacoes=None, avisos=None):
    """Monta (sem gravar) a fila de cada participação. Devolve {participacao: [(item, tipo, original_idx)]}.

    A ordenação explícita por `id` abaixo é parte da prova, não estética. Sem
    ela, a ordem das linhas fica a critério do banco, e o sorteio deixa de ser
    determinado pela semente — o que tornaria impossível a qualquer auditor
    recomputar as filas a partir da semente revelada. Reprodutibilidade é o que
    o desenho promete; ela precisa valer entre processos e entre bancos, não só
    dentro da mesma execução.

    Se `avisos` (uma lista) for passada, mensagens ("aviso", texto) de
    problemas não-fatais — como pool de itens insuficiente para dar a mesma
    cota a todo mundo — são acrescentadas nela.
    """
    participacoes = list(
        participacoes or pesquisa.participacoes.filter(ativa=True).order_by("id")
    )
    if not participacoes:
        return {}

    itens = Item.objects.filter(populacao__pesquisa=pesquisa).select_related("populacao")
    if pesquisa.modo_treino:
        # Numa sessão de calibração todo item tem gabarito — é ele que ensina o
        # critério, exibido após cada resposta. O conceito de item-ouro (gabarito
        # escondido, misturado à fila, medindo atenção) não se aplica aqui: não há
        # análise de população a proteger. Tratá-los como ouro deixaria a fila sem
        # base alguma, e o sorteio devolveria zero filas em silêncio.
        normais = list(itens.order_by("id"))
        ouro = []
    else:
        normais = list(itens.filter(e_ouro=False).order_by("id"))
        ouro = list(itens.filter(e_ouro=True).order_by("id"))
    if not normais:
        return {}

    aleatorio = random.Random(pesquisa.semente)
    alvo = pesquisa.itens_por_avaliador
    n_reteste = int(round(alvo * pesquisa.fracao_reteste))
    n_ouro = min(pesquisa.itens_ouro_por_avaliador, len(ouro))
    n_unicos = max(1, alvo - n_reteste - n_ouro)

    # Itens sorteados para sobreposição: entregues a todos os avaliadores.
    n_sobrepostos = int(round(n_unicos * pesquisa.fracao_sobreposicao))
    equivalentes_sobrepostas = set()
    sobrepostos = (
        _sortear_por_populacao(normais, n_sobrepostos, aleatorio, equivalentes_sobrepostas)
        if n_sobrepostos else []
    )
    ids_sobrepostos = {i.id for i in sobrepostos}
    exclusivos_disponiveis = [i for i in normais if i.id not in ids_sobrepostos]
    aleatorio.shuffle(exclusivos_disponiveis)

    # A parte exclusiva sai de um pool comum, para que avaliadores diferentes
    # vejam itens diferentes fora da sobreposição. A cota é fixada UMA vez,
    # antes do laço: repartir o pool pelo número de avaliadores, e não deixar
    # cada um pedir sua conta cheia por ordem de chegada, é o que evita que os
    # primeiros esvaziem o pool e os últimos da lista fiquem com filas menores
    # — o mesmo viés de população-vs-avaliador que o balanceamento entre
    # populações já existe para evitar, só que agora entre avaliadores.
    faltam = n_unicos - len(sobrepostos)
    cota_exclusiva = faltam
    necessario = faltam * len(participacoes)
    if necessario and len(exclusivos_disponiveis) < necessario:
        cota_exclusiva = len(exclusivos_disponiveis) // len(participacoes)
        if avisos is not None:
            avisos.append((
                "aviso",
                f"Itens insuficientes para dar {faltam} exclusivos a cada um dos "
                f"{len(participacoes)} avaliadores (havia {len(exclusivos_disponiveis)} no "
                f"total, fora sobreposição e ouro). Cada avaliador recebeu {cota_exclusiva} "
                "em vez disso — a fila ficou mais curta que 'itens por avaliador', mas "
                "igual entre todos. Importe mais itens ou reduza 'itens por avaliador'/"
                "aumente a sobreposição para restaurar o tamanho pretendido.",
            ))

    planos = {}
    for participacao in participacoes:
        # Parte das chaves já vem dos itens sobrepostos, comuns a todos.
        equivalentes_usadas = set(equivalentes_sobrepostas)
        exclusivos = _sortear_por_populacao(
            exclusivos_disponiveis, cota_exclusiva, aleatorio, equivalentes_usadas
        )
        ids_usados = {i.id for i in exclusivos}
        exclusivos_disponiveis = [i for i in exclusivos_disponiveis if i.id not in ids_usados]

        base = sobrepostos + exclusivos
        aleatorio.shuffle(base)
        fila = [(item, Atribuicao.Tipo.NORMAL, None) for item in base]

        # Reteste: repete itens já presentes, sempre depois de uma distância
        # mínima, para que a repetição não seja reconhecida de imediato.
        distancia = _distancia_reteste(len(fila))
        if n_reteste and len(fila) > distancia:
            candidatos = aleatorio.sample(range(len(fila)), min(n_reteste, len(fila) // 2))
            for indice_original in sorted(candidatos):
                item = fila[indice_original][0]
                posicao_minima = indice_original + distancia
                if posicao_minima >= len(fila):
                    posicao = len(fila)
                else:
                    posicao = aleatorio.randrange(posicao_minima, len(fila) + 1)
                fila.insert(posicao, (item, Atribuicao.Tipo.RETESTE, indice_original))

        # Itens-ouro espalhados por toda a fila.
        for item in aleatorio.sample(ouro, n_ouro) if n_ouro else []:
            fila.insert(aleatorio.randrange(len(fila) + 1), (item, Atribuicao.Tipo.OURO, None))

        planos[participacao] = fila
    return planos


def aplicar_plano(planos, substituir=False):
    """Grava as filas. Por padrão não mexe em quem já tem atribuições, para
    nunca descartar trabalho já feito por um avaliador."""
    criadas = 0
    for participacao, fila in planos.items():
        if participacao.atribuicoes.exists():
            if not substituir:
                continue
            # A verificação vem antes de qualquer exclusão: apagar as
            # atribuições ainda não respondidas e só então perceber que havia
            # respostas destruiria o resto da fila de quem já começou.
            if participacao.atribuicoes.filter(resposta__isnull=False).exists():
                continue
            participacao.atribuicoes.all().delete()

        objetos = []
        for ordem, (item, tipo, _origem) in enumerate(fila, 1):
            objetos.append(Atribuicao(participacao=participacao, item=item, ordem=ordem, tipo=tipo))
        Atribuicao.objects.bulk_create(objetos)

        # Liga cada reteste à sua primeira apresentação, agora que há ids.
        gravadas = list(participacao.atribuicoes.order_by("ordem"))
        primeira_por_item = {}
        for atribuicao in gravadas:
            if atribuicao.tipo == Atribuicao.Tipo.RETESTE:
                original = primeira_por_item.get(atribuicao.item_id)
                if original:
                    atribuicao.original = original
                    atribuicao.save(update_fields=["original"])
            else:
                primeira_por_item.setdefault(atribuicao.item_id, atribuicao)
        criadas += len(objetos)
    return criadas


def sortear(pesquisa, substituir=False):
    return aplicar_plano(planejar_pesquisa(pesquisa), substituir=substituir)


def proxima_atribuicao(participacao):
    """A próxima da fila ainda não respondida, respeitando a ordem sorteada."""
    return (
        participacao.atribuicoes.filter(resposta__enviada_em__isnull=True)
        .select_related("item", "item__populacao")
        .order_by("ordem")
        .first()
    )
