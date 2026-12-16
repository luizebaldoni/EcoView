from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils.dateparse import parse_date

from app.services.ponto_service import fechar_semana, inicio_semana


class Command(BaseCommand):
    help = 'Cria fechamentos semanais idempotentes (semana iniciada no domingo).'

    def add_arguments(self, parser):
        parser.add_argument('--inicio', help='Data inicial da faixa a fechar (AAAA-MM-DD).')
        parser.add_argument('--fim', help='Data final da faixa a fechar (AAAA-MM-DD).')

    def handle(self, *args, **options):
        inicio = parse_date(options['inicio']) if options['inicio'] else None
        fim = parse_date(options['fim']) if options['fim'] else None
        if options['inicio'] and not inicio or options['fim'] and not fim:
            raise CommandError('Datas devem usar o formato AAAA-MM-DD.')
        if bool(inicio) != bool(fim) or (inicio and fim < inicio):
            raise CommandError('Informe início e fim válidos juntos.')
        from django.utils import timezone
        semana_atual = inicio_semana(timezone.localdate())
        if inicio and inicio_semana(fim) >= semana_atual:
            raise CommandError('Só é permitido fechar semanas completas anteriores à semana atual.')

        usuarios = get_user_model().objects.filter(is_active=True).filter(
            Q(perfil__role='ic') | Q(groups__name='ic') | Q(cartaorfid__isnull=False)
        ).distinct().order_by('pk')
        if inicio:
            inicio = inicio_semana(inicio)
            ultima_semana_solicitada = inicio_semana(fim)
            semanas = []
            while inicio <= ultima_semana_solicitada:
                semanas.append(inicio)
                inicio += timedelta(days=7)
        else:
            # Sem argumentos, fecha a semana anterior completa.
            semanas = [semana_atual - timedelta(days=7)]

        criados = 0
        for semana in semanas:
            for usuario in usuarios.iterator():
                _, criado = fechar_semana(usuario, semana)
                criados += int(criado)
        self.stdout.write(self.style.SUCCESS(f'{criados} fechamento(s) semanal(is) criado(s).'))

