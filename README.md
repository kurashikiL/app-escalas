# App de escalas

Monta escalas de trabalho por setor com **otimização** (Google OR-Tools, CP-SAT), usando os mesmos conceitos do notebook `../simulacao_escala.ipynb`.

## Como abrir

Dê dois cliques em **`rodar_app.bat`**. O app abre no navegador em `http://localhost:8501`.

Ou, pelo terminal, dentro desta pasta:

```
.venv\Scripts\python.exe -m streamlit run app.py
```

O app tem seu próprio ambiente Python (`.venv`), separado do `base` do conda. Para recriá-lo em outra máquina, use `python -m venv .venv` e depois `.venv\Scripts\python.exe -m pip install -r requirements.txt`.

Os dados ficam em `dados/escala.db` (SQLite). Para fazer backup, basta copiar esse arquivo.

## Como usar

1. **Novo setor** (barra lateral). Ele já vem com a configuração do açougue.
2. **Configurar setor**:
   - horário de funcionamento por dia da semana;
   - faixas de **mínimo de pessoas**, que podem variar por dia;
   - regras: almoço mínimo e máximo, domingo de folga a cada N semanas, evitar deixar o setor vazio.
3. **Funcionários**: a equipe e as personalizações de cada um:
   - jornada (horas por dia e dias por semana) e almoço próprio;
   - restrição de horário (não entra antes de, não sai depois de);
   - folgas fixas (obrigatórias) e preferidas (quando possível);
   - histórico do último domingo de folga;
   - **indisponibilidades** (férias, atestado, curso).
4. **Gerar escala**: escolha a segunda-feira de início e o número de semanas.
   - O **diagnóstico** mostra, antes de gerar, se a equipe é suficiente.
   - O resultado vem com um mural semanal, o gráfico e o mapa de cobertura, um resumo por funcionário e uma verificação independente das regras.
   - Dá para baixar em **Excel** (com fórmulas) ou CSV e **salvar** a escala.
5. **Escalas salvas**: consultar, baixar ou excluir escalas anteriores.

## Como funciona (resumo dos conceitos)

| Conceito | Onde |
|---|---|
| Tempo em slots de 30 min | todo o modelo (`escala/modelo.py`) |
| Formulação por padrões (*set covering* de Dantzig): todos os turnos válidos de cada pessoa são enumerados | `gerar_padroes` |
| Restrições suaves com variáveis de déficit e pesos lexicográficos (regra do domingo ≫ cobertura ≫ preferências ≫ desempate) | etapas A e B |
| Curva déficit(n) convexa, escrita como cortes lineares | `curva_deficit` e etapa A |
| Janela deslizante (domingo a cada N semanas) | etapa A |
| **Decomposição hierárquica**: A decide quem trabalha em cada dia; B decide o turno de cada um, dia a dia | `otimizar` |
| Agregação por classe de funcionários idênticos (quebra de simetria) + algoritmo húngaro para equilibrar aberturas e fechamentos | etapa B |
| Limitante de capacidade (pessoas necessárias × turnos disponíveis) | `diagnostico` |
| Verificação independente da escala final | `validar` |

**Por que dividir em duas etapas:** resolver funcionário × dia × turno de uma vez gera cerca de 100 mil variáveis, e o solver não respondeu em 60 s. Com a divisão, um mês com 7 pessoas sai em 3 a 5 s.

O custo disso é que a etapa A **estima** o custo de cada dia com um funcionário "padrão" (a jornada mais comum da equipe), mais uma checagem de quantas pessoas podem cobrir cada horário. Com equipes muito heterogêneas, a escala pode ficar um pouco abaixo do ótimo teórico. Ainda assim, todas as regras rígidas são respeitadas, e o verificador confere isso a cada geração.

## Regras e limitações atuais

- A escala sempre começa numa **segunda-feira** e cobre semanas inteiras, porque a regra das folgas é semanal.
- A **regra do domingo** é tratada como obrigatória. Só é violada se for impossível (por exemplo, por causa de folgas fixas), e nesse caso o app avisa.
- Domingos com o setor fechado ou com a pessoa indisponível contam como domingo de folga.
- Na semana com indisponibilidade, a pessoa trabalha `dias por semana − dias indisponíveis`.
- O horário de fechamento vai no máximo até 23:30 (não há turnos que cruzam a meia-noite).
- Cada funcionário pertence a um único setor.
- Feriados não têm tratamento especial: o setor funciona normalmente.
- A interjornada de 11h (CLT, art. 66) não é verificada. Ela só é cumprida automaticamente quando o setor fica fechado pelo menos 11h por noite (no açougue, das 20:00 às 08:00 são 12h).
