"""Cálculo de estado e previsão de horímetro — usado por horimetro, preventiva e lider."""
from datetime import date, timedelta
from modules.db import query


def get_horimetro_info(eq_id, plano_ultima_horas=None, plano_ultima_data=None,
                       proxima_horas=None, intervalo_horas=None):
    """
    Retorna estado atual e previsão de horímetro de um equipamento.

    Combina três fontes:
      1. horimetro_leituras (leituras manuais)
      2. execucoes_preventivas.leitura_horimetro (registros de manutenção)
      3. plano_ultima_horas / plano_ultima_data (referência do plano)

    Extrapola as horas atuais com base na taxa média diária calculada sobre
    todas as leituras disponíveis (regressão linear simples).

    Retorna dict:
      horas_conhecidas  — leitura mais alta confirmada (float | None)
      data_conhecida    — data dessa leitura (str YYYY-MM-DD | None)
      horas_estimadas   — extrapolação até hoje (float | None)
      taxa_mensal       — média de horas/mês de uso (float | None)
      data_prevista     — ISO date prevista para atingir proxima_horas (str | None)
      dias_previstos    — dias restantes até proxima_horas (int | None)
      faltam_horas      — horas faltantes; negativo = já ultrapassou (float | None)
      status            — 'vencida' | 'proxima' | 'em_dia' | 'sem_dados'
    """
    leituras = []

    for r in query(
        "SELECT data_leitura AS data, horas FROM horimetro_leituras "
        "WHERE equipamento_id=? AND horas IS NOT NULL",
        (eq_id,)
    ):
        leituras.append({'data': r['data'], 'horas': float(r['horas'])})

    for r in query("""
        SELECT ep.data_execucao AS data, ep.leitura_horimetro AS horas
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        WHERE pp.equipamento_id=?
          AND ep.leitura_horimetro IS NOT NULL
          AND ep.status IN ('executada','validada')
    """, (eq_id,)):
        leituras.append({'data': r['data'], 'horas': float(r['horas'])})

    if plano_ultima_horas is not None and plano_ultima_data:
        leituras.append({'data': str(plano_ultima_data)[:10], 'horas': float(plano_ultima_horas)})

    leituras = [l for l in leituras if l['data'] and l['horas'] is not None]
    if not leituras:
        return {
            'horas_conhecidas': None, 'data_conhecida': None,
            'horas_estimadas': None, 'taxa_mensal': None,
            'data_prevista': None, 'dias_previstos': None,
            'faltam_horas': None, 'status': 'sem_dados',
        }

    # Deduplica e ordena cronologicamente
    seen = set()
    uniq = []
    for l in sorted(leituras, key=lambda x: (x['data'][:10], x['horas'])):
        k = (l['data'][:10], round(l['horas'], 1))
        if k not in seen:
            seen.add(k)
            uniq.append(l)

    max_l = max(uniq, key=lambda x: x['horas'])
    horas_conhecidas = max_l['horas']
    data_conhecida   = max_l['data'][:10]

    # Taxa diária via regressão linear (mínimos quadrados) sobre todos os pontos
    taxa_diaria = None
    if len(uniq) >= 2:
        try:
            datas = []
            horas_list = []
            ref = date.fromisoformat(uniq[0]['data'][:10])
            for l in uniq:
                d = date.fromisoformat(l['data'][:10])
                datas.append((d - ref).days)
                horas_list.append(l['horas'])
            n = len(datas)
            sx  = sum(datas)
            sy  = sum(horas_list)
            sxy = sum(x * y for x, y in zip(datas, horas_list))
            sxx = sum(x * x for x in datas)
            denom = n * sxx - sx * sx
            if denom > 0:
                slope = (n * sxy - sx * sy) / denom
                if slope > 0:
                    taxa_diaria = slope
        except Exception:
            pass

    # Extrapolação até hoje
    horas_estimadas = horas_conhecidas
    if taxa_diaria and taxa_diaria > 0:
        try:
            d_ref = date.fromisoformat(data_conhecida)
            dias_desde = (date.today() - d_ref).days
            if dias_desde > 0:
                horas_estimadas = horas_conhecidas + taxa_diaria * dias_desde
        except Exception:
            pass

    taxa_mensal = round(taxa_diaria * 30, 1) if taxa_diaria else None

    # Previsão
    data_prevista  = None
    dias_previstos = None
    faltam_horas   = None

    if proxima_horas is not None:
        faltam_horas = proxima_horas - horas_estimadas
        if faltam_horas > 0:
            if taxa_diaria and taxa_diaria > 0:
                dias_ate = faltam_horas / taxa_diaria
                dias_previstos = int(round(dias_ate))
                data_prevista  = (date.today() + timedelta(days=dias_previstos)).isoformat()
        else:
            dias_previstos = 0
            data_prevista  = date.today().isoformat()

    # Status — "vencida" só se a leitura REAL já ultrapassou o limite.
    # A estimativa extrapolada pode aproximar o alerta "proxima", mas nunca
    # marcar como vencida: sem leitura atual confirmada não há certeza de atraso.
    status = 'sem_dados'
    if proxima_horas is not None and faltam_horas is not None:
        faltam_horas_real = proxima_horas - horas_conhecidas
        if faltam_horas_real <= 0:
            # Leitura real confirmou que o limite foi atingido ou superado
            status = 'vencida'
        else:
            # Leitura real ainda abaixo do limite — usa estimativa só para "proxima"
            limite_alerta = (intervalo_horas * 0.15) if intervalo_horas else (proxima_horas * 0.10)
            status = 'proxima' if faltam_horas <= limite_alerta else 'em_dia'

    return {
        'horas_conhecidas': round(horas_conhecidas, 0),
        'data_conhecida':   data_conhecida,
        'horas_estimadas':  round(horas_estimadas, 0),
        'taxa_mensal':      taxa_mensal,
        'data_prevista':    data_prevista,
        'dias_previstos':   dias_previstos,
        'faltam_horas':     round(faltam_horas, 0) if faltam_horas is not None else None,
        'status':           status,
    }
