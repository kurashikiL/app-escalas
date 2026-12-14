"""Página: cadastro de funcionários do setor e indisponibilidades."""
from datetime import date, time

import pandas as pd
import streamlit as st

from escala import db
from escala.modelo import DIAS_SEMANA

setor_id = st.session_state.setor_id
cfg = db.ler_config(setor_id)
st.title(f"Funcionários: {st.session_state.setor_nome}")


def t(v):
    if not v:
        return None
    h, m = map(int, v.split(":"))
    return time(h, m)


def hhmm(v):
    return None if v is None or pd.isna(v) else f"{v.hour:02d}:{v.minute:02d}"


def vazio(v):
    return v is None or (not isinstance(v, (list, tuple)) and pd.isna(v))


# ------------------------------------------------------------------ cadastro
st.subheader("Equipe")
st.caption(
    f"Campos de almoço em branco usam o padrão do setor ({cfg['almoco_min_h']:g}h a {cfg['almoco_max_h']:g}h). "
    "**Entrada mín.**/**Saída máx.** limitam o horário (por exemplo, só manhã). **Folgas fixas** são obrigatórias; "
    "**preferidas** são atendidas quando possível. **Semanas sem domingo** = quantas semanas atrás foi o último "
    "domingo de folga (1 = domingo passado), para a regra do domingo continuar valendo na virada de mês.")

regs = db.listar_funcionarios(setor_id)
COLS = ["id", "Nome", "Ativo", "Horas/dia", "Dias/semana", "Almoço mín. (h)", "Almoço máx. (h)", "Entrada mín.",
        "Saída máx.", "Folgas fixas", "Folgas preferidas", "Semanas sem domingo"]
df = pd.DataFrame([{
    "id": r["id"], "Nome": r["nome"], "Ativo": r["ativo"], "Horas/dia": r["horas_dia"], "Dias/semana": r["dias_semana"],
    "Almoço mín. (h)": r["almoco_min_h"], "Almoço máx. (h)": r["almoco_max_h"],
    "Entrada mín.": t(r["entrada_min"]), "Saída máx.": t(r["saida_max"]),
    "Folgas fixas": [DIAS_SEMANA[d] for d in r["folgas_fixas"]],
    "Folgas preferidas": [DIAS_SEMANA[d] for d in r["folgas_preferidas"]],
    "Semanas sem domingo": r["semanas_desde_domingo"]} for r in regs], columns=COLS)

ed = st.data_editor(df, num_rows="dynamic", hide_index=True, width="stretch", key=f"func_ed_{setor_id}", column_config={
    "id": None,
    "Nome": st.column_config.TextColumn(required=True, width="medium"),
    "Ativo": st.column_config.CheckboxColumn(default=True, width="small", help="Inativos não entram na escala."),
    "Horas/dia": st.column_config.NumberColumn(min_value=1.0, max_value=12.0, step=0.5, default=8.0, required=True,
                                               help="Horas efetivamente trabalhadas (sem o almoço)."),
    "Dias/semana": st.column_config.NumberColumn(min_value=1, max_value=7, step=1, default=5, required=True),
    "Almoço mín. (h)": st.column_config.NumberColumn(min_value=0.0, max_value=4.0, step=0.5),
    "Almoço máx. (h)": st.column_config.NumberColumn(min_value=0.0, max_value=4.0, step=0.5),
    "Entrada mín.": st.column_config.TimeColumn(step=1800, format="HH:mm", help="Não entra antes deste horário."),
    "Saída máx.": st.column_config.TimeColumn(step=1800, format="HH:mm", help="Não sai depois deste horário."),
    "Folgas fixas": st.column_config.MultiselectColumn(options=DIAS_SEMANA),
    "Folgas preferidas": st.column_config.MultiselectColumn(options=DIAS_SEMANA),
    "Semanas sem domingo": st.column_config.NumberColumn(min_value=1, max_value=8, step=1),
})


def validar_equipe(ed):
    erros, regs = [], []
    nomes = [str(n).strip() for n in ed["Nome"] if not vazio(n)]
    if len(nomes) != len(set(nomes)):
        erros.append("Há nomes repetidos.")
    for i, r in ed.reset_index(drop=True).iterrows():
        if vazio(r["Nome"]) or not str(r["Nome"]).strip():
            erros.append(f"Linha {i + 1}: informe o nome.")
            continue
        nome = str(r["Nome"]).strip()
        amin = None if vazio(r["Almoço mín. (h)"]) else float(r["Almoço mín. (h)"])
        amax = None if vazio(r["Almoço máx. (h)"]) else float(r["Almoço máx. (h)"])
        if (amin if amin is not None else cfg["almoco_min_h"]) > (amax if amax is not None else cfg["almoco_max_h"]):
            erros.append(f"{nome}: almoço mínimo maior que o máximo.")
        ent, sai = hhmm(r["Entrada mín."]), hhmm(r["Saída máx."])
        horas = float(r["Horas/dia"]) if not vazio(r["Horas/dia"]) else 8.0
        if ent and sai:
            janela = (int(sai[:2]) * 60 + int(sai[3:]) - int(ent[:2]) * 60 - int(ent[3:])) / 60
            alm = amin if amin is not None else cfg["almoco_min_h"]
            if janela < horas + alm:
                erros.append(f"{nome}: entre {ent} e {sai} não cabem {horas:g}h de trabalho + {alm:g}h de almoço.")
        fixas = [DIAS_SEMANA.index(d) for d in (r["Folgas fixas"] if not vazio(r["Folgas fixas"]) else [])]
        dias = int(r["Dias/semana"]) if not vazio(r["Dias/semana"]) else 5
        if dias > 7 - len(fixas):
            erros.append(f"{nome}: {dias} dias por semana não cabem com {len(fixas)} folga(s) fixa(s).")
        regs.append(dict(
            id=None if vazio(r["id"]) else int(r["id"]), nome=nome, ativo=bool(r["Ativo"]) if not vazio(r["Ativo"]) else True,
            horas_dia=horas, dias_semana=dias, almoco_min_h=amin, almoco_max_h=amax, entrada_min=ent, saida_max=sai,
            folgas_fixas=fixas,
            folgas_preferidas=[DIAS_SEMANA.index(d) for d in (r["Folgas preferidas"] if not vazio(r["Folgas preferidas"]) else [])],
            semanas_desde_domingo=None if vazio(r["Semanas sem domingo"]) else int(r["Semanas sem domingo"])))
    return regs, erros


novos, erros = validar_equipe(ed)
for e in erros:
    st.error(e)
if st.button("Salvar equipe", type="primary", disabled=bool(erros), icon=":material/save:"):
    db.salvar_funcionarios(setor_id, novos)
    st.session_state.pop("resultado", None)
    st.success(f"{len(novos)} funcionário(s) salvo(s).")
    st.rerun()

# ------------------------------------------------------------------ indisponibilidades
st.subheader("Indisponibilidades")
st.caption("Férias, atestados, cursos: períodos (início e fim, inclusive) em que a pessoa não pode ser escalada. "
           "Na semana afetada, a pessoa trabalha os dias que sobrarem (dias/semana − dias indisponíveis). "
           "Salve a equipe antes de cadastrar alguém novo aqui.")
salvos = db.listar_funcionarios(setor_id)
if not salvos:
    st.info("Cadastre e salve a equipe primeiro.")
    st.stop()
id_por_nome = {r["nome"]: r["id"] for r in salvos}
ind = pd.DataFrame([{"Funcionário": r["funcionario"], "Início": date.fromisoformat(r["inicio"]),
                     "Fim": date.fromisoformat(r["fim"]), "Motivo": r["motivo"]}
                    for r in db.listar_indisponibilidades(setor_id)], columns=["Funcionário", "Início", "Fim", "Motivo"])
ind_ed = st.data_editor(ind, num_rows="dynamic", hide_index=True, width="stretch", key=f"ind_ed_{setor_id}", column_config={
    "Funcionário": st.column_config.SelectboxColumn(options=list(id_por_nome), required=True),
    "Início": st.column_config.DateColumn(format="DD/MM/YYYY", required=True),
    "Fim": st.column_config.DateColumn(format="DD/MM/YYYY", required=True),
    "Motivo": st.column_config.SelectboxColumn(options=["Férias", "Atestado", "Curso", "Outro"], default="Férias"),
})
erros_ind, regs_ind = [], []
for i, r in ind_ed.reset_index(drop=True).iterrows():
    if vazio(r["Funcionário"]) or vazio(r["Início"]) or vazio(r["Fim"]):
        erros_ind.append(f"Linha {i + 1}: preencha funcionário, início e fim.")
        continue
    if r["Fim"] < r["Início"]:
        erros_ind.append(f"Linha {i + 1}: o fim é antes do início.")
    regs_ind.append(dict(funcionario_id=id_por_nome[r["Funcionário"]], inicio=pd.Timestamp(r["Início"]).date().isoformat(),
                         fim=pd.Timestamp(r["Fim"]).date().isoformat(), motivo=None if vazio(r["Motivo"]) else r["Motivo"]))
for e in erros_ind:
    st.error(e)
if st.button("Salvar indisponibilidades", type="primary", disabled=bool(erros_ind), icon=":material/save:"):
    db.salvar_indisponibilidades(setor_id, regs_ind)
    st.session_state.pop("resultado", None)
    st.success("Indisponibilidades salvas.")
