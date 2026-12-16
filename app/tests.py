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
