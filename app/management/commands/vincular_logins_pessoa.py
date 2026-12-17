import re
import unicodedata
from collections import defaultdict

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from app.models import FechamentoSemanal, GradeHorario, Justificativa, PerfilUsuario, RegistroPonto


def _normalize(value):
    value = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '', value)


def _is_principal_login(user):
    username = unicodedata.normalize('NFKD', user.username).encode('ascii', 'ignore').decode().lower()
    return username.endswith(('_ic', '_pos'))


def _find_links():
    users_by_name = defaultdict(list)
    for user in get_user_model().objects.all().order_by('pk'):
        full_name = _normalize(user.get_full_name())
        if full_name:
            users_by_name[full_name].append(user)

    links = []
    unresolved = []
    for users in users_by_name.values():
        if len(users) < 2:
            continue
        principals = [user for user in users if _is_principal_login(user)]
        if len(principals) != 1:
            unresolved.append(users)
            continue
        principal = principals[0]
        principal_profile = getattr(principal, 'perfil', None)
        if principal_profile and principal_profile.conta_principal_id:
            unresolved.append(users)
            continue
        for user in users:
            if user.pk == principal.pk:
                continue
            profile = getattr(user, 'perfil', None)
            if profile and profile.conta_principal_id:
                if profile.conta_principal_id != principal.pk:
                    unresolved.append(users)
                continue
            links.append((user, principal))
    return links, unresolved


def _check_weekly_conflicts(links):
    target_users = defaultdict(set)
    for source, target in links:
        target_users[target.pk].add(source.pk)

    conflicts = []
    for target_id, source_ids in target_users.items():
        account_ids = source_ids | {target_id}
        weeks = defaultdict(list)
        for user_id, week in FechamentoSemanal.objects.filter(
            usuario_id__in=account_ids
        ).values_list('usuario_id', 'semana_inicio'):
            weeks[week].append(user_id)
        conflicts.extend(
            (target_id, week) for week, users in weeks.items() if len(users) > 1
        )
    return conflicts


class Command(BaseCommand):
    help = 'Associa logins duplicados ao login principal terminado em _ic ou _pós.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--apply',
            action='store_true',
            help='Aplica as associações; sem esta opção apenas mostra a prévia.',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        links, unresolved = _find_links()
        if unresolved:
            details = '; '.join(
                ', '.join(user.username for user in users) for users in unresolved
            )
            raise CommandError(
                'Não foi possível escolher exatamente um login _ic/_pós para estes grupos: '
                + details
            )
        conflicts = _check_weekly_conflicts(links)
        if conflicts:
            details = '; '.join(
                f'conta principal id={user_id}, semana={week}'
                for user_id, week in conflicts
            )
            raise CommandError(
                'Há fechamentos semanais duplicados que precisam ser revisados antes da associação: '
                + details
            )

        if not links:
            self.stdout.write('Nenhuma associação pendente encontrada.')
            return

        for source, target in links:
            self.stdout.write(f'{source.username} -> {target.username}')

        if not options['apply']:
            self.stdout.write(self.style.WARNING(
                f'Prévia: {len(links)} login(s) seriam associados. Nada foi alterado; use --apply para aplicar.'
            ))
            return

        for source, target in links:
            profile, _ = PerfilUsuario.objects.get_or_create(
                user=source,
                defaults={
                    'role': getattr(getattr(target, 'perfil', None), 'role', PerfilUsuario.ROLE_IC),
                },
            )
            profile.conta_principal = target
            profile.save(update_fields=['conta_principal', 'atualizado_em'])

            card_ids = list(source.cartaorfid_set.values_list('pk', flat=True))
            source.cartaorfid_set.update(usuario=target)
            RegistroPonto.objects.filter(
                Q(usuario=source) | Q(cartao_id__in=card_ids)
            ).update(
                usuario=target,
                nome_aluno=target.get_full_name() or target.username,
            )
            for fechamento in FechamentoSemanal.objects.select_for_update().filter(usuario=source):
                fechamento.reassign_user(target)
            GradeHorario.objects.filter(usuario=source).update(usuario=target)
            Justificativa.objects.filter(usuario=source).update(usuario=target)

        self.stdout.write(self.style.SUCCESS(
            f'{len(links)} login(s) associado(s); contas continuam ativas.'
        ))
