"""
Sincronização automática de horímetros — Robôs 6 a 11.

Lê o hour_meter do PostgreSQL (monitoramento_robo) e insere leituras
no SQLite de manutenção. Pode ser executado de duas formas:

  1. Script standalone (Task Scheduler diário):
       python sync_horimetros_robo.py

  2. Chamado programaticamente pela rota Flask:
       from sync_horimetros_robo import sync_horimetros
       resultado = sync_horimetros()
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime
from pathlib import Path

# ── Configuração ──────────────────────────────────────────────────────────────

BASE     = Path(__file__).resolve().parent
DB_PATH  = BASE / 'manutencao.db'
ENV_PATH = BASE.parent.parent / '.env'
LOG_PATH = BASE.parent.parent / 'logs' / 'sync_horimetros_robo.log'

# IDs dos robôs que têm leitura automática via rede (robo6 em diante)
ROBO_IDS_AUTO = [f'robo{i}' for i in range(5, 12)]


# ── Utilitários ───────────────────────────────────────────────────────────────

def _load_env() -> dict:
    """Lê variáveis de ambiente do arquivo .env raiz."""
    env: dict = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, _, v = line.partition('=')
                env[k.strip()] = v.strip()
    return env


def _pg_connect(env: dict):
    """Cria conexão psycopg2 com o banco monitoramento_robo."""
    import psycopg2
    return psycopg2.connect(
        host=env.get('POSTGRES_HOST', 'localhost'),
        port=int(env.get('POSTGRES_PORT', 5432)),
        user=env.get('POSTGRES_USER', 'monitor'),
        password=env.get('POSTGRES_PASSWORD', ''),
        dbname=env.get('POSTGRES_DB_ROBO', 'monitoramento_robo'),
        connect_timeout=10,
    )


# ── Função principal ──────────────────────────────────────────────────────────

def sync_horimetros() -> dict:
    """
    Executa a sincronização e retorna um dicionário com o resultado:
      {
        'ok': bool,
        'inseridos': int,
        'ignorados': int,
        'erros': int,
        'detalhes': [str, ...],
        'timestamp': str (ISO),
      }
    """
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=str(LOG_PATH),
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(message)s',
    )
    log = logging.getLogger('sync_horimetros_robo')

    resultado = {
        'ok': False,
        'inseridos': 0,
        'ignorados': 0,
        'erros': 0,
        'detalhes': [],
        'timestamp': datetime.now().isoformat(timespec='seconds'),
    }

    def _detalhe(msg: str):
        resultado['detalhes'].append(msg)
        log.info(msg)

    # 1. Verificar psycopg2
    try:
        import psycopg2
        import psycopg2.extras
    except ImportError:
        msg = 'psycopg2 não instalado. Execute: pip install psycopg2-binary'
        log.error(msg)
        resultado['detalhes'].append(msg)
        return resultado

    # 2. Conectar ao PostgreSQL
    env = _load_env()
    try:
        pg_conn = _pg_connect(env)
        pg_conn.autocommit = True
    except Exception as exc:
        msg = f'Falha ao conectar PostgreSQL: {exc}'
        log.error(msg)
        resultado['detalhes'].append(msg)
        return resultado

    # 3. Buscar últimas leituras dos robôs
    try:
        with pg_conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (machine_id)
                    machine_id,
                    hour_meter,
                    registrado_em
                FROM robot_status
                WHERE machine_id = ANY(%s)
                  AND hour_meter IS NOT NULL
                  AND hour_meter > 0
                ORDER BY machine_id, registrado_em DESC
                """,
                (ROBO_IDS_AUTO,),
            )
            pg_rows = {r['machine_id']: dict(r) for r in cur.fetchall()}
        _detalhe(f'PostgreSQL: {len(pg_rows)} robôs com leitura ({", ".join(sorted(pg_rows))})')
    except Exception as exc:
        msg = f'Falha ao consultar PostgreSQL: {exc}'
        log.error(msg)
        resultado['detalhes'].append(msg)
        pg_conn.close()
        return resultado
    finally:
        pg_conn.close()

    if not pg_rows:
        _detalhe('Nenhum dado encontrado no PostgreSQL.')
        resultado['ok'] = True
        return resultado

    # 4. Processar cada robô no SQLite
    hoje = date.today().isoformat()
    obs_auto = 'Sync automática — Sistema de Monitoramento Robôs'

    try:
        sqlite = sqlite3.connect(str(DB_PATH))
        sqlite.row_factory = sqlite3.Row
    except Exception as exc:
        msg = f'Falha ao abrir SQLite: {exc}'
        log.error(msg)
        resultado['detalhes'].append(msg)
        return resultado

    try:
        for machine_id, pg_row in sorted(pg_rows.items()):
            tag = machine_id.replace('robo', '')
            hora_nova = float(pg_row['hour_meter'])

            # Localizar equipamento pelo tag_alternativa
            eq = sqlite.execute(
                """SELECT id FROM equipamentos
                   WHERE tag_alternativa = ?
                     AND controla_horimetro = 1
                     AND LOWER(nome) LIKE '%rob%'
                   LIMIT 1""",
                (tag,),
            ).fetchone()

            if not eq:
                _detalhe(f'{machine_id}: equipamento não encontrado (tag_alternativa={tag})')
                resultado['erros'] += 1
                continue

            eq_id = eq['id']

            # Última leitura registrada
            ultima = sqlite.execute(
                """SELECT horas FROM horimetro_leituras
                   WHERE equipamento_id = ?
                   ORDER BY horas DESC
                   LIMIT 1""",
                (eq_id,),
            ).fetchone()
            ultima_horas = float(ultima['horas']) if ultima else 0.0

            # Horímetro só cresce — ignorar se valor não avançou
            if hora_nova <= ultima_horas:
                _detalhe(
                    f'{machine_id} (eq={eq_id}): sem avanço '
                    f'({hora_nova:.2f}h ≤ última {ultima_horas:.2f}h) — ignorado'
                )
                resultado['ignorados'] += 1
                continue

            # Evitar duplicata no mesmo dia com mesmo valor
            dup = sqlite.execute(
                """SELECT id FROM horimetro_leituras
                   WHERE equipamento_id = ? AND data_leitura = ? AND horas = ?
                   LIMIT 1""",
                (eq_id, hoje, hora_nova),
            ).fetchone()
            if dup:
                _detalhe(f'{machine_id} (eq={eq_id}): leitura {hora_nova:.2f}h já registrada hoje')
                resultado['ignorados'] += 1
                continue

            # Inserir
            sqlite.execute(
                """INSERT INTO horimetro_leituras
                   (equipamento_id, data_leitura, horas, registrado_por, observacao, criado_em)
                   VALUES (?, ?, ?, 1, ?, ?)""",
                (eq_id, hoje, hora_nova, obs_auto, datetime.now().isoformat(timespec='seconds')),
            )
            _detalhe(f'{machine_id} (eq={eq_id}): inserido {hora_nova:.2f}h')
            resultado['inseridos'] += 1

        sqlite.commit()
        resultado['ok'] = True
        _detalhe(
            f'Concluído: {resultado["inseridos"]} inseridos, '
            f'{resultado["ignorados"]} ignorados, {resultado["erros"]} erros'
        )

    except Exception as exc:
        msg = f'Erro durante inserção: {exc}'
        log.error(msg)
        resultado['detalhes'].append(msg)
        try:
            sqlite.rollback()
        except Exception:
            pass
    finally:
        sqlite.close()

    return resultado


# ── Entry-point CLI ───────────────────────────────────────────────────────────

if __name__ == '__main__':
    import sys
    res = sync_horimetros()
    for linha in res['detalhes']:
        print(linha)
    sys.exit(0 if res['ok'] else 1)
