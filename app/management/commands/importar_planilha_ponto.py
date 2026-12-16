import csv
import re
import unicodedata
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zipfile import BadZipFile

from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.utils.datetime import from_excel

from app.models import (
    CalendarioRegra, CartaoRFID, FechamentoSemanal, GradeHorario,
    Justificativa, PerfilUsuario, RegistroPonto,
)
from app.services.ponto_service import calcular_meta_ajustada, inicio_semana
from scripts.seed_ic_cards import ALUNOS


FILES = {
    'registros': 'RFID_Registros.csv',
    'historico': 'RFID_Histórico_Semanal.csv',
    'grade': 'RFID_GRADE_HORARIOS.csv',
    'calendario': 'RFID_Calendario.csv',
    'justificativas': 'RFID_Justificativas.csv',
    'banco': 'RFID_Banco_de_Horas.csv',
}


def norm(value):
    value = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '', value)


def cell(row, *aliases, default=''):
    normalized = {norm(key): value for key, value in row.items()}
    for alias in aliases:
        value = normalized.get(norm(alias))
        if value is not None and str(value).strip():
            return str(value).strip()
    return default


def parse_date(value):
    value = str(value or '').strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%m/%d/%Y'):
        try:
            return datetime.strptime(value[:10], fmt).date()
        except ValueError:
            pass
    return None


def parse_time(value):
    value = str(value or '').strip()
    for fmt in ('%H:%M:%S', '%H:%M'):
        try:
            return datetime.strptime(value, fmt).time()
        except ValueError:
            pass
    return None


def seconds(value):
    value = str(value or '').strip()
    if not value:
        return 0
    sign = -1 if value.startswith('-') else 1
    value = value.lstrip('+-').replace(',', '.')
    try:
        if ':' in value:
            pieces = value.split(':')
            return sign * (int(pieces[0]) * 3600 + int(pieces[1]) * 60 + (int(pieces[2]) if len(pieces) > 2 else 0))
        return sign * int(float(value) * 3600)
    except (ValueError, TypeError):
        return 0


def read_rows(path):
    if not path.exists():
        return []
    with path.open(encoding='utf-8-sig', newline='') as source:
        sample = source.read(4096)
        source.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=';,\t')
        except csv.Error:
            dialect = csv.excel
        return list(csv.DictReader(source, dialect=dialect))


def excel_date(value, epoch):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)):
        value = from_excel(value, epoch)
        if isinstance(value, datetime):
            return value.date().isoformat()
    return str(value or '').strip()


def excel_time(value, epoch):
    if isinstance(value, datetime):
        value = value.time()
    elif isinstance(value, (int, float)):
        value = from_excel(value, epoch)
        if isinstance(value, datetime):
            value = value.time()
    if isinstance(value, time):
        return value.replace(microsecond=0).isoformat()
    return str(value or '').strip()


def read_excel_records(path):
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except (OSError, ValueError, BadZipFile, InvalidFileException) as exc:
        raise CommandError(f'Não foi possível abrir a planilha {path}: {exc}') from exc

    try:
        sheet = next((item for item in workbook.worksheets if norm(item.title) == 'registros'), None)
        if sheet is None:
            raise CommandError('A planilha não contém uma aba "Registros".')

        rows = sheet.iter_rows(values_only=True)
        headers = next(rows, None)
        if not headers:
            raise CommandError('A aba "Registros" está vazia.')
        columns = {norm(header): index for index, header in enumerate(headers) if header is not None}
        required = {
            'nome': ('nome', 'aluno', 'usuario'),
            'uid': ('uid', 'uid_tag', 'cartao', 'tag'),
            'data': ('data', 'data_ponto', 'dia'),
            'hora': ('hora', 'hora_ponto', 'horario'),
            'tipo': ('tipo', 'tipo_movimento', 'movimento', 'evento'),
        }
        indexes = {
            field: next((columns[norm(alias)] for alias in aliases if norm(alias) in columns), None)
            for field, aliases in required.items()
        }
        if indexes['tipo'] is None and len(headers) > 4:
            indexes['tipo'] = 4
        missing = [field for field, index in indexes.items() if index is None]
        if missing:
            raise CommandError(
                'Cabeçalho incompleto na aba "Registros"; faltam colunas: ' + ', '.join(missing)
            )

        records = []
        for line_number, values in enumerate(rows, start=2):
            if not values[indexes['nome']] and not values[indexes['uid']]:
                continue
            if not any(value is not None for value in values):
                continue
            records.append({
                'nome': values[indexes['nome']],
                'uid': values[indexes['uid']],
                'data': excel_date(values[indexes['data']], workbook.epoch),
                'hora': excel_time(values[indexes['hora']], workbook.epoch),
                'tipo': values[indexes['tipo']],
                'linha': line_number,
            })
        return records
    finally:
        workbook.close()


class Command(BaseCommand):
    help = 'Importa usuários, cartões e abas CSV da planilha RFID sem duplicar registros.'

    def add_arguments(self, parser):
        parser.add_argument('--dir', default='.', help='Pasta que contém os CSVs exportados da planilha.')
        parser.add_argument(
            '--xlsx',
            help='Importa somente os registros da aba "Registros" deste arquivo Excel.',
        )
        parser.add_argument('--dry-run', action='store_true', help='Valida os arquivos sem gravar alterações.')

    @transaction.atomic
    def handle(self, *args, **options):
        folder = Path(options['dir']).expanduser().resolve()
        dry_run = options['dry_run']
        if options['xlsx']:
            workbook_path = Path(options['xlsx']).expanduser().resolve()
            rows = {key: [] for key in FILES}
            rows['registros'] = read_excel_records(workbook_path)
        else:
            rows = {key: read_rows(folder / filename) for key, filename in FILES.items()}
            missing = [filename for filename in FILES.values() if not (folder / filename).exists()]
            if missing:
                raise CommandError('CSV(s) obrigatório(s) ausente(s): ' + ', '.join(missing))

        alunos = {}
        alunos_por_uid = {}
        grupo = Group.objects.filter(name='ic').first()
        if not grupo and not dry_run:
            grupo, _ = Group.objects.get_or_create(name='ic')
        elif not grupo:
            grupo = Group(name='ic')
        for aluno in ALUNOS:
            user = User.objects.filter(username=aluno.username).first()
            if not user:
                user = User(username=aluno.username, first_name=aluno.first_name, last_name=aluno.last_name, is_active=True)
                user.set_unusable_password()
                if not dry_run:
                    user.save()
            elif not dry_run:
                changed = []
                for field, value in [('first_name', aluno.first_name), ('last_name', aluno.last_name)]:
                    if getattr(user, field) != value:
                        setattr(user, field, value)
                        changed.append(field)
                if changed:
                    user.save(update_fields=changed)
            if not dry_run:
                user.groups.add(grupo)
                perfil, _ = PerfilUsuario.objects.get_or_create(user=user, defaults={'role': PerfilUsuario.ROLE_IC})
                perfil.meta_semanal_segundos = aluno.meta_semanal_horas * 3600
                perfil.save(update_fields=['meta_semanal_segundos', 'atualizado_em'])
                CartaoRFID.objects.update_or_create(uid=aluno.uid, defaults={'usuario': user})
            alunos[norm(f'{aluno.first_name} {aluno.last_name}')] = user
            alunos[norm(aluno.username)] = user
            alunos_por_uid[norm(aluno.uid)] = user

        def resolve_user(row):
            identifier = norm(cell(row, 'aluno', 'usuario', 'nome', 'estudante', 'username', 'user'))
            for key, user in alunos.items():
                if identifier and (identifier == key or identifier in key or key in identifier):
                    return user
            uid = cell(row, 'uid', 'uid_tag', 'cartao', 'tag')
            if uid:
                known_user = alunos_por_uid.get(norm(uid))
                if known_user:
                    return known_user
                card = CartaoRFID.objects.filter(uid__iexact=re.sub(r'[^A-Za-z0-9]', '', uid)).select_related('usuario').first()
                if card and card.usuario_id:
                    return card.usuario
                if options['xlsx']:
                    return None
            raise CommandError(f'Não foi possível identificar aluno na linha: {row}')

        counts = {}
        counts['registros'] = 0
        for row in rows['registros']:
            raw_uid = cell(row, 'uid', 'uid_tag', 'cartao', 'tag')
            user = resolve_user(row)
            if raw_uid:
                card = CartaoRFID.objects.filter(uid__iexact=re.sub(r'[^A-Za-z0-9]', '', raw_uid)).first()
            elif dry_run:
                card = CartaoRFID(uid=f'DRYRUN-{user.username}', usuario=user) if user else None
            else:
                card = CartaoRFID.objects.filter(usuario=user).first() if user else None
            if not card and options['xlsx'] and raw_uid:
                normalized_uid = re.sub(r'[^A-Za-z0-9]', '', raw_uid).upper()
                card = CartaoRFID(uid=normalized_uid, usuario=user)
                if not dry_run:
                    card.save()
            elif not card and dry_run and user:
                card = CartaoRFID(uid=raw_uid or f'DRYRUN-{user.username}', usuario=user)
            if not card:
                username = user.username if user else 'usuário não identificado'
                raise CommandError(f'Cartão ausente para {username}: {row}')
            stamp_text = cell(row, 'timestamp', 'data_hora', 'datahora')
            stamp = None
            if stamp_text:
                for fmt in ('%Y-%m-%d %H:%M:%S', '%d/%m/%Y %H:%M:%S', '%Y-%m-%dT%H:%M:%S'):
                    try:
                        stamp = datetime.strptime(stamp_text, fmt)
                        break
                    except ValueError:
                        continue
            day = parse_date(cell(row, 'data', 'data_ponto', 'dia')) or (stamp.date() if stamp else None)
            clock = parse_time(cell(row, 'hora', 'hora_ponto', 'horario')) or (stamp.time() if stamp else None)
            if not day or not clock:
                raise CommandError(f'Data/hora inválida na linha: {row}')
            stamp = stamp or datetime.combine(day, clock)
            if timezone.is_naive(stamp):
                stamp = timezone.make_aware(stamp, timezone.get_current_timezone())
            raw_type = norm(cell(row, 'tipo', 'tipo_movimento', 'movimento', 'evento'))
            movement = RegistroPonto.SAIDA if raw_type in {'saida', 'exit', 'out'} or raw_type.startswith('saida') else RegistroPonto.ENTRADA
            exists = False if dry_run or not card.pk else RegistroPonto.objects.filter(cartao=card, timestamp=stamp, tipo_movimento=movement).exists()
            if not exists and not dry_run:
                RegistroPonto.objects.create(
                    cartao=card, usuario=user,
                    nome_aluno=cell(row, 'nome', 'aluno') or (user.get_full_name() if user else ''),
                    uid_tag=card.uid,
                    tipo_movimento=movement, timestamp=stamp, data_ponto=day, hora_ponto=clock,
                    observacao=cell(row, 'observacao', 'obs'),
                )
            counts['registros'] += int(not exists)

        counts['grades'] = counts['calendario'] = counts['justificativas'] = counts['fechamentos'] = 0
        for row in rows['grade']:
            user = resolve_user(row)
            day_value = norm(cell(row, 'dia_semana', 'dia', 'weekday'))
            day_map = {'domingo': 0, 'segunda': 1, 'terca': 2, 'quarta': 3, 'quinta': 4, 'sexta': 5, 'sabado': 6}
            try:
                weekday = int(day_value)
                weekday = weekday % 7
            except ValueError:
                weekday = next((value for name, value in day_map.items() if day_value.startswith(name)), -1)
            start, end = parse_time(cell(row, 'hora_inicio', 'inicio', 'entrada')), parse_time(cell(row, 'hora_fim', 'fim', 'saida'))
            if weekday < 0 or not start or not end:
                raise CommandError(f'Horário de grade inválido: {row}')
            lookup = dict(usuario=user, dia_semana=weekday, hora_inicio=start, hora_fim=end)
            if not GradeHorario.objects.filter(**lookup).exists():
                if not dry_run:
                    GradeHorario.objects.create(**lookup)
                counts['grades'] += 1

        for row in rows['calendario']:
            title = cell(row, 'nome', 'descricao', 'evento', default='Regra importada')
            start = parse_date(cell(row, 'data_inicio', 'inicio', 'data', 'dia'))
            end = parse_date(cell(row, 'data_fim', 'fim'))
            if not start:
                raise CommandError(f'Data de calendário inválida: {row}')
            kind_text = norm(cell(row, 'tipo', 'regra', 'modo'))
            kind = CalendarioRegra.MEIO_EXPEDIENTE if 'meio' in kind_text else CalendarioRegra.LIVRE if 'livre' in kind_text else CalendarioRegra.FERIADO
            if not CalendarioRegra.objects.filter(nome=title, data_inicio=start, data_fim=end, tipo=kind).exists():
                if not dry_run:
                    CalendarioRegra.objects.create(nome=title, data_inicio=start, data_fim=end, tipo=kind, observacao=cell(row, 'observacao', 'obs'))
                counts['calendario'] += 1

        for row in rows['justificativas']:
            user = resolve_user(row)
            start = parse_date(cell(row, 'data_inicio', 'inicio', 'data'))
            end = parse_date(cell(row, 'data_fim', 'fim')) or start
            if not start:
                raise CommandError(f'Data de justificativa inválida: {row}')
            discount_raw = cell(row, 'desconto_segundos')
            discount = int(discount_raw) if discount_raw else seconds(cell(row, 'desconto', 'horas_descontadas'))
            lookup = dict(usuario=user, data_inicio=start, data_fim=end, descricao=cell(row, 'descricao', 'tipo', 'motivo'))
            if not Justificativa.objects.filter(**lookup).exists():
                if not dry_run:
                    Justificativa.objects.create(**lookup, desconto_segundos=discount, observacao=cell(row, 'observacao', 'obs'))
                counts['justificativas'] += 1

        for row in rows['historico']:
            user = resolve_user(row)
            week_date = parse_date(cell(row, 'semana_inicio', 'inicio_semana', 'data', 'semana'))
            if not week_date:
                raise CommandError(f'Semana inválida no histórico: {row}')
            week_start = inicio_semana(week_date)
            worked_raw = cell(row, 'trabalhado_segundos')
            worked = int(worked_raw) if worked_raw else seconds(cell(row, 'trabalhado', 'horas_trabalhadas', 'total', 'total_horas'))
            target_text = cell(row, 'meta', 'meta_semanal')
            target_seconds = cell(row, 'meta_segundos')
            target = int(target_seconds) if target_seconds else seconds(target_text) if target_text else calcular_meta_ajustada(user, week_start)
            balance_text = cell(row, 'saldo', 'banco_de_horas', 'saldo_horas')
            balance_seconds = cell(row, 'saldo_segundos')
            balance = int(balance_seconds) if balance_seconds else seconds(balance_text)
            if not balance_text:
                balance = worked - target
            lookup = dict(usuario=user, semana_inicio=week_start)
            if not FechamentoSemanal.objects.filter(**lookup).exists():
                if not dry_run:
                    FechamentoSemanal.objects.create(
                        **lookup, semana_fim=week_start + timedelta(days=6),
                        trabalhado_segundos=worked, meta_segundos=target,
                        saldo_segundos=balance,
                    )
                counts['fechamentos'] += 1

        self.stdout.write(self.style.SUCCESS(('Dry-run: ' if dry_run else '') + 'Importação processada.'))
        self.stdout.write(', '.join(f'{key}={value}' for key, value in counts.items()))
        if rows['banco']:
            if dry_run:
                self.stdout.write(self.style.WARNING('Dry-run: a comparação dos saldos será feita após a importação efetiva.'))
                return
            divergencias = []
            comparaveis = 0
            for row in rows['banco']:
                try:
                    user = resolve_user(row)
                except CommandError:
                    divergencias.append(f'aluno não reconhecido: {row}')
                    continue
                esperado_texto = cell(row, 'saldo', 'banco_de_horas', 'saldo_horas', 'saldo_final', 'saldo_segundos')
                if not esperado_texto:
                    continue
                comparaveis += 1
                esperado = int(esperado_texto) if cell(row, 'saldo_segundos') else seconds(esperado_texto)
                calculado = sum(FechamentoSemanal.objects.filter(usuario=user).values_list('saldo_segundos', flat=True))
                if esperado != calculado:
                    divergencias.append(f'{user.username}: planilha={esperado}s Django={calculado}s')
            if divergencias:
                self.stdout.write(self.style.ERROR('DIVERGÊNCIAS — não desligue o Apps Script:'))
                for divergencia in divergencias:
                    self.stdout.write(self.style.ERROR(f'  - {divergencia}'))
            elif comparaveis:
                self.stdout.write(self.style.SUCCESS('Saldos do banco de horas conferidos com os fechamentos importados.'))
            else:
                self.stdout.write(self.style.ERROR(
                    'Não foi possível comparar: não identifiquei coluna de saldo no CSV. '
                    'Revise os cabeçalhos; não desligue o Apps Script até confirmar a igualdade.'
                ))
        elif not dry_run and not options['xlsx']:
            self.stdout.write(self.style.WARNING('Sem RFID_Banco_de_Horas.csv não é possível conferir os saldos finais.'))
