# Como reproduzir

[← README](../README.md)

Todos os comandos rodam a partir da raiz do projeto, como módulos (`python -m src.…`): os scripts importam `src.tse_parser_logs`. Os caminhos ficam definidos em `src/tse_parser_logs.py` (`ZIPS`, `CACHE`, `LOCATIONS`, `RESULTS`).

## Requisitos

Python 3.10+ e os pacotes de [requirements.txt](../requirements.txt): `pip install -r requirements.txt`. A máquina usada tem 24 GB de RAM e 16 threads; os ZIPs ficam num HD.

## 1. Baixar e conferir os dados

**Logs das urnas.** O script baixa do CDN do TSE só os `-log.jez` de cada seção e grava em `data/logs/zips/arqurna_2026_{1|2}t_{UF}_log.zip`:

```
python -m src.tse_dw_zips                                  # todas as UFs, os dois turnos
python -m src.tse_dw_zips --ufs rr df --turnos 1 2         # só algumas UFs
python -m src.tse_dw_zips --tipos todos --ufs df           # ZIP original completo (BU, RDV, etc.)
```

ZIPs já completos são pulados. Use `python -m src.tse_dw_zips -h` para ver as outras opções.

**Boletins de Urna (BU).** Com `--tipos bu`, o mesmo script baixa só os `-bu.dat` e grava em `data/logs/zips/arqurna_2026_{1|2}t_{UF}_bu.zip`:

```
python -m src.tse_dw_zips --tipos bu                         # todas as UFs + ZZ, os dois turnos
python -m src.tse_dw_zips --tipos bu --ufs rr ac --turnos 1
python -m src.tse_dw_zips --tipos bu imgbu                   # inclui também a imagem do BU (-imgbu)
```

Os BUs são opcionais: sem o `_bu.zip` da UF, o resumo só deixa de fora os critérios #52–#58.

**Locais de votação.** Baixe [eleitorado_local_votacao_2026.zip](https://cdn.tse.jus.br/estatistica/sead/odsele/eleitorado_locais_votacao/eleitorado_local_votacao_2026.zip) (cerca de 167 MB) e descompacte em `data/eleitorado_local_votacao_2026/`. O código usa os CSVs por UF; o `_BRASIL.csv` não é necessário.

**Conferir:**

```
python -m src.extras.verificar_dados    # as 27 UFs + ZZ: ZIPs íntegros, nº de seções, locais dos dois turnos
```

**Guarde os ZIPs dos dois turnos.** O log do 2º turno só traz o dia do 1º quando a urna é a mesma. Em RR, 20 seções não teriam nada do 1º turno no log do 2º. Para conferir numa UF: `python -m src.extras.check_1t_in_2t RR`.

## 2. Rodar o Brasil inteiro (sem supervisão)

```
python -m src.run_all --dry-run          # mostra o plano e a memória estimada de cada etapa
python -m src.run_all                    # as 27 UFs (some horas); acrescente ZZ com --ufs para o exterior
python -m src.run_all --ufs SP RJ        # só algumas UFs
python -m src.run_all --changed          # refaz também as etapas mais velhas que o código
python -m src.run_all --sem-bu           # sem os Boletins de Urna (sem #52–#58)
```

Para cada UF, o script:
1. monta o cache do log de cada turno e, logo depois, o dos BUs (`tse_parser_bu`), se houver o `_bu.zip`;
2. executa os dois notebooks por turno e o comparativo;
3. roda o `tse_resumo.py`, com o cruzamento BU × log (#52–#58). Se o parse do BU falhar, o resumo roda com `--sem-bu` e a UF segue.

Ao final, consolida todas as UFs em `results/resumo_brasil.csv` (eleitores em pontos de verificação por UF e turno, com o total) e em `results/resumo_brasil.json`, e roda o `extras/tse_figuras.py` (histogramas em `results/figs/`) e o `extras/tse_tabela_criterios.py` (`results/figs/criterios.md`).

| Saída | Conteúdo |
|---|---|
| `results/{UF}/tse-log-analise-1T.ipynb`, `-2T.ipynb` | Notebook executado de cada turno |
| `results/{UF}/tse-cmp-turnos.ipynb` | Comparativo executado |
| `results/{UF}/resumo_{UF}.json` | Indicadores, pontos em aberto (cada ponto com o nº `crit` da suspeita), `criterios` (seções sinalizadas e % por critério), `bu` (cruzamento com o BU) e, no 2º turno, `entre_turnos` (#45–#51, persistência e painel) |
| `results/{UF}/secoes_{UF}_{1,2}T.parquet` | Métricas dos critérios por seção, sem dados pessoais (base dos histogramas) |
| `results/{UF}/sinais_{UF}_{1,2}T.parquet` | Uma coluna booleana por critério (#1–#44, #52–#58) e uma linha por seção |
| `results/figs/hist_*.png`, `metricas.md`, `postergadas.md`, `criterios.md` | Histogramas e métricas dos critérios, seções postergadas por UF e no Brasil, % das seções sinalizadas por critério |
| `results/_run/run.log` | Uma linha por etapa: início, fim, duração, falhas |
| `results/_run/logs/{UF}_{etapa}.log` | Saída completa de cada etapa |

**Como o script organiza a execução:**
- **Parse sequencial:** um ZIP por vez, da UF menor para a maior (o BU de cada turno logo após o log). O parse do log já usa todos os núcleos, e o HD perde muito desempenho com leituras simultâneas. O BU é lido em um núcleo: segundos nas UFs pequenas, alguns minutos em SP.
- **Notebooks e resumos em paralelo:** até 4 de uma vez (`--slots`), assim que o cache da UF fica pronto, enquanto o parse segue para a próxima UF.
- **Limite de memória:** o padrão é a RAM menos 3 GB (`--mem-gb`). A memória de cada etapa é estimada pelo nº de eleitores no cache: cerca de 0,65 GB por milhão de eleitores num notebook por turno, medido no DF. As etapas de SP (cerca de 18 GB cada) rodam sozinhas, no fim.
- **Retomada:** pode interromper a qualquer momento (Ctrl+C, fechar o terminal, queda de energia) e rodar de novo o mesmo comando. As UFs já completas são puladas e aparecem no log como `complete UFs, skipped`.
  - Uma etapa é pulada se a saída existe e é mais nova que o cache da UF (no resumo, também que o cache dos BUs).
  - Um resumo gravado antes da tabela de critérios ou do cruzamento com o BU é sempre refeito.
  - Editar o código não refaz etapas prontas. Para isso, use `--changed` (refaz o que for mais velho que o gerador ou os parsers) ou `--force` (refaz todos os notebooks e resumos).
  - Mudar `VERSION` no parser cria caches novos, e tudo o que depende deles é refeito.
  - Um parse interrompido não grava o marcador `_ok`, e aquele ZIP é lido de novo do início.
  - Um notebook interrompido fica como `_tmp_*.ipynb` e é refeito.
  - No Ctrl+C, o script encerra também os processos filhos (kernel do notebook, workers do parse).
- **Falhas:** uma etapa que falha é tentada mais uma vez e depois registrada no log. As outras UFs continuam.
- **Notebooks:** cada notebook é executado com nome temporário e só ganha o nome final se terminar sem erro.
- **Windows:** o computador não entra em suspensão durante a execução.

**Tempo.** O mais demorado é o **parse** (geração do cache), limitado pela leitura dos ZIPs no HD:
- cerca de 1,5–2,5 GB de ZIP por minuto; MG (14,4 GB nos dois turnos) leva uns 8 min;
- os 144 GB do Brasil, em torno de 1–1,5 h.

Os notebooks e resumos custam cerca de 20 s por milhão de eleitores por etapa. Em MG, cada notebook levou cerca de 4,5 min. Eles rodam em paralelo com o parse da UF seguinte, então quase não somam tempo. A exceção é SP, cujas etapas, de uns 10 min cada, rodam sozinhas no fim. Estimativa para o Brasil: 2–3 h.

## 3. Etapas avulsas (uma UF)

**Cache (parser dos logs).** `src/tse_parser_logs.py` lê o ZIP, interpreta o log de cada seção e grava em `data/logs/cache/{zip}_v{VERSION}/` (hoje v6) três tabelas: eleitores, seções e eventos de mesário. O cache é feito na primeira chamada e reaproveitado nas seguintes.

```
python -c "import src.tse_parser_logs as t; t.load(t.zip_log('SP', 1))"
```

- Monte o cache fora do Jupyter: de dentro do kernel, o cache de MG falhou com `FloatingPointError`. O `run_all.py` já faz isso.
- Tempo por turno: RR e AC, cerca de 10 s; DF, menos de 1 min; PE, cerca de 2 min; MG, 2–4 min.
- Mudar `VERSION` em `tse_parser_logs.py` invalida o cache e força um novo parse.

```python
import src.tse_parser_logs as tse_parser_logs
voters, sections, mesarios = tse_parser_logs.load(tse_parser_logs.zip_log('RR', 2))
log = tse_parser_logs.read_section_log(tse_parser_logs.zip_log('RR', 2), '0001', '0574')   # log bruto de uma seção
locais = tse_parser_logs.load_locais('RR', 2)                                               # aptos, município, local
```

**Cache (parser dos BUs).** `src/tse_parser_bu.py` lê o `_bu.zip` e grava `data/logs/cache/{zip}_v2/` com duas tabelas: uma linha por seção (urna, carga, horários, aptos, habilitações por tipo) e uma por votável (cargo, tipo de voto, partido, número, votos). Leva poucos segundos por UF pequena.

- O `-bu.dat` é ASN.1 (DER). Não há biblioteca ASN.1 no ambiente, então o parser tem um decodificador TLV próprio e lê os campos pela posição. A estrutura foi deduzida dos arquivos e conferida com o log da mesma seção (ver o docstring do módulo).

```
python -m src.tse_parser_bu RR AC        # refaz o cache dos BUs dessas UFs, nos dois turnos
```

```python
import src.tse_parser_bu as tse_parser_bu
bu, votos = tse_parser_bu.load('RR', 1)
```

**Notebooks.** São gerados com a UF e o turno fixos e depois executados:

```
python src/extras/build_tse_log_nb.py results/RR/tse-log-analise-1T.ipynb RR 1
python src/extras/build_tse_log_nb.py results/RR/tse-log-analise-2T.ipynb RR 2
python src/extras/build_tse_cmp_nb.py results/RR/tse-cmp-turnos.ipynb RR
python -m nbconvert --to notebook --execute --inplace results/RR/tse-log-analise-1T.ipynb   # idem para os outros dois
```

Para mudar a análise, edite os geradores em `src/extras/build_*.py`, não os notebooks.

**Resumo.**

```
python -m src.tse_resumo RR              # results/RR/resumo_RR.json
python -m src.tse_resumo DF PE MG        # várias UFs: um results/{UF}/resumo_{UF}.json para cada
python -m src.tse_resumo --sem-bu MG     # sem o cruzamento com os BUs (#52–#58)
python -m src.tse_integridade RR AC      # só a varredura de log corrompido (#11)
python -m src.tse_vsc RR AC              # assinaturas das seções sinalizadas (depois do resumo); baixa o vota.vsc
python -m src.tse_rdv RR AC              # RDV × BU (precisa de tse_dw_zips.py --tipos rdv)
python -m src.tse_liberacoes --todas --so-1   # só o #1; sem --so-1 lê todos os logs (1 h ou mais)
python -m src.tse_liberacoes --todas --so-22  # ritmo do #22, só com o cache (cerca de 10 min ou mais)
python -m src.tse_diferencial --todas    # seções sinalizadas × demais do mesmo local (depois do resumo)
python -m src.tse_turnos --todas         # 1º × 2º turno: sinais de cada critério em um turno, no outro ou nos dois
```

Grava também `results/{UF}/secoes_{UF}_{1,2}T.parquet` e `sinais_{UF}_{1,2}T.parquet`. Depois, as figuras e a tabela dos critérios:

```
python -m src.extras.tse_tabela_criterios   # results/figs/criterios.md (ou só algumas UFs: ... RR AC)
python -m src.extras.tse_figuras         # todas as UFs com resumo; ou: python -m src.extras.tse_figuras RR AC
```

Os números alimentam as tabelas das conclusões (`results/conclusoes-log-urnas.md`, escritas à mão a partir de [modelo-conclusoes.md](modelo-conclusoes.md)).
