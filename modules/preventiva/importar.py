"""Importação de planos preventivos em lote via Excel."""
import io
import openpyxl
from datetime import datetime, timedelta
from flask import request, render_template, redirect, url_for, flash, send_file, session
from modules.db import query, execute, now, log_audit
from modules.auth import login_required, role_required


def register(preventiva_bp):

    @preventiva_bp.route('/modelo-excel')
    @login_required
    def modelo_excel():
        """Gera e baixa a planilha modelo para importação de planos preventivos."""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Planos Preventivos'

        # Cabeçalhos
        cabecalhos = [
            'codigo_equipamento', 'nome_plano', 'descricao',
            'tipo_gatilho', 'intervalo_dias', 'intervalo_horas',
            'ultima_execucao', 'executor_nome', 'revisao_equipamento',
            'checklist_1', 'checklist_2', 'checklist_3', 'checklist_4', 'checklist_5'
        ]
        ws.append(cabecalhos)

        # Linha de instrução (linha 2, cor diferente)
        instrucoes = [
            '(TAG do equip.)', '(nome do plano)', '(opcional)',
            'tempo OU horimetro', '(dias, ex: 30)', '(horas, ex: 250)',
            'dd/mm/aaaa', '(nome exato)', '(ex: 0, 1, 2 — revisão do documento)',
            'item checklist 1', 'item checklist 2', 'item checklist 3', 'item checklist 4', 'item checklist 5'
        ]
        ws.append(instrucoes)

        # Exemplos
        ws.append(['302 01p', 'Preventiva Mensal', 'Verificação geral', 'tempo', 30, '',
                   '01/05/2026', 'LORIMAR GARCIA PFEIFER', 0,
                   'Verificar nível de óleo', 'Inspecionar correia', 'Limpar filtros', '', ''])
        ws.append(['303 06', 'Preventiva por Horímetro', '', 'horimetro', '', 250,
                   '', '', 0,
                   'Trocar óleo do motor', 'Verificar vedações', '', '', ''])
        ws.append(['302 01p', 'Verificação Semestral', 'Manutenção completa', 'tempo', 182, '',
                   '01/01/2026', '', 1,
                   'Calibrar sensores', 'Verificar alinhamento', 'Testar freios', '', ''])

        # Formatar cabeçalho
        from openpyxl.styles import PatternFill, Font, Alignment
        header_fill = PatternFill(start_color='1E3A8A', end_color='1E3A8A', fill_type='solid')
        instr_fill = PatternFill(start_color='EFF6FF', end_color='EFF6FF', fill_type='solid')
        for col, cell in enumerate(ws[1], 1):
            cell.fill = header_fill
            cell.font = Font(color='FFFFFF', bold=True)
            cell.alignment = Alignment(horizontal='center')
        for cell in ws[2]:
            cell.fill = instr_fill
            cell.font = Font(italic=True, color='64748B')

        # Ajustar largura das colunas
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 18

        # Aba de equipamentos (para consulta)
        ws2 = wb.create_sheet('Equipamentos (ref.)')
        ws2.append(['TAG/Código', 'Nome', 'Fábrica', 'Setor'])
        for eq in query("SELECT codigo, nome, fabrica, (SELECT nome FROM setores WHERE id=setor_id) as setor FROM equipamentos WHERE status='ativo' ORDER BY codigo"):
            ws2.append([eq['codigo'], eq['nome'], eq['fabrica'], eq['setor'] or ''])

        # Aba de colaboradores (para consulta)
        ws3 = wb.create_sheet('Colaboradores (ref.)')
        ws3.append(['Nome', 'Cargo'])
        for c in query("SELECT nome, cargo FROM colaboradores WHERE ativo=1 ORDER BY nome"):
            ws3.append([c['nome'], c['cargo'] or ''])

        buf = io.BytesIO()
        wb.save(buf); buf.seek(0)
        return send_file(buf, as_attachment=True,
                         download_name='modelo_planos_preventivos.xlsx',
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    @preventiva_bp.route('/importar', methods=['GET', 'POST'])
    @role_required('admin', 'manutencao', 'sgq')
    def importar():
        resultado = None
        if request.method == 'POST':
            arquivo = request.files.get('arquivo')
            if not arquivo or arquivo.filename == '':
                flash('Selecione um arquivo Excel.', 'danger')
                return redirect(request.url)

            try:
                wb = openpyxl.load_workbook(arquivo, read_only=True, data_only=True)
                ws = wb.active
                rows = list(ws.iter_rows(values_only=True))
            except Exception as e:
                flash(f'Erro ao ler arquivo: {e}', 'danger')
                return redirect(request.url)

            if len(rows) < 3:
                flash('Arquivo sem dados (mínimo 3 linhas: cabeçalho + instrução + 1 dado).', 'danger')
                return redirect(request.url)

            # Cabeçalho na linha 1, dados a partir da linha 3 (pula instrução)
            headers = [str(h).strip().lower() if h else '' for h in rows[0]]
            dados = rows[2:]  # pula linha de instrução

            # Índices das colunas
            def idx(nome): return next((i for i, h in enumerate(headers) if nome in h), None)

            i_cod     = idx('codigo')
            i_nome    = idx('nome_plano') if idx('nome_plano') is not None else idx('nome')
            i_desc    = idx('descri')
            i_gatilho = idx('gatilho') if idx('gatilho') is not None else idx('tipo')
            i_dias    = idx('dias')
            i_horas   = idx('horas')
            i_ultima  = idx('ultima')
            i_exec    = idx('executor')
            i_revisao = idx('revisao_equipamento') if idx('revisao_equipamento') is not None else idx('revisao')
            i_checks  = [i for i, h in enumerate(headers) if 'checklist' in h]

            # Rastrear revisão por equipamento (só aplica uma vez por TAG)
            eq_revisao_aplicada = {}

            # Cache de equipamentos e colaboradores
            eqs = {r['codigo']: r['id'] for r in query("SELECT id, codigo FROM equipamentos WHERE status='ativo'")}
            cols = {r['nome'].lower(): r['id'] for r in query("SELECT id, nome FROM colaboradores WHERE ativo=1")}

            inseridos = atualizados = ignorados = 0
            erros = []

            for lin, row in enumerate(dados, start=3):
                if not any(v for v in row if v):
                    continue  # linha vazia

                codigo = str(row[i_cod]).strip().upper() if i_cod is not None and row[i_cod] else ''
                nome_plano = str(row[i_nome]).strip() if i_nome is not None and row[i_nome] else ''

                if not codigo or not nome_plano:
                    ignorados += 1
                    continue

                eq_id = eqs.get(codigo)
                if not eq_id:
                    erros.append(f'Linha {lin}: TAG "{codigo}" não encontrada.')
                    ignorados += 1
                    continue

                tipo_gatilho = str(row[i_gatilho]).strip().lower() if i_gatilho is not None and row[i_gatilho] else 'tempo'
                if tipo_gatilho not in ('tempo', 'horimetro'):
                    tipo_gatilho = 'tempo'

                try:
                    intervalo_dias = int(float(str(row[i_dias]).strip())) if i_dias is not None and row[i_dias] and str(row[i_dias]).strip() not in ('', 'None') else None
                except Exception:
                    intervalo_dias = None

                try:
                    intervalo_horas = float(str(row[i_horas]).strip()) if i_horas is not None and row[i_horas] and str(row[i_horas]).strip() not in ('', 'None') else None
                except Exception:
                    intervalo_horas = None

                # Data de última execução
                ultima_exec = None
                if i_ultima is not None and row[i_ultima]:
                    v = str(row[i_ultima]).strip()
                    for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y'):
                        try:
                            ultima_exec = datetime.strptime(v, fmt).strftime('%Y-%m-%d')
                            break
                        except ValueError:
                            continue
                    if not ultima_exec and hasattr(row[i_ultima], 'strftime'):
                        ultima_exec = row[i_ultima].strftime('%Y-%m-%d')

                # Executor
                executor_id = None
                if i_exec is not None and row[i_exec]:
                    exec_nome = str(row[i_exec]).strip().lower()
                    executor_id = cols.get(exec_nome)

                # Descrição
                descricao = str(row[i_desc]).strip() if i_desc is not None and row[i_desc] else None

                # Revisão
                revisao_excel = None
                if i_revisao is not None and row[i_revisao] is not None:
                    try:
                        revisao_excel = int(float(str(row[i_revisao]).strip()))
                    except Exception:
                        revisao_excel = None

                # Próxima execução
                proxima_data = None
                if tipo_gatilho == 'tempo' and intervalo_dias:
                    base = datetime.strptime(ultima_exec, '%Y-%m-%d') if ultima_exec else datetime.now()
                    proxima_data = (base + timedelta(days=intervalo_dias)).strftime('%Y-%m-%d')

                # Verificar se já existe plano com mesmo nome para este equipamento
                existente = query(
                    "SELECT id FROM planos_preventivos WHERE equipamento_id=? AND nome=?",
                    (eq_id, nome_plano), one=True
                )

                if existente:
                    execute(
                        """UPDATE planos_preventivos SET descricao=?,tipo_gatilho=?,intervalo_dias=?,
                           intervalo_horas=?,ultima_execucao_data=?,proxima_execucao_data=?,
                           executor_id=?,atualizado_em=? WHERE id=?""",
                        (descricao, tipo_gatilho, intervalo_dias, intervalo_horas,
                         ultima_exec, proxima_data, executor_id, now(), existente['id'])
                    )
                    pid = existente['id']
                    atualizados += 1
                else:
                    pid = execute(
                        """INSERT INTO planos_preventivos
                           (equipamento_id, nome, descricao, tipo_gatilho, intervalo_dias,
                            intervalo_horas, ultima_execucao_data, proxima_execucao_data,
                            executor_id, ativo, criado_em, criado_por)
                           VALUES (?,?,?,?,?,?,?,?,?,1,?,?)""",
                        (eq_id, nome_plano, descricao, tipo_gatilho, intervalo_dias,
                         intervalo_horas, ultima_exec, proxima_data,
                         executor_id, now(), session.get('user_id'))
                    )
                    inseridos += 1

                # Revisão a nível de equipamento — aplica apenas uma vez por TAG
                if revisao_excel is not None and eq_id not in eq_revisao_aplicada:
                    eq_atual = query("SELECT revisao_planos FROM equipamentos WHERE id=?", (eq_id,), one=True)
                    rev_atual_eq = eq_atual['revisao_planos'] or 0 if eq_atual else 0
                    if revisao_excel >= rev_atual_eq:
                        execute(
                            "UPDATE equipamentos SET revisao_planos=?, atualizado_em=? WHERE id=?",
                            (revisao_excel, now(), eq_id)
                        )
                        if revisao_excel > rev_atual_eq:
                            execute(
                                """INSERT INTO equipamento_revisoes
                                   (equipamento_id, revisao, motivo, usuario_id, criado_em)
                                   VALUES (?,?,?,?,?)""",
                                (eq_id, revisao_excel, 'Definida via importação em lote',
                                 session.get('user_id'), now())
                            )
                    eq_revisao_aplicada[eq_id] = revisao_excel

                # Checklist: adicionar apenas itens novos
                for i_c in i_checks:
                    item = str(row[i_c]).strip() if i_c < len(row) and row[i_c] else ''
                    if not item or item.lower() in ('none', ''):
                        continue
                    ja_existe = query(
                        "SELECT id FROM plano_checklist WHERE plano_id=? AND item=?",
                        (pid, item), one=True
                    )
                    if not ja_existe:
                        execute("INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                                (pid, item, i_c))

            resultado = {
                'inseridos': inseridos, 'atualizados': atualizados,
                'ignorados': ignorados, 'erros': erros
            }
            if erros:
                flash(f'Importação com avisos: {inseridos} inseridos, {atualizados} atualizados. Veja detalhes abaixo.', 'warning')
            else:
                flash(f'Importação concluída: {inseridos} inseridos, {atualizados} atualizados.', 'success')

        return render_template('preventiva/importar.html', resultado=resultado)
