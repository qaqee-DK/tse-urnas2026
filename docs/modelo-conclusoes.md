# Logs de urna — Eleições 2026: conclusões

<!-- Modelo de results/conclusoes-log-urnas.md (os links são relativos a results/). Os campos {ASSIM} vêm de results/resumo_brasil.csv/.json,
     results/{UF}/resumo_{UF}.json e results/figs/; os comentários dizem o que vai em cada seção.
     Títulos de mesário são dados pessoais: não entram no documento. -->

UFs analisadas: **{UFS}**, nos dois turnos (1º turno em {DATA_1T}, 2º turno em {DATA_2T}). São **{SECOES_1T} seções** no 1º turno e {SECOES_2T} no 2º. Os logs registram **{ELEITORES_1T} habilitações de eleitor** no 1º turno e {ELEITORES_2T} no 2º. Rodada de {DATA_RODADA}, com os critérios #1–#58 na definição atual.

**Numeração.** Toda suspeita tem um número **#1 a #58**, o mesmo da tabela [Suspeitas analisadas](../docs/criterios.md), dos resumos (`crit` em `resumo_{UF}.json`), dos sinais por seção (`sinais_{UF}_{T}T.parquet`) e das figuras.

## Base

**Dados:**
- arquivos de urna do TSE: ZIPs oficiais `arqurna_2026_{1|2}t_{UF}_log.zip`, um log por seção;
- semântica dos eventos conforme a descrição oficial do log ([log-do-ecossistema.md](../docs/log-do-ecossistema.md));
- Boletins de Urna (BU): ZIPs `arqurna_2026_{1|2}t_{UF}_bu.zip`, um `-bu.dat` por seção, cruzados com o log;
- cadastro de locais de votação do TSE (`data/eleitorado_local_votacao_2026`), usado para eleitores aptos, distâncias e municípios.

**Código:**
- parser dos logs: [tse_parser_logs.py](../src/tse_parser_logs.py) (cache v{VER_LOG});
- parser dos BUs: [tse_parser_bu.py](../src/tse_parser_bu.py) (cache v{VER_BU});
- os critérios #1–#58 por seção: [tse_criterios.py](../src/tse_criterios.py);
- pontos em aberto, indicadores, procedimento e a resposta percentual de cada critério: [tse_resumo.py](../src/tse_resumo.py);
- histogramas e métricas: [tse_figuras.py](../src/extras/tse_figuras.py), em `results/figs/`;
- tabela de percentuais por critério: [tse_tabela_criterios.py](../src/extras/tse_tabela_criterios.py), em [results/figs/criterios.md](../results/figs/criterios.md);
- notebooks por UF em `results/{UF}/`, gerados por [build_tse_log_nb.py](../src/extras/build_tse_log_nb.py) e [build_tse_cmp_nb.py](../src/extras/build_tse_cmp_nb.py);
- execução em lote: [run_all.py](../src/run_all.py), consolidado em `results/resumo_brasil.csv` / `.json`. {RODADA: duração, etapas concluídas, falhas (results/_run/run.log)}

## Veredicto

<!-- 4 a 6 itens, cada um com uma frase em negrito e o detalhe em subitens:
     - BU × log: votos inseridos sem eleitor? % de seções em que o BU bate com o log; nº de divergências; casos sem explicação.
     - % e nº de eleitores em pontos de verificação (#1–#5) por turno; critérios dominantes; UFs com maior proporção.
     - persistência entre turnos (#1, #2, #3): seções nos dois turnos × esperado por acaso.
     - o que é perfil ou procedimento.
     - efeitos do próprio código (artefatos), remetendo a Próximos passos. -->

### Eleitores em pontos de verificação por UF e turno

Eleitores em pontos de verificação são os liberados dentro dos pontos em aberto (#1–#5), contados uma vez por seção; fonte: `results/resumo_brasil.csv`. As três últimas colunas contam as seções com o mesmo critério nos dois turnos.

{TAB_UF}

- **Eleitores em pontos de verificação, por critério no Brasil:**

  | Critério | 1º turno | 2º turno |
  |---|---|---|
  | #1 | {seções}, {eleitores} | {seções}, {eleitores} |
  | #2 | {seções}, {eleitores} | {seções}, {eleitores} |
  | #3 | {seções}, {eleitores} | {seções}, {eleitores} |
  | #4 | {seções}, {eleitores} | não se aplica |
  | #5 | não se aplica | {seções}, {eleitores} |

  A soma passa do total porque uma seção pode ter mais de um ponto.

## Resposta por critério (#1–#58)

Seções sinalizadas no Brasil e UF com a maior proporção. A tabela completa, por UF e turno, está em [results/figs/criterios.md](../results/figs/criterios.md). Para #45–#51, a base são as seções dos dois turnos.

{TAB_CRIT}

**Como ler a tabela:**
- Os percentuais de perfil (#14, #18, #19, #25, #27, #28) e os de procedimento (#29–#44) sinalizam desvios em relação à UF. Por si só, não são suspeita.
- Persistência: {seções com sinal de procedimento em cada turno, nos dois, esperado se independentes}.
- #51: {% de seções com a mesma equipe nos dois turnos, toda nova, urna trocada}.
- Painel de prioridade: {locais com excesso de seções sinalizadas pelo painel, p < 0,001, × esperado por acaso}.

## Indicadores verificados

| Indicador | 1º turno | 2º turno |
|---|---|---|
| Habilitação biométrica | | |
| Liberação manual após falha da digital | | |
| Eleitores sem biometria cadastrada | | |
| Liberação por digital de mesário sem identificação | | |
| Relógio voltando | | |
| Comparecimento > 100% dos aptos | | |
| Eleitores habilitados após as 17h | | |
| Eleitores habilitados após as 19h | | |
| Seções com o encerramento iniciado ≥ 18h45 (Brasília) | | |
| Abertura com mais de 30 min de atraso | | |
| Votos rápidos demais (< 3 s por cargo) | | |
| Seções com troca de urna / com log arquivado | | |

<!-- Leitura por turno: cargos na cédula e tempo por cargo; fila pós-17h e UFs com mais fila;
     seções postergadas (results/figs/postergadas.md); relógio. -->

## Informação, não suspeita

<!-- Sinais com explicação de perfil, cadastro, energia ou procedimento (#24, #28, #39, #40, #43...),
     com % por turno e as UFs de pico. Fuso e eleições locais junto com a geral, se houver.
     Fecha com o link para results/figs/metricas.md e results/figs/postergadas.md. -->

## Procedimento da seção (#29–#44)

<!-- Procedimentos graves (#29–#31, #33) combinados com outros sinais: nº de seções por turno e combinações mais comuns.
     Contagens de #29, #31, #33 (e repetição entre turnos), #36 e #37. -->

## Comparação entre turnos (#45–#51)

| Critério | Seções no 1º | no 2º | nos dois | esperado por acaso | vezes o esperado |
|---|---:|---:|---:|---:|---:|
| #1 sem identificação | | | | | |
| #2 leitor inoperante | | | | | |
| #3 "já votou" | | | | | |
| #18 falha biométrica | | | | | |
| #19 liberação por mesário | | | | | |
| #24 troca de urna / log arquivado | | | | | |
| #27 comparecimento atípico | | | | | |
| #28 sem biometria | | | | | |
| #33 voto não registrado | | | | | |
| #38 erros | | | | | |
| #12 voto de curta duração | | | | | |
| #25 pós-17h (1% por construção) | | | | | |

<!-- Esperado por acaso = n1 × n2 / seções da UF, somado por UF.
     O que se repete (causa local) × o que não se repete; municípios onde #1/#2 persistentes se concentram. -->

## Boletim de Urna × log (#52–#58)

**Verificação.** O BU de cada seção foi lido e comparado com o log da mesma seção:

| Verificação | Resultado |
|---|---|
| Seções com BU e log | |
| Aptos do BU = cadastro | |
| Comparecimento do BU = eleitores que votaram no log | |
| Habilitações por tipo (biométrica, manual, sem biometria) idênticas | |
| Urna do BU = última urna do log | |
| BU emitido depois do último voto | |

**Divergências #52–#57 (seção × turno):**

| Grupo | Casos | Explicação |
|---|---:|---|
| | | |

<!-- Classificar cada divergência: efeito do código, contingência com log incompleto, log de outra urna, sem explicação. -->

**Votação diferente das outras seções do local (#58).** <!-- nº e % por turno, persistência, perfil das seções, artefatos. -->

## Pontos em aberto

Prioridade pela intensidade e pela repetição entre os turnos. A lista completa, por UF, está em `results/{UF}/resumo_{UF}.json` (campo `pontos`).

**#3 "já votou" nos dois turnos:**

| Seção | Local | Eleitores após alerta: 1º / 2º turno |
|---|---|---|
| | | |

**#2 leitor inoperante nos dois turnos:**

| Seção | Local | Liberações por mesário: 1º / 2º turno |
|---|---|---|
| | | |

**#1 sem identificação nos dois turnos:**

| Seção | Local | Liberações sem identificação: 1º / 2º turno |
|---|---|---|
| | | |

<!-- Também: votos no BU sem eleitor no log (#52); votação tardia no 1º turno (#4), por UF e casos extremos. -->

## Itens fora do padrão já explicados

<!-- Um item por explicação, remetendo às seções acima. -->

## Correções do parser feitas nesta análise

<!-- Problema e correção de cada mudança no parser desde a rodada anterior. -->

## Limitações

- O log tem resolução de **1 segundo** e não registra o identificador digitado, a idade do eleitor nem o conteúdo do voto.
- Os ajustes manuais de relógio ficam em outro aplicativo da urna (SCUE), que o parser não lê.
- **A postergação do 2º turno é inferida** pelo início do encerramento (≥ 18h45 de Brasília), porque o log não a registra.
- **"Fora do padrão" é relativo às outras seções da mesma UF.** Com 500 mil seções, milhares de desvios são esperados por acaso. Por isso:
  - os critérios dos pontos em aberto são absolutos (> 30, > 30%, > 30 eleitores após alerta ou > 10%, > 2 h, ≥ 30 min);
  - a persistência entre turnos é usada como filtro.
- **O BU é lido pela posição dos campos** na estrutura DER, sem a especificação ASN.1 oficial. Os campos usados foram validados contra o log e o cadastro.
- Distâncias usam as coordenadas do cadastro de locais do TSE. Erros nesse cadastro aparecem como deslocamentos.
- Títulos de mesário são dados pessoais e não entram neste documento.
<!-- Acrescentar as limitações do código vigentes na rodada (ex.: fuso por UF, chave do local no #58). -->

## Próximos passos

<!-- 1. Atas e ocorrências, por prioridade.
     2. Digitais de mesário (wsqmes.jez) das seções mais fortes.
     3. Correções no código antes de uma nova rodada.
     4. UFs ainda não rodadas. -->
