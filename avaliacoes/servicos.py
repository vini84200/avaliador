"""Regras de criação de pesquisa e importação de itens.

Vivem aqui, e não nos comandos, porque as mesmas regras precisam valer para a
linha de comando e para a interface do pesquisador. Duplicá-las abriria espaço
para os dois caminhos divergirem — e o que diverge silenciosamente num estudo é
justamente o que invalida a comparação.
"""
import random
import secrets

from django.db import transaction
from django.utils.text import slugify

from .models import Item, Pergunta, Pesquisa, Populacao, Rotulo

CAMPOS_DA_PESQUISA = (
    "descricao", "instrucoes", "campos_exibicao", "itens_por_avaliador",
    "fracao_sobreposicao", "fracao_reteste", "itens_ouro_por_avaliador",
    "semente", "cega_dupla", "modo_treino", "termo_consentimento",
    "checagem_cegamento",
)


@transaction.atomic
def criar_pesquisa_de_definicao(config):
    """Cria pesquisa, roteiro e populações a partir de um dicionário."""
    nome = config.get("nome")
    if not nome:
        raise ValueError('A definição precisa de "nome".')
    slug = config.get("slug") or slugify(nome)[:50]
    if Pesquisa.objects.filter(slug=slug).exists():
        raise ValueError(f"Já existe pesquisa com slug '{slug}'.")
    if not config.get("perguntas"):
        raise ValueError("A definição precisa de ao menos uma pergunta.")
    if not config.get("populacoes"):
        raise ValueError("A definição precisa de ao menos uma população.")

    pesquisa = Pesquisa.objects.create(
        nome=nome, slug=slug,
        **{c: config[c] for c in CAMPOS_DA_PESQUISA if c in config},
    )

    for ordem, definicao in enumerate(config["perguntas"]):
        faltando = {"codigo", "texto"} - set(definicao)
        if faltando:
            raise ValueError(f"Pergunta sem {', '.join(sorted(faltando))}: {definicao}")
        Pergunta.objects.create(
            pesquisa=pesquisa, ordem=definicao.get("ordem", ordem),
            codigo=definicao["codigo"], texto=definicao["texto"],
            ajuda=definicao.get("ajuda", ""),
            tipo=definicao.get("tipo", Pergunta.Tipo.ESCALA),
            opcoes=definicao.get("opcoes", {}),
            obrigatoria=definicao.get("obrigatoria", True),
        )

    for ordem, definicao in enumerate(config.get("rotulos") or []):
        Rotulo.objects.create(
            pesquisa=pesquisa, ordem=definicao.get("ordem", ordem),
            codigo=definicao["codigo"], nome=definicao["nome"],
            descricao=definicao.get("descricao", ""),
            gravidade=definicao.get("gravidade", 1),
        )

    # Aleatoriedade do sistema, não a semente da pesquisa: a semente é
    # registrada e divulgada para auditoria, e derivar os códigos dela
    # permitiria refazer o sorteio e quebrar o cegamento.
    populacoes = list(config["populacoes"])
    secrets.SystemRandom().shuffle(populacoes)
    for indice, definicao in enumerate(populacoes):
        Populacao.objects.create(
            pesquisa=pesquisa,
            codigo=definicao.get("codigo") or chr(ord("A") + indice),
            nome=definicao["nome"],
            descricao=definicao.get("descricao", ""),
            tamanho_total=definicao.get("tamanho_total", 0),
            metadados=definicao.get("metadados", {}),
        )
    return pesquisa


def importar_registros(populacao, registros, chave_externa=None, chave_equivalencia=None,
                       campo_gabarito=None, campo_explicacao=None, amostra=0, semente=None):
    """Converte registros em itens de uma população."""
    if not registros:
        raise ValueError("Nenhum registro no arquivo.")

    universo = len(registros)
    if amostra and universo > amostra:
        # A semente da pesquisa mantém a amostra auditável: reimportar com os
        # mesmos parâmetros seleciona exatamente os mesmos itens.
        semente = semente if semente is not None else populacao.pesquisa.semente
        registros = random.Random(semente).sample(registros, amostra)

    itens = []
    for indice, registro in enumerate(registros, 1):
        if not isinstance(registro, dict):
            raise ValueError(f"Registro {indice} não é um objeto: {registro!r}")
        dados = dict(registro)
        gabarito = dados.pop(campo_gabarito, None) if campo_gabarito else None
        explicacao = dados.pop(campo_explicacao, "") if campo_explicacao else ""
        chave = str(registro.get(chave_externa, indice)) if chave_externa else str(indice)
        equivalencia = ""
        if chave_equivalencia:
            equivalencia = str(registro.get(chave_equivalencia, "")).strip().casefold()
        itens.append(Item(
            populacao=populacao,
            chave_externa=chave[:200],
            chave_equivalencia=equivalencia[:200],
            dados=dados,
            e_ouro=bool(gabarito),
            gabarito=gabarito or {},
            explicacao=explicacao or "",
        ))

    criados = Item.objects.bulk_create(itens, ignore_conflicts=True)
    # O universo é o total do arquivo, não a amostra: é dele que sai o
    # rendimento estimado, e usar o tamanho da amostra o subestimaria.
    if not populacao.tamanho_total:
        populacao.tamanho_total = universo
        populacao.save(update_fields=["tamanho_total"])

    return {"criados": len(criados), "universo": universo,
            "ouro": sum(1 for i in itens if i.e_ouro)}


def campos_para_exibir(pesquisa, item):
    """Aplica `campos_exibicao` ao JSON do item. Campos ausentes são omitidos
    em silêncio: uma população pode ter metadados que outra não tem, e mostrar
    'None' entregaria a origem do item."""
    campos = []
    for definicao in pesquisa.campos_exibicao or []:
        chave = definicao.get("chave")
        if not chave:
            continue
        valor = item.dados
        for parte in str(chave).split("."):
            if isinstance(valor, dict):
                valor = valor.get(parte)
            else:
                valor = None
                break
        if valor in (None, "", [], {}):
            continue
        campos.append({
            "rotulo": definicao.get("rotulo", chave),
            "tipo": definicao.get("tipo", "texto"),
            "valor": valor,
            "ajuda": definicao.get("ajuda", ""),
        })
    return campos


def diagnosticar_exibicao(pesquisa, limite=200):
    """Confere se `campos_exibicao` de fato resolve nos itens importados.

    Um campo com chave errada não dá erro em lugar nenhum: ele simplesmente não
    aparece na tela do avaliador, e a falha só seria notada quando o estudo já
    estivesse em coleta. Aqui ela aparece antes.
    """
    itens = list(Item.objects.filter(populacao__pesquisa=pesquisa)[:limite])
    definicoes = pesquisa.campos_exibicao or []
    tipos_validos = {"texto", "destaque", "citacao", "lista", "codigo", "json", "html"}

    relatorio = []
    for definicao in definicoes:
        chave = definicao.get("chave")
        presentes = sum(1 for i in itens if _resolver(i.dados, chave) not in (None, "", [], {}))
        relatorio.append({
            "chave": chave,
            "rotulo": definicao.get("rotulo", chave),
            "tipo": definicao.get("tipo", "texto"),
            "tipo_valido": definicao.get("tipo", "texto") in tipos_validos,
            "presentes": presentes,
            "total": len(itens),
            "pct": round(100 * presentes / len(itens)) if itens else 0,
        })

    chaves_declaradas = {d.get("chave") for d in definicoes}
    nao_exibidas = set()
    for item in itens:
        if isinstance(item.dados, dict):
            nao_exibidas |= set(item.dados) - chaves_declaradas
    return {
        "campos": relatorio,
        "itens_analisados": len(itens),
        "nao_exibidas": sorted(nao_exibidas),
        "sem_campos": not definicoes,
    }


def _resolver(dados, chave):
    valor = dados
    for parte in str(chave or "").split("."):
        if isinstance(valor, dict):
            valor = valor.get(parte)
        else:
            return None
    return valor


# Um conjunto de itens-ouro só com casos ruins ensina o avaliador a responder
# sempre negativo, e só com casos bons, o contrário. Classificar cada gabarito
# permite mostrar o equilíbrio enquanto ele é montado, e não depois.
def classificar_gabarito(pesquisa, gabarito):
    """Devolve "bom", "ruim" ou "misto" conforme a resposta esperada."""
    if not gabarito:
        return None
    veredictos = []
    for pergunta in pesquisa.perguntas.all():
        esperado = gabarito.get(pergunta.codigo)
        if esperado is None:
            continue
        if pergunta.tipo == "binaria":
            veredictos.append("bom" if esperado is True else "ruim")
        elif pergunta.tipo == "escala":
            minimo, maximo = pergunta.faixa()
            meio = (minimo + maximo) / 2
            faixa = esperado if isinstance(esperado, dict) else {"minimo": esperado, "maximo": esperado}
            piso = faixa.get("minimo", minimo)
            teto = faixa.get("maximo", maximo)
            if piso > meio:
                veredictos.append("bom")
            elif teto < meio:
                veredictos.append("ruim")
    if not veredictos:
        return None
    if all(v == "bom" for v in veredictos):
        return "bom"
    if all(v == "ruim" for v in veredictos):
        return "ruim"
    return "misto"


def resumo_itens_ouro(pesquisa):
    """Estado da curadoria: quantos há, como estão distribuídos e o que falta."""
    from .models import Item

    itens = list(Item.objects.filter(populacao__pesquisa=pesquisa, e_ouro=True)
                 .select_related("populacao"))
    contagem = {"bom": 0, "ruim": 0, "misto": 0, "indefinido": 0}
    detalhados = []
    for item in itens:
        classe = classificar_gabarito(pesquisa, item.gabarito) or "indefinido"
        contagem[classe] += 1
        detalhados.append({"item": item, "classe": classe,
                           "tem_explicacao": bool(item.explicacao)})

    # 8 a 12 é a faixa recomendada pelo protocolo: menos não cobre a sessão
    # inteira, mais consome tempo do avaliador sem ganho de precisão.
    alvo = max(8, pesquisa.itens_ouro_por_avaliador)
    avisos = []
    if len(itens) < alvo:
        avisos.append(f"Faltam {alvo - len(itens)} para o mínimo recomendado de {alvo}.")
    if itens and abs(contagem["bom"] - contagem["ruim"]) > max(2, len(itens) // 3):
        avisos.append(
            "O conjunto está desequilibrado entre casos bons e ruins — só com casos ruins, "
            "o gabarito recompensa quem responde sempre negativo.")
    sem_explicacao = sum(1 for d in detalhados if not d["tem_explicacao"])
    if sem_explicacao:
        avisos.append(
            f"{sem_explicacao} item(ns) sem explicação: na calibração eles informam acerto e "
            f"erro, mas não ensinam o critério.")
    return {"itens": detalhados, "contagem": contagem, "total": len(itens),
            "alvo": alvo, "avisos": avisos}


# Operações de ciclo de vida da pesquisa. Vivem aqui porque são acionáveis de
# dois lugares — o painel da pesquisa e as ações em lote da listagem — e uma
# regra que valesse só em um dos caminhos seria pior que não existir.

def sortear_filas(pesquisa):
    """Monta as filas. Devolve [(nível, mensagem)]."""
    from .amostragem import sortear

    if not pesquisa.participacoes.filter(ativa=True).exists():
        return [("erro", "Nenhum avaliador ativo — inclua avaliadores antes de sortear.")]
    criadas = sortear(pesquisa)
    if not criadas:
        return [("aviso", "Nada a sortear: todos os avaliadores já têm fila.")]
    return [("sucesso",
             f"{criadas} atribuições criadas. Quem já tinha fila não foi alterado.")]


def abrir_coleta(pesquisa):
    """Abre a pesquisa, recusando o que impediria a coleta de valer."""
    from .models import Atribuicao, Item

    if not pesquisa.perguntas.exists():
        return [("erro", "A pesquisa não tem roteiro — defina ao menos uma pergunta.")]
    if not Atribuicao.objects.filter(participacao__pesquisa=pesquisa).exists():
        return [("erro", "Sorteie as filas antes de abrir a coleta.")]

    mensagens = []
    faltam_ouro = (
        pesquisa.itens_ouro_por_avaliador
        and not Item.objects.filter(populacao__pesquisa=pesquisa, e_ouro=True).exists()
    )
    if faltam_ouro:
        # Aviso, não impedimento: há estudos legítimos sem controle de atenção
        # (painel pequeno de especialistas conhecidos), mas quem abre assim
        # precisa saber que abriu.
        mensagens.append(("aviso",
                          "Aberta SEM itens-ouro — não haverá controle de atenção dos avaliadores."))
    pesquisa.estado = pesquisa.Estado.COLETA
    pesquisa.save(update_fields=["estado"])
    if not pesquisa.protocolo_versoes:
        registrar_protocolo(pesquisa, justificativa="", usuario=None)
        mensagens.append(("sucesso",
                          "Protocolo registrado (versão 1) e travado. Alterá-lo agora exige "
                          "justificativa escrita, que fica no histórico."))
    mensagens.append(("sucesso", "Coleta aberta. Os avaliadores já podem começar."))
    return mensagens


def encerrar_coleta(pesquisa):
    pesquisa.estado = pesquisa.Estado.ENCERRADA
    pesquisa.save(update_fields=["estado"])
    return [("sucesso",
             "Coleta encerrada. Aplique os critérios de exclusão e faça a leitura cega "
             "antes de revelar as populações.")]


def reabrir_coleta(pesquisa):
    """Volta ao estado de coleta. As respostas já enviadas são preservadas —
    encerrar por engano não pode custar o trabalho dos avaliadores."""
    pesquisa.estado = pesquisa.Estado.COLETA
    pesquisa.save(update_fields=["estado"])
    return [("aviso", "Coleta reaberta. As respostas já enviadas foram preservadas.")]


# Registro do protocolo. Um roteiro editado no meio da coleta invalida a
# comparação entre quem respondeu antes e depois da edição, e não deixa rastro
# algum de que isso aconteceu. Aqui a edição continua possível — alterações de
# protocolo são legítimas quando documentadas — mas passa a exigir justificativa
# e a ficar registrada, para que o relatório final possa apresentar as duas
# versões, como o protocolo exige.

# A semente NÃO entra aqui: o snapshot é exibido no painel durante a coleta, e
# imprimir a semente ali derrubaria o selo. O que entra é o compromisso
# `H(semente‖sal)`, que prova que ela não mudou sem revelá-la.
CAMPOS_DO_PROTOCOLO = (
    "campos_exibicao", "itens_por_avaliador", "fracao_sobreposicao",
    "fracao_reteste", "itens_ouro_por_avaliador", "cega_dupla",
    "semente_compromisso",
)


def snapshot_protocolo(pesquisa):
    """O roteiro e os parâmetros de sorteio, no formato em que são comparados."""
    return {
        **{campo: getattr(pesquisa, campo) for campo in CAMPOS_DO_PROTOCOLO},
        "perguntas": [
            {"codigo": p.codigo, "texto": p.texto, "tipo": p.tipo,
             "ajuda": p.ajuda, "opcoes": p.opcoes, "obrigatoria": p.obrigatoria}
            for p in pesquisa.perguntas.all()
        ],
        "rotulos": [
            {"codigo": r.codigo, "nome": r.nome, "descricao": r.descricao,
             "gravidade": r.gravidade}
            for r in pesquisa.rotulos.all()
        ],
    }


def registrar_protocolo(pesquisa, justificativa="", usuario=None):
    """Anexa a versão atual ao histórico e trava a edição."""
    from django.utils import timezone

    pesquisa.protocolo_versoes = list(pesquisa.protocolo_versoes or []) + [{
        "em": timezone.now().isoformat(),
        "por": usuario.get_username() if usuario else "",
        "justificativa": justificativa,
        "protocolo": snapshot_protocolo(pesquisa),
    }]
    pesquisa.protocolo_destravado = False
    pesquisa.protocolo_justificativa_pendente = ""
    pesquisa.save(update_fields=[
        "protocolo_versoes", "protocolo_destravado", "protocolo_justificativa_pendente",
    ])


def protocolo_travado(pesquisa):
    """Roteiro e parâmetros estão somente-leitura?

    Em rascunho nada trava: o estudo ainda está sendo montado. Depois que a
    coleta abre, trava — salvo destravamento explícito e justificado.
    """
    return (
        pesquisa.estado != pesquisa.Estado.RASCUNHO
        and not pesquisa.protocolo_destravado
    )


def destravar_protocolo(pesquisa, justificativa="", usuario=None):
    """Libera a edição do roteiro, exigindo o porquê por escrito."""
    justificativa = (justificativa or "").strip()
    if not justificativa:
        return [("erro",
                 "Destravar o protocolo exige justificativa escrita — é ela que permite "
                 "reportar depois o que mudou e por quê.")]
    if pesquisa.estado == pesquisa.Estado.RASCUNHO:
        return [("aviso", "Pesquisa em rascunho: o protocolo já é editável.")]
    pesquisa.protocolo_destravado = True
    pesquisa.protocolo_justificativa_pendente = justificativa[:500]
    pesquisa.save(update_fields=["protocolo_destravado", "protocolo_justificativa_pendente"])
    return [("aviso",
             "Protocolo destravado. Faça as alterações e trave de volta — a nova versão só "
             "entra no histórico ao travar.")]


def retravar_protocolo(pesquisa, usuario=None):
    """Fecha a edição, gravando uma versão nova apenas se algo de fato mudou."""
    if not pesquisa.protocolo_destravado:
        return [("aviso", "O protocolo já está travado.")]

    justificativa = pesquisa.protocolo_justificativa_pendente
    if not diferencas_protocolo(pesquisa):
        pesquisa.protocolo_destravado = False
        pesquisa.protocolo_justificativa_pendente = ""
        pesquisa.save(update_fields=["protocolo_destravado", "protocolo_justificativa_pendente"])
        return [("sucesso", "Protocolo travado de volta. Nada havia mudado.")]

    registrar_protocolo(pesquisa, justificativa=justificativa, usuario=usuario)
    versao = len(pesquisa.protocolo_versoes)
    return [("sucesso",
             f"Protocolo travado como versão {versao}. As versões anteriores seguem no "
             f"histórico — o relatório final deve apresentar a análise segundo cada uma.")]


def diferencas_protocolo(pesquisa):
    """O que mudou entre a última versão registrada e o estado atual."""
    versoes = pesquisa.protocolo_versoes or []
    if not versoes:
        return []
    anterior = versoes[-1].get("protocolo") or {}
    atual = snapshot_protocolo(pesquisa)

    diferencas = []
    for campo in CAMPOS_DO_PROTOCOLO:
        if anterior.get(campo) != atual.get(campo):
            diferencas.append(f"{campo}: {anterior.get(campo)!r} → {atual.get(campo)!r}")

    for bloco, chave in (("perguntas", "codigo"), ("rotulos", "codigo")):
        antes = {d[chave]: d for d in anterior.get(bloco) or []}
        depois = {d[chave]: d for d in atual.get(bloco) or []}
        for codigo in sorted(set(depois) - set(antes)):
            diferencas.append(f"{bloco}: '{codigo}' foi acrescentado")
        for codigo in sorted(set(antes) - set(depois)):
            diferencas.append(f"{bloco}: '{codigo}' foi removido")
        for codigo in sorted(set(antes) & set(depois)):
            if antes[codigo] != depois[codigo]:
                diferencas.append(f"{bloco}: '{codigo}' foi alterado")
    return diferencas
