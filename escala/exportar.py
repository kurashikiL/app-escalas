"""Exportação da escala para Excel (.xlsx), com as mesmas abas do notebook.

Escala    - mural semanal (funcionário x dia), pronto para imprimir
Cobertura - pessoas no setor a cada meia hora, calculadas por FÓRMULA a partir da aba Detalhe
Mínimo    - mínimo exigido por meia hora (configuração do setor), usado na Cobertura
Resumo    - indicadores por funcionário (fórmulas) e regras usadas
Detalhe   - uma linha por funcionário por dia (fonte das fórmulas)
"""
from __future__ import annotations

from datetime import time as dtime
from io import BytesIO

import pandas as pd
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as col
from openpyxl.worksheet.table import Table, TableStyleInfo

from .modelo import DIAS_SEMANA, Setor, calcular_cobertura, hhmm_para_slot

FONTE = "Arial"
AZUL_ESCURO, VERMELHO = "1F4E78", "C00000"


def _h(hhmm):
    return dtime(*map(int, hhmm.split(":"))) if isinstance(hhmm, str) else None


def exportar_excel(escala: pd.DataFrame, setor: Setor) -> bytes:
    f_normal = Font(name=FONTE, size=10)
    f_bold = Font(name=FONTE, size=10, bold=True)
    f_titulo = Font(name=FONTE, size=14, bold=True)
    f_sub = Font(name=FONTE, size=9, italic=True, color="666666")
    f_branca = Font(name=FONTE, size=10, bold=True, color="FFFFFF")
    fill_cab = PatternFill("solid", fgColor=AZUL_ESCURO)
    fill_dom = PatternFill("solid", fgColor=VERMELHO)
    fill_cinza = PatternFill("solid", fgColor="D9D9D9")
    fill_indisp = PatternFill("solid", fgColor="FFF2CC")
    fill_tot = PatternFill("solid", fgColor="DDEBF7")
    fino = Side(style="thin", color="BFBFBF")
    borda = Border(left=fino, right=fino, top=fino, bottom=fino)
    centro = Alignment(horizontal="center", vertical="center", wrap_text=True)

    escala = escala.sort_values(["data"], kind="stable").reset_index(drop=True)
    funcs = list(dict.fromkeys(escala.funcionario))
    datas = sorted(pd.to_datetime(escala.data.unique()))
    periodo = f"{datas[0]:%d/%m/%Y} a {datas[-1]:%d/%m/%Y}"
    n_lin = len(escala) + 1
    rng = lambda c: f"Detalhe!${c}$2:${c}${n_lin}"

    wb = Workbook()

    # ------------------------------------------------------------------ Detalhe
    det = wb.active
    det.title = "Detalhe"
    det.append(["Data", "Semana", "Dia", "Funcionário", "Status", "Entrada", "Início almoço", "Fim almoço", "Saída",
                "Almoço (h)", "Horas trabalhadas", "Entrada (min)", "Ini. almoço (min)", "Fim almoço (min)", "Saída (min)"])
    for i, r in enumerate(escala.itertuples(), start=2):
        det.append([pd.Timestamp(r.data).to_pydatetime(), int(r.semana), r.dia_semana, r.funcionario, r.status,
                    _h(r.entrada), _h(r.almoco_ini), _h(r.almoco_fim), _h(r.saida)])
        trab = f'$E{i}="TRABALHO"'
        det[f"J{i}"] = f'=IF({trab},(H{i}-G{i})*24,"")'
        det[f"K{i}"] = f'=IF({trab},((I{i}-F{i})-(H{i}-G{i}))*24,"")'
        for c_min, c_hora in zip("LMNO", "FGHI"):           # minutos inteiros: comparações exatas nas fórmulas
            det[f"{c_min}{i}"] = f'=IF({trab},ROUND({c_hora}{i}*1440,0),"")'
        for c in "ABCDEFGHIJKLMNO":
            det[f"{c}{i}"].font = f_normal
            det[f"{c}{i}"].border = borda
        det[f"A{i}"].number_format = "dd/mm/yyyy"
        for c in "FGHI":
            det[f"{c}{i}"].number_format = "hh:mm"
        det[f"J{i}"].number_format = det[f"K{i}"].number_format = "0.0"
        if r.status != "TRABALHO":
            for c in "ABCDEFGHIJK":
                det[f"{c}{i}"].fill = fill_indisp if r.status == "INDISPONÍVEL" else fill_cinza
    for c in det[1]:
        c.font, c.fill, c.alignment = f_branca, fill_cab, centro
    for c, w in zip("ABCDEFGHIJKLMNO", [12, 8, 6, 16, 14, 9, 12, 11, 9, 10, 15, 11, 14, 14, 11]):
        det.column_dimensions[c].width = w
    for c in "LMNO":
        det.column_dimensions[c].hidden = True
    det["L1"].comment = Comment("Colunas L–O (ocultas): horários em minutos desde 00:00, usados nas fórmulas "
                                "da aba Cobertura.", "app de escalas")
    tab = Table(displayName="tbEscala", ref=f"A1:O{n_lin}")
    tab.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=False)
    det.add_table(tab)
    det.freeze_panes = "A2"

    # ------------------------------------------------------------------ Escala (mural)
    esc = wb.create_sheet("Escala", 0)
    esc["A1"] = f"Escala — {setor.nome}: {periodo}"
    esc["A1"].font = f_titulo
    esc["A2"] = "Gerada pelo app de escalas (otimização com OR-Tools). Cinza = folga; amarelo = indisponível."
    esc["A2"].font = f_sub
    por_chave = {(r.funcionario, pd.Timestamp(r.data)): r for r in escala.itertuples()}
    linha = 4
    for w in sorted(escala.semana.unique()):
        dias_w = [d for d in datas if por_chave[(funcs[0], d)].semana == w]
        c = esc.cell(linha, 1, f"Semana {w}")
        c.font, c.fill, c.alignment = f_branca, fill_cab, centro
        for j, d in enumerate(dias_w, start=2):
            c = esc.cell(linha, j, f"{DIAS_SEMANA[d.weekday()]} {d:%d/%m}")
            c.font, c.alignment = f_branca, centro
            c.fill = fill_dom if d.weekday() == 6 else fill_cab
        for k, f in enumerate(funcs, start=1):
            c = esc.cell(linha + k, 1, f)
            c.font, c.border = f_bold, borda
            for j, d in enumerate(dias_w, start=2):
                r = por_chave[(f, d)]
                if r.status == "TRABALHO":
                    alm = f"almoço {r.almoco_ini}–{r.almoco_fim}" if isinstance(r.almoco_ini, str) else "sem almoço"
                    txt = f"{r.entrada}–{r.saida}\n{alm}"
                else:
                    txt = r.status
                c = esc.cell(linha + k, j, txt)
                c.font, c.alignment, c.border = f_normal, centro, borda
                if r.status != "TRABALHO":
                    c.font = f_bold
                    c.fill = fill_indisp if r.status == "INDISPONÍVEL" else fill_cinza
            esc.row_dimensions[linha + k].height = 28
        tot = linha + len(funcs) + 1
        c = esc.cell(tot, 1, "Pessoas no dia")
        c.font, c.fill = f_bold, fill_tot
        for j in range(2, 2 + len(dias_w)):
            L = col(j)
            c = esc.cell(tot, j, f'=COUNTIF({L}{linha + 1}:{L}{linha + len(funcs)},"*:*")')
            c.font, c.alignment, c.fill, c.border = f_bold, centro, fill_tot, borda
        linha = tot + 2
    esc.column_dimensions["A"].width = 16
    for j in range(2, 9):
        esc.column_dimensions[col(j)].width = 19
    esc.freeze_panes = "B4"
    esc.page_setup.orientation = "landscape"
    esc.page_setup.fitToWidth, esc.page_setup.fitToHeight = 1, 0
    esc.sheet_properties.pageSetUpPr.fitToPage = True

    # ------------------------------------------------------------------ Mínimo e Cobertura
    _, dem = calcular_cobertura(escala, setor, [d.date() for d in datas])
    horarios = list(dem.columns)
    R_HORA, R_MIN, R0 = 4, 5, 6
    C0 = 3
    CF = C0 + len(horarios) - 1
    C_FALTA = CF + 1
    ult = R0 + len(datas) - 1

    def cabecalho(ws, titulo, sub):
        ws["A1"], ws["A2"] = titulo, sub
        ws["A1"].font, ws["A2"].font = f_titulo, f_sub
        ws.cell(R_HORA, 1, "Data")
        ws.cell(R_HORA, 2, "Dia")
        ws.cell(R_MIN, 1, "minutos (aux.)")
        for t, hh in enumerate(horarios):
            j = C0 + t
            ws.cell(R_HORA, j, _h(hh)).number_format = "hh:mm"
            ws.cell(R_MIN, j, f"=ROUND({col(j)}{R_HORA}*1440,0)")
        for j in range(1, CF + 1):
            c = ws.cell(R_HORA, j)
            c.font, c.fill, c.alignment = f_branca, fill_cab, centro
        ws.row_dimensions[R_MIN].hidden = True
        ws.row_dimensions[R_HORA].height = 30
        ws.column_dimensions["A"].width = 13
        ws.column_dimensions["B"].width = 6
        for j in range(C0, CF + 1):
            ws.column_dimensions[col(j)].width = 6.5
        for k, d in enumerate(datas):
            i = R0 + k
            ws.cell(i, 1, d.to_pydatetime()).number_format = "dd/mm/yyyy"
            ws.cell(i, 2, DIAS_SEMANA[d.weekday()])
            cor = VERMELHO if d.weekday() == 6 else "000000"
            ws.cell(i, 1).font = ws.cell(i, 2).font = Font(name=FONTE, size=10, bold=d.weekday() == 6, color=cor)
        ws.freeze_panes = ws.cell(R0, C0)

    mn = wb.create_sheet("Mínimo", 2)
    cabecalho(mn, f"Mínimo de pessoas exigido — {setor.nome}",
              "Configuração do setor no momento da geração. Pode ser editado: a aba Cobertura usa estes valores.")
    for k, d in enumerate(datas):
        for t, hh in enumerate(horarios):
            c = mn.cell(R0 + k, C0 + t, int(dem.loc[d, hh]))
            c.font, c.alignment, c.border = Font(name=FONTE, size=10, color="0000FF"), centro, borda

    cob = wb.create_sheet("Cobertura", 1)
    cabecalho(cob, f"Pessoas no setor a cada meia hora — {setor.nome}",
              "Calculado por fórmula a partir da aba Detalhe. Vermelho = abaixo do mínimo (aba Mínimo).")
    c = cob.cell(R_HORA, C_FALTA, "Falta no dia (h-pessoa)")
    c.font, c.fill, c.alignment = f_branca, fill_cab, centro
    cob.column_dimensions[col(C_FALTA)].width = 13
    for k in range(len(datas)):
        i = R0 + k
        for t in range(len(horarios)):
            ref = f"{col(C0 + t)}${R_MIN}"
            # presentes = (entrada <= t < saída) - (início do almoço <= t < fim do almoço)
            f = (f'=COUNTIFS({rng("A")},$A{i},{rng("L")},"<="&{ref},{rng("O")},">"&{ref})'
                 f'-COUNTIFS({rng("A")},$A{i},{rng("M")},"<="&{ref},{rng("N")},">"&{ref})')
            c = cob.cell(i, C0 + t, f)
            c.font, c.alignment, c.border = f_normal, centro, borda
        faixa = f"{col(C0)}{i}:{col(CF)}{i}"
        minimo = f"'Mínimo'!{col(C0)}{i}:{col(CF)}{i}"
        c = cob.cell(i, C_FALTA, f"=SUMPRODUCT(({minimo}>{faixa})*({minimo}-{faixa}))*0.5")
        c.number_format, c.alignment, c.border, c.font = "0.0", centro, borda, f_bold
    cob.cell(ult + 1, 1, "Total no período").font = f_bold
    c = cob.cell(ult + 1, C_FALTA, f"=SUM({col(C_FALTA)}{R0}:{col(C_FALTA)}{ult})")
    c.font, c.number_format, c.alignment = f_bold, "0.0", centro
    area = f"{col(C0)}{R0}:{col(CF)}{ult}"
    ref_min = f"'Mínimo'!{col(C0)}{R0}"                    # mesma posição na aba Mínimo (referência relativa)
    cob.conditional_formatting.add(area, FormulaRule(formula=[f"{col(C0)}{R0}<{ref_min}"],
                                                     fill=PatternFill("solid", fgColor="F8CBAD"),
                                                     font=Font(name=FONTE, bold=True, color=VERMELHO)))
    cob.conditional_formatting.add(area, FormulaRule(formula=[f"AND({ref_min}>0,{col(C0)}{R0}>={ref_min})"],
                                                     fill=PatternFill("solid", fgColor="E2EFDA")))

    # ------------------------------------------------------------------ Resumo
    res = wb.create_sheet("Resumo", 3)
    res["A1"], res["A2"] = f"Resumo por funcionário — {setor.nome}", f"Período: {periodo}. Calculado por fórmula a partir da aba Detalhe."
    res["A1"].font, res["A2"].font = f_titulo, f_sub
    cab = ["Funcionário", "Dias trabalhados", "Folgas", "Domingos de folga", "Sábados de folga",
           "Aberturas", "Fechamentos", "Almoço médio (h)", "Horas trabalhadas"]
    for j, v in enumerate(cab, start=1):
        c = res.cell(4, j, v)
        c.font, c.fill, c.alignment, c.border = f_branca, fill_cab, centro, borda
    abre = min(hhmm_para_slot(h[0]) for h in setor.funcionamento.values() if h) * 30
    fecha = max(hhmm_para_slot(h[1]) for h in setor.funcionamento.values() if h) * 30
    D_, E_, C_, L_, O_, J_, K_ = (rng(x) for x in "DECLOJK")
    for k, f in enumerate(funcs):
        i = 5 + k
        res.cell(i, 1, f).font = f_bold
        formulas = [f'=COUNTIFS({D_},$A{i},{E_},"TRABALHO")',
                    f'=COUNTIFS({D_},$A{i},{E_},"FOLGA")',
                    f'=COUNTIFS({D_},$A{i},{E_},"FOLGA",{C_},"dom")',
                    f'=COUNTIFS({D_},$A{i},{E_},"FOLGA",{C_},"sáb")',
                    f'=COUNTIFS({D_},$A{i},{L_},{abre})',
                    f'=COUNTIFS({D_},$A{i},{O_},{fecha})',
                    f'=IFERROR(AVERAGEIFS({J_},{D_},$A{i},{E_},"TRABALHO"),0)',
                    f'=SUMIFS({K_},{D_},$A{i})']
        for j, fm in enumerate(formulas, start=2):
            c = res.cell(i, j, fm)
            c.font, c.alignment, c.border = f_normal, centro, borda
        res.cell(i, 8).number_format = "0.00"
        res.cell(i, 9).number_format = "0.0"
        res.cell(i, 1).border = borda
    res.cell(4, 6).comment = Comment(f"Turnos começando às {abre // 60:02d}:{abre % 60:02d} (abertura mais cedo do setor).", "app de escalas")
    res.cell(4, 7).comment = Comment(f"Turnos terminando às {fecha // 60:02d}:{fecha % 60:02d} (fechamento mais tarde do setor).", "app de escalas")
    ri = 5 + len(funcs) + 2
    regras = [("Regras do setor usadas na geração", None),
              ("Almoço", f"de {setor.almoco_min_h:g}h a {setor.almoco_max_h:g}h (salvo exceções por funcionário)"),
              ("Domingo", f"pelo menos 1 domingo de folga a cada {setor.domingo_cada_semanas} semanas"
               if setor.domingo_cada_semanas else "regra desativada"),
              ("Setor vazio", "evitado com prioridade" if setor.evitar_setor_vazio else "sem prioridade especial")]
    for wd in range(7):
        h = setor.funcionamento.get(wd)
        regras.append((f"Funcionamento {DIAS_SEMANA[wd]}", f"{h[0]} às {h[1]}" if h else "fechado"))
    for k, (a, b) in enumerate(regras):
        res.cell(ri + k, 1, a).font = f_bold if b else Font(name=FONTE, size=11, bold=True)
        if b:
            res.cell(ri + k, 2, b).font = f_normal
    res.column_dimensions["A"].width = 20
    for j in range(2, 10):
        res.column_dimensions[col(j)].width = 15
    res.row_dimensions[4].height = 30

    # fonte Arial em tudo
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if c.font.name != FONTE:
                    c.font = Font(name=FONTE, size=c.font.size or 10, bold=c.font.bold, italic=c.font.italic,
                                  color=c.font.color)
    wb.calculation.fullCalcOnLoad = True
    wb.active = 0
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
