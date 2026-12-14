"""Página: configuração do setor (funcionamento, faixas de demanda e regras)."""
from datetime import time

import pandas as pd
import streamlit as st

from escala import db
from escala.modelo import DIAS_SEMANA, Setor, matriz_demanda, slot_para_hhmm, hhmm_para_slot

setor_id = st.session_state.setor_id
cfg = db.ler_config(setor_id)
st.title(f"Configurar setor: {st.session_state.setor_nome}")


def t(hhmm):
    h, m = map(int, hhmm.split(":"))
    return time(h, m)


def hhmm(v):
    return None if v is None or pd.isna(v) else f"{v.hour:02d}:{v.minute:02d}"


COL_HORA = dict(step=1800, format="HH:mm")

# ------------------------------------------------------------------ funcionamento
st.subheader("Horário de funcionamento")
st.caption("Os turnos só podem acontecer dentro deste horário. Horários em múltiplos de 30 min.")
func_df = pd.DataFrame([{"Dia": DIAS_SEMANA[wd], "Aberto": cfg["funcionamento"].get(str(wd)) is not None,
                         "Abre": t((cfg["funcionamento"].get(str(wd)) or ["08:00", "20:00"])[0]),
                         "Fecha": t((cfg["funcionamento"].get(str(wd)) or ["08:00", "20:00"])[1])} for wd in range(7)])
func_ed = st.data_editor(func_df, hide_index=True, width=520, key=f"func_{setor_id}", column_config={
    "Dia": st.column_config.TextColumn(disabled=True, width="small"),
    "Aberto": st.column_config.CheckboxColumn(width="small"),
    "Abre": st.column_config.TimeColumn(**COL_HORA, required=True),
    "Fecha": st.column_config.TimeColumn(**COL_HORA, required=True)})

# ------------------------------------------------------------------ demanda
st.subheader("Mínimo de pessoas por faixa de horário")
st.caption("Cada linha é uma faixa: marque os dias em que vale, o horário e o mínimo de pessoas. "
           "Quando faixas se sobrepõem, vale o **maior** mínimo. Use **+** no fim da tabela para adicionar faixas.")
dem_df = pd.DataFrame([{**{DIAS_SEMANA[wd]: wd in f["dias"] for wd in range(7)},
                        "Início": t(f["inicio"]), "Fim": t(f["fim"]), "Mínimo": int(f["minimo"])} for f in cfg["demanda"]],
                      columns=DIAS_SEMANA + ["Início", "Fim", "Mínimo"])
dem_ed = st.data_editor(dem_df, hide_index=True, num_rows="dynamic", width="stretch", key=f"dem_{setor_id}",
                        column_config={**{d: st.column_config.CheckboxColumn(d, default=True, width="small")
                                          for d in DIAS_SEMANA},
                                       "Início": st.column_config.TimeColumn(**COL_HORA, required=True),
                                       "Fim": st.column_config.TimeColumn(**COL_HORA, required=True),
                                       "Mínimo": st.column_config.NumberColumn(min_value=0, max_value=50, step=1,
                                                                               required=True, default=1)})

# ------------------------------------------------------------------ regras
st.subheader("Regras")
c1, c2, c3 = st.columns(3)
alm_min = c1.number_input("Almoço mínimo (h)", 0.0, 4.0, float(cfg["almoco_min_h"]), 0.5,
                          help="0 permite turnos sem almoço (por exemplo, jornadas de até 6h).")
alm_max = c1.number_input("Almoço máximo (h)", 0.0, 4.0, float(cfg["almoco_max_h"]), 0.5)
antes = c2.number_input("Trabalho mínimo antes e depois do almoço (h)", 0.5, 4.0,
                        float(cfg["trabalho_min_antes_depois_almoco_h"]), 0.5,
                        help="Evita almoço logo na entrada ou na saída.")
domingo = c2.number_input("Domingo de folga a cada N semanas (0 = desativado)", 0, 8,
                          int(cfg["domingo_cada_semanas"]), 1,
                          help="Comércio: Lei 10.101/2000, art. 6º — pelo menos 1 domingo a cada 3 semanas.")
vazio = c3.toggle("Evitar deixar o setor vazio", bool(cfg["evitar_setor_vazio"]),
                  help="Com gente de menos, prefere 'um a menos no pico' a 'ninguém na abertura'.")
peso_vazio = c3.slider("Quanto pior é o setor vazio", 1, 10, int(cfg["peso_setor_vazio"]), disabled=not vazio,
                       help="3 = uma meia hora com o setor vazio custa como 3 meias horas com uma pessoa a menos.")


# ------------------------------------------------------------------ validação + prévia
def montar_config():
    erros = []
    funcionamento = {}
    for r in func_ed.itertuples():
        wd = DIAS_SEMANA.index(r.Dia)
        if not r.Aberto:
            funcionamento[str(wd)] = None
            continue
        a, b = hhmm(r.Abre), hhmm(r.Fecha)
        if a is None or b is None or a >= b:
            erros.append(f"Funcionamento de {r.Dia}: o horário de fechamento precisa ser depois da abertura.")
        funcionamento[str(wd)] = [a, b]
    demanda = []
    for i, r in dem_ed.reset_index(drop=True).iterrows():
        dias = [wd for wd, d in enumerate(DIAS_SEMANA) if bool(r[d])]
        a, b = hhmm(r["Início"]), hhmm(r["Fim"])
        if not dias or a is None or b is None or pd.isna(r["Mínimo"]):
            erros.append(f"Faixa {i + 1}: preencha dias, início, fim e mínimo.")
            continue
        if a >= b:
            erros.append(f"Faixa {i + 1}: o fim precisa ser depois do início.")
        demanda.append({"dias": dias, "inicio": a, "fim": b, "minimo": int(r["Mínimo"])})
    for v in [h for x in funcionamento.values() if x for h in x] + [h for f in demanda for h in (f["inicio"], f["fim"])]:
        if v and int(v[3:]) % 30:
            erros.append(f"Horário {v}: use múltiplos de 30 minutos.")
    if alm_min > alm_max:
        erros.append("O almoço mínimo não pode ser maior que o máximo.")
    nova = {**cfg, "funcionamento": funcionamento, "demanda": demanda, "almoco_min_h": alm_min, "almoco_max_h": alm_max,
            "trabalho_min_antes_depois_almoco_h": antes, "domingo_cada_semanas": int(domingo),
            "evitar_setor_vazio": bool(vazio), "peso_setor_vazio": int(peso_vazio)}
    return nova, sorted(set(erros))


nova, erros = montar_config()
for e in erros:
    st.error(e)

st.subheader("Prévia: mínimo de pessoas em cada meia hora")
if not erros:
    s = Setor("prévia", {int(k): (tuple(v) if v else None) for k, v in nova["funcionamento"].items()}, nova["demanda"])
    M = matriz_demanda(s)
    abertos = [v for v in nova["funcionamento"].values() if v]
    if abertos:
        a = min(hhmm_para_slot(v[0]) for v in abertos)
        b = max(hhmm_para_slot(v[1]) for v in abertos)
        prev = pd.DataFrame(M[:, a:b], index=DIAS_SEMANA, columns=[slot_para_hhmm(x) for x in range(a, b)])
        mx = max(1, prev.values.max())
        st.dataframe(prev.style.map(lambda v: "" if v == 0 else
                                    f"background-color: rgba(37,125,224,{0.15 + 0.6 * v / mx:.2f})"), width="stretch")

if st.button("Salvar configuração", type="primary", disabled=bool(erros), icon=":material/save:"):
    db.salvar_config(setor_id, nova)
    st.session_state.pop("resultado", None)
    st.success("Configuração salva.")

# ------------------------------------------------------------------ renomear / excluir
with st.expander("Renomear ou excluir este setor"):
    novo_nome = st.text_input("Novo nome", st.session_state.setor_nome)
    if st.button("Renomear") and novo_nome.strip():
        db.renomear_setor(setor_id, novo_nome)
        st.rerun()
    st.divider()
    confirma = st.checkbox(f"Confirmo que quero excluir “{st.session_state.setor_nome}”, com todos os seus "
                           "funcionários e escalas salvas.")
    if st.button("Excluir setor", disabled=not confirma, icon=":material/delete:"):
        db.excluir_setor(setor_id)
        st.session_state.pop("sel_setor", None)
        st.rerun()
