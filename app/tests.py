from datetime import datetime, time as datetime_time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from io import StringIO

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook

from .models import (
    BriseSensorReading, CalendarioRegra, CartaoRFID,
    GradeHorario, PerfilUsuario, RegistroPonto,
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
