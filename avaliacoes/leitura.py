"""Leitura de arquivos de dados e inferência do que fazer com cada campo.

Aceita JSON, CSV e Parquet, e normaliza tudo para uma lista de dicionários — a
partir daí o resto da plataforma não sabe de que formato veio.

A inferência de esquema existe para que o assistente possa propor uma tela
inicial em vez de exigir que o pesquisador descreva campo a campo. As sugestões
são palpites explícitos, sempre revisáveis na etapa seguinte.
"""
import csv
import io
import json

FORMATOS = {"json": "JSON", "csv": "CSV", "parquet": "Parquet"}

# Um texto longo é para ler, não para bater o olho: vira citação em bloco. Um
# texto curto no primeiro campo costuma ser o objeto avaliado, e ganha destaque.
LIMITE_TEXTO_LONGO = 180


def detectar_formato(nome_arquivo):
    nome = (nome_arquivo or "").lower()
    for extensao in ("json", "csv", "parquet"):
        if nome.endswith("." + extensao):
            return extensao
    return ""


def ler_arquivo(conteudo, nome_arquivo):
    """Devolve (registros, formato). Levanta ValueError com mensagem legível."""
    formato = detectar_formato(nome_arquivo)
    if not formato:
        raise ValueError(
            f"Não reconheci o formato de '{nome_arquivo}'. Use .json, .csv ou .parquet."
        )
    if formato == "parquet":
        return _ler_parquet(conteudo), formato

    try:
        texto = conteudo.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"'{nome_arquivo}' não está em UTF-8.")

    if formato == "csv":
        registros = list(csv.DictReader(io.StringIO(texto)))
        if not registros:
            raise ValueError(f"'{nome_arquivo}' não tem linhas além do cabeçalho.")
        return registros, formato

    try:
        dados = json.loads(texto)
    except json.JSONDecodeError as erro:
        raise ValueError(f"JSON inválido em '{nome_arquivo}': {erro}")
    if isinstance(dados, dict):
        dados = dados.get("itens") or dados.get("items") or dados.get("data") or []
    if not isinstance(dados, list):
        raise ValueError(
            f"'{nome_arquivo}' precisa ser uma lista de objetos, ou um objeto com \"itens\"."
        )
    if dados and not isinstance(dados[0], dict):
        raise ValueError(f"'{nome_arquivo}': a lista precisa conter objetos, não valores soltos.")
    return dados, formato


def _ler_parquet(conteudo):
    try:
        import pyarrow.parquet as pq
    except ImportError:
        raise ValueError(
            "Leitura de Parquet exige o pacote pyarrow, que não está instalado. "
            "Converta o arquivo para JSON ou CSV, ou instale a dependência opcional."
        )
    try:
        tabela = pq.read_table(io.BytesIO(conteudo))
    except Exception as erro:
        raise ValueError(f"Não consegui ler o Parquet: {erro}")
    return tabela.to_pylist()


def _amostra_de_valores(registros, chave, limite=40):
    valores = []
    for registro in registros[:limite]:
        valor = registro.get(chave) if isinstance(registro, dict) else None
        if valor not in (None, "", [], {}):
            valores.append(valor)
    return valores


def inferir_esquema(registros, limite=200):
    """Descreve cada campo encontrado e sugere como exibi-lo."""
    amostra = registros[:limite]
    chaves = []
    for registro in amostra:
        if isinstance(registro, dict):
            for chave in registro:
                if chave not in chaves:
                    chaves.append(chave)

    campos = []
    for posicao, chave in enumerate(chaves):
        valores = _amostra_de_valores(amostra, chave)
        presentes = sum(
            1 for r in amostra
            if isinstance(r, dict) and r.get(chave) not in (None, "", [], {})
        )
        exemplo = valores[0] if valores else ""
        comprimento = (
            sum(len(str(v)) for v in valores) / len(valores) if valores else 0
        )
        campos.append({
            "chave": chave,
            "rotulo": _rotulo_legivel(chave),
            "tipo": _sugerir_tipo(exemplo, comprimento, posicao),
            "exibir": _sugerir_exibir(chave, presentes, len(amostra)),
            "presentes": presentes,
            "total": len(amostra),
            "pct": round(100 * presentes / len(amostra)) if amostra else 0,
            "exemplo": str(exemplo)[:160],
            "comprimento_medio": round(comprimento),
        })
    return campos


def _rotulo_legivel(chave):
    return str(chave).replace("_", " ").replace(".", " › ").strip().capitalize()


def _sugerir_tipo(exemplo, comprimento, posicao):
    if isinstance(exemplo, (list, tuple)):
        return "lista"
    if isinstance(exemplo, dict):
        return "json"
    if comprimento > LIMITE_TEXTO_LONGO:
        return "citacao"
    if posicao == 0:
        return "destaque"
    return "texto"


def _sugerir_exibir(chave, presentes, total):
    """Campos de identificação interna e campos quase sempre vazios ficam fora
    por padrão: mostrar um id ao avaliador só ocupa espaço, e um campo raro
    aparece em uns itens e não em outros, o que sugere diferenças entre
    populações que na verdade são lacunas de dados."""
    nome = str(chave).lower()
    if nome in {"id", "_id", "uuid", "indice", "index", "chave", "key"}:
        return False
    if total and presentes / total < 0.1:
        return False
    return True
