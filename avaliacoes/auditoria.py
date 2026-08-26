"""Cadeia de auditoria: registro encadeado por hash das decisões do estudo.

Cada evento guarda o hash do anterior, então alterar um evento antigo invalida
todos os posteriores. Serve para tornar **evidente** a adulteração desajeitada
de um registro — não para impedi-la.

O que esta cadeia garante, e o que não garante
---------------------------------------------

Ela **não** é à prova de quem tem escrita no banco: com acesso ao Postgres, é
possível reescrever um evento e recalcular a cadeia inteira, e nada aqui
detectaria. Prometer o contrário seria falso.

O que a torna prova de verdade é a **ancoragem externa**: publicar o hash da
ponta em algum lugar que o próprio pesquisador não possa reescrever depois — um
carimbo de tempo criptográfico, o caderno do experimento, o pré-registro, um
e-mail. A partir do momento em que a ponta está ancorada, qualquer alteração em
qualquer evento anterior passa a ser detectável por quem tiver a âncora.

Em resumo: a cadeia liga os eventos entre si; a âncora liga a cadeia ao mundo.
Uma sem a outra não sustenta a afirmação de que o registro não foi mexido.

Escopo da cadeia
----------------

A cadeia é **por pesquisa**, para que a exportação de um estudo seja
verificável isoladamente — que é o caso de uso real (mandar o registro junto do
artigo). O preço: apagar um estudo inteiro não é detectável pela cadeia, só
pela ausência da âncora correspondente.

Serialização canônica
---------------------

O hash depende de reproduzir os bytes exatamente, então a serialização é
fixada aqui e documentada no relatório de auditoria: JSON com chaves ordenadas,
sem espaços, sem escapar não-ASCII. Mudar isso quebra a verificação de todos os
registros já emitidos.
"""
import functools
import hashlib
import json
import subprocess
import tomllib
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

# Hash de partida da cadeia. Só precisa ser um valor fixo e reconhecível.
GENESE = "0" * 64


@functools.lru_cache(maxsize=1)
def versao_do_codigo():
    """Qual versão do código produziu este registro.

    Um evento de auditoria sem isso não permite responder à pergunta mais óbvia
    de quem audita depois: "com qual código isto foi gerado?" — que importa
    justamente quando o comportamento mudou entre versões.

    A versão do pyproject é a de referência, mas sozinha ela engana: o código
    em execução costuma estar à frente da última tag. Quando o repositório está
    à mão, `git describe` acrescenta a distância até a tag e o commit, e sinaliza
    `dirty` se há alteração não commitada rodando — que é exatamente o caso que
    mais interessa a uma auditoria.

    Em cache: o processo não muda de versão enquanto vive, e não vale um
    subprocesso por evento.
    """
    versao = _versao_do_pyproject()
    detalhe = _descricao_do_git()
    if detalhe and detalhe not in (versao, f"v{versao}"):
        return f"{versao} ({detalhe})"
    return versao


def _versao_do_pyproject():
    try:
        caminho = Path(settings.BASE_DIR) / "pyproject.toml"
        with open(caminho, "rb") as arquivo:
            return tomllib.load(arquivo)["project"]["version"]
    except Exception:
        # Sem pyproject legível, o registro continua — dizer "desconhecida" é
        # melhor que impedir a gravação de um evento por causa do rótulo.
        return "desconhecida"


def _descricao_do_git():
    try:
        saida = subprocess.run(
            ["git", "describe", "--tags", "--always", "--dirty"],
            cwd=str(settings.BASE_DIR), capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return None
    return saida.stdout.strip() if saida.returncode == 0 else None


def canonicalizar(valor):
    """Serialização canônica — a verificação depende de reproduzi-la byte a byte."""
    return json.dumps(
        valor, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )


def calcular_hash(sequencia, momento, ator, tipo, dados, hash_anterior, versao_codigo=""):
    """O hash de um evento. Alterar a ordem ou o formato aqui invalida o passado.

    A versão do código entra no hash de propósito: fora dele, seria possível
    reescrever qual versão produziu um registro sem quebrar a cadeia.
    """
    corpo = canonicalizar({
        "sequencia": sequencia,
        "momento": momento.isoformat() if hasattr(momento, "isoformat") else str(momento),
        "ator": ator or "",
        "tipo": tipo,
        "dados": dados,
        "hash_anterior": hash_anterior,
        "versao_codigo": versao_codigo or "",
    })
    return hashlib.sha256(corpo.encode("utf-8")).hexdigest()


def digest(valor):
    """Hash de um objeto qualquer, pela mesma serialização canônica."""
    return hashlib.sha256(canonicalizar(valor).encode("utf-8")).hexdigest()


@transaction.atomic
def registrar(pesquisa, tipo, dados=None, usuario=None):
    """Acrescenta um evento à cadeia da pesquisa.

    Duas chamadas concorrentes para a mesma pesquisa não podem calcular o mesmo
    próximo elo a partir do mesmo "último evento" — isso não bifurcaria a
    cadeia silenciosamente (a unicidade de `sequencia` no banco impede isso),
    mas faria uma das duas gravações levantar `IntegrityError`, e o registro de
    auditoria não pode ser o que faz uma ação do pesquisador falhar por causa de
    outra ação simultânea e sem relação nenhuma.

    A trava é sobre a própria linha de `Pesquisa`, não sobre "o último evento":
    o último evento pode não existir ainda (primeiro evento da cadeia), e nesse
    caso não haveria linha nenhuma para `select_for_update` travar — foi
    justamente esse buraco, testado sob concorrência real contra Postgres com
    20 threads simultâneas, que expôs o problema. `Pesquisa` sempre existe, e
    travá-la primeiro serializa toda a seção crítica: só depois de conseguir a
    trava é que a consulta pelo último evento acontece, e nesse ponto ela já
    enxerga qualquer gravação que a trava anterior tenha acabado de liberar —
    ao contrário de travar o último evento em si, cuja consulta já havia fixado
    QUAL linha travar antes de bloquear, e não percebe que uma mais nova passou
    a existir quando é liberada.
    """
    from .models import EventoAuditoria, Pesquisa

    Pesquisa.objects.select_for_update().get(pk=pesquisa.pk)

    ultimo = EventoAuditoria.objects.filter(pesquisa=pesquisa).order_by("-sequencia").first()
    sequencia = (ultimo.sequencia + 1) if ultimo else 1
    hash_anterior = ultimo.hash if ultimo else GENESE
    momento = timezone.now()
    dados = dados or {}
    ator = ""
    if usuario is not None and getattr(usuario, "is_authenticated", False):
        ator = usuario.get_username()

    versao = versao_do_codigo()
    return EventoAuditoria.objects.create(
        pesquisa=pesquisa, sequencia=sequencia, momento=momento, ator=ator,
        tipo=tipo, dados=dados, hash_anterior=hash_anterior, versao_codigo=versao,
        hash=calcular_hash(sequencia, momento, ator, tipo, dados, hash_anterior, versao),
    )


def verificar_cadeia(pesquisa):
    """Recomputa a cadeia inteira e aponta o primeiro problema.

    Devolve {"integra": bool, "eventos": n, "ponta": hash, "problema": str|None,
    "sequencia_do_problema": int|None}. Aponta o primeiro elo quebrado em vez de
    só dizer "inválida", porque o número da sequência é o que permite ir olhar o
    que foi mexido.
    """
    from .models import EventoAuditoria

    eventos = list(EventoAuditoria.objects.filter(pesquisa=pesquisa).order_by("sequencia"))
    if not eventos:
        return {"integra": True, "eventos": 0, "ponta": None,
                "problema": None, "sequencia_do_problema": None}

    anterior = GENESE
    for indice, evento in enumerate(eventos, 1):
        if evento.sequencia != indice:
            return _problema(
                eventos, evento.sequencia,
                f"buraco na sequência: esperado {indice}, encontrado {evento.sequencia}. "
                f"Um evento foi removido ou inserido fora de ordem.")
        if evento.hash_anterior != anterior:
            return _problema(
                eventos, evento.sequencia,
                "o elo não fecha com o evento anterior — a cadeia foi cortada ou reordenada.")
        esperado = calcular_hash(evento.sequencia, evento.momento, evento.ator,
                                 evento.tipo, evento.dados, evento.hash_anterior,
                                 evento.versao_codigo)
        if esperado != evento.hash:
            return _problema(
                eventos, evento.sequencia,
                "o conteúdo do evento não corresponde ao seu hash — ele foi alterado "
                "depois de registrado.")
        anterior = evento.hash

    return {"integra": True, "eventos": len(eventos), "ponta": anterior,
            "problema": None, "sequencia_do_problema": None}


def _problema(eventos, sequencia, texto):
    return {"integra": False, "eventos": len(eventos), "ponta": None,
            "problema": texto, "sequencia_do_problema": sequencia}


def ponta(pesquisa):
    """Hash do último evento — o valor a ancorar fora da plataforma."""
    from .models import EventoAuditoria

    ultimo = EventoAuditoria.objects.filter(pesquisa=pesquisa).order_by("-sequencia").first()
    return ultimo.hash if ultimo else None


# ---------------------------------------------------------------------- regras
#
# Cada regra é uma invariante do protocolo que a cadeia permite conferir
# mecanicamente. O enunciado e o "por que importa" ficam junto do código de
# propósito: um veredito sem o motivo vira carimbo, e quem lê o relatório
# precisa poder discordar da regra, não só do resultado.

GRAVE, ATENCAO, INFO = "grave", "atenção", "informativo"

REGRAS = [
    ("R1", GRAVE, "A cadeia de auditoria está íntegra.",
     "Se está quebrada, o registro foi alterado depois de gravado e nada abaixo "
     "pode ser tomado como verdadeiro."),
    ("R2", GRAVE, "A semente revelada corresponde ao compromisso registrado no sorteio.",
     "Se não corresponde, a semente foi trocada depois do sorteio — a aleatorização "
     "pode ter sido escolhida em vez de sorteada."),
    ("R3", GRAVE, "As filas gravadas correspondem ao digest registrado no sorteio.",
     "Se não correspondem, as atribuições foram alteradas depois do sorteio."),
    ("R4", GRAVE, "O protocolo não foi alterado durante a coleta sem justificativa.",
     "Um roteiro que muda no meio da coleta faz quem respondeu antes e depois medir "
     "coisas diferentes, e a comparação entre eles deixa de valer."),
    ("R5", GRAVE, "Nenhuma exclusão foi decidida depois do desbloqueio.",
     "Excluir depois de saber qual população é qual seleciona quem concorda com o "
     "resultado esperado — é o viés que a exclusão declarada existe para evitar."),
    ("R6", GRAVE, "As conclusões cegas foram registradas antes do desbloqueio.",
     "Escrever as conclusões antes de saber quem é quem é o que impede a "
     "reinterpretação retrospectiva."),
    ("R7", ATENCAO, "Nenhum gabarito de item-ouro foi alterado com a coleta aberta.",
     "Mudar o gabarito no meio muda retroativamente a nota de atenção de quem já "
     "respondeu."),
    ("R8", ATENCAO, "As filas não foram re-sorteadas depois de existirem respostas.",
     "Re-sortear descarta trabalho feito e pode ser usado para trocar a alocação "
     "depois de ver os primeiros resultados."),
    ("R9", ATENCAO, "O consentimento foi registrado antes da primeira resposta.",
     "Julgamento coletado sem consentimento registrado não pode ser usado."),
    ("R10", ATENCAO, "A coleta não foi reaberta depois de encerrada.",
     "Coletar mais dados depois de ver os primeiros muda o que um p-valor significa; "
     "se aconteceu, precisa ser reportado."),
    ("R11", INFO, "O protocolo tem uma única versão.",
     "Com mais de uma, o relatório final deve apresentar a análise segundo cada uma."),
    ("R12", INFO, "Os dados não foram exportados antes do desbloqueio.",
     "Exportar durante a fase cega é legítimo, mas tira os dados do controle da "
     "plataforma antes da leitura cega estar registrada."),
    ("R13", ATENCAO, "Todos consentiram ao mesmo texto de termo, e ao texto em vigor.",
     "Se o termo mudou no meio, pessoas diferentes concordaram com coisas diferentes. "
     "Não invalida o estudo, mas precisa constar do relatório — e o comitê de ética "
     "precisa saber a qual texto cada um consentiu."),
]


def _veredito(codigo, ok, detalhe="", aplicavel=True):
    gravidade, enunciado, porque = next(
        (g, e, p) for c, g, e, p in REGRAS if c == codigo)
    return {"codigo": codigo, "gravidade": gravidade, "enunciado": enunciado,
            "porque": porque, "ok": ok, "aplicavel": aplicavel, "detalhe": detalhe}


def avaliar_regras(pesquisa):
    """Roda todas as regras e devolve a lista de vereditos."""
    from .models import Atribuicao, EventoAuditoria, Resposta
    from .servicos import conferir_compromisso_da_semente, digest_do_plano

    eventos = list(EventoAuditoria.objects.filter(pesquisa=pesquisa).order_by("sequencia"))
    por_tipo = {}
    for evento in eventos:
        por_tipo.setdefault(evento.tipo, []).append(evento)

    cadeia = verificar_cadeia(pesquisa)
    vereditos = [_veredito("R1", cadeia["integra"], cadeia["problema"] or
                           f"{cadeia['eventos']} eventos conferidos.")]

    # R2 — compromisso da semente
    conferencia = conferir_compromisso_da_semente(pesquisa)
    if not pesquisa.semente_compromisso:
        vereditos.append(_veredito(
            "R2", True, "Sorteio anterior à auditoria: não há compromisso a conferir. "
                        "Nenhuma garantia retroativa é reivindicada.", aplicavel=False))
    elif conferencia is None:
        vereditos.append(_veredito(
            "R2", True, "Semente ainda selada — a conferência só cabe após a revelação.",
            aplicavel=False))
    else:
        vereditos.append(_veredito(
            "R2", conferencia,
            "Confere." if conferencia else
            "NÃO confere: a semente atual não produz o compromisso registrado."))

    # R3 — digest do plano
    registrados = [e.dados.get("digest_do_plano") for e in por_tipo.get("filas_sorteadas", [])]
    registrados = [d for d in registrados if d]
    if not registrados:
        vereditos.append(_veredito("R3", True, "Sorteio não registrado na cadeia.",
                                   aplicavel=False))
    else:
        atual = digest_do_plano(pesquisa)
        bate = atual in registrados
        vereditos.append(_veredito(
            "R3", bate, "Confere." if bate else
            "As filas atuais não correspondem a nenhum digest registrado."))

    # R4 — protocolo alterado durante a coleta
    primeira = Resposta.objects.filter(
        atribuicao__participacao__pesquisa=pesquisa, enviada_em__isnull=False
    ).order_by("enviada_em").values_list("enviada_em", flat=True).first()
    alteracoes = por_tipo.get("protocolo_alterado", [])
    durante = [e for e in alteracoes if primeira and e.momento >= primeira]
    sem_justificativa = [e for e in durante if not (e.dados.get("justificativa") or "").strip()]
    vereditos.append(_veredito(
        "R4", not sem_justificativa,
        f"{len(durante)} alteração(ões) durante a coleta, todas justificadas."
        if durante and not sem_justificativa else
        f"{len(sem_justificativa)} alteração(ões) sem justificativa." if sem_justificativa
        else "Nenhuma alteração durante a coleta."))

    # R5 — exclusão após o desbloqueio
    tardias = [e for e in por_tipo.get("exclusao_alterada", []) if e.dados.get("desbloqueada")]
    vereditos.append(_veredito(
        "R5", not tardias,
        "Nenhuma." if not tardias else
        f"{len(tardias)} exclusão(ões) decididas depois do desbloqueio."))

    # R6 — conclusões antes do desbloqueio
    if pesquisa.desbloqueada_em is None:
        vereditos.append(_veredito("R6", True, "Ainda não desbloqueada.", aplicavel=False))
    else:
        registro = por_tipo.get("conclusoes_cegas_registradas", [])
        antes = bool(registro) and registro[0].momento <= pesquisa.desbloqueada_em
        vereditos.append(_veredito(
            "R6", antes or bool(pesquisa.conclusoes_cegas.strip()),
            "Registradas antes." if antes else
            "Conclusões presentes, mas sem evento anterior ao desbloqueio na cadeia."))

    # R7 — gabarito alterado com a coleta aberta
    quentes = [e for e in por_tipo.get("gabarito_alterado", [])
               if e.dados.get("com_coleta_aberta")]
    vereditos.append(_veredito(
        "R7", not quentes,
        "Nenhum." if not quentes else
        f"{len(quentes)} alteração(ões) de gabarito com a coleta aberta."))

    # R8 — re-sorteio após respostas
    sorteios = por_tipo.get("filas_sorteadas", [])
    tardio = [e for e in sorteios if primeira and e.momento > primeira]
    vereditos.append(_veredito(
        "R8", not tardio,
        "Nenhum re-sorteio após respostas." if not tardio else
        f"{len(tardio)} sorteio(s) depois de já existirem respostas."))

    # R9 — consentimento antes da primeira resposta
    if not pesquisa.termo_consentimento.strip():
        vereditos.append(_veredito("R9", True, "Estudo sem termo exigido.", aplicavel=False))
    else:
        faltando = pesquisa.participacoes.filter(
            consentimento_em__isnull=True,
            atribuicoes__resposta__enviada_em__isnull=False).distinct().count()
        vereditos.append(_veredito(
            "R9", faltando == 0,
            "Todos consentiram antes de responder." if faltando == 0 else
            f"{faltando} avaliador(es) responderam sem consentimento registrado."))

    # R10 — reabertura
    reaberturas = por_tipo.get("coleta_reaberta", [])
    vereditos.append(_veredito(
        "R10", not reaberturas,
        "Não houve reabertura." if not reaberturas else
        f"A coleta foi reaberta {len(reaberturas)} vez(es) — reporte isso."))

    # R11 — versões de protocolo
    versoes = len(pesquisa.protocolo_versoes or [])
    vereditos.append(_veredito(
        "R11", versoes <= 1,
        f"{versoes} versão(ões) registrada(s)." +
        ("" if versoes <= 1 else " Apresente a análise segundo cada uma.")))

    # R12 — exportação antes do desbloqueio
    cegas = [e for e in por_tipo.get("dados_exportados", []) if e.dados.get("cega")]
    vereditos.append(_veredito(
        "R12", not cegas,
        "Nenhuma exportação durante a fase cega." if not cegas else
        f"{len(cegas)} exportação(ões) durante a fase cega."))

    # R13 — a que texto cada um consentiu
    from .servicos import hash_do_termo

    if not pesquisa.termo_consentimento.strip():
        vereditos.append(_veredito("R13", True, "Estudo sem termo exigido.", aplicavel=False))
    else:
        aceites = set(
            pesquisa.participacoes.filter(consentimento_em__isnull=False)
            .values_list("consentimento_termo_hash", flat=True))
        vigente = hash_do_termo(pesquisa)
        antigos = {h for h in aceites if h and h != vigente}
        sem_hash = "" in aceites
        if not aceites:
            vereditos.append(_veredito("R13", True, "Ninguém consentiu ainda.",
                                       aplicavel=False))
        elif antigos:
            vereditos.append(_veredito(
                "R13", False,
                f"{len(antigos) + 1} versões distintas de termo foram aceitas. Informe no "
                f"relatório a qual texto cada avaliador consentiu."))
        elif sem_hash:
            vereditos.append(_veredito(
                "R13", False,
                "Há aceites registrados sem o texto identificado — anteriores a este "
                "controle. Não é possível provar a que se consentiu."))
        else:
            vereditos.append(_veredito("R13", True, "Todos consentiram ao texto em vigor."))

    return vereditos


def resumo_das_regras(vereditos):
    """Contagem por situação, para o cabeçalho das telas e do relatório."""
    aplicaveis = [v for v in vereditos if v["aplicavel"]]
    falhas = [v for v in aplicaveis if not v["ok"]]
    return {
        "total": len(vereditos),
        "aplicaveis": len(aplicaveis),
        "falhas": len(falhas),
        "graves": len([v for v in falhas if v["gravidade"] == GRAVE]),
        "tudo_certo": not falhas,
    }


# ------------------------------------------------------------------- saídas

def exportar_json(pesquisa):
    """Registro completo, suficiente para verificação independente."""
    from .models import EventoAuditoria

    eventos = EventoAuditoria.objects.filter(pesquisa=pesquisa).order_by("sequencia")
    cadeia = verificar_cadeia(pesquisa)
    return {
        "pesquisa": {"slug": pesquisa.slug, "nome": pesquisa.nome,
                     "estado": pesquisa.estado,
                     "desbloqueada_em": pesquisa.desbloqueada_em},
        "semente": {
            "compromisso": pesquisa.semente_compromisso or None,
            "revelada_em": pesquisa.semente_revelada_em,
            # Semente e sal só saem depois da revelação — antes disso o
            # documento não pode ser o vazamento que o selo evita.
            "semente": pesquisa.semente if pesquisa.semente_revelada_em else None,
            "sal": pesquisa.semente_sal if pesquisa.semente_revelada_em else None,
        },
        "cadeia": cadeia,
        "eventos": [
            {"sequencia": e.sequencia, "momento": e.momento, "ator": e.ator,
             "tipo": e.tipo, "dados": e.dados, "versao_codigo": e.versao_codigo,
             "hash_anterior": e.hash_anterior, "hash": e.hash}
            for e in eventos
        ],
        "consentimentos": [
            {"avaliador": p.avaliador.get_username(), "em": p.consentimento_em,
             "termo_hash": p.consentimento_termo_hash}
            for p in pesquisa.participacoes.select_related("avaliador")
            .filter(consentimento_em__isnull=False)
        ],
        "termo_hash_vigente": _hash_do_termo_vigente(pesquisa),
        "regras": avaliar_regras(pesquisa),
        "serializacao_canonica": (
            'json.dumps(valor, sort_keys=True, separators=(",", ":"), '
            'ensure_ascii=False, default=str)'
        ),
    }


def _hash_do_termo_vigente(pesquisa):
    from .servicos import hash_do_termo

    return hash_do_termo(pesquisa) or None


def relatorio_para_llm(pesquisa):
    """Registro em texto, ordenado para inspeção automatizada.

    As regras vêm **antes** do log de propósito. Quem lê recebe o critério antes
    dos dados, e não o contrário — é o mesmo princípio das conclusões cegas: o
    julgamento formado depois de ver o resultado tende a se acomodar a ele.
    """
    vereditos = avaliar_regras(pesquisa)
    resumo = resumo_das_regras(vereditos)
    cadeia = verificar_cadeia(pesquisa)
    linhas = []

    linhas += [
        "# REGISTRO DE AUDITORIA PARA INSPEÇÃO",
        "",
        f"Estudo: {pesquisa.nome} ({pesquisa.slug})",
        f"Estado: {pesquisa.get_estado_display()}",
        f"Gerado em: {timezone.now().isoformat()}",
        f"Versão do código que gerou este relatório: {versao_do_codigo()}",
        "",
        "## 1. O QUE É ESTE DOCUMENTO",
        "",
        "Registro encadeado por hash das decisões de um estudo de avaliação humana",
        "cega. Cada evento carrega o hash do anterior, então alterar um registro",
        "antigo invalida todos os posteriores.",
        "",
        "O que se espera de quem inspeciona: conferir os vereditos da seção 3",
        "contra o log da seção 4, e sinalizar qualquer conclusão que o log não",
        "sustente. As regras da seção 2 são o critério — discorde delas se tiver",
        "motivo, mas diga qual.",
        "",
        "LIMITE DESTE REGISTRO: a cadeia vive no mesmo banco que os dados. Quem",
        "tem acesso de escrita pode reescrever um evento e recalcular a cadeia",
        "inteira, e nada aqui detectaria. O que torna o registro uma prova é a",
        "ancoragem externa do hash da ponta. Sem âncora, trate este documento",
        "como registro de boa-fé, não como prova de integridade.",
        "",
        "## 2. REGRAS",
        "",
    ]
    for codigo, gravidade, enunciado, porque in REGRAS:
        linhas += [f"{codigo} [{gravidade}] {enunciado}", f"    Por que importa: {porque}", ""]

    linhas += [
        "## 3. RESULTADO AUTOMÁTICO",
        "",
        f"Regras aplicáveis: {resumo['aplicaveis']} de {resumo['total']}. "
        f"Falhas: {resumo['falhas']} (graves: {resumo['graves']}).",
        "",
    ]
    for veredito in vereditos:
        if not veredito["aplicavel"]:
            situacao = "NÃO SE APLICA"
        else:
            situacao = "OK" if veredito["ok"] else "FALHA"
        linhas.append(f"{veredito['codigo']}: {situacao} — {veredito['detalhe']}")
    linhas.append("")

    linhas += [
        "## 4. LOG DE EVENTOS",
        "",
        f"Integridade da cadeia: {'íntegra' if cadeia['integra'] else 'QUEBRADA'}"
        + (f" no elo {cadeia['sequencia_do_problema']}" if not cadeia["integra"] else ""),
        f"Hash da ponta: {cadeia['ponta'] or '—'}",
        "",
    ]
    from .models import EventoAuditoria

    for evento in EventoAuditoria.objects.filter(pesquisa=pesquisa).order_by("sequencia"):
        linhas += [
            f"[{evento.sequencia}] {evento.momento.isoformat()} "
            f"ator={evento.ator or '(não registrado)'} tipo={evento.tipo}",
            f"    versão do código: {evento.versao_codigo or '(não registrada)'}",
            f"    dados: {canonicalizar(evento.dados)}",
            f"    hash: {evento.hash}",
            f"    anterior: {evento.hash_anterior}",
        ]
    linhas.append("")

    linhas += [
        "## 5. COMO VERIFICAR SEM A PLATAFORMA",
        "",
        "Para cada evento, em ordem de sequência:",
        "",
        '  corpo = json.dumps({"sequencia":…, "momento": ISO-8601, "ator":…,',
        '                      "tipo":…, "dados":…, "hash_anterior":…,',
        '                      "versao_codigo":…},',
        '                     sort_keys=True, separators=(",", ":"),',
        '                     ensure_ascii=False, default=str)',
        "  hash = sha256(corpo.encode('utf-8')).hexdigest()",
        "",
        f"O hash_anterior do primeiro evento é {GENESE}.",
        "O hash de cada evento tem de ser o hash_anterior do seguinte.",
        "",
        "Semente: confira sha256 sobre {\"sal\":…,\"semente\":…} no mesmo formato",
        "canônico contra o compromisso registrado no evento semente_comprometida.",
        "",
    ]
    return "\n".join(linhas)


# ------------------------------------------------------- ancoragem externa
#
# A cadeia liga os eventos entre si. A âncora liga a cadeia ao mundo.
#
# Sem ancoragem, quem tem escrita no banco reescreve um evento e recalcula todos
# os hashes seguintes, e o registro continua parecendo íntegro. Carimbar o hash
# da ponta num terceiro que o pesquisador não controla fixa aquele estado num
# instante — e a partir daí qualquer alteração retroativa fica detectável por
# quem guardou a âncora.
#
# OpenTimestamps foi escolhido por não exigir conta, chave nem contrato: o hash
# vai para servidores de calendário públicos e acaba agregado numa transação
# Bitcoin. A contrapartida é que a prova nasce PENDENTE e só vira atestação
# algumas horas depois, quando o bloco fecha.

CALENDARIOS = (
    "https://a.pool.opentimestamps.org",
    "https://b.pool.opentimestamps.org",
)


def ancorar(pesquisa, usuario=None, calendarios=CALENDARIOS, tempo_limite=15):
    """Carimba a ponta da cadeia. Devolve [(nível, mensagem)].

    Falhar aqui nunca pode interromper um estudo: sem rede, a mensagem diz o
    que ficou por fazer e a âncora manual continua disponível.

    O fato de ter ancorado NÃO vira um evento na própria cadeia. Se virasse, a
    ponta se moveria para esse novo evento — que por sua vez estaria
    desancorado, levando a próxima rodada automática a ancorá-lo e gerar outro
    evento de ancoragem, indefinidamente: um estudo parado acumularia um
    "cadeia_ancorada" a cada rodada, para sempre, sem que nada de real tivesse
    acontecido. `AncoraAuditoria` já é o registro completo do que foi ancorado,
    quando e com que prova — não precisa duplicar isso dentro do que protege.
    """
    from .models import AncoraAuditoria, EventoAuditoria

    ultimo = EventoAuditoria.objects.filter(pesquisa=pesquisa).order_by("-sequencia").first()
    if ultimo is None:
        return [("aviso", "Nada a ancorar: a cadeia ainda está vazia.")]

    ja = pesquisa.ancoras.filter(
        hash_ancorado=ultimo.hash, estado__in=[AncoraAuditoria.Estado.PENDENTE,
                                               AncoraAuditoria.Estado.CONFIRMADA]).first()
    if ja:
        return [("aviso", f"A ponta atual já está ancorada (âncora de {ja.momento:%d/%m/%Y}).")]

    ator = ""
    if usuario is not None and getattr(usuario, "is_authenticated", False):
        ator = usuario.get_username()

    ancora = AncoraAuditoria(
        pesquisa=pesquisa, sequencia_ancorada=ultimo.sequencia, hash_ancorado=ultimo.hash,
        ator=ator)
    try:
        ancora.prova = _carimbar(ultimo.hash, calendarios, tempo_limite)
        ancora.estado = AncoraAuditoria.Estado.PENDENTE
        ancora.detalhe = "Aguardando a atestação no Bitcoin (algumas horas)."
        ancora.save()
    except Exception as erro:  # rede fora, calendário fora, formato inesperado
        ancora.estado = AncoraAuditoria.Estado.FALHOU
        ancora.detalhe = str(erro)[:300]
        ancora.save()
        return [("erro",
                 f"Não foi possível carimbar agora ({erro}). O estudo segue normalmente — "
                 f"anote o hash da ponta ({ultimo.hash[:16]}…) fora da plataforma e tente "
                 f"o carimbo depois.")]

    return [("sucesso",
             f"Ponta da cadeia carimbada até o evento #{ultimo.sequencia}. A prova fica "
             f"pendente até a confirmação no Bitcoin — o serviço de ancoragem confere isso "
             f"sozinho nas próximas rodadas.")]


def _carimbar(hash_hex, calendarios, tempo_limite):
    """Submete o hash aos calendários e devolve a prova serializada."""
    from opentimestamps.calendar import RemoteCalendar
    from opentimestamps.core.timestamp import DetachedTimestampFile, Timestamp
    from opentimestamps.core.op import OpSHA256
    from opentimestamps.core.serialize import BytesSerializationContext

    digest_bytes = bytes.fromhex(hash_hex)
    timestamp = Timestamp(digest_bytes)

    erros = []
    for url in calendarios:
        try:
            calendario = RemoteCalendar(url)
            calendario.timeout = tempo_limite
            timestamp.merge(calendario.submit(digest_bytes))
        except Exception as erro:
            erros.append(f"{url}: {erro}")
    if not timestamp.attestations and not timestamp.ops:
        raise RuntimeError("; ".join(erros) or "nenhum calendário respondeu")

    detached = DetachedTimestampFile(OpSHA256(), timestamp)
    contexto = BytesSerializationContext()
    detached.serialize(contexto)
    return contexto.getbytes()


def atualizar_ancoras(pesquisa=None):
    """Promove âncoras pendentes a confirmadas quando o Bitcoin já as atestou."""
    from .models import AncoraAuditoria

    consulta = AncoraAuditoria.objects.filter(estado=AncoraAuditoria.Estado.PENDENTE)
    if pesquisa is not None:
        consulta = consulta.filter(pesquisa=pesquisa)

    mensagens = []
    for ancora in consulta:
        try:
            confirmada, detalhe = _conferir_atestacao(bytes(ancora.prova or b""))
        except Exception as erro:
            mensagens.append(("aviso", f"Âncora #{ancora.pk}: não deu para conferir ({erro})."))
            continue
        if confirmada:
            ancora.estado = AncoraAuditoria.Estado.CONFIRMADA
            ancora.detalhe = detalhe
            ancora.save(update_fields=["estado", "detalhe"])
            mensagens.append(("sucesso", f"Âncora #{ancora.pk} confirmada: {detalhe}"))
        else:
            mensagens.append(("aviso", f"Âncora #{ancora.pk} ainda pendente."))
    if not mensagens:
        mensagens.append(("aviso", "Nenhuma âncora pendente."))
    return mensagens


def _conferir_atestacao(prova):
    """A prova já contém atestação do Bitcoin?"""
    from opentimestamps.core.notary import BitcoinBlockHeaderAttestation, PendingAttestation
    from opentimestamps.core.serialize import BytesDeserializationContext
    from opentimestamps.core.timestamp import DetachedTimestampFile

    if not prova:
        return False, "sem prova guardada"
    detached = DetachedTimestampFile.deserialize(BytesDeserializationContext(prova))
    for _msg, atestacao in detached.timestamp.all_attestations():
        if isinstance(atestacao, BitcoinBlockHeaderAttestation):
            return True, f"atestada no bloco Bitcoin {atestacao.height}"
        if isinstance(atestacao, PendingAttestation):
            continue
    return False, "ainda só com atestação pendente"
