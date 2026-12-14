"""Página: gerar a escala otimizada do setor."""
from datetime import date, timedelta

import streamlit as st

from escala import db
from escala.modelo import otimizar
from escala.visual import mostrar_resultado

setor_id = st.session_state.setor_id
st.title(f"Gerar escala: {st.session_state.setor_nome}")

setor = db.montar_setor(setor_id)
funcionarios = db.montar_funcionarios(setor_id)
if not funcionarios:
    st.info("Cadastre os funcionários do setor na página **Funcionários** antes de gerar a escala.")
    st.stop()

hoje = date.today()
c1, c2, c3 = st.columns(3)
inicio = c1.date_input("Início (segunda-feira)", hoje + timedelta(days=(7 - hoje.weekday()) % 7), format="DD/MM/YYYY")
if inicio.weekday() != 0:
    inicio = inicio - timedelta(days=inicio.weekday())
    c1.caption(f"A escala começa numa segunda: ajustado para **{inicio:%d/%m/%Y}**.")
n_semanas = c2.number_input("Semanas", 1, 12, 5, 1)
tempo = c3.slider("Tempo máximo do otimizador (s)", 10, 300, 60, 10,
                  help="Mais tempo pode melhorar escalas difíceis; nos casos simples ele termina antes.")
fim = inicio + timedelta(days=7 * int(n_semanas) - 1)
st.caption(f"Período: **{inicio:%d/%m/%Y}** a **{fim:%d/%m/%Y}** · {len(funcionarios)} funcionário(s) ativo(s)")


# ------------------------------------------------------------------ diagnóstico de capacidade
@st.cache_data(show_spinner="Calculando a necessidade mínima de pessoas…")
def _diagnostico(setor_json: str, horas: tuple):
    from escala.modelo import Funcionario, diagnostico
    return diagnostico(db.setor_de_json(setor_json), [Funcionario("x", horas_dia=h) for h in horas])


with st.expander("Diagnóstico: a equipe é suficiente?", expanded=False):
    st.caption("Limitante, como no notebook: quantas pessoas cada dia da semana precisa (com a jornada mais comum "
               "da equipe) para não faltar ninguém, comparado com quantos turnos a equipe consegue fazer.")
    diag = _diagnostico(db.setor_para_json(setor), tuple(f.horas_dia for f in funcionarios))
    necessarios = diag.necessarias.fillna(0).sum()
    oferta = sum(f.dias_semana for f in funcionarios)
    d1, d2, d3 = st.columns(3)
    d1.metric("Turnos necessários por semana", int(necessarios))
    d2.metric("Turnos que a equipe faz por semana", int(oferta))
    d3.metric("Sobra", int(oferta - necessarios))
    st.dataframe(diag.rename(columns={"dia": "Dia", "necessarias": "Pessoas necessárias"}).set_index("Dia").T,
                 width="stretch")
    if diag.necessarias.isna().any():
        st.error("Em algum dia a demanda não pode ser atendida nem com muita gente (por exemplo, um mínimo "
                 "fora do horário de funcionamento ou uma jornada que não cabe no horário).")
    elif oferta < necessarios:
        st.warning(f"Faltam cerca de {int(necessarios - oferta)} turnos por semana: haverá déficit. "
                   "A escala gerada será a melhor possível com a equipe atual.")
    elif oferta == necessarios:
        st.info("A conta fecha sem sobra: qualquer falta, ou regras como a do domingo, podem gerar déficit.")
    else:
        st.success("A equipe tem folga suficiente para cobrir o mínimo (indisponibilidades e restrições "
                   "individuais ainda podem gerar déficit pontual).")

# ------------------------------------------------------------------ otimização
if st.button("Gerar escala", type="primary", icon=":material/auto_awesome:"):
    barra = st.progress(0.0, text="Preparando…")
    res = otimizar(setor, funcionarios, inicio, int(n_semanas), tempo_limite=tempo,
                   progresso=lambda txt, frac: barra.progress(min(frac, 1.0), text=txt))
    barra.empty()
    if res.escala.empty:
        st.error("Não foi possível gerar a escala.\n\n- " + "\n- ".join(res.avisos))
    else:
        st.session_state.resultado = dict(res=res, setor=setor, funcionarios=funcionarios, inicio=inicio,
                                          n_semanas=int(n_semanas), setor_id=setor_id)

r = st.session_state.get("resultado")
if r and r["setor_id"] == setor_id:
    st.divider()
    st.subheader(f"Escala de {r['inicio']:%d/%m/%Y} ({r['n_semanas']} semanas)")
    mostrar_resultado(r["res"].escala, r["setor"], r["res"].indicadores, r["res"].avisos, r["funcionarios"], chave="nova")
    with st.form("salvar"):
        desc = st.text_input("Descrição (opcional)", placeholder="Ex.: escala de dezembro, versão aprovada")
        if st.form_submit_button("Salvar esta escala", icon=":material/save:"):
            db.salvar_escala(setor_id, r["inicio"], r["n_semanas"], desc, r["res"].escala.to_json(date_format="iso"),
                             r["res"].indicadores, r["setor"])
            st.success("Escala salva. Veja em **Escalas salvas**.")
