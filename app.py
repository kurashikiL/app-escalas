"""App de escalas: ponto de entrada.

Rodar:  streamlit run app.py   (ou dê dois cliques em rodar_app.bat)
"""
import sqlite3

import streamlit as st

from escala import db

st.set_page_config(page_title="Escalas", page_icon=":material/calendar_month:", layout="wide")
db.inicializar()


def _criar_setor():
    nome = st.session_state.get("novo_setor", "").strip()
    if not nome:
        return
    try:
        st.session_state.sel_setor = db.criar_setor(nome)
        st.session_state.novo_setor = ""
        st.session_state.pop("resultado", None)
    except sqlite3.IntegrityError:
        st.session_state.erro_setor = f"Já existe um setor chamado “{nome}”."


setores = db.listar_setores()
nomes = {s["id"]: s["nome"] for s in setores}

with st.sidebar:
    st.subheader("Setor")
    if setores:
        if st.session_state.get("sel_setor") not in nomes:
            st.session_state.sel_setor = setores[0]["id"]
        st.selectbox("Setor atual", list(nomes), format_func=nomes.get, key="sel_setor",
                     label_visibility="collapsed", on_change=lambda: st.session_state.pop("resultado", None))
    with st.popover("Novo setor", icon=":material/add:", width="stretch"):
        st.text_input("Nome do setor", key="novo_setor", placeholder="Ex.: Açougue, Padaria, Caixas")
        st.button("Criar setor", on_click=_criar_setor, type="primary")
    if msg := st.session_state.pop("erro_setor", None):
        st.error(msg)

paginas = [
    st.Page("paginas/setor.py", title="Configurar setor", icon=":material/store:", default=True),
    st.Page("paginas/funcionarios.py", title="Funcionários", icon=":material/group:"),
    st.Page("paginas/gerar.py", title="Gerar escala", icon=":material/auto_awesome:"),
    st.Page("paginas/salvas.py", title="Escalas salvas", icon=":material/folder_open:"),
]
pg = st.navigation(paginas)

if not setores:
    st.title("Bem-vindo ao app de escalas")
    st.info("Comece criando um setor na barra lateral (**Novo setor**). Ele já vem com a configuração do "
            "açougue (08:00–20:00; 2 pessoas, e 4 nos picos), que você pode ajustar.")
    st.stop()

st.session_state.setor_id = st.session_state.sel_setor
st.session_state.setor_nome = nomes[st.session_state.sel_setor]
pg.run()
