"""Reservado: o grupo Pesquisador é montado pelo sinal `post_migrate` em
`apps.py`, não aqui.

Uma migração de dados não serve para isso: ela roda antes de o Django criar os
objetos `Permission` da própria aplicação, então a consulta volta vazia e o
grupo nasce sem permissão alguma — uma falha silenciosa que só aparece quando
alguém tenta usar a conta.
"""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("avaliacoes", "0004_participacao_excluida_participacao_motivo_exclusao_and_more"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]
    operations = []
