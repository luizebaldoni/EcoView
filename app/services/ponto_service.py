from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from app.models import (
    CalendarioRegra,
    CartaoRFID,
    FechamentoSemanal,
    GradeHorario,
    Justificativa,
    RegistroPonto,
)
from app.services.identity_service import conta_principal


def inicio_semana(data):
    """Retorna o domingo da semana da data informada."""
    return data - timedelta(days=(data.weekday() + 1) % 7)


def _registro_kwargs(cartao, tipo, instante, *, automatico=False, duracao=0, acumulado=0):
    usuario = cartao.usuario
    return {
        'cartao': cartao,
        'usuario': usuario,
        'nome_aluno': (usuario.get_full_name() if usuario else '') or (usuario.username if usuario else 'Aluno sem cadastro'),
        'uid_tag': cartao.uid,
        'tipo_movimento': tipo,
        'timestamp': instante,
        'data_ponto': timezone.localtime(instante).date(),
        'hora_ponto': timezone.localtime(instante).time().replace(microsecond=0),
        'tempo_permanencia_segundos': max(0, int(duracao)),
        'acumulado_dia_segundos': max(0, int(acumulado)),
        'saida_automatica': automatico,
    }


@transaction.atomic
def registrar_batida(cartao, instante=None):
    """Registra uma batida, fechando entradas abandonadas às 20h ou na virada do dia."""
    instante = instante or timezone.localtime(timezone.now())
    cartao = CartaoRFID.objects.select_for_update().select_related('usuario').get(pk=cartao.pk)
    ultimo = (
        RegistroPonto.objects.select_for_update()
        .filter(cartao=cartao)
        .order_by('-timestamp', '-pk')
        .first()
    )

    if ultimo and ultimo.tipo_movimento == RegistroPonto.ENTRADA:
        data_entrada = timezone.localtime(ultimo.timestamp).date()
        hora_entrada = timezone.localtime(ultimo.timestamp).time()
        if data_entrada < instante.date() or hora_entrada >= time(20, 0):
            saida = RegistroPonto.objects.create(**_registro_kwargs(
                cartao, RegistroPonto.SAIDA, ultimo.timestamp,
                automatico=True, duracao=0,
            ))
            saida.observacao = 'Saída automática (sem permanência contabilizada).'
            saida.save(update_fields=['observacao'])
            ultimo = saida

    if ultimo and ultimo.tipo_movimento == RegistroPonto.ENTRADA:
        duracao = max(0, int((instante - ultimo.timestamp).total_seconds()))
        hoje = timezone.localtime(instante).date()
        registros_dia = RegistroPonto.objects.filter(usuario=cartao.usuario, data_ponto=hoje) if cartao.usuario_id else []
        acumulado = sum(r.tempo_permanencia_segundos for r in registros_dia)
        return RegistroPonto.objects.create(**_registro_kwargs(
            cartao, RegistroPonto.SAIDA, instante,
            duracao=duracao, acumulado=acumulado + duracao,
        ))

    return RegistroPonto.objects.create(**_registro_kwargs(cartao, RegistroPonto.ENTRADA, instante))


def _dias_semana(inicio, fim):
    atual = inicio
    while atual <= fim:
        yield atual
        atual += timedelta(days=1)


def calcular_meta_ajustada(usuario, semana_inicio):
    """Calcula a meta da semana, reduzindo dias anteriores à entrada, regras e justificativas."""
    perfil = getattr(usuario, 'perfil', None)
    meta = perfil.meta_semanal_segundos if perfil else 20 * 3600
    semana_fim = semana_inicio + timedelta(days=6)
    dias_base = [d for d in _dias_semana(semana_inicio, semana_fim) if d.weekday() < 5]
    if not dias_base:
        return 0
    meta_dia = meta / 5
    inicio_aluno = perfil.data_inicio if perfil else None
    elegivel = 0.0

    for dia in dias_base:
        if inicio_aluno and dia < inicio_aluno:
            continue
        regras = CalendarioRegra.objects.filter(data_inicio__lte=dia).filter(
            models_q_end(dia)
        )
        fator = 1.0
        for regra in regras:
            if regra.tipo in {CalendarioRegra.FERIADO, CalendarioRegra.LIVRE}:
                fator = 0.0
                break
            if regra.tipo == CalendarioRegra.MEIO_EXPEDIENTE:
                fator = min(fator, 0.5)
        elegivel += fator

    reducao_justificada = 0
    for justificativa in Justificativa.objects.filter(
        usuario=usuario, data_inicio__lte=semana_fim, data_fim__gte=semana_inicio
    ):
        dias_justificados = sum(1 for dia in dias_base if justificativa.data_inicio <= dia <= justificativa.data_fim)
        if inicio_aluno:
            dias_justificados = sum(
                1 for dia in dias_base
                if justificativa.data_inicio <= dia <= justificativa.data_fim and dia >= inicio_aluno
            )
        if justificativa.desconto_segundos:
            total_dias = sum(
                1 for dia in _dias_semana(justificativa.data_inicio, justificativa.data_fim)
                if dia.weekday() < 5
            )
            if total_dias:
                reducao_justificada += int(justificativa.desconto_segundos * dias_justificados / total_dias)
        else:
            reducao_justificada += int(meta_dia * dias_justificados)
    return max(0, int(meta_dia * elegivel) - reducao_justificada)


def models_q_end(dia):
    from django.db.models import Q
    return Q(data_fim__gte=dia) | Q(data_fim__isnull=True, data_inicio=dia)


def _intervalos_trabalhados(usuario, inicio, fim):
    registros = list(RegistroPonto.objects.filter(
        usuario=usuario,
        timestamp__date__gte=inicio - timedelta(days=1),
        timestamp__date__lte=fim + timedelta(days=1),
    ).order_by('timestamp', 'pk'))
    aberto = None
    spans = []
    for registro in registros:
        if registro.tipo_movimento == RegistroPonto.ENTRADA:
            aberto = registro.timestamp
        elif aberto:
            spans.append((aberto, registro.timestamp))
            aberto = None
    return spans


def calcular_aderencia_grade(usuario, semana_inicio):
    """Retorna segundos programados, segundos efetivamente sobrepostos e percentual."""
    semana_fim = semana_inicio + timedelta(days=6)
    grade = list(GradeHorario.objects.filter(usuario=usuario, ativo=True))
    spans = _intervalos_trabalhados(usuario, semana_inicio, semana_fim)
    agendado = sobreposto = 0
    for dia in _dias_semana(semana_inicio, semana_fim):
        dia_grade = [g for g in grade if g.dia_semana == (dia.weekday() + 1) % 7]
        for turno in dia_grade:
            inicio = timezone.make_aware(datetime.combine(dia, turno.hora_inicio), timezone.get_current_timezone())
            fim = timezone.make_aware(datetime.combine(dia, turno.hora_fim), timezone.get_current_timezone())
            if fim <= inicio:
                fim += timedelta(days=1)
            agendado += int((fim - inicio).total_seconds())
            for real_inicio, real_fim in spans:
                sobre_inicio, sobre_fim = max(inicio, real_inicio), min(fim, real_fim)
                if sobre_fim > sobre_inicio:
                    sobreposto += int((sobre_fim - sobre_inicio).total_seconds())
    return {
        'segundos_grade': agendado,
        'segundos_sobrepostos': sobreposto,
        'percentual': round(100 * sobreposto / agendado, 2) if agendado else 0,
    }


def fechar_semana(usuario, semana_inicio):
    """Cria um fechamento semanal uma única vez; fechamentos existentes nunca são alterados."""
    usuario = conta_principal(usuario)
    semana_inicio = inicio_semana(semana_inicio)
    semana_fim = semana_inicio + timedelta(days=6)
    spans = _intervalos_trabalhados(usuario, semana_inicio, semana_fim)
    inicio_periodo = timezone.make_aware(datetime.combine(semana_inicio, time.min), timezone.get_current_timezone())
    fim_periodo = timezone.make_aware(datetime.combine(semana_fim + timedelta(days=1), time.min), timezone.get_current_timezone())
    trabalhado = sum(
        max(0, int((min(fim, fim_periodo) - max(inicio, inicio_periodo)).total_seconds()))
        for inicio, fim in spans
        if min(fim, fim_periodo) > max(inicio, inicio_periodo)
    )
    meta = calcular_meta_ajustada(usuario, semana_inicio)
    fechamento, criado = FechamentoSemanal.objects.get_or_create(
        usuario=usuario,
        semana_inicio=semana_inicio,
        defaults={
            'semana_fim': semana_fim,
            'trabalhado_segundos': trabalhado,
            'meta_segundos': meta,
            'saldo_segundos': trabalhado - meta,
        },
    )
    return fechamento, criado


def fechar_entradas_pos_20h(agora=None):
    """Fecha entradas abertas cuja origem foi às 20h ou depois."""
    agora = agora or timezone.localtime(timezone.now())
    entradas = RegistroPonto.objects.filter(tipo_movimento=RegistroPonto.ENTRADA).order_by('cartao_id', '-timestamp', '-pk')
    vistos = set()
    fechadas = 0
    for entrada in entradas:
        if entrada.cartao_id in vistos:
            continue
        vistos.add(entrada.cartao_id)
        entrada_local = timezone.localtime(entrada.timestamp)
        if entrada_local.date() == agora.date() and entrada_local.time() < time(20, 0):
            continue
        atual = RegistroPonto.objects.filter(cartao_id=entrada.cartao_id).order_by('-timestamp', '-pk').first()
        if atual and atual.pk == entrada.pk:
            RegistroPonto.objects.create(**_registro_kwargs(
                entrada.cartao, RegistroPonto.SAIDA, entrada.timestamp, automatico=True,
            ))
            fechadas += 1
    return fechadas
