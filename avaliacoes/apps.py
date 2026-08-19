from django.apps import AppConfig
from django.db.models.signals import post_migrate


class AvaliacoesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "avaliacoes"
    verbose_name = "Avaliações"

    def ready(self):
        # O grupo é montado por sinal, e não por migração de dados, porque as
        # permissões só existem depois que TODAS as migrações rodam: uma
        # migração de dados que consulte `Permission` encontra a tabela vazia e
        # cria um grupo sem poder nenhum — falha silenciosa, que só aparece
        # quando alguém tenta usar a conta.
        post_migrate.connect(sincronizar_grupo_pesquisador, sender=self)


# (modelo, ações). "view" sem "change" nas respostas é deliberado: resultado de
# avaliação não deve ser editável por quem conduz o estudo.
PERMISSOES_PESQUISADOR = [
    ("pesquisa", ["add", "change", "view", "delete"]),
    ("populacao", ["add", "change", "view", "delete"]),
    ("item", ["add", "change", "view", "delete"]),
    ("pergunta", ["add", "change", "view", "delete"]),
    ("rotulo", ["add", "change", "view", "delete"]),
    ("participacao", ["add", "change", "view", "delete"]),
    ("atribuicao", ["view", "delete"]),
    ("resposta", ["view"]),
    ("respostapergunta", ["view"]),
    ("respostarotulo", ["view"]),
]


def sincronizar_grupo_pesquisador(sender=None, **kwargs):
    from django.contrib.auth.models import Group, Permission

    grupo, _ = Group.objects.get_or_create(name="Pesquisador")
    codigos = [f"{acao}_{modelo}" for modelo, acoes in PERMISSOES_PESQUISADOR for acao in acoes]
    grupo.permissions.set(
        Permission.objects.filter(codename__in=codigos, content_type__app_label="avaliacoes")
    )
