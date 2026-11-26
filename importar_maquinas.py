"""
Importação de Cadastro de Máquinas.xlsx para o banco manutencao.db
- Apaga e recria todos os equipamentos e setores
- TAGs duplicadas recebem sufixo de setor; tag original fica em tag_alternativa
"""
import sqlite3, openpyxl, re, sys
from datetime import datetime
from collections import Counter

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

DB   = r'F:\Arquivos\Departamento da Qualidade\TREINAMENTOS - CIENCIA DE DADOS E IA\manutencao\manutencao.db'
XLSX = r'F:\Arquivos\Departamento da Qualidade\TREINAMENTOS - CIENCIA DE DADOS E IA\Cadastro de Máquinas.xlsx'

# ─── Mapeamentos ─────────────────────────────────────────────────────────────

FAB_MAP = {1: 'Fab 1', 2: 'Fab 2', '1': 'Fab 1', '2': 'Fab 2'}

TIPO_MAP = {
    'Corretiva':                                    'corretiva',
    'Preventiva / Corretiva':                       'preventiva,corretiva',
    'Verificação / Preventiva / Corretiva':         'verificacao_display,preventiva,corretiva',
    'Verificação Display / Corretiva':              'verificacao_display,corretiva',
    'Verificação Display / Preventiva / Corretiva': 'verificacao_display,preventiva,corretiva',
}

# Normalização de nomes de setor (strip + mapa de equivalências)
SETOR_NORM = {
    'Jato de granalha':           'Jato de Granalha',
    'Laser  ':                    'Laser',
    'Solda robô':                 'Solda Robô',
    'Solda Manual Fábrica 2':     'Solda Manual Fábrica 02',
    'Solda Manual Fábrica 01':    'Solda Manual Fábrica 01',
    'Solda Manual fábrica 01': 'Solda Manual Fábrica 01',
}

def norm_setor(v):
    if not v:
        return None
    s = str(v).strip()
    return SETOR_NORM.get(s, s) or None

def clean(v, na_vals=('N/A', 'N/a', 'n/a', 'Nao', 'Não', 'None', 'none', 'NA')):
    if v is None:
        return None
    s = str(v).strip()
    if not s or s in na_vals:
        return None
    return s

def fmt_date(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime('%Y-%m-%d')
    s = str(v).strip()
    if not s or s == ' ':
        return None
    for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y'):
        try:
            return datetime.strptime(s, fmt).strftime('%Y-%m-%d')
        except ValueError:
            pass
    return None

def abrev_setor(s):
    """Abreviação de 1-8 chars para sufixo de desambiguação."""
    if not s:
        return ''
    words = re.sub(r'[^\w\s]', '', s).split()
    return ''.join(w[:3].upper() for w in words[:2])

# ─── Conexão ─────────────────────────────────────────────────────────────────

conn = sqlite3.connect(DB)
conn.execute("PRAGMA foreign_keys = OFF")
conn.execute("PRAGMA journal_mode = WAL")
now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

# ─── 1. Limpar tabelas dependentes ───────────────────────────────────────────

print("=" * 60)
print("ETAPA 1 — Limpando banco de dados")
print("=" * 60)

tabelas_dependentes = [
    'os_fotos', 'os_pecas', 'os_historico', 'ordens_servico',
    'horimetro_leituras', 'documentos',
    'plano_checklist', 'execucoes_preventivas', 'planos_preventivos',
    'equipamentos', 'setores',
]
for t in tabelas_dependentes:
    try:
        cur = conn.execute(f'DELETE FROM {t}')
        print(f'  ✓ {t}: {cur.rowcount} registros removidos')
    except Exception as e:
        print(f'  ✗ {t}: {e}')

conn.commit()

# ─── 2. Ler Excel ─────────────────────────────────────────────────────────────

print()
print("=" * 60)
print("ETAPA 2 — Lendo Excel")
print("=" * 60)

wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
ws = wb.active
rows = list(ws.values)
dados = [r for r in rows[1:] if r[0] is not None and str(r[0]).strip() != '']
print(f'  {len(dados)} equipamentos encontrados no arquivo')

# ─── 3. Criar setores ─────────────────────────────────────────────────────────

print()
print("=" * 60)
print("ETAPA 3 — Criando setores")
print("=" * 60)

setor_map = {}  # (nome_norm, fab) → id
for r in dados:
    fab = FAB_MAP.get(r[7])
    if not fab:
        continue
    setor = norm_setor(r[8])
    if not setor:
        continue
    key = (setor, fab)
    if key not in setor_map:
        cur = conn.execute(
            "INSERT INTO setores (nome, fabrica, ativo, criado_em) VALUES (?,?,1,?)",
            (setor, fab, now_str)
        )
        setor_map[key] = cur.lastrowid

conn.commit()
print(f'  {len(setor_map)} setores criados:')
for (nome, fab), sid in sorted(setor_map.items()):
    print(f'    [{fab}] {nome}')

# ─── 4. Identificar TAGs duplicadas ──────────────────────────────────────────

print()
print("=" * 60)
print("ETAPA 4 — Resolvendo TAGs duplicadas")
print("=" * 60)

tag_counter = Counter(str(r[0]).strip().upper() for r in dados)
tags_dup = {t for t, c in tag_counter.items() if c > 1}
print(f'  TAGs únicas: {tag_counter.total() - sum(c for c in tag_counter.values() if c > 1)}')
print(f'  TAGs duplicadas ({len(tags_dup)} TAGs, {sum(tag_counter[t] for t in tags_dup)} ocorrências):')
for t in sorted(tags_dup):
    print(f'    {t} → {tag_counter[t]}x')

# ─── 5. Inserir equipamentos ─────────────────────────────────────────────────

print()
print("=" * 60)
print("ETAPA 5 — Inserindo equipamentos")
print("=" * 60)

inseridos   = 0
pulados     = 0
desambig    = []
codigos_usados = set()

for r in dados:
    tag_orig = str(r[0]).strip()
    codigo   = tag_orig.upper()

    nome      = clean(r[1]) or codigo
    fabricante= clean(r[2])
    if fabricante and fabricante.upper() in ('N/A', 'N/A'): fabricante = None
    modelo    = clean(r[3])
    if modelo and modelo.upper() in ('N/A',): modelo = None

    numero_serie = clean(r[4])
    capacidade   = clean(r[5])
    data_aq      = fmt_date(r[6])

    fab_raw = r[7]
    fab     = FAB_MAP.get(fab_raw, 'Fab 1')

    setor     = norm_setor(r[8])
    setor_id  = setor_map.get((setor, fab)) if setor else None
    local_set = clean(r[9])

    tipo_raw = clean(r[11])
    tipo_mnt = TIPO_MAP.get(tipo_raw) if tipo_raw else None
    if tipo_raw and not tipo_mnt:
        # Fallback: tentar parsear separando por /
        partes = [p.strip().lower() for p in tipo_raw.split('/')]
        mapped = []
        for p in partes:
            if 'verif' in p:   mapped.append('verificacao_display')
            elif 'prev' in p:  mapped.append('preventiva')
            elif 'corr' in p:  mapped.append('corretiva')
        tipo_mnt = ','.join(dict.fromkeys(mapped)) or None

    controla_hor = 1 if r[26] and str(r[26]).strip().lower() == 'x' else 0

    # ── Desambiguação de TAGs duplicadas ──────────────────────────────────────
    tag_alt = None
    if codigo in tags_dup:
        tag_alt = codigo   # preserva original para exibição
        # Gera sufixo único: TAG-SETORABB-F1/F2
        fab_num = '1' if fab == 'Fab 1' else '2'
        suf = f"-{abrev_setor(setor)}-F{fab_num}" if setor else f"-F{fab_num}"
        candidate = codigo + suf
        # Se ainda conflitar (mesmo setor + fab), adicionar número
        n = 2
        base = candidate
        while candidate in codigos_usados:
            candidate = base + f"-{n}"
            n += 1
        desambig.append((tag_orig, candidate, nome, fab, setor or ''))
        codigo = candidate

    if codigo in codigos_usados:
        print(f'  ✗ PULADO (duplicata irresolvível): {codigo} — {nome}')
        pulados += 1
        continue

    codigos_usados.add(codigo)

    try:
        conn.execute(
            """INSERT INTO equipamentos
               (codigo, nome, fabricante, modelo, numero_serie, capacidade, fabrica,
                setor_id, local_setor, data_instalacao, status, tipo_manutencao,
                controla_horimetro, tag_alternativa, criado_em, criado_por)
               VALUES (?,?,?,?,?,?,?,?,?,?,'ativo',?,?,?,?,1)""",
            (codigo, nome, fabricante, modelo, numero_serie, capacidade,
             fab, setor_id, local_set, data_aq,
             tipo_mnt, controla_hor, tag_alt, now_str)
        )
        inseridos += 1
    except Exception as e:
        print(f'  ✗ ERRO: {codigo} — {e}')
        pulados += 1

conn.commit()
conn.execute("PRAGMA foreign_keys = ON")
conn.close()

# ─── Relatório final ──────────────────────────────────────────────────────────

print()
print("=" * 60)
print("RESULTADO")
print("=" * 60)
print(f'  Equipamentos inseridos : {inseridos}')
print(f'  Pulados/erros          : {pulados}')
print(f'  Setores criados        : {len(setor_map)}')

if desambig:
    print()
    print(f'  TAGs desambiguadas ({len(desambig)}):')
    print(f'  {"TAG ORIG":<12} {"CÓDIGO SISTEMA":<25} {"NOME":<35} FAB / SETOR')
    print('  ' + '-' * 100)
    for orig, cod, nom, fab, set_ in desambig:
        print(f'  {orig:<12} {cod:<25} {nom[:34]:<35} {fab} / {set_}')

print()
print("Importação concluída!")
