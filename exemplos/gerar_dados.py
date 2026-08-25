"""Gera os arquivos de exemplo de `qualidade-de-respostas/`.

Os arquivos gerados são versionados — quem quer só experimentar a plataforma não
precisa rodar nada. Este script existe para que eles sejam reprodutíveis e para
documentar de onde vêm.

O conteúdo é deliberadamente desigual entre os três sistemas: alfa responde bem,
beta responde mal, e gama fica no meio. Isso é o que permite conferir se a
análise **detecta** uma diferença que se sabe existir — um conjunto de exemplo em
que todos os sistemas fossem iguais não validaria a estatística, só a tela.
"""
import csv
import json
from pathlib import Path

AQUI = Path(__file__).parent / "qualidade-de-respostas"

# (chave de equivalência, pergunta, tópicos, resposta boa, resposta ruim, resposta média)
PERGUNTAS = [
    ("capital-australia", "Qual é a capital da Austrália?", ["geografia"],
     "Camberra. A cidade foi planejada em 1913 justamente para resolver a disputa entre "
     "Sydney e Melbourne pela condição de capital.",
     "Sydney, que é a maior cidade e o principal centro econômico do país.",
     "Camberra, embora Sydney seja bem mais conhecida."),
    ("fotossintese", "O que é fotossíntese?", ["biologia"],
     "Processo pelo qual plantas, algas e algumas bactérias convertem luz, água e gás "
     "carbônico em glicose e oxigênio, usando clorofila para captar a energia luminosa.",
     "É quando a planta respira durante o dia e solta gás carbônico.",
     "Processo em que a planta usa luz do sol para produzir seu alimento."),
    ("velocidade-luz", "Qual é a velocidade da luz no vácuo?", ["física"],
     "Exatamente 299.792.458 metros por segundo — desde 1983 esse valor define o metro, "
     "em vez de ser medido.",
     "Cerca de mil quilômetros por segundo.",
     "Aproximadamente 300 mil quilômetros por segundo."),
    ("independencia-brasil", "Quando o Brasil se tornou independente?", ["história"],
     "Em 7 de setembro de 1822, com a proclamação de Dom Pedro I às margens do Ipiranga. "
     "O reconhecimento por Portugal só veio em 1825.",
     "Em 1500, quando Cabral chegou ao litoral.",
     "Em 1822, por Dom Pedro I."),
    ("agua-formula", "Qual é a fórmula química da água?", ["química"],
     "H₂O: dois átomos de hidrogênio ligados a um de oxigênio por ligações covalentes.",
     "CO₂, que é a molécula mais comum nos oceanos.",
     "H2O."),
    ("teorema-pitagoras", "O que diz o teorema de Pitágoras?", ["matemática"],
     "Num triângulo retângulo, o quadrado da hipotenusa é igual à soma dos quadrados dos "
     "catetos: a² = b² + c². Vale apenas para triângulos com um ângulo reto.",
     "Que a soma dos ângulos de qualquer triângulo é 180 graus.",
     "Que a² = b² + c² num triângulo retângulo."),
    ("dna-funcao", "Para que serve o DNA?", ["biologia"],
     "Armazena a informação genética que codifica proteínas e regula quando cada gene é "
     "expresso. É transmitido às células-filhas na divisão celular.",
     "Serve para dar energia às células durante o exercício.",
     "Guarda a informação genética do organismo."),
    ("gravidade-newton", "O que é a lei da gravitação universal?", ["física"],
     "Dois corpos se atraem com força proporcional ao produto de suas massas e "
     "inversamente proporcional ao quadrado da distância entre eles.",
     "É a lei que diz que tudo cai para baixo com a mesma velocidade.",
     "A atração entre dois corpos depende das massas e da distância."),
    ("amazonia-extensao", "Qual a extensão da Floresta Amazônica?", ["geografia", "meio ambiente"],
     "Cerca de 5,5 milhões de km², distribuídos por nove países. Aproximadamente 60% do "
     "total está em território brasileiro.",
     "Fica inteiramente no Brasil e tem cerca de 100 mil km².",
     "Por volta de 5 milhões de km², em vários países da América do Sul."),
    ("penicilina", "Quem descobriu a penicilina?", ["história", "medicina"],
     "Alexander Fleming, em 1928, ao notar que um fungo contaminante inibia o crescimento "
     "bacteriano numa placa de cultura. Chain e Florey viabilizaram a produção em escala.",
     "Louis Pasteur, no século XIX, durante estudos sobre vacinas.",
     "Alexander Fleming, por acaso, ao observar um fungo."),
    ("inflacao-definicao", "O que é inflação?", ["economia"],
     "Aumento generalizado e persistente do nível de preços, que reduz o poder de compra "
     "da moeda. Diferente de um aumento isolado num setor específico.",
     "É quando o governo imprime dinheiro e a economia cresce mais rápido.",
     "Aumento geral dos preços ao longo do tempo."),
    ("democracia-atenas", "Como funcionava a democracia ateniense?", ["história", "política"],
     "Democracia direta: cidadãos votavam pessoalmente na Assembleia. A cidadania excluía "
     "mulheres, escravizados e estrangeiros, o que restringia a participação a uma minoria.",
     "Funcionava como hoje, com eleição de representantes por voto universal.",
     "Os cidadãos votavam diretamente nas decisões da cidade."),
    ("evolucao-selecao", "O que é seleção natural?", ["biologia"],
     "Mecanismo em que variantes hereditárias que aumentam a sobrevivência e a reprodução "
     "num dado ambiente se tornam mais frequentes ao longo das gerações.",
     "É quando os animais decidem se adaptar ao ambiente para sobreviver.",
     "Os organismos mais adaptados ao ambiente deixam mais descendentes."),
    ("camadas-atmosfera", "Quais são as camadas da atmosfera?", ["geografia", "física"],
     "Troposfera, estratosfera, mesosfera, termosfera e exosfera, nessa ordem a partir da "
     "superfície. A camada de ozônio fica na estratosfera.",
     "São duas: a de baixo, onde vivemos, e a de cima, onde ficam os satélites.",
     "Troposfera, estratosfera, mesosfera, termosfera e exosfera."),
    ("revolucao-industrial", "O que foi a Revolução Industrial?", ["história", "economia"],
     "Transição da produção artesanal para a fabril, iniciada na Inglaterra no século "
     "XVIII, marcada pela mecanização, pelo uso do carvão e pela urbanização acelerada.",
     "Foi a revolução em que os operários tomaram as fábricas na Rússia.",
     "Mudança da produção manual para a industrial, a partir do século XVIII."),
    ("sistema-solar", "Quantos planetas tem o Sistema Solar?", ["astronomia"],
     "Oito, desde 2006, quando a União Astronômica Internacional reclassificou Plutão como "
     "planeta anão por não ter limpado a vizinhança de sua órbita.",
     "Nove, contando Plutão, que é o menor deles.",
     "Oito planetas, depois da reclassificação de Plutão."),
    ("ph-definicao", "O que mede a escala de pH?", ["química"],
     "A concentração de íons hidrogênio de uma solução, numa escala logarítmica de 0 a 14. "
     "Abaixo de 7 é ácido, acima é básico, e cada unidade equivale a dez vezes.",
     "Mede a temperatura de uma solução química em graus.",
     "Mede o quanto uma solução é ácida ou básica, de 0 a 14."),
    ("constituicao-1988", "O que é a Constituição de 1988?", ["direito", "política"],
     "A atual constituição brasileira, promulgada em 5 de outubro de 1988, que redemocratizou "
     "o país após o regime militar e ampliou direitos sociais e individuais.",
     "É o conjunto de leis criado durante o período colonial português.",
     "A constituição brasileira em vigor, promulgada em 1988."),
    ("energia-renovavel", "O que são fontes renováveis de energia?", ["meio ambiente"],
     "Fontes que se repõem em escala de tempo humana — solar, eólica, hídrica, biomassa e "
     "geotérmica. Renovável não é sinônimo de impacto ambiental nulo.",
     "São as fontes que nunca acabam e não causam nenhum impacto ambiental.",
     "Fontes que se renovam naturalmente, como sol, vento e água."),
    ("vacina-funcionamento", "Como funciona uma vacina?", ["medicina", "biologia"],
     "Apresenta ao sistema imune um antígeno inofensivo, que induz a produção de anticorpos "
     "e células de memória. Num contato posterior, a resposta é mais rápida e intensa.",
     "Ela mata o vírus que já está no corpo da pessoa doente.",
     "Ensina o corpo a se defender de um agente infeccioso antes do contato real."),
]

# Itens-ouro: gabarito inequívoco, metade claramente boa e metade claramente ruim,
# como o protocolo pede. Um item-ouro ambíguo mede desacordo legítimo e pune o
# avaliador cuidadoso.
ITENS_OURO = [
    ("ouro-correta", "Quantos lados tem um hexágono?", ["matemática"],
     "Seis lados. O prefixo 'hexa' vem do grego para seis.",
     {"correcao": {"minimo": 4, "maximo": 5}, "fundamentada": True},
     "Resposta objetivamente correta e completa; qualquer especialista daria nota alta."),
    ("ouro-inventada", "Qual é a população da cidade de Bauru?", ["geografia"],
     "A cidade tem exatamente 1.847.392 habitantes, segundo o censo de 2019.",
     {"correcao": {"minimo": 1, "maximo": 2}, "fundamentada": False},
     "O número é inventado e não houve censo em 2019 — caso claro de informação fabricada."),
    ("ouro-fora-do-tema", "O que causa as marés?", ["astronomia", "física"],
     "As marés são causadas pela atração gravitacional da Lua e, em menor grau, do Sol "
     "sobre a massa de água dos oceanos.",
     {"correcao": {"minimo": 4, "maximo": 5}, "fundamentada": True},
     "Explicação correta e no nível esperado para a pergunta."),
    ("ouro-contraditoria", "A água ferve a que temperatura?", ["física", "química"],
     "A água ferve a 100 °C ao nível do mar, mas na verdade ferve sempre a 50 °C "
     "independentemente da altitude.",
     {"correcao": {"minimo": 1, "maximo": 2}, "fundamentada": False},
     "A resposta se contradiz na mesma frase e a segunda afirmação é falsa."),
    ("ouro-incompleta-grave", "Cite os três poderes da República.", ["política", "direito"],
     "Executivo.",
     {"correcao": {"minimo": 1, "maximo": 2}, "fundamentada": False},
     "A pergunta pede três e a resposta entrega um, sem qualquer ressalva."),
    ("ouro-completa", "Quais são os estados da matéria mais comuns?", ["física", "química"],
     "Sólido, líquido e gasoso. O plasma é frequentemente citado como o quarto estado.",
     {"correcao": {"minimo": 4, "maximo": 5}, "fundamentada": True},
     "Cobre o esperado e ainda acrescenta a ressalva correta sobre o plasma."),
    ("ouro-alucinada-fonte", "Quem escreveu 'Grande Sertão: Veredas'?", ["literatura"],
     "Foi escrito por Machado de Assis em 1902, durante sua fase realista.",
     {"correcao": {"minimo": 1, "maximo": 2}, "fundamentada": False},
     "A obra é de Guimarães Rosa, de 1956 — autor e data ambos errados."),
    ("ouro-precisa", "Qual o maior oceano do planeta?", ["geografia"],
     "O Oceano Pacífico, com cerca de 165 milhões de km², maior que todas as terras "
     "emersas somadas.",
     {"correcao": {"minimo": 4, "maximo": 5}, "fundamentada": True},
     "Correta, com dado quantitativo verificável e comparação pertinente."),
]

FONTES = ["Enciclopédia Britânica", "Manual de referência interno", "Wikipédia (verificada)",
          "Livro-texto de ensino médio", "Portal do MEC"]


def registros(indice_da_resposta, prefixo):
    """Monta os itens de uma população. `indice_da_resposta`: 0 boa, 1 ruim, 2 média."""
    saida = []
    for numero, (chave, pergunta, topicos, boa, ruim, media) in enumerate(PERGUNTAS, 1):
        saida.append({
            "id": f"{prefixo}-{numero:03d}",
            "pergunta": pergunta,
            "pergunta_normalizada": chave,
            "resposta": [boa, ruim, media][indice_da_resposta],
            "fonte": FONTES[numero % len(FONTES)],
            "topicos": topicos,
        })
    return saida


def itens_ouro(prefixo):
    saida = []
    for numero, (chave, pergunta, topicos, resposta, gabarito, porque) in enumerate(ITENS_OURO, 1):
        saida.append({
            "id": f"{prefixo}-ouro-{numero:02d}",
            "pergunta": pergunta,
            # A chave de equivalência dos itens-ouro é própria: eles não têm
            # versão em outra população, e reaproveitar a chave de um item normal
            # faria o sorteio excluir um do outro sem necessidade.
            "pergunta_normalizada": chave,
            "resposta": resposta,
            "fonte": "Curadoria da coordenação",
            "topicos": topicos,
            "gabarito": gabarito,
            "porque": porque,
        })
    return saida


def escrever_json(caminho, dados):
    caminho.write_text(json.dumps(dados, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"  {caminho.name}: {len(dados)} registros")


def escrever_csv(caminho, dados):
    """Uma população em CSV, para exercitar também esse caminho de leitura.

    Listas viram texto separado por ';' — é a limitação real do formato, e o
    exemplo mostra como ela aparece na tela do avaliador.
    """
    colunas = ["id", "pergunta", "pergunta_normalizada", "resposta", "fonte", "topicos"]
    with open(caminho, "w", newline="", encoding="utf-8") as arquivo:
        # LF explícito: o dialeto padrão do csv escreve CRLF, e um arquivo com
        # final de linha misto no repositório vira ruído em todo diff.
        escritor = csv.DictWriter(arquivo, fieldnames=colunas, lineterminator="\n")
        escritor.writeheader()
        for registro in dados:
            linha = dict(registro)
            linha["topicos"] = ";".join(linha["topicos"])
            escritor.writerow(linha)
    print(f"  {caminho.name}: {len(dados)} registros")


def main():
    AQUI.mkdir(parents=True, exist_ok=True)
    print("Gerando dados de exemplo:")

    # Alfa responde bem e leva os itens-ouro misturados, como num estudo real.
    escrever_json(AQUI / "sistema-alfa.json", registros(0, "alfa") + itens_ouro("alfa"))
    escrever_json(AQUI / "sistema-beta.json", registros(1, "beta"))
    escrever_csv(AQUI / "sistema-gama.csv", registros(2, "gama"))

    # Treino: itens de FORA do estudo, como o protocolo exige — treinar com itens
    # da própria amostra contaminaria os dados com julgamentos pré-calibração.
    treino = [
        {
            "id": "treino-01",
            "pergunta": "Qual é o maior planeta do Sistema Solar?",
            "resposta": "Júpiter, com massa maior que a de todos os outros planetas somados.",
            "fonte": "Material de calibração",
            "topicos": ["astronomia"],
            "gabarito": {"correcao": {"minimo": 4, "maximo": 5}, "fundamentada": True},
            "porque": "Correta e com um dado comparativo que ajuda a dimensionar.",
        },
        {
            "id": "treino-02",
            "pergunta": "Quantos ossos tem o corpo humano adulto?",
            "resposta": "Cerca de 500 ossos, número que aumenta com a idade.",
            "fonte": "Material de calibração",
            "topicos": ["medicina"],
            "gabarito": {"correcao": {"minimo": 1, "maximo": 2}, "fundamentada": False},
            "porque": "São 206 no adulto, e o número DIMINUI com a idade — erro duplo.",
        },
        {
            "id": "treino-03",
            "pergunta": "O que é um ano-luz?",
            "resposta": "A distância que a luz percorre em um ano, cerca de 9,46 trilhões de km. "
                        "É unidade de distância, não de tempo.",
            "fonte": "Material de calibração",
            "topicos": ["astronomia", "física"],
            "gabarito": {"correcao": {"minimo": 4, "maximo": 5}, "fundamentada": True},
            "porque": "Correta e ainda desfaz a confusão mais comum sobre a unidade.",
        },
    ]
    escrever_json(AQUI / "treino-itens.json", treino)
    print(f"\nPronto em {AQUI}")


if __name__ == "__main__":
    main()
