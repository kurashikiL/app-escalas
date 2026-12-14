"""Componentes visuais do app: mural, mapa de cobertura, gráfico do dia e resumo por funcionário."""
from __future__ import annotations

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from .exportar import exportar_excel
from .modelo import DIAS_SEMANA, Setor, calcular_cobertura, hhmm_para_slot, validar

AZUL, CINZA, VERMELHO = "#257de0", "#666666", "#dc3c3d"
COR_STATUS = {"FOLGA": "background-color:#e6e6e6;color:#444;font-weight:600",
              "INDISPONÍVEL": "background-color:#fff2cc;color:#7a5c00;font-weight:600",
              "FECHADO": "background-color:#f2f2f2;color:#999"}


def mural(escala: pd.DataFrame, semana: int) -> pd.io.formats.style.Styler:
    s = escala[escala.semana == semana].copy()

    def texto(r):
        if r.status != "TRABALHO":
            return r.status
        alm = f"alm {r.almoco_ini}–{r.almoco_fim}" if isinstance(r.almoco_ini, str) else "sem almoço"
        return f"{r.entrada}–{r.saida} ({alm})"

    s["turno"] = s.apply(texto, axis=1)
    s["dia"] = s.dia_semana + " " + s.data.dt.strftime("%d/%m")
    ordem_func = list(dict.fromkeys(escala.funcionario))
    tab = s.pivot(index="funcionario", columns="dia", values="turno")[list(dict.fromkeys(s.dia))].loc[ordem_func]
    tab.index.name = None
    tab.columns.name = None
    return tab.style.map(lambda v: COR_STATUS.get(v, ""))


def mapa_cobertura(cob: pd.DataFrame, dem: pd.DataFrame) -> pd.io.formats.style.Styler:
    tab = cob.copy()
    tab.index = [f"{DIAS_SEMANA[d.weekday()]} {d:%d/%m}" for d in cob.index]
    d = dem.copy()
    d.index = tab.index

    def cor(_):
        out = pd.DataFrame("", index=tab.index, columns=tab.columns)
        out[tab.values < d.values] = "background-color:#f8cbad;color:#c00000;font-weight:700"
        out[(tab.values >= d.values) & (d.values > 0)] = "background-color:#e2efda"
        out[d.values == 0] = "color:#bbb"
        return out
    return tab.style.apply(cor, axis=None)


def grafico_dia(cob: pd.DataFrame, dem: pd.DataFrame, dia: pd.Timestamp) -> alt.Chart:
    horas = list(cob.columns)
    df = pd.DataFrame({"horário": horas, "pessoas no setor": cob.loc[dia].values, "mínimo exigido": dem.loc[dia].values})
    df["falta"] = np.clip(df["mínimo exigido"] - df["pessoas no setor"], 0, None)
    # para desenhar degraus que terminam no fim do último slot
    ult = pd.Timestamp(f"2000-01-01 {horas[-1]}") + pd.Timedelta(minutes=30)
    df["t"] = pd.to_datetime("2000-01-01 " + df["horário"])
    df = pd.concat([df, df.iloc[[-1]].assign(t=ult, horário=f"{ult:%H:%M}")], ignore_index=True)
    longo = df.melt(id_vars=["t", "horário", "falta"], value_vars=["pessoas no setor", "mínimo exigido"],
                    var_name="série", value_name="pessoas")
    x = alt.X("t:T", title=None, axis=alt.Axis(format="%H:%M", grid=False))
    linhas = alt.Chart(longo).mark_line(interpolate="step-after", strokeWidth=2).encode(
        x=x, y=alt.Y("pessoas:Q", title="pessoas", axis=alt.Axis(tickMinStep=1)),
        color=alt.Color("série:N", scale=alt.Scale(domain=["pessoas no setor", "mínimo exigido"], range=[AZUL, CINZA]),
                        legend=alt.Legend(orient="top", title=None)),
        strokeDash=alt.StrokeDash("série:N", scale=alt.Scale(domain=["pessoas no setor", "mínimo exigido"],
                                                            range=[[1, 0], [5, 4]]), legend=None),
        tooltip=[alt.Tooltip("horário:N"), alt.Tooltip("série:N"), alt.Tooltip("pessoas:Q")])
    falta = alt.Chart(df[df.falta > 0]).mark_bar(color=VERMELHO, opacity=0.35, align="left").encode(
        x=x, x2=alt.X2("fim:T"), y="pessoas no setor:Q", y2="mínimo exigido:Q",
        tooltip=[alt.Tooltip("horário:N"), alt.Tooltip("falta:Q", title="faltam")]
    ).transform_calculate(fim="toDate(datum.t) + 30*60*1000")
    return (falta + linhas).properties(height=260)


def resumo_funcionarios(escala: pd.DataFrame, setor: Setor) -> pd.DataFrame:
    abre = {wd: h[0] for wd, h in setor.funcionamento.items() if h}
    fecha = {wd: h[1] for wd, h in setor.funcionamento.items() if h}
    t = escala[escala.status == "TRABALHO"]
    f = escala[escala.status == "FOLGA"]
    ordem = list(dict.fromkeys(escala.funcionario))
    res = pd.DataFrame({
        "dias trabalhados": t.groupby("funcionario").size(),
        "horas trabalhadas": t.groupby("funcionario").horas.sum(),
        "folgas": f.groupby("funcionario").size(),
        "domingos de folga": f[f.dia_semana == "dom"].groupby("funcionario").size(),
        "sábados de folga": f[f.dia_semana == "sáb"].groupby("funcionario").size(),
        "aberturas": t[t.apply(lambda r: r.entrada == abre.get(r.data.weekday()), axis=1)].groupby("funcionario").size(),
        "fechamentos": t[t.apply(lambda r: r.saida == fecha.get(r.data.weekday()), axis=1)].groupby("funcionario").size(),
        "almoço médio (h)": t.groupby("funcionario").almoco_h.mean().round(2),
        "indisponível (dias)": escala[escala.status == "INDISPONÍVEL"].groupby("funcionario").size(),
    }).reindex(ordem).fillna(0)
    inteiros = [c for c in res.columns if c not in ("horas trabalhadas", "almoço médio (h)")]
    res[inteiros] = res[inteiros].astype(int)
    return res


def mostrar_resultado(escala: pd.DataFrame, setor: Setor, indicadores: dict, avisos: list[str],
                      funcionarios=None, chave: str = "res"):
    """Painel completo de uma escala (usado na geração e nas escalas salvas)."""
    escala = escala.copy()
    escala["data"] = pd.to_datetime(escala["data"])
    dias = [d.date() for d in sorted(escala.data.unique())]
    cob, dem = calcular_cobertura(escala, setor, dias)

    cols = st.columns(len(indicadores))
    for c, (k, v) in zip(cols, indicadores.items()):
        c.metric(k, v)
    for a in avisos:
        st.warning(a)
    if funcionarios is not None:
        erros = validar(escala, setor, funcionarios)
        if erros:
            st.error("O verificador encontrou problemas:\n\n- " + "\n- ".join(erros[:20]))
        else:
            st.success("Verificação independente: todas as regras rígidas foram cumpridas "
                       "(jornada, almoço, horários, folgas fixas, indisponibilidades, dias por semana e domingos).")

    aba1, aba2, aba3, aba4 = st.tabs(["Mural semanal", "Cobertura", "Por funcionário", "Detalhe"])
    with aba1:
        semanas = sorted(escala.semana.unique())
        w = st.segmented_control("Semana", semanas, default=semanas[0], format_func=lambda s: f"Semana {s}",
                                 key=f"{chave}_sem") or semanas[0]
        st.dataframe(mural(escala, w), width="stretch")
    with aba2:
        dia = st.selectbox("Dia", cob.index, format_func=lambda d: f"{DIAS_SEMANA[d.weekday()]} {d:%d/%m/%Y}",
                           key=f"{chave}_dia")
        st.altair_chart(grafico_dia(cob, dem, dia), width="stretch")
        st.caption("Período inteiro: vermelho = abaixo do mínimo, verde = atendido, cinza = sem exigência.")
        st.dataframe(mapa_cobertura(cob, dem), width="stretch")
    with aba3:
        st.dataframe(resumo_funcionarios(escala, setor), width="stretch")
    with aba4:
        st.dataframe(escala.assign(data=escala.data.dt.strftime("%d/%m/%Y")), width="stretch", hide_index=True)

    nome_arq = f"escala_{setor.nome}_{dias[0]:%Y-%m-%d}".replace(" ", "_")
    c1, c2 = st.columns(2)
    c1.download_button("Baixar Excel", exportar_excel(escala, setor), f"{nome_arq}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary", key=f"{chave}_xlsx", icon=":material/download:")
    c2.download_button("Baixar CSV", escala.to_csv(index=False).encode("utf-8-sig"), f"{nome_arq}.csv",
                       mime="text/csv", key=f"{chave}_csv", icon=":material/table:")
    return cob, dem
