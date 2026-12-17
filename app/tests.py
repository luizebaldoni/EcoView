from datetime import date, datetime, time as datetime_time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook

from .models import (
    BriseSensorReading, CalendarioRegra, CartaoRFID,
    FechamentoSemanal, GradeHorario, Justificativa, PerfilUsuario, RegistroPonto,
)

class TestReceiveSensorData(TestCase):
    def setUp(self):
        self.client = Client()
        self.url = reverse('receive_sensor_data')

    def test_brise_named_payload_creates_record(self):
        payload = {
            "monitoring": "brise",
            "device_id": "test_esp",
            "battery": 75.0,
            "ds18b20_1": 24.1,
            "ds18b20_2": 24.2,
            "ds18b20_3": 23.9,
            "ds18b20_4": 24.0,
            "ds18b20_5": 24.3,
            "ds18b20_6": 24.4,
            "dht11_1_temp": 23.5,
            "dht11_1_hum": 55.1,
            "dht11_2_temp": 23.0,
            "dht11_2_hum": 54.8,
            "uv_1": 0.12,
            "uv_2": 0.13,
            "wind_1": 1.2,
            "wind_2": 1.1,
        }
        response = self.client.post(self.url, data=payload, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(BriseSensorReading.objects.using('default').count(), 1)
        r = BriseSensorReading.objects.using('default').first()
        self.assertEqual(r.device_id, 'test_esp')
        self.assertAlmostEqual(r.ds18b20_1, 24.1)
        self.assertAlmostEqual(r.dht11_1_hum, 55.1)
@override_settings(PONTO_API_KEY='test-api-key')
class TestPointWorkflow(TestCase):
    def setUp(self):
        self.client = Client()
        self.ic_group = Group.objects.create(name='ic')
        self.adm_group = Group.objects.create(name='adm')

        self.ic_user = User.objects.create_user(username='ic_user', password='secret123', first_name='IC', last_name='Aluno')
        self.ic_user.groups.add(self.ic_group)
        PerfilUsuario.objects.create(user=self.ic_user, role=PerfilUsuario.ROLE_IC)

        self.other_user = User.objects.create_user(username='outro_user', password='secret123', first_name='Outro', last_name='Aluno')
        self.other_user.groups.add(self.ic_group)
        PerfilUsuario.objects.create(user=self.other_user, role=PerfilUsuario.ROLE_IC)

        self.admin_user = User.objects.create_user(username='admin_user', password='secret123', first_name='Admin', last_name='User')
        self.admin_user.groups.add(self.adm_group)
        PerfilUsuario.objects.create(user=self.admin_user, role=PerfilUsuario.ROLE_ADMIN)

        self.ic_card = CartaoRFID.objects.create(uid='ABC123', usuario=self.ic_user)
        self.other_card = CartaoRFID.objects.create(uid='XYZ789', usuario=self.other_user)

        self.receive_url = reverse('registrar_ponto_rfid')
        self.dashboard_url = reverse('ponto_dashboard')
        self.export_url = reverse('exportar_relatorio_ponto')

    def _create_manual_record(self, user, card, tipo, minutes_offset=0):
        ts = timezone.now() + timedelta(minutes=minutes_offset)
        return RegistroPonto.objects.create(
            cartao=card,
            usuario=user,
            nome_aluno=user.get_full_name() or user.username,
            uid_tag=card.uid,
            tipo_movimento=tipo,
            timestamp=ts,
            data_ponto=ts.date(),
            hora_ponto=ts.time().replace(microsecond=0),
        )

    def test_registrar_ponto_alterna_entrada_saida(self):
        response1 = self.client.post(self.receive_url, data='ABC123', content_type='text/plain', HTTP_X_API_KEY='test-api-key')
        self.assertEqual(response1.status_code, 200)
        self.assertEqual(RegistroPonto.objects.count(), 1)
        self.assertEqual(RegistroPonto.objects.first().tipo_movimento, RegistroPonto.ENTRADA)

        response2 = self.client.post(self.receive_url, data='ABC123', content_type='text/plain', HTTP_X_API_KEY='test-api-key')
        self.assertEqual(response2.status_code, 200)
        self.assertEqual(RegistroPonto.objects.count(), 2)
        self.assertEqual(RegistroPonto.objects.order_by('-timestamp').first().tipo_movimento, RegistroPonto.SAIDA)

    def test_api_ping_and_rejects_bad_key(self):
        self.assertEqual(self.client.get(self.receive_url, {'ping': '1'}).status_code, 200)
        response = self.client.post(self.receive_url, data='ABC123', content_type='text/plain', HTTP_X_API_KEY='wrong')
        self.assertEqual(response.status_code, 401)

    def test_open_entry_from_previous_day_is_auto_closed_before_new_entry(self):
        yesterday = timezone.now() - timedelta(days=1)
        RegistroPonto.objects.create(
            cartao=self.ic_card, usuario=self.ic_user, tipo_movimento=RegistroPonto.ENTRADA,
            timestamp=yesterday, data_ponto=timezone.localtime(yesterday).date(),
            hora_ponto=timezone.localtime(yesterday).time(),
        )
        response = self.client.post(self.receive_url, data='ABC123', content_type='text/plain', HTTP_X_API_KEY='test-api-key')
        self.assertEqual(response.status_code, 200)
        registros = list(RegistroPonto.objects.order_by('pk'))
        self.assertEqual(len(registros), 3)
        self.assertEqual(registros[1].tipo_movimento, RegistroPonto.SAIDA)
        self.assertTrue(registros[1].saida_automatica)
        self.assertEqual(registros[1].tempo_permanencia_segundos, 0)
        self.assertEqual(registros[2].tipo_movimento, RegistroPonto.ENTRADA)

    def test_week_starts_sunday(self):
        from .services.ponto_service import inicio_semana
        self.assertEqual(inicio_semana(timezone.localdate()), timezone.localdate() - timedelta(days=(timezone.localdate().weekday() + 1) % 7))

    def test_alias_login_uses_primary_account_history(self):
        primary = User.objects.create_user(
            username='pessoa_ic',
            password='secret123',
            first_name='Pessoa',
            last_name='Teste',
        )
        primary.groups.add(self.ic_group)
        PerfilUsuario.objects.create(user=primary, role=PerfilUsuario.ROLE_IC)
        alias = User.objects.create_user(
            username='pessoa',
            password='secret123',
            first_name='Pessoa',
            last_name='Teste',
        )
        alias.groups.add(self.ic_group)
        PerfilUsuario.objects.create(user=alias, role=PerfilUsuario.ROLE_IC)
        card = CartaoRFID.objects.create(uid='ALIAS01', usuario=alias)
        record = self._create_manual_record(alias, card, RegistroPonto.ENTRADA)
        closure = FechamentoSemanal.objects.create(
            usuario=alias,
            semana_inicio=date(2026, 12, 6),
            semana_fim=date(2026, 12, 12),
            trabalhado_segundos=3600,
            meta_segundos=0,
            saldo_segundos=3600,
        )

        call_command('vincular_logins_pessoa', '--apply', stdout=StringIO())
        alias.refresh_from_db()
        card.refresh_from_db()
        record.refresh_from_db()
        closure.refresh_from_db()
        self.assertEqual(alias.perfil.conta_principal_id, primary.pk)
        self.assertEqual(card.usuario_id, primary.pk)
        self.assertEqual(record.usuario_id, primary.pk)
        self.assertEqual(closure.usuario_id, primary.pk)

        self.client.force_login(alias)
        response = self.client.get(self.dashboard_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ALIAS01')
        self.assertEqual(list(response.context['page_obj'].object_list), [record])
        self.assertEqual(response.context['bank_rows'][0]['usuario'].pk, primary.pk)

        self.client.force_login(self.admin_user)
        with patch(
            'app.views._admin_users_queryset',
            return_value=User.objects.filter(pk__in=[primary.pk, alias.pk]),
        ):
            admin_response = self.client.get(self.dashboard_url)
        self.assertEqual(admin_response.status_code, 200)
        bank_user_ids = [row['usuario'].pk for row in admin_response.context['bank_rows']]
        self.assertEqual(bank_user_ids.count(primary.pk), 1)
        self.assertNotIn(alias.pk, bank_user_ids)

    def test_account_link_dry_run_does_not_change_records(self):
        alias = User.objects.create_user(
            username='pessoa',
            first_name='Pessoa',
            last_name='Teste',
        )
        primary = User.objects.create_user(
            username='pessoa_pós',
            first_name='Pessoa',
            last_name='Teste',
        )
        card = CartaoRFID.objects.create(uid='ALIAS02', usuario=alias)
        record = self._create_manual_record(alias, card, RegistroPonto.ENTRADA)

        output = StringIO()
        call_command('vincular_logins_pessoa', stdout=output)

        self.assertIn('pessoa -> pessoa_pós', output.getvalue())
        card.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(card.usuario_id, alias.pk)
        self.assertEqual(record.usuario_id, alias.pk)

    def test_account_link_matches_username_stem_when_display_names_differ(self):
        primary = User.objects.create_user(
            username='gabrielle_ic',
            first_name='Gabrielle',
            last_name='Barcellos IC',
        )
        alias = User.objects.create_user(
            username='gabrielle',
            first_name='Gabrielle',
            last_name='Barcellos',
        )
        card = CartaoRFID.objects.create(uid='ALIAS04', usuario=alias)

        output = StringIO()
        call_command('vincular_logins_pessoa', '--apply', stdout=output)

        alias.refresh_from_db()
        card.refresh_from_db()
        self.assertIn('gabrielle -> gabrielle_ic', output.getvalue())
        self.assertEqual(alias.perfil.conta_principal_id, primary.pk)
        self.assertEqual(card.usuario_id, primary.pk)

    def test_account_link_matches_nameless_login_to_exact_full_name(self):
        primary = User.objects.create_user(
            username='luize',
            first_name='Luize',
            last_name='Baldoni',
        )
        alias = User.objects.create_user(username='luizebaldoni')
        card = CartaoRFID.objects.create(uid='0417796A2F6481', usuario=alias)

        output = StringIO()
        call_command('vincular_logins_pessoa', '--apply', stdout=output)

        alias.refresh_from_db()
        card.refresh_from_db()
        self.assertIn('luizebaldoni -> luize', output.getvalue())
        self.assertEqual(alias.perfil.conta_principal_id, primary.pk)
        self.assertEqual(card.usuario_id, primary.pk)

    def test_account_link_aborts_when_weekly_closures_conflict(self):
        primary = User.objects.create_user(
            username='pessoa_ic',
            first_name='Pessoa',
            last_name='Teste',
        )
        alias = User.objects.create_user(
            username='pessoa',
            first_name='Pessoa',
            last_name='Teste',
        )
        card = CartaoRFID.objects.create(uid='ALIAS03', usuario=alias)
        week_start = date(2026, 12, 6)
        for user in (primary, alias):
            FechamentoSemanal.objects.create(
                usuario=user,
                semana_inicio=week_start,
                semana_fim=week_start + timedelta(days=6),
                trabalhado_segundos=3600,
                meta_segundos=0,
                saldo_segundos=3600,
            )

        from django.core.management.base import CommandError
        with self.assertRaisesMessage(CommandError, 'fechamentos semanais duplicados'):
            call_command('vincular_logins_pessoa', '--apply', stdout=StringIO())

        card.refresh_from_db()
        self.assertEqual(card.usuario_id, alias.pk)
        self.assertEqual(FechamentoSemanal.objects.filter(usuario=alias).count(), 1)
        self.assertFalse(PerfilUsuario.objects.filter(user=alias).exists())

    @patch('django.utils.timezone.localdate', return_value=date(2026, 12, 21))
    def test_weekly_command_catches_up_all_weeks_after_last_snapshot(self, _localdate):
        self.other_card.delete()
        FechamentoSemanal.objects.create(
            usuario=self.ic_user,
            semana_inicio=date(2026, 11, 29),
            semana_fim=date(2026, 12, 5),
            trabalhado_segundos=0,
            meta_segundos=0,
            saldo_segundos=0,
        )

        output = StringIO()
        call_command('fechar_semanas_ponto', stdout=output)

        self.assertIn('2 fechamento(s) semanal(is) criado(s).', output.getvalue())
        self.assertTrue(FechamentoSemanal.objects.filter(
            usuario=self.ic_user, semana_inicio=date(2026, 12, 6)
        ).exists())
        self.assertTrue(FechamentoSemanal.objects.filter(
            usuario=self.ic_user, semana_inicio=date(2026, 12, 13)
        ).exists())
        self.assertEqual(FechamentoSemanal.objects.filter(usuario=self.other_user).count(), 0)

    def test_adjusted_meta_respects_start_date_and_holiday(self):
        from .services.ponto_service import calcular_meta_ajustada
        sunday = datetime(2025, 3, 2).date()
        profile = PerfilUsuario.objects.get(user=self.ic_user)
        profile.data_inicio = sunday + timedelta(days=1)
        profile.save(update_fields=['data_inicio'])
        CalendarioRegra.objects.create(
            nome='Feriado', tipo=CalendarioRegra.FERIADO,
            data_inicio=sunday + timedelta(days=2),
        )
        self.assertEqual(calcular_meta_ajustada(self.ic_user, sunday), 16 * 3600)

    def test_grade_adherence_uses_actual_schedule_intersection(self):
        from .services.ponto_service import calcular_aderencia_grade
        sunday = datetime(2025, 3, 2).date()
        GradeHorario.objects.create(
            usuario=self.ic_user, dia_semana=1,
            hora_inicio=datetime.strptime('09:00', '%H:%M').time(),
            hora_fim=datetime.strptime('11:00', '%H:%M').time(),
        )
        for kind, hour in ((RegistroPonto.ENTRADA, 9), (RegistroPonto.SAIDA, 10)):
            instant = timezone.make_aware(datetime(2025, 3, 3, hour, 0))
            RegistroPonto.objects.create(
                cartao=self.ic_card, usuario=self.ic_user, tipo_movimento=kind,
                timestamp=instant, data_ponto=instant.date(), hora_ponto=instant.time(),
            )
        result = calcular_aderencia_grade(self.ic_user, sunday)
        self.assertEqual(result['percentual'], 50)

    def test_weekly_close_is_idempotent_and_immutable(self):
        from django.core.exceptions import ValidationError
        from .services.ponto_service import fechar_semana
        sunday = datetime(2025, 3, 2).date()
        for kind, hour in ((RegistroPonto.ENTRADA, 9), (RegistroPonto.SAIDA, 10)):
            instant = timezone.make_aware(datetime(2025, 3, 3, hour, 0))
            RegistroPonto.objects.create(
                cartao=self.ic_card, usuario=self.ic_user, tipo_movimento=kind,
                timestamp=instant, data_ponto=instant.date(), hora_ponto=instant.time(),
            )
        fechamento, created = fechar_semana(self.ic_user, sunday)
        same, created_again = fechar_semana(self.ic_user, sunday)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(fechamento.pk, same.pk)
        self.assertEqual(fechamento.trabalhado_segundos, 3600)
        fechamento.saldo_segundos += 1
        with self.assertRaises(ValidationError):
            fechamento.save()

    def test_ic_only_sees_own_records_in_dashboard(self):
        self._create_manual_record(self.ic_user, self.ic_card, RegistroPonto.ENTRADA, minutes_offset=-90)
        self._create_manual_record(self.ic_user, self.ic_card, RegistroPonto.SAIDA, minutes_offset=-30)
        self._create_manual_record(self.other_user, self.other_card, RegistroPonto.ENTRADA, minutes_offset=-120)

        self.client.force_login(self.ic_user)
        response = self.client.get(self.dashboard_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.ic_user.get_full_name())
        self.assertNotContains(response, self.other_user.get_full_name())

    def test_dashboard_formats_history_and_shows_spreadsheet_identity_columns(self):
        self._create_manual_record(self.ic_user, self.ic_card, RegistroPonto.ENTRADA, minutes_offset=-90)
        self._create_manual_record(self.ic_user, self.ic_card, RegistroPonto.SAIDA, minutes_offset=-30)
        today = timezone.localdate()
        this_week_start = today - timedelta(days=(today.weekday() + 1) % 7)
        previous_week_start = this_week_start - timedelta(days=7)
        FechamentoSemanal.objects.create(
            usuario=self.ic_user,
            semana_inicio=previous_week_start,
            semana_fim=previous_week_start + timedelta(days=6),
            trabalhado_segundos=3600,
            meta_segundos=7200,
            saldo_segundos=-3600,
        )

        self.client.force_login(self.ic_user)
        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'UID do cartão')
        self.assertContains(response, 'ABC123')
        self.assertContains(response, '01:00')
        self.assertContains(response, '02:00')
        self.assertContains(response, '-01:00')
        self.assertNotContains(response, '3600 s')

    def test_admin_sees_each_users_bank_and_history_separately(self):
        self._create_manual_record(self.ic_user, self.ic_card, RegistroPonto.ENTRADA, minutes_offset=-90)
        self._create_manual_record(self.other_user, self.other_card, RegistroPonto.ENTRADA, minutes_offset=-80)
        self._create_manual_record(self.ic_user, self.ic_card, RegistroPonto.SAIDA, minutes_offset=-30)
        self._create_manual_record(self.other_user, self.other_card, RegistroPonto.SAIDA, minutes_offset=-20)

        today = timezone.localdate()
        this_week_start = today - timedelta(days=(today.weekday() + 1) % 7)
        previous_week_start = this_week_start - timedelta(days=7)
        for user in (self.ic_user, self.other_user):
            FechamentoSemanal.objects.create(
                usuario=user,
                semana_inicio=previous_week_start,
                semana_fim=previous_week_start + timedelta(days=6),
                trabalhado_segundos=3600,
                meta_segundos=7200,
                saldo_segundos=-3600,
            )

        self.client.force_login(self.admin_user)
        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)
        bank_rows = response.context['bank_rows']
        self.assertEqual(len(bank_rows), 2)
        self.assertEqual({row['weekly_seconds'] for row in bank_rows}, {3600})
        self.assertEqual(response.context['weekly_total_hhmm'], '02:00')
        history_users = {item.usuario.username for item in response.context['historico_semanal']}
        self.assertEqual(history_users, {self.ic_user.username, self.other_user.username})
        self.assertContains(response, self.ic_user.get_full_name())
        self.assertContains(response, self.other_user.get_full_name())

    def test_admin_can_export_csv(self):
        self._create_manual_record(self.ic_user, self.ic_card, RegistroPonto.ENTRADA, minutes_offset=-90)
        self._create_manual_record(self.other_user, self.other_card, RegistroPonto.ENTRADA, minutes_offset=-120)

        self.client.force_login(self.admin_user)
        response = self.client.get(self.export_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv')
        content = response.content.decode('utf-8')
        self.assertIn(self.ic_user.get_full_name(), content)
        self.assertIn(self.other_user.get_full_name(), content)

    def test_only_admin_can_manage_calendar_rules(self):
        payload = {
            'form_type': 'calendario',
            'nome': 'Feriado de teste',
            'tipo': CalendarioRegra.FERIADO,
            'data_inicio': '2026-12-25',
            'data_fim': '',
            'observacao': '',
        }
        self.client.force_login(self.ic_user)
        denied = self.client.post(self.dashboard_url, payload)
        self.assertEqual(denied.status_code, 403)
        self.client.force_login(self.admin_user)
        accepted = self.client.post(self.dashboard_url, payload)
        self.assertEqual(accepted.status_code, 302)
        self.assertTrue(CalendarioRegra.objects.filter(nome='Feriado de teste').exists())

    def test_admin_can_create_ic_profile_and_card_together(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('cadastrar_cartao'), {
            'form_type': 'perfil',
            'first_name': 'Nova',
            'last_name': 'Aluna',
            'username': 'nova_aluna',
            'email': 'nova@example.com',
            'group_name': 'ic',
            'uid': 'aa bb cc 11',
            'temporary_password': 'temporary-secret-123',
            'meta_semanal_horas': '12',
        })

        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='nova_aluna')
        card = CartaoRFID.objects.get(uid='AABBCC11')
        profile = PerfilUsuario.objects.get(user=user)
        self.assertEqual(card.usuario, user)
        self.assertEqual(profile.role, PerfilUsuario.ROLE_IC)
        self.assertEqual(profile.meta_semanal_segundos, 12 * 3600)
        self.assertTrue(profile.must_change_password)
        self.assertTrue(user.groups.filter(name='ic').exists())
        self.assertTrue(user.is_active)
        self.assertTrue(user.check_password('temporary-secret-123'))

    def test_ic_cannot_create_profiles(self):
        self.client.force_login(self.ic_user)
        response = self.client.post(reverse('cadastrar_cartao'), {
            'form_type': 'perfil',
            'first_name': 'Não',
            'last_name': 'Permitido',
            'username': 'nao_permitido',
            'group_name': 'ic',
            'uid': 'AABBCCDD',
            'temporary_password': 'temporary-secret-123',
            'meta_semanal_horas': '20',
        })

        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username='nao_permitido').exists())

    def test_admin_cannot_create_profile_with_existing_card_uid(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('cadastrar_cartao'), {
            'form_type': 'perfil',
            'first_name': 'Duplicada',
            'last_name': 'UID',
            'username': 'duplicate_uid',
            'group_name': 'ic',
            'uid': 'abc123',
            'temporary_password': 'temporary-secret-123',
            'meta_semanal_horas': '20',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Este UID já está cadastrado.')
        self.assertFalse(User.objects.filter(username='duplicate_uid').exists())

    def test_new_admin_category_gets_admin_role_and_must_change_password(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('cadastrar_cartao'), {
            'form_type': 'perfil',
            'first_name': 'Novo',
            'last_name': 'Professor',
            'username': 'novo_professor',
            'group_name': 'professor',
            'uid': 'AA112233',
            'temporary_password': 'temporary-secret-123',
            'meta_semanal_horas': '20',
        })

        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='novo_professor')
        self.assertTrue(user.groups.filter(name='professor').exists())
        profile = PerfilUsuario.objects.get(user=user)
        self.assertEqual(profile.role, PerfilUsuario.ROLE_SUPERVISOR)
        self.assertTrue(profile.must_change_password)

    def test_new_administrator_category_gets_administrator_role(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('cadastrar_cartao'), {
            'form_type': 'perfil',
            'first_name': 'Nova',
            'last_name': 'Administradora',
            'username': 'nova_administradora',
            'group_name': 'adm',
            'uid': 'AA112244',
            'temporary_password': 'temporary-secret-123',
            'meta_semanal_horas': '20',
        })

        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='nova_administradora')
        profile = PerfilUsuario.objects.get(user=user)
        self.assertTrue(user.groups.filter(name='adm').exists())
        self.assertEqual(profile.role, PerfilUsuario.ROLE_ADMIN)
        self.assertTrue(profile.must_change_password)

    def test_first_login_requires_password_change_before_access(self):
        user = User.objects.create_user(
            username='first_login_user',
            password='temporary-secret-123',
            first_name='Primeiro',
            last_name='Login',
        )
        user.groups.add(self.ic_group)
        profile = PerfilUsuario.objects.create(
            user=user,
            role=PerfilUsuario.ROLE_IC,
            must_change_password=True,
        )

        login_response = self.client.post(reverse('login'), {
            'username': 'first_login_user',
            'password': 'temporary-secret-123',
        })
        self.assertRedirects(login_response, reverse('password_change'))
        self.assertRedirects(self.client.get(self.dashboard_url), reverse('password_change'))

        change_response = self.client.post(reverse('password_change'), {
            'new_password1': 'new-personal-password-456',
            'new_password2': 'new-personal-password-456',
        })
        self.assertRedirects(change_response, reverse('home'))
        profile.refresh_from_db()
        user.refresh_from_db()
        self.assertFalse(profile.must_change_password)
        self.assertTrue(user.check_password('new-personal-password-456'))
        self.assertEqual(self.client.get(self.dashboard_url).status_code, 200)

    def test_first_login_password_must_match_and_differ_from_temporary(self):
        user = User.objects.create_user(username='password_change_user', password='temporary-secret-123')
        user.groups.add(self.ic_group)
        PerfilUsuario.objects.create(user=user, role=PerfilUsuario.ROLE_IC, must_change_password=True)
        self.client.force_login(user)

        reused = self.client.post(reverse('password_change'), {
            'new_password1': 'temporary-secret-123',
            'new_password2': 'temporary-secret-123',
        })
        self.assertEqual(reused.status_code, 200)

        mismatch = self.client.post(reverse('password_change'), {
            'new_password1': 'new-personal-password-456',
            'new_password2': 'different-personal-password',
        })
        self.assertEqual(mismatch.status_code, 200)
        self.assertTrue(PerfilUsuario.objects.get(user=user).must_change_password)


class TestImportRfidExcel(TestCase):
    def test_imports_registers_from_excel_idempotently_and_supports_dry_run(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'RFID.xlsx'
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = 'Registros'
            sheet.append(['Nome', 'UID', 'Data', 'Hora', 'Movimento'])
            sheet.append(['Não Cadastrado', '97F3965F', datetime(2026, 12, 15), datetime_time(8, 30), 'Entrada'])
            sheet.append(['Não Cadastrado', '131DE74C', datetime(2026, 12, 15), datetime_time(9, 0), 'Saída (Automática - Pós 20h)'])
            workbook.save(path)

            call_command('importar_planilha_ponto', '--xlsx', str(path), '--dry-run', stdout=StringIO())
            self.assertEqual(RegistroPonto.objects.count(), 0)

            call_command('importar_planilha_ponto', '--xlsx', str(path), stdout=StringIO())
            call_command('importar_planilha_ponto', '--xlsx', str(path), stdout=StringIO())

        self.assertEqual(RegistroPonto.objects.count(), 2)
        known_record = RegistroPonto.objects.get(uid_tag='97F3965F')
        self.assertEqual(known_record.usuario.username, 'fabiana')
        self.assertEqual(known_record.tipo_movimento, RegistroPonto.ENTRADA)
        self.assertEqual(known_record.data_ponto.isoformat(), '2026-12-15')
        self.assertEqual(known_record.hora_ponto.isoformat(), '08:30:00')
        unknown_record = RegistroPonto.objects.get(uid_tag='131DE74C')
        self.assertIsNone(unknown_record.usuario)
        self.assertEqual(unknown_record.nome_aluno, 'Não Cadastrado')
        self.assertEqual(unknown_record.tipo_movimento, RegistroPonto.SAIDA)


class TestImportWeeklyHistory(TestCase):
    def create_workbook(self, path):
        workbook = Workbook()
        users = workbook.active
        users.title = 'Usuarios'
        users.append([None, 'NOME', 'Porcentagem de Presença'])
        users.append(['UID001', 'Ada Lovelace', 0])

        history = workbook.create_sheet('Histórico Semanal')
        history.append([
            'Nome', 'UID', 'Período da Semana', 'Total Trabalhado', 'Meta',
            'Saldo da Semana', 'Total em Segundos', 'Saldo em Segundos',
        ])
        history.append([
            'Ada Lovelace', 'UID001', '11/10/2026 a 17/10/2026',
            '01:00:00', '00:00:00', '+01:00:00', 3600, 3600,
        ])

        bank = workbook.create_sheet('Banco de Horas')
        bank.append(['Nome', 'UID', 'Saldo do Banco', 'Saldo em Segundos'])
        bank.append(['Ada Lovelace', 'UID001', '+01:00:00', 3600])

        grade = workbook.create_sheet('GRADE_HORARIOS')
        grade.append(['UID', 'Nome', 'Dia_Semana', 'Inicio', 'Fim'])
        grade.append(['UID001', 'Ada Lovelace', 2, datetime_time(9), datetime_time(12)])

        calendar = workbook.create_sheet('Calendario')
        calendar.append(['data_inicio', 'data_fim', 'Descrição', 'fator', 'modo'])
        calendar.append(['12/10/2026', '12/10/2026', 'Feriado', 0, 'GRADE'])
        calendar.append([
            '19/12/2026', '17/01/2026', 'Ferias coletiva 1109', 0, 'LIVRE',
        ])

        justifications = workbook.create_sheet('Justificativas')
        justifications.append(['UID', 'Nome', 'data_inicio', 'data_fim', 'Motivo'])
        justifications.append([
            'UID00X', 'Ada Lovelace', '02/12/2026', '02/12/2026', 'Consulta',
        ])
        workbook.save(path)

    def setUp(self):
        self.user = User.objects.create_user(
            username='ada_lovelace',
            password='original-secure-password',
            first_name='Ada',
            last_name='Lovelace',
        )
        self.seed_user = User.objects.create_user(
            username='ada',
            first_name='Ada',
            last_name='Lovelace',
        )
        self.card = CartaoRFID.objects.create(uid='UID001', usuario=self.seed_user)
        RegistroPonto.objects.create(
            cartao=self.card,
            usuario=self.seed_user,
            nome_aluno='Ada',
            uid_tag='UID001',
            tipo_movimento=RegistroPonto.ENTRADA,
            timestamp=timezone.now(),
        )

    def test_imports_history_rules_and_reconciles_identity_idempotently(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'RFID.xlsx'
            self.create_workbook(path)

            dry_run = StringIO()
            call_command('importar_historico_semanal', '--xlsx', str(path), '--dry-run', stdout=dry_run)
            self.assertIn('fechamentos_criados=1', dry_run.getvalue())
            self.assertIn('associada a Ada Lovelace pelo nome único', dry_run.getvalue())
            self.assertEqual(FechamentoSemanal.objects.count(), 0)
            self.assertEqual(self.card.usuario, self.seed_user)

            call_command('importar_historico_semanal', '--xlsx', str(path), stdout=StringIO())
            call_command('importar_historico_semanal', '--xlsx', str(path), stdout=StringIO())

        self.assertEqual(FechamentoSemanal.objects.count(), 1)
        fechamento = FechamentoSemanal.objects.get()
        self.assertEqual(fechamento.semana_inicio.isoformat(), '2026-10-11')
        self.assertEqual(fechamento.semana_fim.isoformat(), '2026-10-17')
        self.assertEqual(fechamento.saldo_segundos, 3600)
        self.card.refresh_from_db()
        self.assertEqual(self.card.usuario, self.user)
        record = RegistroPonto.objects.get()
        self.assertEqual(record.usuario, self.user)
        self.assertEqual(record.nome_aluno, 'Ada Lovelace')
        self.assertEqual(GradeHorario.objects.get().dia_semana, 1)
        self.assertTrue(CalendarioRegra.objects.filter(
            nome='Ferias coletiva 1109', data_fim=datetime(2027, 1, 17).date()
        ).exists())
        self.assertEqual(Justificativa.objects.count(), 1)
        self.assertTrue(self.user.check_password('original-secure-password'))
        self.assertFalse(self.seed_user.has_usable_password())

    def test_conflicting_immutable_weekly_close_rolls_back_everything(self):
        FechamentoSemanal.objects.create(
            usuario=self.user,
            semana_inicio=datetime(2026, 10, 11).date(),
            semana_fim=datetime(2026, 10, 17).date(),
            trabalhado_segundos=1,
            meta_segundos=0,
            saldo_segundos=1,
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'RFID.xlsx'
            self.create_workbook(path)
            from django.core.management.base import CommandError

            with self.assertRaises(CommandError):
                call_command('importar_historico_semanal', '--xlsx', str(path), stdout=StringIO())

        self.card.refresh_from_db()
        self.assertEqual(self.card.usuario, self.seed_user)
        self.assertEqual(GradeHorario.objects.count(), 0)
        self.assertEqual(CalendarioRegra.objects.count(), 0)
        self.assertEqual(Justificativa.objects.count(), 0)

    def test_resolves_primary_account_using_usable_linked_login(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=['password'])

        seed_profile, _ = PerfilUsuario.objects.get_or_create(
            user=self.seed_user,
            defaults={'role': PerfilUsuario.ROLE_IC},
        )
        seed_profile.conta_principal = self.user
        seed_profile.save(update_fields=['conta_principal', 'atualizado_em'])

        alias = User.objects.create_user(
            username='ada_alternate',
            password='alternate-secure-password',
            first_name='Ada',
            last_name='Lovelace',
        )
        PerfilUsuario.objects.create(
            user=alias,
            role=PerfilUsuario.ROLE_IC,
            conta_principal=self.user,
        )

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'RFID.xlsx'
            self.create_workbook(path)
            output = StringIO()
            call_command(
                'importar_historico_semanal',
                '--xlsx',
                str(path),
                '--dry-run',
                stdout=output,
            )

        self.assertIn('Ada Lovelace -> ada_lovelace', output.getvalue())
        self.assertEqual(FechamentoSemanal.objects.count(), 0)

    def test_refuses_to_import_when_only_unusable_password_account_matches(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=['password'])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'RFID.xlsx'
            self.create_workbook(path)
            from django.core.management.base import CommandError

            with self.assertRaisesMessage(CommandError, 'nenhuma tem senha utilizável'):
                call_command(
                    'importar_historico_semanal',
                    '--xlsx',
                    str(path),
                    '--dry-run',
                    stdout=StringIO(),
                )

        self.card.refresh_from_db()
        self.assertEqual(self.card.usuario, self.seed_user)
        self.assertEqual(FechamentoSemanal.objects.count(), 0)


class TestSeedRfidCards(TestCase):
    def test_seed_creates_user_without_password_and_preserves_existing_password(self):
        from scripts.seed_ic_cards import ALUNOS, ensure_user

        aluno = ALUNOS[0]
        user = ensure_user(aluno)
        self.assertFalse(user.has_usable_password())

        user.set_password('existing-secure-password')
        user.save(update_fields=['password'])
        original_password_hash = user.password
        ensure_user(aluno)
        user.refresh_from_db()

        self.assertEqual(user.password, original_password_hash)
        self.assertTrue(user.check_password('existing-secure-password'))

    def test_seed_refuses_to_reassign_a_card_owned_by_another_user(self):
        from scripts.seed_ic_cards import ALUNOS, ensure_card, ensure_user

        aluno = ALUNOS[0]
        intended_user = ensure_user(aluno)
        existing_owner = User.objects.create_user(username='other-card-owner')
        card = CartaoRFID.objects.create(uid=aluno.uid, usuario=existing_owner)

        with self.assertRaisesRegex(ValueError, 'já está associado a outro usuário'):
            ensure_card(intended_user, aluno.uid)

        card.refresh_from_db()
        self.assertEqual(card.usuario_id, existing_owner.id)
