import re
import unicodedata
from datetime import date, datetime, time, timedelta
from math import isfinite
from pathlib import Path
from zipfile import BadZipFile

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from app.models import (
    CalendarioRegra,
    CartaoRFID,
    FechamentoSemanal,
    GradeHorario,
    Justificativa,
    RegistroPonto,
    normalize_rfid_uid,
)
from app.services.identity_service import conta_principal


def _norm(value):
    value = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '', value)


def _sheet(workbook, name):
    return next((sheet for sheet in workbook.worksheets if _norm(sheet.title) == _norm(name)), None)


def _rows(sheet):
    if sheet is None:
        raise CommandError('A planilha não contém uma das abas obrigatórias.')
    values = sheet.iter_rows(values_only=True)
    headers = next(values, None)
    if not headers:
        return []
    columns = {_norm(header): index for index, header in enumerate(headers) if header is not None}
    result = []
    for line, row in enumerate(values, start=2):
        if not any(value is not None for value in row):
            continue
        result.append((line, columns, row))
    return result


def _value(columns, row, *aliases):
    for alias in aliases:
        index = columns.get(_norm(alias))
        if index is not None and index < len(row):
            value = row[index]
            if value is not None and str(value).strip():
                return value
    return None


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is not None:
        for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y'):
            try:
                return datetime.strptime(str(value).strip()[:10], fmt).date()
            except ValueError:
                pass
    return None


def _time(value):
    if isinstance(value, datetime):
        return value.time().replace(microsecond=0)
    if isinstance(value, time):
        return value.replace(microsecond=0)
    if isinstance(value, (int, float)):
        seconds = round(float(value) * 24 * 60 * 60)
        return (datetime.min + timedelta(seconds=seconds)).time()
    if value is not None:
        for fmt in ('%H:%M:%S', '%H:%M'):
            try:
                return datetime.strptime(str(value).strip(), fmt).time()
            except ValueError:
                pass
    return None


def _seconds(value):
    if isinstance(value, timedelta):
        return int(value.total_seconds())
    if isinstance(value, time):
        return value.hour * 3600 + value.minute * 60 + value.second
    if value is None:
        raise ValueError('valor ausente')
    text = str(value).strip()
    sign = -1 if text.startswith('-') else 1
    text = text.lstrip('+-')
    if ':' in text:
        parts = text.split(':')
        if len(parts) != 3:
            raise ValueError('duração inválida')
        return sign * (int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]))
    number = float(text.replace(',', '.'))
    if not number.is_integer():
        raise ValueError('segundos devem ser inteiros')
    return sign * int(number)


def _period(value):
    if not value:
        return None, None
    match = re.fullmatch(r'\s*(.+?)\s+a\s+(.+?)\s*', str(value), flags=re.IGNORECASE)
    if not match:
        return None, None
    return _date(match.group(1)), _date(match.group(2))


def _resolve_users(roster):
    user_model = get_user_model()
    users = list(user_model.objects.filter(is_active=True))
    usable_account_ids = {
        conta_principal(user).pk
        for user in users
        if user.has_usable_password()
    }
    resolved = {}
    for uid, name in roster.items():
        name_key = _norm(name)
        matches = [
            user for user in users
            if _norm(user.get_full_name()) == name_key or _norm(user.username) == name_key
        ]
        matches = list({conta_principal(user).pk: conta_principal(user) for user in matches}.values())
        usable = [user for user in matches if user.pk in usable_account_ids]
        if len(usable) == 1:
            resolved[uid] = usable[0]
        elif not matches:
            raise CommandError(f'Nenhuma conta ativa corresponde a "{name}" (UID {uid}); nenhuma conta foi criada.')
        elif not usable:
            usernames = ', '.join(user.username for user in matches)
            raise CommandError(
                f'Contas encontradas para "{name}" (UID {uid}), mas nenhuma tem senha utilizável: '
                f'{usernames}. Resolva a conta antes de importar.'
            )
        else:
            usernames = ', '.join(user.username for user in usable)
            raise CommandError(
                f'Identidade ambígua para "{name}" (UID {uid}), com múltiplas contas utilizáveis: {usernames}. '
                'Resolva manualmente antes de importar.'
            )
    return resolved


class Command(BaseCommand):
    help = 'Importa o histórico semanal e regras da planilha sem criar contas ou alterar senhas.'

    def add_arguments(self, parser):
        parser.add_argument('--xlsx', required=True, help='Caminho para a planilha RFID.xlsx.')
        parser.add_argument('--dry-run', action='store_true', help='Valida e mostra as alterações sem gravá-las.')

    @transaction.atomic
    def handle(self, *args, **options):
        path = Path(options['xlsx']).expanduser().resolve()
        if not path.is_file():
            raise CommandError(f'Arquivo não encontrado: {path}')
        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except (OSError, ValueError, BadZipFile, InvalidFileException) as exc:
            raise CommandError(f'Não foi possível abrir a planilha: {exc}') from exc

        try:
            counts, warnings = self._import_workbook(workbook, options['dry_run'])
        finally:
            workbook.close()

        prefix = 'Dry-run: ' if options['dry_run'] else ''
        self.stdout.write(self.style.SUCCESS(prefix + 'Importação do histórico processada.'))
        self.stdout.write(', '.join(f'{key}={value}' for key, value in counts.items()))
        for warning in warnings:
            self.stdout.write(self.style.WARNING(warning))

    def _import_workbook(self, workbook, dry_run):
        required_sheets = {
            'usuarios': _sheet(workbook, 'Usuarios'),
            'historico': _sheet(workbook, 'Histórico Semanal'),
            'banco': _sheet(workbook, 'Banco de Horas'),
            'grade': _sheet(workbook, 'GRADE_HORARIOS'),
            'calendario': _sheet(workbook, 'Calendario'),
            'justificativas': _sheet(workbook, 'Justificativas'),
        }
        missing = [name for name, sheet in required_sheets.items() if sheet is None]
        if missing:
            raise CommandError('Abas obrigatórias ausentes: ' + ', '.join(missing))

        roster = {}
        for line, columns, row in _rows(required_sheets['usuarios']):
            uid = normalize_rfid_uid(row[0] if row else '')
            name = _value(columns, row, 'nome')
            if not uid or not name:
                raise CommandError(f'Identidade inválida na aba Usuarios, linha {line}.')
            if uid in roster and _norm(roster[uid]) != _norm(name):
                raise CommandError(f'UID {uid} aparece com nomes diferentes na aba Usuarios.')
            roster[uid] = str(name).strip()

        users = _resolve_users(roster)
        if not roster:
            raise CommandError('A aba Usuarios não contém identidades.')

        snapshots = []
        seen_snapshots = set()
        for line, columns, row in _rows(required_sheets['historico']):
            uid = normalize_rfid_uid(_value(columns, row, 'uid'))
            name = _value(columns, row, 'nome')
            if uid not in users or _norm(roster[uid]) != _norm(name):
                raise CommandError(f'Nome/UID sem correspondência na aba Histórico Semanal, linha {line}.')
            start, end = _period(_value(columns, row, 'período da semana', 'periodo'))
            if not start or not end or start.weekday() != 6 or end != start + timedelta(days=6):
                raise CommandError(f'Período deve ser domingo a sábado na linha {line} do Histórico Semanal.')
            try:
                worked = _seconds(_value(columns, row, 'total em segundos'))
                target = _seconds(_value(columns, row, 'meta'))
                balance = _seconds(_value(columns, row, 'saldo em segundos'))
            except (TypeError, ValueError) as exc:
                raise CommandError(f'Duração inválida na linha {line} do Histórico Semanal: {exc}') from exc
            if worked < 0 or target < 0 or worked - target != balance:
                raise CommandError(f'Equação trabalhado - meta = saldo inválida na linha {line}.')
            key = (uid, start)
            if key in seen_snapshots:
                raise CommandError(f'Fechamento duplicado na linha {line}: {uid}, {start}.')
            seen_snapshots.add(key)
            snapshots.append({
                'uid': uid,
                'user': users[uid],
                'start': start,
                'end': end,
                'worked': worked,
                'target': target,
                'balance': balance,
                'line': line,
            })
        if not snapshots:
            raise CommandError('A aba Histórico Semanal não contém fechamentos.')
        all_weeks = {item['start'] for item in snapshots}
        for uid in users:
            user_weeks = {item['start'] for item in snapshots if item['uid'] == uid}
            if user_weeks != all_weeks:
                raise CommandError(
                    f'Histórico incompleto para {roster[uid]} (UID {uid}); '
                    'cada pessoa deve ter fechamento em todas as semanas listadas.'
                )

        balance_by_uid = {}
        for line, columns, row in _rows(required_sheets['banco']):
            uid = normalize_rfid_uid(_value(columns, row, 'uid'))
            name = _value(columns, row, 'nome')
            if uid not in users or _norm(name) != _norm(roster.get(uid)):
                raise CommandError(f'Nome/UID sem correspondência na aba Banco de Horas, linha {line}.')
            if uid in balance_by_uid:
                raise CommandError(f'UID duplicado na aba Banco de Horas, linha {line}: {uid}.')
            try:
                balance_by_uid[uid] = _seconds(_value(columns, row, 'saldo em segundos'))
            except (TypeError, ValueError) as exc:
                raise CommandError(f'Saldo inválido na linha {line} do Banco de Horas.') from exc
        computed_balances = {}
        for item in snapshots:
            computed_balances[item['uid']] = computed_balances.get(item['uid'], 0) + item['balance']
        if balance_by_uid != computed_balances:
            raise CommandError('A soma dos fechamentos semanais não confere com a aba Banco de Horas.')

        calendar_rows, warnings = self._calendar_rows(required_sheets['calendario'])
        grade_rows = self._grade_rows(required_sheets['grade'], users, roster)
        justification_rows, justification_warnings = self._justification_rows(
            required_sheets['justificativas'], users, roster
        )
        warnings.extend(justification_warnings)

        counts = {
            'fechamentos_criados': 0,
            'fechamentos_iguais': 0,
            'cartoes_criados_ou_reassociados': 0,
            'batidas_reassociadas': 0,
            'grades_criadas': 0,
            'calendario_criado': 0,
            'justificativas_criadas': 0,
        }
        cards_by_uid = {}
        for uid, user in users.items():
            card = CartaoRFID.objects.filter(uid__iexact=uid).first()
            records = RegistroPonto.objects.filter(cartao=card) if card else RegistroPonto.objects.none()
            if not card or card.usuario_id != user.pk:
                counts['cartoes_criados_ou_reassociados'] += 1
            counts['batidas_reassociadas'] += records.exclude(
                usuario=user, nome_aluno=user.get_full_name()
            ).count()
            cards_by_uid[uid] = card

        for item in snapshots:
            existing = FechamentoSemanal.objects.filter(
                usuario=item['user'], semana_inicio=item['start']
            ).first()
            expected = (
                item['end'], item['worked'], item['target'], item['balance']
            )
            if existing:
                actual = (
                    existing.semana_fim,
                    existing.trabalhado_segundos,
                    existing.meta_segundos,
                    existing.saldo_segundos,
                )
                if actual != expected:
                    raise CommandError(
                        f'Conflito com fechamento imutável: {item["user"].username}, '
                        f'{item["start"]}. Nada foi alterado.'
                    )
                counts['fechamentos_iguais'] += 1
            else:
                counts['fechamentos_criados'] += 1
                if not dry_run:
                    FechamentoSemanal.objects.create(
                        usuario=item['user'],
                        semana_inicio=item['start'],
                        semana_fim=item['end'],
                        trabalhado_segundos=item['worked'],
                        meta_segundos=item['target'],
                        saldo_segundos=item['balance'],
                    )

        for uid, user in users.items():
            card = cards_by_uid[uid]
            if not card:
                if not dry_run:
                    CartaoRFID.objects.create(uid=uid, usuario=user)
            elif card.usuario_id != user.pk and not dry_run:
                card.usuario = user
                card.save(update_fields=['usuario'])
            if card and not dry_run:
                RegistroPonto.objects.filter(cartao=card).exclude(
                    usuario=user, nome_aluno=user.get_full_name()
                ).update(usuario=user, nome_aluno=user.get_full_name())

        for item in grade_rows:
            if not GradeHorario.objects.filter(**item).exists():
                counts['grades_criadas'] += 1
                if not dry_run:
                    GradeHorario.objects.create(**item)

        for item in calendar_rows:
            exact = CalendarioRegra.objects.filter(**item).exists()
            conflict = CalendarioRegra.objects.filter(
                nome=item['nome'], data_inicio=item['data_inicio'], data_fim=item['data_fim']
            ).exclude(tipo=item['tipo'], observacao=item['observacao']).exists()
            if conflict:
                raise CommandError(f'Regra de calendário conflitante: {item["nome"]}, {item["data_inicio"]}.')
            if not exact:
                counts['calendario_criado'] += 1
                if not dry_run:
                    CalendarioRegra.objects.create(**item)

        for item in justification_rows:
            exact = Justificativa.objects.filter(**item).exists()
            conflict = Justificativa.objects.filter(
                usuario=item['usuario'],
                data_inicio=item['data_inicio'],
                data_fim=item['data_fim'],
                descricao=item['descricao'],
            ).exclude(desconto_segundos=item['desconto_segundos'], observacao=item['observacao']).exists()
            if conflict:
                raise CommandError(
                    f'Justificativa conflitante para {item["usuario"].username}, {item["data_inicio"]}.'
                )
            if not exact:
                counts['justificativas_criadas'] += 1
                if not dry_run:
                    Justificativa.objects.create(**item)

        self.stdout.write('Contas identificadas: ' + ', '.join(
            f'{roster[uid]} -> {user.username}' for uid, user in users.items()
        ))
        return counts, warnings

    def _grade_rows(self, sheet, users, roster):
        result = []
        for line, columns, row in _rows(sheet):
            uid = normalize_rfid_uid(_value(columns, row, 'uid'))
            name = _value(columns, row, 'nome')
            if uid not in users or _norm(name) != _norm(roster.get(uid)):
                raise CommandError(f'Nome/UID sem correspondência na aba GRADE_HORARIOS, linha {line}.')
            try:
                excel_day = int(_value(columns, row, 'dia_semana'))
            except (TypeError, ValueError):
                raise CommandError(f'Dia inválido na aba GRADE_HORARIOS, linha {line}.')
            start = _time(_value(columns, row, 'inicio', 'hora_inicio'))
            end = _time(_value(columns, row, 'fim', 'hora_fim'))
            if excel_day not in range(1, 8) or not start or not end:
                raise CommandError(f'Grade inválida na linha {line}; dias devem ser 1 a 7.')
            result.append({
                'usuario': users[uid],
                'dia_semana': excel_day - 1,
                'hora_inicio': start,
                'hora_fim': end,
                'ativo': True,
            })
        return result

    def _calendar_rows(self, sheet):
        result = []
        warnings = []
        for line, columns, row in _rows(sheet):
            start = _date(_value(columns, row, 'data_inicio'))
            end = _date(_value(columns, row, 'data_fim'))
            name = str(_value(columns, row, 'descricao', 'nome') or '').strip()
            if not start or not end or not name:
                raise CommandError(f'Regra de calendário incompleta na linha {line}.')
            if end < start:
                if (
                    _norm(name) == 'feriascoletiva1109'
                    and start == date(2026, 12, 19)
                    and end == date(2026, 1, 17)
                ):
                    end = date(2027, 1, 17)
                    warnings.append(
                        'Calendário: "Ferias coletiva 1109" corrigido para 19/12/2026–17/01/2027, conforme confirmado.'
                    )
                else:
                    raise CommandError(f'Período de calendário invertido na linha {line}: {name}.')
            mode = _norm(_value(columns, row, 'modo', 'tipo'))
            try:
                factor = float(str(_value(columns, row, 'fator') or '1').replace(',', '.'))
            except ValueError as exc:
                raise CommandError(f'Fator de calendário inválido na linha {line}.') from exc
            if not isfinite(factor) or not 0 <= factor <= 1:
                raise CommandError(f'Fator de calendário fora do intervalo 0–1 na linha {line}.')
            if mode == 'livre':
                kind = CalendarioRegra.LIVRE
            elif mode == 'grade' and factor <= 0:
                kind = CalendarioRegra.FERIADO
            elif mode == 'grade' and factor < 1:
                kind = CalendarioRegra.MEIO_EXPEDIENTE
            elif mode == 'grade':
                continue
            else:
                raise CommandError(f'Modo de calendário desconhecido na linha {line}: {mode}.')
            result.append({
                'nome': name,
                'tipo': kind,
                'data_inicio': start,
                'data_fim': end,
                'observacao': '',
            })
        return result, warnings

    def _justification_rows(self, sheet, users, roster):
        result = []
        warnings = []
        seen = set()
        for line, columns, row in _rows(sheet):
            uid = normalize_rfid_uid(_value(columns, row, 'uid'))
            name = str(_value(columns, row, 'nome') or '').strip()
            start = _date(_value(columns, row, 'data_inicio'))
            end = _date(_value(columns, row, 'data_fim'))
            description = str(_value(columns, row, 'motivo', 'descricao') or '').strip()
            if uid not in users:
                matching_uids = [
                    roster_uid for roster_uid, roster_name in roster.items()
                    if _norm(roster_name) == _norm(name)
                ]
                if len(matching_uids) == 1:
                    warnings.append(
                        f'Justificativas linha {line}: UID {uid} não consta na lista; '
                        f'associada a {name} pelo nome único ({matching_uids[0]}).'
                    )
                    uid = matching_uids[0]
            if (
                uid not in users
                or _norm(name) != _norm(roster[uid])
                or not start
                or not end
                or end < start
            ):
                raise CommandError(f'Justificativa inválida na linha {line}.')
            key = (uid, start, end, _norm(description))
            if key in seen:
                continue
            seen.add(key)
            result.append({
                'usuario': users[uid],
                'data_inicio': start,
                'data_fim': end,
                'descricao': description,
                'desconto_segundos': 0,
                'observacao': '',
            })
        return result, warnings
