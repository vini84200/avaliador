"""Imprime a análise de uma pesquisa no terminal (mesmos números da tela)."""
from django.core.management.base import BaseCommand, CommandError

from avaliacoes.analise import montar_analise
from avaliacoes.models import Pesquisa


class Command(BaseCommand):
    help = "Análise estatística de uma pesquisa."

    def add_arguments(self, parser):
        parser.add_argument("slug")

    def handle(self, *args, **opcoes):
        try:
            pesquisa = Pesquisa.objects.get(slug=opcoes["slug"])
        except Pesquisa.DoesNotExist:
            raise CommandError(f"Pesquisa '{opcoes['slug']}' não existe.")

        dados = montar_analise(pesquisa)
        self.stdout.write(f"\n{pesquisa.nome} — {dados['total_respostas']} julgamentos")
        if dados["cega"]:
            self.stdout.write(self.style.WARNING("Análise cega: populações identificadas por código."))

        for bloco in dados["perguntas"]:
            self.stdout.write(f"\n=== {bloco['pergunta'].texto}")
            for linha in bloco["por_populacao"]:
                d = linha.get("descritivas")
                if d and d.get("n"):
                    ic = d.get("ic95_mediana")
                    faixa = f" IC95 {ic}" if ic else ""
                    self.stdout.write(
                        f"  {linha['rotulo']:<28} n={d['n']:<5} mediana={d['mediana']}{faixa} "
                        f"IQR={d['q1']}–{d['q3']} média={d['media']}"
                    )
                else:
                    self.stdout.write(f"  {linha['rotulo']:<28} n={linha['n']}")
            if bloco["comparacao"]:
                g = bloco["comparacao"]["global"]
                self.stdout.write(f"  Kruskal-Wallis: H={g['h']} gl={g['gl']} p={g['p']}")
                for par in bloco["comparacao"]["pares"]:
                    self.stdout.write(
                        f"    {par['rotulo']:<14} p={par['p']} p_holm={par['p_ajustado']} "
                        f"delta={par['delta']} ({par['magnitude']})"
                    )
            self.stdout.write(f"  alpha de Krippendorff: {bloco['alpha']} — {bloco['alpha_leitura']}")

        self.stdout.write("\n=== Problemas marcados")
        for linha in dados["rotulos"]:
            celulas = "  ".join(
                f"{c['rotulo']}: {c['taxa']}%" if c["taxa"] is not None else f"{c['rotulo']}: —"
                for c in linha["celulas"]
            )
            self.stdout.write(f"  {linha['rotulo'].nome:<40} {celulas}")

        self.stdout.write("\n=== Avaliadores")
        for a in dados["avaliadores"]:
            self.stdout.write(
                f"  {str(a['participacao'].avaliador):<18} {a['feitas']}/{a['total']} "
                f"ouro={a['ouro_taxa']}% reteste={a['reteste'].get('taxa_identica')} "
                f"tempo_mediano={a['tempo_mediano']}s"
            )
