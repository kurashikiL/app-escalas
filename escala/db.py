"""Persistência local em SQLite (arquivo dados/escala.db).

Tabelas:
  setores            - nome + configuração (funcionamento, faixas de demanda, regras) em JSON
  funcionarios       - cadastro e personalizações de cada pessoa (um setor por funcionário)
  indisponibilidades - férias, atestados, cursos... (períodos em que a pessoa não pode ser escalada)
  escalas            - escalas geradas e salvas (para consultar e exportar depois)
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from .modelo import Funcionario, Setor

# o caminho pode ser trocado pela variável de ambiente ESCALA_DB (útil para testes ou para guardar em outra pasta)
CAMINHO_DB = Path(os.environ.get("ESCALA_DB", Path(__file__).resolve().parent.parent / "dados" / "escala.db"))

ESQUEMA = """
CREATE TABLE IF NOT EXISTS setores (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    nome   TEXT NOT NULL UNIQUE,
    config TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS funcionarios (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    setor_id              INTEGER NOT NULL REFERENCES setores(id) ON DELETE CASCADE,
    nome                  TEXT NOT NULL,
    ativo                 INTEGER NOT NULL DEFAULT 1,
    horas_dia             REAL NOT NULL DEFAULT 8,
    dias_semana           INTEGER NOT NULL DEFAULT 5,
    almoco_min_h          REAL,
    almoco_max_h          REAL,
    entrada_min           TEXT,
    saida_max             TEXT,
    folgas_fixas          TEXT NOT NULL DEFAULT '[]',
    folgas_preferidas     TEXT NOT NULL DEFAULT '[]',
    semanas_desde_domingo INTEGER
);
CREATE TABLE IF NOT EXISTS indisponibilidades (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    funcionario_id INTEGER NOT NULL REFERENCES funcionarios(id) ON DELETE CASCADE,
    inicio         TEXT NOT NULL,
    fim            TEXT NOT NULL,
    motivo         TEXT
);
CREATE TABLE IF NOT EXISTS escalas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    setor_id    INTEGER NOT NULL REFERENCES setores(id) ON DELETE CASCADE,
    criada_em   TEXT NOT NULL,
    inicio      TEXT NOT NULL,
    n_semanas   INTEGER NOT NULL,
    descricao   TEXT,
    escala      TEXT NOT NULL,
    indicadores TEXT NOT NULL,
    setor       TEXT NOT NULL            -- cópia da configuração do setor usada na geração
);
"""

# Configuração inicial de um setor novo: a do açougue do notebook
CONFIG_PADRAO = {
    "funcionamento": {str(wd): ["08:00", "20:00"] for wd in range(7)},
    "demanda": [
        {"dias": list(range(7)), "inicio": "08:00", "fim": "20:00", "minimo": 2},
        {"dias": list(range(7)), "inicio": "10:30", "fim": "13:00", "minimo": 4},
        {"dias": list(range(7)), "inicio": "16:00", "fim": "18:30", "minimo": 4},
    ],
    "almoco_min_h": 1.0,
    "almoco_max_h": 3.0,
    "trabalho_min_antes_depois_almoco_h": 0.5,
    "domingo_cada_semanas": 3,
    "evitar_setor_vazio": True,
    "peso_setor_vazio": 3,
}


@contextmanager
def conectar():
    CAMINHO_DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(CAMINHO_DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def inicializar():
    with conectar() as con:
        con.executescript(ESQUEMA)


# ----------------------------------------------------------------------------- setores
def listar_setores() -> list[dict]:
    with conectar() as con:
        return [dict(r) for r in con.execute("SELECT id, nome FROM setores ORDER BY nome")]


def criar_setor(nome: str) -> int:
    with conectar() as con:
        cur = con.execute("INSERT INTO setores (nome, config) VALUES (?, ?)", (nome.strip(), json.dumps(CONFIG_PADRAO)))
        return cur.lastrowid


def renomear_setor(setor_id: int, nome: str):
    with conectar() as con:
        con.execute("UPDATE setores SET nome = ? WHERE id = ?", (nome.strip(), setor_id))


def excluir_setor(setor_id: int):
    with conectar() as con:
        con.execute("DELETE FROM setores WHERE id = ?", (setor_id,))


def ler_config(setor_id: int) -> dict:
    with conectar() as con:
        r = con.execute("SELECT config FROM setores WHERE id = ?", (setor_id,)).fetchone()
    return {**CONFIG_PADRAO, **json.loads(r["config"])}


def salvar_config(setor_id: int, config: dict):
    with conectar() as con:
        con.execute("UPDATE setores SET config = ? WHERE id = ?", (json.dumps(config), setor_id))


def montar_setor(setor_id: int) -> Setor:
    with conectar() as con:
        nome = con.execute("SELECT nome FROM setores WHERE id = ?", (setor_id,)).fetchone()["nome"]
    cfg = ler_config(setor_id)
    func = {int(k): (tuple(v) if v else None) for k, v in cfg["funcionamento"].items()}
    return Setor(nome=nome, funcionamento=func, demanda=cfg["demanda"],
                 almoco_min_h=cfg["almoco_min_h"], almoco_max_h=cfg["almoco_max_h"],
                 trabalho_min_antes_depois_almoco_h=cfg["trabalho_min_antes_depois_almoco_h"],
                 domingo_cada_semanas=cfg["domingo_cada_semanas"],
                 evitar_setor_vazio=cfg["evitar_setor_vazio"], peso_setor_vazio=cfg["peso_setor_vazio"])


# ----------------------------------------------------------------------------- funcionários
def listar_funcionarios(setor_id: int) -> list[dict]:
    with conectar() as con:
        linhas = [dict(r) for r in con.execute("SELECT * FROM funcionarios WHERE setor_id = ? ORDER BY id", (setor_id,))]
    for r in linhas:
        r["folgas_fixas"] = json.loads(r["folgas_fixas"])
        r["folgas_preferidas"] = json.loads(r["folgas_preferidas"])
        r["ativo"] = bool(r["ativo"])
    return linhas


def salvar_funcionarios(setor_id: int, registros: list[dict]):
    """Sincroniza a lista: atualiza quem tem id, insere quem não tem e apaga quem sumiu."""
    campos = ["nome", "ativo", "horas_dia", "dias_semana", "almoco_min_h", "almoco_max_h", "entrada_min",
              "saida_max", "folgas_fixas", "folgas_preferidas", "semanas_desde_domingo"]
    with conectar() as con:
        existentes = {r["id"] for r in con.execute("SELECT id FROM funcionarios WHERE setor_id = ?", (setor_id,))}
        mantidos = set()
        for r in registros:
            valores = [json.dumps(r[c]) if c.startswith("folgas") else r[c] for c in campos]
            if r.get("id") in existentes:
                con.execute(f"UPDATE funcionarios SET {', '.join(c + ' = ?' for c in campos)} WHERE id = ?",
                            valores + [r["id"]])
                mantidos.add(r["id"])
            else:
                con.execute(f"INSERT INTO funcionarios (setor_id, {', '.join(campos)}) "
                            f"VALUES (?, {', '.join('?' * len(campos))})", [setor_id] + valores)
        for fid in existentes - mantidos:
            con.execute("DELETE FROM funcionarios WHERE id = ?", (fid,))


def listar_indisponibilidades(setor_id: int) -> list[dict]:
    with conectar() as con:
        return [dict(r) for r in con.execute(
            "SELECT i.id, i.funcionario_id, f.nome AS funcionario, i.inicio, i.fim, i.motivo "
            "FROM indisponibilidades i JOIN funcionarios f ON f.id = i.funcionario_id "
            "WHERE f.setor_id = ? ORDER BY i.inicio", (setor_id,))]


def salvar_indisponibilidades(setor_id: int, registros: list[dict]):
    """Substitui todas as indisponibilidades do setor pela lista dada (funcionario_id, inicio, fim, motivo)."""
    with conectar() as con:
        con.execute("DELETE FROM indisponibilidades WHERE funcionario_id IN "
                    "(SELECT id FROM funcionarios WHERE setor_id = ?)", (setor_id,))
        con.executemany("INSERT INTO indisponibilidades (funcionario_id, inicio, fim, motivo) VALUES (?, ?, ?, ?)",
                        [(r["funcionario_id"], r["inicio"], r["fim"], r.get("motivo")) for r in registros])


def montar_funcionarios(setor_id: int) -> list[Funcionario]:
    """Funcionários ATIVOS do setor, prontos para o modelo."""
    indisp: dict[int, list] = {}
    for r in listar_indisponibilidades(setor_id):
        indisp.setdefault(r["funcionario_id"], []).append(
            (date.fromisoformat(r["inicio"]), date.fromisoformat(r["fim"])))
    return [Funcionario(nome=r["nome"], horas_dia=r["horas_dia"], dias_semana=r["dias_semana"],
                        almoco_min_h=r["almoco_min_h"], almoco_max_h=r["almoco_max_h"],
                        entrada_min=r["entrada_min"], saida_max=r["saida_max"],
                        folgas_fixas=r["folgas_fixas"], folgas_preferidas=r["folgas_preferidas"],
                        indisponivel=indisp.get(r["id"], []), semanas_desde_domingo=r["semanas_desde_domingo"])
            for r in listar_funcionarios(setor_id) if r["ativo"]]


# ----------------------------------------------------------------------------- escalas salvas
def setor_para_json(setor: Setor) -> str:
    return json.dumps({**setor.__dict__, "funcionamento": {str(k): v for k, v in setor.funcionamento.items()}})


def setor_de_json(txt: str) -> Setor:
    d = json.loads(txt)
    d["funcionamento"] = {int(k): (tuple(v) if v else None) for k, v in d["funcionamento"].items()}
    return Setor(**d)


def salvar_escala(setor_id: int, inicio: date, n_semanas: int, descricao: str, escala_json: str,
                  indicadores: dict, setor: Setor) -> int:
    with conectar() as con:
        cur = con.execute("INSERT INTO escalas (setor_id, criada_em, inicio, n_semanas, descricao, escala, "
                          "indicadores, setor) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (setor_id, datetime.now().isoformat(timespec="seconds"), inicio.isoformat(), n_semanas,
                           descricao, escala_json, json.dumps(indicadores, default=str), setor_para_json(setor)))
        return cur.lastrowid


def listar_escalas(setor_id: int) -> list[dict]:
    with conectar() as con:
        return [dict(r) for r in con.execute(
            "SELECT id, criada_em, inicio, n_semanas, descricao, indicadores FROM escalas "
            "WHERE setor_id = ? ORDER BY criada_em DESC", (setor_id,))]


def ler_escala(escala_id: int) -> dict:
    with conectar() as con:
        return dict(con.execute("SELECT * FROM escalas WHERE id = ?", (escala_id,)).fetchone())


def excluir_escala(escala_id: int):
    with conectar() as con:
        con.execute("DELETE FROM escalas WHERE id = ?", (escala_id,))
