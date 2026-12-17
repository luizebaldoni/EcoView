from datetime import datetime

from django.core.exceptions import ValidationError
from django.conf import settings
from django.db import models
from django.utils import timezone
def _current_local_time():
    return timezone.localtime(timezone.now()).time().replace(microsecond=0)
def normalize_rfid_uid(value):
    if value is None:
        return ''
    value = str(value).strip()
    value = ''.join(ch for ch in value if ch.isalnum())
    return value.upper()
class SensorReading(models.Model):
    timestamp = models.DateTimeField(default=timezone.now)
    sensor1 = models.FloatField()
    sensor2 = models.FloatField()
    sensor3 = models.FloatField()
    sensor4 = models.FloatField()
    sensor5 = models.FloatField()
    sensor6 = models.FloatField()
    sensor7 = models.FloatField()
    sensor8 = models.FloatField()
    sensor9 = models.FloatField()
    sensor10 = models.FloatField()
    sensor11 = models.FloatField()
    sensor12 = models.FloatField()
    sensor13 = models.FloatField()
    sensor14 = models.FloatField(null=True, blank=True)
    device_id = models.CharField(max_length=50, blank=True, null=True)
    battery_level = models.FloatField(blank=True, null=True)
    def __str__(self):
        return f"{self.device_id} - {self.timestamp.strftime('%Y-%m-%d %H:%M:%S')}"
    class Meta:
        ordering = ['-timestamp']
class PerfilUsuario(models.Model):
    ROLE_IC = 'ic'
    ROLE_ADMIN = 'admin'
    ROLE_SUPERVISOR = 'supervisor'
    ROLE_CHOICES = (
        (ROLE_IC, 'IC / Estagiário / Aluno'),
        (ROLE_ADMIN, 'Administrador'),
        (ROLE_SUPERVISOR, 'Pós-Graduação / Coordenador / Supervisor'),
    )
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='perfil')
    conta_principal = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='contas_alternativas',
        help_text='Conta principal da pessoa quando este login é alternativo.',
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_IC)
    meta_semanal_segundos = models.PositiveIntegerField(default=20 * 60 * 60, verbose_name='Meta semanal (segundos)')
    data_inicio = models.DateField(null=True, blank=True, verbose_name='Data de início')
    must_change_password = models.BooleanField(default=False, verbose_name='Deve alterar a senha no próximo login')
    ativo = models.BooleanField(default=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)
    def __str__(self):
        return f"{self.user.username} - {self.get_role_display()}"
    def is_ic(self):
        return self.role == self.ROLE_IC
    def is_admin_like(self):
        return self.role in {self.ROLE_ADMIN, self.ROLE_SUPERVISOR}
class CartaoRFID(models.Model):
    uid = models.CharField(max_length=50, unique=True, verbose_name='UID do Cartão')
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name='Dono do Cartão',
        null=True,
        blank=True,
    )
    cadastrado_em = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    def save(self, *args, **kwargs):
        self.uid = normalize_rfid_uid(self.uid)
        super().save(*args, **kwargs)
    def __str__(self):
        return f"{self.usuario.username if self.usuario else 'Sem dono'} - {self.uid}"
class AccessLog(models.Model):
    uid = models.CharField(max_length=32)
    autorizado = models.BooleanField()
    timestamp = models.DateTimeField(auto_now_add=True)
    cartao = models.ForeignKey(CartaoRFID, on_delete=models.SET_NULL, null=True, blank=True)
    def __str__(self):
        estado = 'Autorizado' if self.autorizado else 'Negado'
        return f"{self.uid} - {estado} - {self.timestamp}"
class RegistroPonto(models.Model):
    ENTRADA = 'ENTRADA'
    SAIDA = 'SAIDA'
    TIPO_CHOICES = (
        (ENTRADA, 'Entrada'),
        (SAIDA, 'Saída'),
    )
    cartao = models.ForeignKey(CartaoRFID, on_delete=models.CASCADE, related_name='registros')
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='registros_ponto',
        null=True,
        blank=True,
    )
    nome_aluno = models.CharField(max_length=150, default='', blank=True)
    uid_tag = models.CharField(max_length=50, default='', blank=True)
    tipo_movimento = models.CharField(max_length=10, choices=TIPO_CHOICES, default=ENTRADA)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True, verbose_name='Data/Hora da Batida')
    data_ponto = models.DateField(default=timezone.localdate, db_index=True)
    hora_ponto = models.TimeField(default=_current_local_time)
    observacao = models.TextField(blank=True)
    tempo_permanencia_segundos = models.PositiveIntegerField(default=0)
    acumulado_dia_segundos = models.PositiveIntegerField(default=0)
    saida_automatica = models.BooleanField(default=False)
    def save(self, *args, **kwargs):
        if self.timestamp:
            local_ts = timezone.localtime(self.timestamp)
            if not self.data_ponto:
                self.data_ponto = local_ts.date()
            if not self.hora_ponto:
                self.hora_ponto = local_ts.time().replace(microsecond=0)
        elif self.data_ponto and self.hora_ponto:
            combined = datetime.combine(self.data_ponto, self.hora_ponto)
            self.timestamp = timezone.make_aware(combined, timezone.get_current_timezone())
        if self.cartao_id:
            self.uid_tag = self.uid_tag or self.cartao.uid
            if not self.usuario_id and self.cartao.usuario_id:
                self.usuario = self.cartao.usuario
        if not self.nome_aluno and self.usuario_id:
            self.nome_aluno = self.usuario.get_full_name() or self.usuario.username
        super().save(*args, **kwargs)
    def __str__(self):
        return f"{self.nome_aluno} - {self.tipo_movimento} em {self.timestamp}"
    class Meta:
        ordering = ['-timestamp']


class CalendarioRegra(models.Model):
    FERIADO = 'FERIADO'
    MEIO_EXPEDIENTE = 'MEIO_EXPEDIENTE'
    LIVRE = 'LIVRE'
    TIPO_CHOICES = (
        (FERIADO, 'Feriado'),
        (MEIO_EXPEDIENTE, 'Meio expediente'),
        (LIVRE, 'Período livre'),
    )
    nome = models.CharField(max_length=150)
    tipo = models.CharField(max_length=20, choices=TIPO_CHOICES)
    data_inicio = models.DateField(db_index=True)
    data_fim = models.DateField(null=True, blank=True)
    observacao = models.TextField(blank=True)

    def __str__(self):
        return f'{self.nome} ({self.data_inicio})'


class GradeHorario(models.Model):
    # Domingo=0, alinhado ao histórico semanal da planilha.
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='grade_horarios')
    dia_semana = models.PositiveSmallIntegerField(help_text='0=domingo ... 6=sábado')
    hora_inicio = models.TimeField()
    hora_fim = models.TimeField()
    ativo = models.BooleanField(default=True)

    class Meta:
        ordering = ['usuario_id', 'dia_semana', 'hora_inicio']
        constraints = [models.CheckConstraint(condition=models.Q(dia_semana__lte=6), name='grade_dia_semana_0_6')]

    def __str__(self):
        return f'{self.usuario} - {self.dia_semana}: {self.hora_inicio}-{self.hora_fim}'


class Justificativa(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='justificativas')
    data_inicio = models.DateField(db_index=True)
    data_fim = models.DateField()
    descricao = models.CharField(max_length=200, blank=True)
    desconto_segundos = models.PositiveIntegerField(default=0, help_text='Redução da meta semanal em segundos')
    observacao = models.TextField(blank=True)

    def __str__(self):
        return f'{self.usuario} - {self.data_inicio} a {self.data_fim}'


class FechamentoSemanal(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='fechamentos_semanais')
    semana_inicio = models.DateField(help_text='Domingo')
    semana_fim = models.DateField(help_text='Sábado')
    trabalhado_segundos = models.PositiveIntegerField(default=0)
    meta_segundos = models.PositiveIntegerField(default=0)
    saldo_segundos = models.IntegerField(default=0)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-semana_inicio', 'usuario_id']
        constraints = [models.UniqueConstraint(fields=['usuario', 'semana_inicio'], name='fechamento_usuario_semana_unico')]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError('Fechamentos semanais são imutáveis.')
        super().save(*args, **kwargs)

    def reassign_user(self, usuario):
        if not self.pk:
            raise ValidationError('O fechamento precisa estar salvo antes da reassociação.')
        type(self).objects.filter(pk=self.pk).update(usuario=usuario)
        self.usuario = usuario

    def delete(self, *args, **kwargs):
        raise ValidationError('Fechamentos semanais são imutáveis.')

    def __str__(self):
        return f'{self.usuario} - semana de {self.semana_inicio}'
class BriseSensorReading(models.Model):
    """Sensor readings for Brise Vegetal monitoring (6 DS18B20, 2 DHT11 (temp+hum), 2 UV, 2 anemometers)"""
    timestamp = models.DateTimeField(default=timezone.now)
    ds18b20_1 = models.FloatField(null=True, blank=True)
    ds18b20_2 = models.FloatField(null=True, blank=True)
    ds18b20_3 = models.FloatField(null=True, blank=True)
    ds18b20_4 = models.FloatField(null=True, blank=True)
    ds18b20_5 = models.FloatField(null=True, blank=True)
    ds18b20_6 = models.FloatField(null=True, blank=True)
    dht11_1_temp = models.FloatField(null=True, blank=True)
    dht11_1_hum = models.FloatField(null=True, blank=True)
    dht11_2_temp = models.FloatField(null=True, blank=True)
    dht11_2_hum = models.FloatField(null=True, blank=True)
    uv_1 = models.FloatField(null=True, blank=True)
    uv_2 = models.FloatField(null=True, blank=True)
    wind_1 = models.FloatField(null=True, blank=True)
    wind_2 = models.FloatField(null=True, blank=True)
    device_id = models.CharField(max_length=50, blank=True, null=True)
    battery_level = models.FloatField(blank=True, null=True)
    def __str__(self):
        return f"BRISE {self.device_id} - {self.timestamp.strftime('%Y-%m-%d %H:%M:%S')}"
class PavimentosSensorReading(models.Model):
    """Placeholder model for pavimentos monitoring sensors. Add fields as needed."""
    timestamp = models.DateTimeField(default=timezone.now)
    sensor_a = models.FloatField(null=True, blank=True)
    sensor_b = models.FloatField(null=True, blank=True)
    device_id = models.CharField(max_length=50, blank=True, null=True)
    battery_level = models.FloatField(blank=True, null=True)
    def __str__(self):
        return f"PAV {self.device_id} - {self.timestamp.strftime('%Y-%m-%d %H:%M:%S')}"