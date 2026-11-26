"""Importa a aba Registro da planilha de corretivas para o SGM.

Uso:
    python importar_registro_corretivas.py "caminho.xlsx" --replace

O processo é transacional, atualiza O.S. pelo número e marca registros da
planilha como históricos para não gerar notificações retroativas.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sqlite3
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook

BASE = Path(__file__).resolve().parent
DB = BASE / "manutencao.db"


def texto(valor) -> str:
    return str(valor or "").strip()


def codigo(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return texto(valor)


def chave(valor) -> str:
    normal = unicodedata.normalize("NFKD", texto(valor)).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]", "", normal.upper())


def data_hora(valor, apoio=None):
    if isinstance(valor, str):
        bruto = valor.strip()
        formatos = ("%d/%m/%Y %H:%M", "%d/%m/%Y%H:%M", "%m/%d/%Y %H:%M:%S")
        for formato in formatos:
            try:
                valor = datetime.strptime(bruto, formato)
                break
            except ValueError:
                pass
        if not isinstance(valor, datetime):
            partes = [int(x) for x in re.findall(r"\d+", bruto)]
            if len(partes) >= 4 and isinstance(apoio, datetime):
                a, b = partes[0], partes[1]
                # Textos com segundo grupo > 12 estão no formato mês/dia.
                dia, mes = (b, a) if b > 12 and a <= 12 else (a, min(b, 12))
                try:
                    valor = datetime(apoio.year, mes, dia, partes[-2], partes[-1])
                except ValueError:
                    valor = None
    if not isinstance(valor, datetime):
        return None
    # Duas células da fonte possuem 8026/2029; a execução confirma 2026.
    if not 2020 <= valor.year <= 2030 or (valor.year > datetime.now().year + 1):
        if isinstance(apoio, datetime) and 2020 <= apoio.year <= 2030:
            valor = valor.replace(year=apoio.year)
    return valor


def status_sgm(valor: str) -> str:
    v = chave(valor)
    if v in {"REALIZADO", "CONCLUIDO", "CONCLUIDA"}:
        return "concluída"
    return "aberta"


def principal():
    parser = argparse.ArgumentParser()
    parser.add_argument("arquivo", type=Path)
    parser.add_argument("--replace", action="store_true", help="remove as O.S. existentes antes da importação")
    args = parser.parse_args()
    if not args.arquivo.exists():
        raise SystemExit(f"Arquivo não encontrado: {args.arquivo}")
    if not DB.exists():
        raise SystemExit(f"Banco não encontrado: {DB}")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = DB.with_name(f"manutencao_backup_antes_registro_{stamp}.db")
    shutil.copy2(DB, backup)

    wb = load_workbook(args.arquivo, read_only=True, data_only=True)
    if "Registro" not in wb.sheetnames:
        raise SystemExit("A planilha não possui a aba 'Registro'.")
    ws = wb["Registro"]

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=OFF")
        existentes = {r[1] for r in con.execute("PRAGMA table_info(ordens_servico)")}
        for nome in ("solicitante_historico", "mf_historico", "equipamento_historico", "setor_historico"):
            if nome not in existentes:
                con.execute(f"ALTER TABLE ordens_servico ADD COLUMN {nome} TEXT")

        if args.replace:
            con.execute("DELETE FROM notificacao_leituras WHERE evento_chave LIKE 'os_nova:%' OR evento_chave LIKE 'os_status:%'")
            for tabela in ("os_fotos", "os_pecas", "os_historico"):
                con.execute(f"DELETE FROM {tabela}")
            con.execute("DELETE FROM ordens_servico")

        equipamentos = {chave(r["codigo"]): r for r in con.execute("SELECT id,codigo,nome FROM equipamentos")}
        generico = con.execute("SELECT id FROM equipamentos WHERE codigo='HIST-SEM-MF'").fetchone()
        if not generico:
            cur = con.execute(
                """INSERT INTO equipamentos
                   (codigo,nome,fabrica,status,observacoes,criado_em,criado_por)
                   VALUES ('HIST-SEM-MF','Não especificado','Histórico','inativo',
                           'Equipamento técnico usado somente para registros históricos',?,1)""",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),),
            )
            equipamento_generico = cur.lastrowid
        else:
            equipamento_generico = generico["id"]

        inseridos = atualizados = ignorados = 0
        for linha, row in enumerate(ws.iter_rows(values_only=True), 1):
            if linha == 1 or not row or row[0] is None:
                continue
            try:
                numero = str(int(float(row[0])))
            except (TypeError, ValueError):
                ignorados += 1
                continue

            inicio_exec = row[9] if len(row) > 9 else None
            inicio_exec = data_hora(inicio_exec)
            solicitado_em = data_hora(row[2] if len(row) > 2 else None, inicio_exec)
            solicitado_em = solicitado_em or inicio_exec or data_hora(row[10] if len(row) > 10 else None)
            if solicitado_em is None:
                ignorados += 1
                continue
            inicio_exec = inicio_exec or solicitado_em
            conclusao = data_hora(row[10] if len(row) > 10 else None, inicio_exec)
            mf = codigo(row[3] if len(row) > 3 else None)
            setor = texto(row[4] if len(row) > 4 else None)
            equipe = texto(row[5] if len(row) > 5 else None)
            solicitado = texto(row[6] if len(row) > 6 else None) or "Não informado"
            profissionais = ", ".join(x for x in (
                texto(row[7] if len(row) > 7 else None),
                texto(row[8] if len(row) > 8 else None),
            ) if x)
            executado = texto(row[12] if len(row) > 12 else None)
            situacao = status_sgm(texto(row[13] if len(row) > 13 else None))
            eq = equipamentos.get(chave(mf)) if mf else None
            eq_id = eq["id"] if eq else equipamento_generico
            eq_nome = None if eq else ("Não especificado" if not mf else "Equipamento histórico")
            concluido_em = conclusao.strftime("%Y-%m-%d %H:%M:%S") if conclusao else None
            data_execucao = inicio_exec.strftime("%Y-%m-%d") if inicio_exec else None
            equipe_sgm = equipe.lower().replace("elétrica", "eletricista").replace("mecânica", "mecânico")
            valores = (
                eq_id, "corretiva", "normal", solicitado, solicitado_em.strftime("%Y-%m-%d"),
                situacao, data_execucao, executado, solicitado_em.strftime("%Y-%m-%d %H:%M:%S"),
                concluido_em or solicitado_em.strftime("%Y-%m-%d %H:%M:%S"), 1, equipe_sgm,
                concluido_em, profissionais, texto(row[1]), mf or None, eq_nome, setor or None, numero,
            )
            existe = con.execute("SELECT id FROM ordens_servico WHERE numero=?", (numero,)).fetchone()
            if existe:
                con.execute(
                    """UPDATE ordens_servico SET equipamento_id=?,tipo=?,prioridade=?,descricao=?,
                       data_abertura=?,status=?,data_execucao=?,descricao_execucao=?,criado_em=?,
                       atualizado_em=?,is_historico=?,equipe=?,concluido_em=?,tecnico_responsavel=?,
                       solicitante_historico=?,mf_historico=?,equipamento_historico=?,setor_historico=?
                       WHERE numero=?""", valores,
                )
                atualizados += 1
            else:
                con.execute(
                    """INSERT INTO ordens_servico
                       (equipamento_id,tipo,prioridade,descricao,data_abertura,status,data_execucao,
                        descricao_execucao,criado_em,atualizado_em,is_historico,equipe,concluido_em,
                        tecnico_responsavel,solicitante_historico,mf_historico,equipamento_historico,
                        setor_historico,numero)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", valores,
                )
                inseridos += 1

        con.commit()
        total = con.execute("SELECT COUNT(*) FROM ordens_servico").fetchone()[0]
        maior = con.execute("SELECT MAX(CAST(numero AS INTEGER)) FROM ordens_servico WHERE numero GLOB '[0-9]*'").fetchone()[0]
        print(f"Backup: {backup}")
        print(f"Inseridos: {inseridos} | Atualizados: {atualizados} | Ignorados: {ignorados}")
        print(f"Total no sistema: {total} | Próxima O.S.: {int(maior) + 1}")
    except Exception:
        con.rollback()
        print(f"Falha na importação. Banco preservado; backup: {backup}", file=sys.stderr)
        raise
    finally:
        con.close()


if __name__ == "__main__":
    principal()
