"""Página: escalas salvas do setor."""
import json
from io import StringIO

import pandas as pd
import streamlit as st

from escala import db
from escala.visual import mostrar_resultado

setor_id = st.session_state.setor_id
st.title(f"Escalas salvas: {st.session_state.setor_nome}")

escalas = db.listar_escalas(setor_id)
if not escalas:
    st.info("Nenhuma escala salva ainda. Gere uma em **Gerar escala** e clique em **Salvar esta escala**.")
    st.stop()


def rotulo(e):
    ini = pd.Timestamp(e["inicio"])
    txt = f"{ini:%d/%m/%Y} · {e['n_semanas']} semanas · salva em {pd.Timestamp(e['criada_em']):%d/%m/%Y %H:%M}"
    return f"{txt} — {e['descricao']}" if e["descricao"] else txt


escolha = st.selectbox("Escala", escalas, format_func=rotulo)
reg = db.ler_escala(escolha["id"])
escala = pd.read_json(StringIO(reg["escala"]))
escala["data"] = pd.to_datetime(escala["data"]).dt.tz_localize(None)
setor = db.setor_de_json(reg["setor"])
st.caption("Usa a configuração do setor do momento em que a escala foi gerada.")
mostrar_resultado(escala, setor, json.loads(reg["indicadores"]), [], chave=f"salva_{escolha['id']}")

with st.expander("Excluir esta escala"):
    if st.button("Excluir", icon=":material/delete:"):
        db.excluir_escala(escolha["id"])
        st.rerun()
