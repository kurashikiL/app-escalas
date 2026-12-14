@echo off
REM Abre o app de escalas no navegador
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Criando o ambiente Python do app na primeira execucao...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)
.venv\Scripts\python.exe -m streamlit run app.py
