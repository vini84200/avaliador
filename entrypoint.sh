#!/bin/sh
set -e

echo "Aguardando o banco..."
until python -c "
import os, sys
import psycopg
try:
    psycopg.connect(
        dbname=os.environ['POSTGRES_DB'], user=os.environ['POSTGRES_USER'],
        password=os.environ['POSTGRES_PASSWORD'], host=os.environ.get('POSTGRES_HOST','db'),
    ).close()
except Exception as erro:
    print(erro, file=sys.stderr); sys.exit(1)
" 2>/dev/null; do sleep 1; done

python manage.py migrate --noinput

# Cria a conta de coordenação só se ainda não existir — nunca sobrescreve senha.
if [ -n "$DJANGO_SUPERUSER_USERNAME" ]; then
  python manage.py shell -c "
from django.contrib.auth import get_user_model
import os
U = get_user_model()
nome = os.environ['DJANGO_SUPERUSER_USERNAME']
if not U.objects.filter(username=nome).exists():
    U.objects.create_superuser(nome, os.environ.get('DJANGO_SUPERUSER_EMAIL',''), os.environ['DJANGO_SUPERUSER_PASSWORD'])
    print(f'Superusuário {nome} criado.')
"
fi

exec "$@"
