# Logs de urna — Eleições 2026

Análise dos logs das urnas eletrônicas (`logd.dat`) e dos Boletins de Urna (BU) do 1º e do 2º turno de 2026, por UF. O objetivo é procurar votos ou procedimentos fora do padrão: votos rápidos demais, liberação manual excessiva, mesários sem identificação, alertas de "já votou", votação fora do horário, comparecimento anômalo, a repetição desses sinais entre os turnos e o cruzamento do log com o BU da mesma seção. A lista completa está em [docs/criterios.md](docs/criterios.md).

O repositório traz o código e a documentação. As saídas (por UF, agregados do Brasil e conclusões) são geradas localmente em `results/`, a partir dos dados públicos do TSE.

## Estrutura

```
docs/         critérios, reprodução, modelo das conclusões e formato oficial do log
src/          parsers, critérios e análises (ver "Pontos de entrada")
  extras/       geradores de notebooks, tabelas, histogramas e conferência dos dados
results/      saídas por UF, agregados do Brasil, conclusões e logs de execução (fora do git)
data/         dados do TSE (fora do git)
```

### O que está no repositório

| Pasta ou arquivo | No git | Por quê |
|---|---|---|
| `src/`, `docs/` | sim | Código e documentação |
| `LICENSE`, `LICENSE-TEXTOS.md` | sim | Licenças: MIT para o código, CC BY 4.0 para os textos |
| `data/` | não | Dados oficiais do TSE (grandes e públicos no portal do TSE), baixados com `src/tse_dw_zips.py` |
| `results/` | não | Saídas por seção e agregados do Brasil, regeneráveis com `run_all.py`; conclusões escritas à mão; logs de execução |
| `*.ipynb` | não | As saídas dos notebooks trazem títulos de mesário (dados pessoais) |
| `*.parquet`, `*.log`, `*.tmp`, caches | não | Intermediários, grandes ou regeneráveis |
| `results-paper/` | não | Artigo e figuras, escritos e revisados à mão e publicados fora do repositório |

## Começo rápido

```
pip install -r requirements.txt
python -m src.tse_dw_zips --ufs rr ac                  # logs de duas UFs pequenas
python -m src.tse_dw_zips --tipos bu --ufs rr ac       # Boletins de Urna
python -m src.run_all --ufs RR AC                      # parse, notebooks e resumos
```

Uma rodada parcial regrava os agregados do Brasil em `results/` só com as UFs disponíveis. Para refazê-los com todas, rode de novo com `--ufs` e as 27 UFs mais o ZZ.

Antes de rodar, baixe o cadastro de locais de votação. O passo a passo, os requisitos de máquina e os tempos estão em [docs/reproducao.md](docs/reproducao.md).

## Pontos de entrada

| Script | Para quê |
|---|---|
| `src/tse_dw_zips.py` | Baixar os logs e os BUs do TSE |
| **`src/run_all.py`** | **Rodar tudo, para todas as UFs, sem supervisão** |
| `src/tse_parser_logs.py` | Parser e cache dos logs (biblioteca) |
| `src/tse_parser_bu.py` | Parser e cache dos Boletins de Urna (biblioteca) |
| `src/tse_integridade.py` | Linhas danificadas e logs corrompidos, para o #11 |
| `src/tse_horarios.py` | Abertura, encerramento e zerésima das seções com mais de uma urna ou log (os logs do pacote não vêm em ordem de tempo) |
| `src/tse_vsc.py` | Confere o SHA-512 dos arquivos das seções sinalizadas contra o `vota.vsc` |
| `src/tse_liberacoes.py` | #1 e #22: gravação da digital desconhecida, tentativas de biometria e ritmo das liberações |
| `src/tse_rdv.py` | Reconta o RDV (registro digital do voto) e compara com o BU, votável por votável |
| `src/tse_diferencial.py` | Testa se as seções sinalizadas têm mais comparecimento (e brancos e nulos) que as outras do mesmo local de votação |
| `src/tse_turnos.py` | Compara os dois turnos: em cada critério, as seções sinalizadas no 1º, no 2º, nos dois e só em um |
| `src/tse_criterios.py` | Os critérios #1–#58 por seção, num só lugar (biblioteca, usada pelo `tse_resumo.py`) |
| `src/tse_resumo.py` | Indicadores, pontos em aberto e resposta percentual de cada critério de uma UF |
| `src/extras/` | Scripts auxiliares, chamados pelo `run_all.py` ou usados nas etapas avulsas:<br>`verificar_dados.py` (os dados de todas as UFs estão completos?)<br>`build_tse_log_nb.py`, `build_tse_cmp_nb.py` (gerar os notebooks de uma UF)<br>`tse_figuras.py` (histogramas e métricas dos critérios, seções postergadas)<br>`tse_tabela_criterios.py` (% das seções sinalizadas por critério, por UF e turno)<br>`check_1t_in_2t.py` (o log do 2º turno contém o do 1º?) |

## Cuidados

- **Títulos de mesário são dados pessoais.** Eles aparecem nas saídas dos notebooks, que por isso ficam fora do git (`*.ipynb`). Não os coloque nas conclusões.
- O log da urna é cumulativo: o do 2º turno traz o dia do 1º. O parser usa só o último dia com eleitor habilitado de cada seção.
- **Fusos dentro da UF** (Fernando de Noronha, oeste do AM): os horários usam a hora de abertura de cada município (`tse_parser_logs.hora_abertura`).
- **Exterior (ZZ):** as urnas estão em fusos do mundo todo e a votação vai das 8h às 17h locais. Os horários usam a hora de abertura de cada cidade, como nas UFs. O log não permite conferir se o relógio da urna está no fuso certo da cidade.
- "Fora do padrão" é relativo às outras seções da mesma UF. Com dezenas de milhares de seções, centenas de desvios são esperados por acaso. Por isso os pontos em aberto usam limites absolutos, e a persistência entre turnos serve de filtro.

## Licença

Código sob a licença [MIT](LICENSE). Textos sob a [CC BY 4.0](LICENSE-TEXTOS.md), exceto a transcrição do documento técnico do TSE em `docs/log-do-ecossistema.md`.
