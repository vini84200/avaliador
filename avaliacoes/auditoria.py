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
import hashlib
import json

from django.db import transaction
from django.utils import timezone

# Hash de partida da cadeia. Só precisa ser um valor fixo e reconhecível.
GENESE = "0" * 64


def canonicalizar(valor):
    """Serialização canônica — a verificação depende de reproduzi-la byte a byte."""
    return json.dumps(
        valor, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )


def calcular_hash(sequencia, momento, ator, tipo, dados, hash_anterior):
    """O hash de um evento. Alterar a ordem ou o formato aqui invalida o passado."""
    corpo = canonicalizar({
        "sequencia": sequencia,
        "momento": momento.isoformat() if hasattr(momento, "isoformat") else str(momento),
        "ator": ator or "",
        "tipo": tipo,
        "dados": dados,
        "hash_anterior": hash_anterior,
    })
    return hashlib.sha256(corpo.encode("utf-8")).hexdigest()


def digest(valor):
    """Hash de um objeto qualquer, pela mesma serialização canônica."""
    return hashlib.sha256(canonicalizar(valor).encode("utf-8")).hexdigest()


@transaction.atomic
def registrar(pesquisa, tipo, dados=None, usuario=None):
    """Acrescenta um evento à cadeia da pesquisa.

    `select_for_update` na última linha serializa quem escreve: dois eventos
    concorrentes pegando o mesmo `hash_anterior` produziriam uma bifurcação
    silenciosa, que é exatamente o tipo de furo que a cadeia deveria denunciar.
    """
    from .models import EventoAuditoria

    ultimo = (
        EventoAuditoria.objects.select_for_update()
        .filter(pesquisa=pesquisa).order_by("-sequencia").first()
    )
    sequencia = (ultimo.sequencia + 1) if ultimo else 1
    hash_anterior = ultimo.hash if ultimo else GENESE
    momento = timezone.now()
    dados = dados or {}
    ator = ""
    if usuario is not None and getattr(usuario, "is_authenticated", False):
        ator = usuario.get_username()

    return EventoAuditoria.objects.create(
        pesquisa=pesquisa, sequencia=sequencia, momento=momento, ator=ator,
        tipo=tipo, dados=dados, hash_anterior=hash_anterior,
        hash=calcular_hash(sequencia, momento, ator, tipo, dados, hash_anterior),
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
                                 evento.tipo, evento.dados, evento.hash_anterior)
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
