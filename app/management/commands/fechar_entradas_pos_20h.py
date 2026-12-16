from django.core.management.base import BaseCommand

from app.services.ponto_service import fechar_entradas_pos_20h


class Command(BaseCommand):
    help = 'Fecha entradas abertas registradas às 20h ou depois, sem contabilizar permanência.'

    def handle(self, *args, **options):
        total = fechar_entradas_pos_20h()
        self.stdout.write(self.style.SUCCESS(f'{total} entrada(s) fechada(s) automaticamente.'))

