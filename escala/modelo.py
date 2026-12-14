"""Motor de otimização da escala (OR-Tools CP-SAT).

Mesmos conceitos do notebook simulacao_escala.ipynb, generalizados para funcionários diferentes entre si
(jornada, almoço, restrição de horário, folgas fixas/preferidas, indisponibilidades) e para uma demanda
mínima que pode variar por dia da semana.

DECOMPOSIÇÃO HIERÁRQUICA (resolver funcionário x dia x turno de uma vez gera ~100 mil variáveis binárias,
grande demais para responder em segundos; por isso o problema é quebrado em dois níveis):

  ETAPA A - quem trabalha em cada dia (todas as semanas juntas, por causa da regra do domingo)
     * dias trabalhados por semana, folgas fixas, indisponibilidades           (rígidas)
     * domingo de folga a cada N semanas                                       (suave, peso altíssimo)
     * custo do dia = curva déficit(n) do dia da semana (como no notebook), com cortes lineares
     * checagem por slot: quantos dos escalados PODEM cobrir aquele horário (respeita restrições
       individuais, por exemplo "só manhã")
     * bônus por folga preferida e equidade dos domingos de folga

  ETAPA B - qual turno cada escalado faz (um modelo exato por dia)
     * formulação por padrões (set covering de Dantzig): todos os turnos válidos de cada pessoa
     * agregação por classe de funcionários idênticos naquele dia (quebra de simetria) + algoritmo
       húngaro para decidir quem faz cada turno
     * cobertura mínima como restrição suave (variáveis de déficit), com peso extra para setor vazio
     * equidade de aberturas e fechamentos ao longo do período (custos acumulados dia a dia)
     * desempate: almoço curto e central
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd
from ortools.sat.python import cp_model
from scipy.optimize import linear_sum_assignment

SLOT_MIN = 30
SLOTS_DIA = 24 * 60 // SLOT_MIN          # 48 slots de 30 min por dia (00:00-24:00)
DIAS_SEMANA = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]

# Pesos (ordem lexicográfica: cada nível domina os de baixo)
PESO_DOMINGO = 1_000_000     # violar a regra do domingo
PESO_FALTA = 1_000           # cada meia hora-pessoa abaixo do mínimo
PESO_PREFERENCIA = 40        # folga num dia preferido
PESO_EQUIDADE = 10           # equilíbrio entre funcionários
PESO_ALMOCO = 1              # desempate do almoço


# ----------------------------------------------------------------------------- utilidades de horário
def hhmm_para_slot(hhmm: str) -> int:
    h, m = map(int, str(hhmm)[:5].split(":"))
    return (h * 60 + m) // SLOT_MIN


def slot_para_hhmm(slot: int) -> str:
    m = slot * SLOT_MIN
    return f"{m // 60:02d}:{m % 60:02d}"


# ----------------------------------------------------------------------------- dados de entrada
@dataclass
class Setor:
    nome: str
    # funcionamento[dia da semana] = ("HH:MM", "HH:MM") ou None se fechado (0 = segunda ... 6 = domingo)
    funcionamento: dict[int, tuple[str, str] | None]
    # faixas: {"dias": [0..6], "inicio": "10:30", "fim": "13:00", "minimo": 4}; num slot vale o MAIOR mínimo
    demanda: list[dict]
    almoco_min_h: float = 1.0
    almoco_max_h: float = 3.0
    trabalho_min_antes_depois_almoco_h: float = 0.5
    domingo_cada_semanas: int = 3          # 0 = regra desativada
    evitar_setor_vazio: bool = True
    peso_setor_vazio: int = 3              # quanto pior é "ninguém" do que "um a menos"


@dataclass
class Funcionario:
    nome: str
    horas_dia: float = 8.0
    dias_semana: int = 5
    almoco_min_h: float | None = None      # None = usa o do setor
    almoco_max_h: float | None = None
    entrada_min: str | None = None         # não entra antes de
    saida_max: str | None = None           # não sai depois de
    folgas_fixas: list[int] = field(default_factory=list)
    folgas_preferidas: list[int] = field(default_factory=list)
    indisponivel: list[tuple[date, date]] = field(default_factory=list)   # períodos (início, fim), inclusive
    semanas_desde_domingo: int | None = None   # histórico: semanas desde o último domingo de folga


@dataclass
class Resultado:
    escala: pd.DataFrame
    cobertura: pd.DataFrame
    demanda: pd.DataFrame
    indicadores: dict
    avisos: list[str]
    status: str


# ----------------------------------------------------------------------------- pré-processamento
def matriz_demanda(setor: Setor) -> np.ndarray:
    """Mínimo de pessoas por (dia da semana, slot); 0 fora do horário de funcionamento."""
    dem = np.zeros((7, SLOTS_DIA), dtype=int)
    for faixa in setor.demanda:
        a, b = hhmm_para_slot(faixa["inicio"]), hhmm_para_slot(faixa["fim"])
        for wd in faixa["dias"]:
            dem[wd, a:b] = np.maximum(dem[wd, a:b], int(faixa["minimo"]))
    for wd in range(7):
        h = setor.funcionamento.get(wd)
        if h is None:
            dem[wd, :] = 0
        else:
            dem[wd, :hhmm_para_slot(h[0])] = 0
            dem[wd, hhmm_para_slot(h[1]):] = 0
    return dem


def gerar_padroes(abre: int, fecha: int, slots_trab: int, almocos: list[int], antes_depois: int) -> list[tuple]:
    """Todos os turnos válidos em [abre, fecha): (ini, fim, alm_ini, alm_fim, custo_desempate, cobertura)."""
    padroes = []
    for alm in almocos:
        dur = slots_trab + alm
        for ini in range(abre, fecha - dur + 1):
            fim = ini + dur
            if alm == 0:
                padroes.append((ini, fim, None, None, 0, frozenset(range(ini, fim))))
                continue
            for a in range(ini + antes_depois, fim - alm - antes_depois + 1):
                desvio = abs((a + alm / 2) - (ini + dur / 2))
                cob = frozenset(range(ini, a)) | frozenset(range(a + alm, fim))
                padroes.append((ini, fim, a, a + alm, int(round(2 * desvio)) + 4 * (alm - 2), cob))
    return padroes


def _almocos(setor: Setor, f: Funcionario) -> list[int]:
    amin = setor.almoco_min_h if f.almoco_min_h is None else f.almoco_min_h
    amax = setor.almoco_max_h if f.almoco_max_h is None else f.almoco_max_h
    return list(range(int(round(amin * 60 / SLOT_MIN)), int(round(amax * 60 / SLOT_MIN)) + 1))


def _resolver(m: cp_model.CpModel, tempo: float) -> tuple[cp_model.CpSolver, int]:
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = float(tempo)
    s.parameters.num_workers = 8
    s.parameters.random_seed = 42
    return s, s.Solve(m)


# ----------------------------------------------------------------------------- curva déficit(n)
def curva_deficit(dem: np.ndarray, padroes: list[tuple], n_max: int, peso_vazio: int, tempo: float = 3,
                  parar_em_zero: bool = False) -> list[int]:
    """Como no notebook: menor custo de cobertura de um dia com n pessoas 'padrão' (variáveis agregadas)."""
    slots = [t for t in range(SLOTS_DIA) if dem[t] > 0]
    curva = []
    for n in range(n_max + 1):
        if n == 0 or not padroes:
            curva.append(int(dem.sum()) + peso_vazio * len(slots))
            continue
        m = cp_model.CpModel()
        c = [m.NewIntVar(0, n, "") for _ in padroes]
        m.Add(sum(c) == n)
        custo = []
        for t in slots:
            pres = sum(c[p] for p, pd_ in enumerate(padroes) if t in pd_[5])
            f = m.NewIntVar(0, int(dem[t]), "")
            m.Add(f >= int(dem[t]) - pres)
            custo.append(f)
            if peso_vazio:
                v = m.NewBoolVar("")
                m.Add(pres + v >= 1)
                custo.append(peso_vazio * v)
        m.Minimize(sum(custo))
        s, st = _resolver(m, tempo)
        curva.append(int(round(s.ObjectiveValue())) if st in (cp_model.OPTIMAL, cp_model.FEASIBLE) else curva[-1])
        if parar_em_zero and curva[-1] == 0:
            break
    # garante não-crescente (mais gente nunca piora)
    for i in range(1, len(curva)):
        curva[i] = min(curva[i], curva[i - 1])
    return curva


def _eh_convexa(v: list[int]) -> bool:
    d = np.diff(v)
    return all(d[i] <= d[i + 1] for i in range(len(d) - 1))


# ----------------------------------------------------------------------------- orquestração
def otimizar(setor: Setor, funcionarios: list[Funcionario], inicio: date, n_semanas: int,
             tempo_limite: float = 60, progresso=None) -> Resultado:
    def avisar(txt, frac):
        if progresso:
            progresso(txt, frac)

    assert inicio.weekday() == 0, "a escala precisa começar numa segunda-feira"
    E, D = len(funcionarios), 7 * n_semanas
    dias = [inicio + timedelta(days=i) for i in range(D)]
    DEM = matriz_demanda(setor)
    avisos: list[str] = []
    antes_depois = int(round(setor.trabalho_min_antes_depois_almoco_h * 60 / SLOT_MIN))
    peso_vazio = setor.peso_setor_vazio if setor.evitar_setor_vazio else 0

    # ---------------- turnos possíveis de cada funcionário em cada dia
    avisar("Gerando os turnos possíveis…", 0.02)
    cache: dict = {}
    padroes: dict[tuple[int, int], list] = {}
    indisp = np.zeros((E, D), dtype=bool)
    for e, f in enumerate(funcionarios):
        for (a, b) in f.indisponivel:
            for d, dia in enumerate(dias):
                if a <= dia <= b:
                    indisp[e, d] = True
        almocos, slots_trab = _almocos(setor, f), int(round(f.horas_dia * 60 / SLOT_MIN))
        for d, dia in enumerate(dias):
            wd, h = dia.weekday(), setor.funcionamento.get(dia.weekday())
            if h is None or indisp[e, d] or wd in f.folgas_fixas:
                padroes[e, d] = []
                continue
            abre, fecha = hhmm_para_slot(h[0]), hhmm_para_slot(h[1])
            if f.entrada_min:
                abre = max(abre, hhmm_para_slot(f.entrada_min))
            if f.saida_max:
                fecha = min(fecha, hhmm_para_slot(f.saida_max))
            chave = (abre, fecha, slots_trab, tuple(almocos), antes_depois)
            if chave not in cache:
                cache[chave] = gerar_padroes(*chave)
            padroes[e, d] = cache[chave]
        possiveis = [d for d in range(D) if not indisp[e, d] and dias[d].weekday() not in f.folgas_fixas
                     and setor.funcionamento.get(dias[d].weekday())]
        if possiveis and all(not padroes[e, d] for d in possiveis):
            avisos.append(f"{f.nome}: nenhum turno possível — a jornada de {f.horas_dia:g}h + almoço não cabe "
                          f"no horário permitido para essa pessoa.")

    # ---------------- curva déficit(n) por dia da semana (funcionário 'padrão' = jornada mais comum)
    avisar("Calculando a curva de déficit de cada dia da semana…", 0.05)
    horas_padrao = pd.Series([f.horas_dia for f in funcionarios]).mode().iloc[0] if funcionarios else 8
    f_padrao = Funcionario("padrão", horas_dia=horas_padrao)
    curvas: dict[int, list[int]] = {}
    cache_curva: dict = {}
    for wd in range(7):
        h = setor.funcionamento.get(wd)
        if h is None:
            continue
        chave = (tuple(DEM[wd]), h)
        if chave not in cache_curva:
            pads = gerar_padroes(hhmm_para_slot(h[0]), hhmm_para_slot(h[1]),
                                 int(round(horas_padrao * 60 / SLOT_MIN)), _almocos(setor, f_padrao), antes_depois)
            cache_curva[chave] = curva_deficit(DEM[wd], pads, E, peso_vazio)
        curvas[wd] = cache_curva[chave]

    # ---------------- ETAPA A: quem trabalha em cada dia
    avisar("Etapa A: distribuindo folgas (regra do domingo, preferências)…", 0.15)
    m = cp_model.CpModel()
    trab = {(e, d): (m.NewBoolVar(f"t_{e}_{d}") if padroes[e, d] else 0) for e in range(E) for d in range(D)}
    for e, f in enumerate(funcionarios):
        for w in range(n_semanas):
            sem = range(7 * w, 7 * w + 7)
            alvo = max(0, f.dias_semana - int(indisp[e, list(sem)].sum()))
            disp = sum(1 for d in sem if padroes[e, d])
            if disp < alvo:
                avisos.append(f"{f.nome}, semana {w + 1}: só {disp} dia(s) possível(is) para {alvo} exigido(s); "
                              f"escalado(a) em {disp}.")
                alvo = disp
            m.Add(sum(trab[e, d] for d in sem) == alvo)

    obj = []
    # domingo de folga a cada J semanas
    J = setor.domingo_cada_semanas or 0
    domingos = [d for d in range(D) if dias[d].weekday() == 6]
    viol_dom = []
    if J > 0:
        for e, f in enumerate(funcionarios):
            janelas = [list(range(k, k + J)) for k in range(len(domingos) - J + 1)]
            if f.semanas_desde_domingo is not None and domingos:
                janelas.append(list(range(min(len(domingos), max(1, J + 1 - int(f.semanas_desde_domingo))))))
            for jan in janelas:
                v = m.NewBoolVar("")
                m.Add(sum(1 - trab[e, domingos[k]] for k in jan) + v >= 1)
                viol_dom.append((v, f.nome))
        obj.append(PESO_DOMINGO * sum(v for v, _ in viol_dom))

    # custo do dia: curva déficit(n) (cortes lineares se convexa; senão, tabela com AddElement)
    for d, dia in enumerate(dias):
        wd = dia.weekday()
        if wd not in curvas:
            continue
        tabela = curvas[wd]
        n_d = m.NewIntVar(0, E, f"n_{d}")
        m.Add(n_d == sum(trab[e, d] for e in range(E)))
        c = m.NewIntVar(0, max(tabela), f"c_{d}")
        if _eh_convexa(tabela):
            for k in range(len(tabela) - 1):
                m.Add(c >= tabela[k] + (tabela[k + 1] - tabela[k]) * (n_d - k))
        else:
            m.AddElement(n_d, tabela, c)
        obj.append(PESO_FALTA * c)

    # checagem por slot: escalados que PODEM estar no setor naquele horário (restrições individuais)
    uniao: dict[int, frozenset] = {}
    cobrivel = {}
    for (e, d), lista in padroes.items():
        if id(lista) not in uniao:
            uniao[id(lista)] = frozenset().union(*(p[5] for p in lista)) if lista else frozenset()
        cobrivel[e, d] = uniao[id(lista)]
    for d, dia in enumerate(dias):
        wd = dia.weekday()
        for t in range(SLOTS_DIA):
            if DEM[wd, t] == 0:
                continue
            podem = [trab[e, d] for e in range(E) if t in cobrivel[e, d]]
            short = m.NewIntVar(0, int(DEM[wd, t]), "")
            m.Add(sum(podem) + short >= int(DEM[wd, t]))
            obj.append(PESO_FALTA * short)

    # folgas preferidas e equidade de domingos
    pref = [1 - trab[e, d] for e, f in enumerate(funcionarios) for d in range(D)
            if dias[d].weekday() in f.folgas_preferidas and padroes[e, d]]
    if pref:
        obj.append(-PESO_PREFERENCIA * sum(pref))
    if domingos and E > 1:
        cont = [sum(1 - trab[e, d] for d in domingos) for e in range(E)]
        hi, lo = m.NewIntVar(0, len(domingos), ""), m.NewIntVar(0, len(domingos), "")
        m.AddMaxEquality(hi, cont)
        m.AddMinEquality(lo, cont)
        obj.append(PESO_EQUIDADE * (hi - lo))
    m.Minimize(sum(obj))
    s, st = _resolver(m, tempo_limite * 0.5)
    status_a = s.StatusName(st)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return Resultado(pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), {}, avisos + [f"Etapa A sem solução: {status_a}"], status_a)
    trabalha = np.array([[bool(s.Value(trab[e, d])) if padroes[e, d] else False for d in range(D)] for e in range(E)])
    for v, nome in viol_dom:
        if s.Value(v):
            avisos.append(f"{nome}: impossível dar folga num domingo dentro da janela de {J} semanas "
                          f"(verifique folgas fixas, indisponibilidades e dias por semana).")
    n_pref = int(sum(s.Value(p) for p in pref)) if pref else 0

    # ---------------- ETAPA B: turno de cada escalado, dia a dia
    # Agregação por CLASSE: quem tem exatamente o mesmo conjunto de turnos possíveis é intercambiável
    # naquele dia, então o modelo decide "quantos da classe k fazem o turno p" (quebra de simetria,
    # como no notebook). Depois o algoritmo húngaro escolhe QUEM faz cada turno dentro da classe,
    # equilibrando aberturas e fechamentos. Dias com a mesma demanda e as mesmas classes reaproveitam a solução.
    abre_cnt, fecha_cnt = np.zeros(E), np.zeros(E)
    escolha: dict[tuple[int, int], tuple] = {}
    cache_dia: dict = {}
    status_b = "OPTIMAL"
    for d, dia in enumerate(dias):
        avisar(f"Etapa B: turnos de {dia:%d/%m}…", 0.5 + 0.48 * d / D)
        wd = dia.weekday()
        W = [e for e in range(E) if trabalha[e, d]]
        if not W:
            continue
        h = setor.funcionamento[wd]
        slot_abre, slot_fecha = hhmm_para_slot(h[0]), hhmm_para_slot(h[1])
        classes: dict[int, list[int]] = {}
        for e in W:
            classes.setdefault(id(padroes[e, d]), []).append(e)
        chave = (tuple(DEM[wd]), tuple(sorted((k, len(v)) for k, v in classes.items())))
        if chave not in cache_dia:
            ks = list(classes)
            m = cp_model.CpModel()
            c = {(k, p): m.NewIntVar(0, len(classes[k]), "") for k in ks for p in range(len(padroes[classes[k][0], d]))}
            for k in ks:
                m.Add(sum(c[k, p] for p in range(len(padroes[classes[k][0], d]))) == len(classes[k]))
            obj = []
            for t in range(SLOTS_DIA):
                if DEM[wd, t] == 0:
                    continue
                pres = sum(c[k, p] for k in ks for p, pd_ in enumerate(padroes[classes[k][0], d]) if t in pd_[5])
                f_ = m.NewIntVar(0, int(DEM[wd, t]), "")
                m.Add(f_ >= int(DEM[wd, t]) - pres)
                obj.append(PESO_FALTA * f_)
                if peso_vazio:
                    v = m.NewBoolVar("")
                    m.Add(pres + v >= 1)
                    obj.append(PESO_FALTA * peso_vazio * v)
            obj += [PESO_ALMOCO * pd_[4] * c[k, p] for k in ks
                    for p, pd_ in enumerate(padroes[classes[k][0], d]) if pd_[4]]
            m.Minimize(sum(obj))
            s, st = _resolver(m, max(2.0, tempo_limite * 0.5 / max(1, D)))
            if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                return Resultado(pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), {},
                                 avisos + [f"Etapa B sem solução em {dia:%d/%m}: {s.StatusName(st)}"], s.StatusName(st))
            if st == cp_model.FEASIBLE:
                status_b = "FEASIBLE"
            cache_dia[chave] = {k: [p for p in range(len(padroes[classes[k][0], d])) for _ in range(s.Value(c[k, p]))]
                                for k in ks}
        for k, membros in classes.items():
            turnos = [padroes[membros[0], d][p] for p in cache_dia[chave][k]]
            custo = np.array([[abre_cnt[e] * (t_[0] == slot_abre) + fecha_cnt[e] * (t_[1] == slot_fecha)
                               for t_ in turnos] for e in membros])
            lin, col = linear_sum_assignment(custo)                       # algoritmo húngaro
            for i, j in zip(lin, col):
                e = membros[i]
                escolha[e, d] = turnos[j]
                abre_cnt[e] += turnos[j][0] == slot_abre
                fecha_cnt[e] += turnos[j][1] == slot_fecha

    # ---------------- montar a escala
    avisar("Montando a escala…", 0.99)
    linhas = []
    for d, dia in enumerate(dias):
        wd = dia.weekday()
        for e, f in enumerate(funcionarios):
            reg = dict(data=pd.Timestamp(dia), semana=d // 7 + 1, dia_semana=DIAS_SEMANA[wd], funcionario=f.nome,
                       status=None, entrada=None, almoco_ini=None, almoco_fim=None, saida=None, almoco_h=None, horas=None)
            if (e, d) in escolha:
                ini, fim, a1, a2 = escolha[e, d][:4]
                alm = 0 if a1 is None else a2 - a1
                reg.update(status="TRABALHO", entrada=slot_para_hhmm(ini), saida=slot_para_hhmm(fim),
                           almoco_ini=None if a1 is None else slot_para_hhmm(a1),
                           almoco_fim=None if a1 is None else slot_para_hhmm(a2),
                           almoco_h=alm * SLOT_MIN / 60, horas=(fim - ini - alm) * SLOT_MIN / 60)
            elif setor.funcionamento.get(wd) is None:
                reg["status"] = "FECHADO"
            elif indisp[e, d]:
                reg["status"] = "INDISPONÍVEL"
            else:
                reg["status"] = "FOLGA"
            linhas.append(reg)
    escala = pd.DataFrame(linhas)
    cobertura, demanda = calcular_cobertura(escala, setor, dias)
    falta = np.clip(demanda.to_numpy() - cobertura.to_numpy(), 0, None)
    vazio = (cobertura.to_numpy() == 0) & (demanda.to_numpy() > 0)
    indicadores = {
        "Horas-pessoa faltando": float(falta.sum() * SLOT_MIN / 60),
        "Dias com cobertura completa": f"{int((falta.sum(1) == 0).sum())} de {D}",
        "Meias-horas com setor vazio": int(vazio.sum()),
        "Folgas preferidas atendidas": f"{n_pref} de {len(pref)}" if pref else "—",
        "Status (folgas / turnos)": f"{status_a} / {status_b}",
    }
    return Resultado(escala, cobertura, demanda, indicadores, avisos, f"{status_a}/{status_b}")


# ----------------------------------------------------------------------------- cobertura e verificação
def calcular_cobertura(escala: pd.DataFrame, setor: Setor, dias: list[date]):
    """Pessoas presentes e mínimo exigido por slot, na faixa em que o setor abre em algum dia."""
    DEM = matriz_demanda(setor)
    abertos = [h for h in setor.funcionamento.values() if h]
    a = min(hhmm_para_slot(h[0]) for h in abertos) if abertos else 0
    b = max(hhmm_para_slot(h[1]) for h in abertos) if abertos else SLOTS_DIA
    cols = [slot_para_hhmm(t) for t in range(a, b)]
    idx = pd.to_datetime(dias)
    cob = np.zeros((len(dias), b - a), dtype=int)
    pos = {pd.Timestamp(d): i for i, d in enumerate(dias)}
    for r in escala[escala.status == "TRABALHO"].itertuples():
        i = pos[r.data]
        cob[i, hhmm_para_slot(r.entrada) - a:hhmm_para_slot(r.saida) - a] += 1
        if isinstance(r.almoco_ini, str):
            cob[i, hhmm_para_slot(r.almoco_ini) - a:hhmm_para_slot(r.almoco_fim) - a] -= 1
    dem = np.array([DEM[d.weekday(), a:b] for d in dias])
    return pd.DataFrame(cob, index=idx, columns=cols), pd.DataFrame(dem, index=idx, columns=cols)


def validar(escala: pd.DataFrame, setor: Setor, funcionarios: list[Funcionario]) -> list[str]:
    """Verificador independente: confere as regras rígidas direto na escala final."""
    erros = []
    por_nome = {f.nome: f for f in funcionarios}
    for r in escala[escala.status == "TRABALHO"].itertuples():
        f = por_nome[r.funcionario]
        dia = f"{r.funcionario} {r.data:%d/%m}"
        if abs(r.horas - f.horas_dia) > 1e-9:
            erros.append(f"{dia}: {r.horas}h trabalhadas (deveria {f.horas_dia}h)")
        amin = setor.almoco_min_h if f.almoco_min_h is None else f.almoco_min_h
        amax = setor.almoco_max_h if f.almoco_max_h is None else f.almoco_max_h
        if not (amin - 1e-9 <= r.almoco_h <= amax + 1e-9):
            erros.append(f"{dia}: almoço de {r.almoco_h}h")
        h = setor.funcionamento.get(r.data.weekday())
        if h is None or r.entrada < h[0] or r.saida > h[1]:
            erros.append(f"{dia}: fora do horário de funcionamento")
        if f.entrada_min and r.entrada < f.entrada_min:
            erros.append(f"{dia}: entra antes de {f.entrada_min}")
        if f.saida_max and r.saida > f.saida_max:
            erros.append(f"{dia}: sai depois de {f.saida_max}")
        if r.data.weekday() in f.folgas_fixas:
            erros.append(f"{dia}: escalado na folga fixa")
        if any(a <= r.data.date() <= b for a, b in f.indisponivel):
            erros.append(f"{dia}: escalado num dia indisponível")
    for (nome, w), g in escala.groupby(["funcionario", "semana"]):
        n = int((g.status == "TRABALHO").sum())
        if n > por_nome[nome].dias_semana:
            erros.append(f"{nome}, semana {w}: {n} dias trabalhados (máx. {por_nome[nome].dias_semana})")
    J = setor.domingo_cada_semanas or 0
    if J > 0:
        for nome, g in escala[escala.dia_semana == "dom"].groupby("funcionario"):
            folgou = (g.sort_values("data").status != "TRABALHO").to_numpy()
            for k in range(len(folgou) - J + 1):
                if not folgou[k:k + J].any():
                    erros.append(f"{nome}: sem domingo de folga nas semanas {k + 1}–{k + J}")
    return erros


# ----------------------------------------------------------------------------- diagnóstico de capacidade
def diagnostico(setor: Setor, funcionarios: list[Funcionario], n_max: int = 25) -> pd.DataFrame:
    """Limitante simples (como no notebook): quantas pessoas 'padrão' cada dia da semana precisa para zerar
    o déficit, comparado com o que a equipe entrega por semana (soma de dias trabalhados)."""
    DEM = matriz_demanda(setor)
    antes_depois = int(round(setor.trabalho_min_antes_depois_almoco_h * 60 / SLOT_MIN))
    horas = pd.Series([f.horas_dia for f in funcionarios]).mode().iloc[0] if funcionarios else 8.0
    linhas, cache = [], {}
    for wd in range(7):
        h = setor.funcionamento.get(wd)
        if h is None or DEM[wd].sum() == 0:
            linhas.append(dict(dia=DIAS_SEMANA[wd], necessarias=0))
            continue
        chave = (tuple(DEM[wd]), h)
        if chave not in cache:
            pads = gerar_padroes(hhmm_para_slot(h[0]), hhmm_para_slot(h[1]), int(round(horas * 60 / SLOT_MIN)),
                                 _almocos(setor, Funcionario("padrão", horas_dia=horas)), antes_depois)
            curva = curva_deficit(DEM[wd], pads, n_max, 0, tempo=3, parar_em_zero=True) if pads else [1]
            cache[chave] = len(curva) - 1 if curva[-1] == 0 else None   # primeiro n com déficit zero
        linhas.append(dict(dia=DIAS_SEMANA[wd], necessarias=cache[chave]))
    return pd.DataFrame(linhas)
