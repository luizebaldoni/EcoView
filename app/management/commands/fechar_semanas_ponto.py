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

        usuarios = list(get_user_model().objects.filter(is_active=True).filter(
            Q(cartaorfid__isnull=False) | Q(registros_ponto__isnull=False)
        ).filter(
            Q(perfil__isnull=True) | Q(perfil__conta_principal__isnull=True)
        ).distinct().order_by('pk'))
        fechamentos_pendentes = []
        if inicio:
            inicio = inicio_semana(inicio)
            ultima_semana_solicitada = inicio_semana(fim)
            semanas_solicitadas = []
            while inicio <= ultima_semana_solicitada:
                semanas_solicitadas.append(inicio)
                inicio += timedelta(days=7)
            fechamentos_pendentes = [
                (usuario, semana) for usuario in usuarios for semana in semanas_solicitadas
            ]
        else:
            # Fecha semanas pendentes desde o último snapshot, inclusive após timer interrompido.
            ultima_semana_completa = semana_atual - timedelta(days=7)
            for usuario in usuarios:
                ultima = usuario.fechamentos_semanais.order_by('-semana_inicio').values_list(
                    'semana_inicio', flat=True
                ).first()
                proxima = ultima + timedelta(days=7) if ultima else ultima_semana_completa
                while proxima <= ultima_semana_completa:
                    fechamentos_pendentes.append((usuario, proxima))
                    proxima += timedelta(days=7)

        criados = 0
        for usuario, semana in fechamentos_pendentes:
            _, criado = fechar_semana(usuario, semana)
            criados += int(criado)
        self.stdout.write(self.style.SUCCESS(f'{criados} fechamento(s) semanal(is) criado(s).'))
