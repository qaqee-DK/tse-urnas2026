# Critérios de análise (#1 a #58)

[← README](../README.md)

## Suspeitas analisadas

Cada suspeita tem um número (**#**), que é a referência usada nas conclusões, nos resumos (`crit` em `resumo_{UF}.json`) e nas figuras.

Na tabela, *z* é o z robusto (mediana/MAD) da seção em relação às outras seções da mesma UF e turno. O limiar é *Z* = 3,5 (`tse_parser_logs.Z_FLAG`).

**Horário de encerramento.** No 1º turno, a votação termina às 17h (horário de Brasília). No 2º turno, parte das seções teve a votação postergada até as 19h. O log não registra a postergação, então uma seção conta como **postergada** quando o encerramento começa a partir das 18h45 (horário de Brasília; `tse_parser_logs.horarios`). No 2º turno valem dois critérios:
- **17h:** o critério do 1º turno, aplicado só às seções não postergadas;
- **19h:** eleitores habilitados depois das 19h, em qualquer seção.

A proporção de seções postergadas é informação, não suspeita. Ela aparece nas conclusões por UF e para o Brasil (`results/figs/postergadas.md`).

**Pontos em aberto**

Critérios absolutos de `tse_resumo.py`. São eles que contam os eleitores em pontos de verificação das conclusões. Quando uma seção cai em mais de um, conta uma vez só, pelo maior número.

| # | Suspeita | Critério | Eleitores em pontos de verificação | Por que importa |
|---:|---|---|---|---|
| 1 | Liberações pela digital de um mesário que a urna não identifica | > 30 eleitores liberados por uma digital de mesário que a urna não consegue associar a um mesário (*"Digital coletada bate com uma digital gravada após o registro inicial de mesário"*). A causa provável é um mesário sem biometria cadastrada | as liberações sem identificação | Falha de rastreabilidade: não se sabe quem autorizou o voto. Por si só, não indica voto irregular |
| 2 | Leitor biométrico inoperante: > 30% liberados à mão após 4 falhas de digital | > 30% dos eleitores liberados à mão depois de 4 falhas de digital | todas as liberações por mesário | Sem biometria, a identificação do eleitor depende só do mesário. Um único título concentrando as liberações agrava o caso |
| 3 | Habilitação logo após o alerta "eleitor já votou" | > 30 eleitores habilitados logo após um alerta *"O eleitor identificado já votou"*, ou esses eleitores > 10% da seção. Alertas repetidos sem habilitação em seguida (novas tentativas com o mesmo título) não contam | eleitores habilitados logo após um alerta | Alguém tentou habilitar um título que já tinha votado: erro sistemático de procedimento ou tentativa de votar por outro |
| 4 | Último voto > 2 h após as 17h, bem depois das vizinhas do local | 1º turno e seções não postergadas do 2º: último voto > 2 h depois das 17h, e ≥ 1 h depois da vizinha mais tardia do mesmo local. Na seção única do local, a referência é o percentil 90 das demais da zona no município. ≥ 4 h depois das 17h sempre conta | eleitores habilitados após as 17h | Votos muito depois do horário só se explicam por fila. Fora disso, são votos inseridos com a seção já vazia. Fila de verdade atrasa o local inteiro, por isso a comparação com as vizinhas **Previsto no procedimento:** quem está na fila às 17h recebe senha e vota (Código Eleitoral, art. 153). |
| 5 | Último voto ≥ 30 min após as 19h (2º turno) | Último voto ≥ 30 min depois das 19h, em qualquer seção | eleitores habilitados após as 19h | Depois do fim da postergação só resta a fila, que no 2º turno é curta |

**Indicadores de integridade**

Devem ser zero, ou explicados por urna de contingência.

| # | Suspeita | Critério | Por que importa |
|---:|---|---|---|
| 6 | Relógio da urna voltando no tempo entre eleitores | Horário de habilitação menor que o do eleitor anterior | Indicaria manipulação do relógio ou inserção de registros fora de ordem |
| 7 | Eleitor antes da abertura ou depois do encerramento da urna | Eleitor antes de "Urna pronta" ou depois do encerramento | Indicaria votos fora do período de votação |
| 8 | Urna encerrada antes das 17h | Urna encerrada antes das 17h (a postergação só atrasa o fim) | Eleitores podem ter sido impedidos de votar |
| 9 | Mais votantes que eleitores aptos, confirmado no BU | Eleitores que votaram acima dos aptos da seção (inclui eleitores em trânsito). Habilitação sem voto não conta, e o BU precisa confirmar o excesso | Votos a mais que eleitores |
| 10 | Liberação por mesário que não está registrado na seção | Mesário libera eleitores numa seção onde não está registrado (nos notebooks, a seção é sinalizada com ≥ 3 liberações) | Pessoa sem papel na seção autorizando votos |
| 11 | Log ilegível ou corrompido, inclusive o que a própria urna arquivou assim | Pacote ilegível, linha fora do formato, mensagem com caracteres trocados ou log que a própria urna arquivou como corrompido (`tse_integridade.py`) | Impede a auditoria da seção, e o parser pode deixar de contar eleitores |

**Sinais por seção em cada turno**

Notebooks `tse-log-analise-{1,2}T`.

| # | Suspeita | Critério | Por que importa |
|---:|---|---|---|
| 12 | Dois ou mais votos com menos de 3 s por cargo | Duração do voto < 3 s por cargo, ou seja 18 s com 6 cargos; a seção é sinalizada com ≥ 2 | Duração abaixo do usual para ler e digitar. A duração, sozinha, não diz quem votou |
| 13 | Votos com todos os cargos digitados a ≤ 2 s um do outro | Todos os intervalos entre cargos ≤ 2 s (só na cédula de 6 cargos); ≥ 3 votos e z > Z | Ritmo pouco comum, também possível para quem leva os números anotados ou decorados |
| 14 | Seção que vota mais rápido que o padrão da UF | Só o lado rápido. Qualquer uma das duas:<br>mediana do tempo por cargo com z < −Z;<br>distribuição dos tempos diferente da da UF (KS com p < 1% / nº de seções e z de D > Z), com o maior desvio do lado dos votos curtos.<br>Seções que votam mais devagar que a UF não contam | Votos rápidos demais para a seção como um todo. Votar devagar é perfil do eleitorado (idade, escolaridade, cédula longa) e não pesa como indício |
| 15 | Cinco ou mais eleitores habilitados em sequência muito curta | ≥ 5 eleitores seguidos com intervalos ≤ o 1º percentil da UF; pior se forem liberações manuais | Conferir se havia fila e tempo para cada eleitor chegar à cabine |
| 16 | Intervalos entre eleitores regulares demais | Coeficiente de variação dos intervalos com z < −Z | Filas humanas são irregulares; um ritmo constante não é natural |
| 17 | Mais de 45 min sem eleitor durante a votação | Intervalo > 45 min entre eleitores durante a votação | Urna parada, troca de urna ou seção vazia: verificar na ata |
| 18 | Falhas de digital acima do padrão da UF | Proporção de falhas, ou tentativas de digital, com z > Z | Leitor com defeito, ou falha forçada para liberar eleitores à mão **Previsto no procedimento:** depois de 4 tentativas sem reconhecer a digital, o mesário libera o eleitor com a própria digital. |
| 19 | Liberações por mesário acima do padrão da UF | Proporção de eleitores liberados por mesário com z > Z | O mesário decide quem vota; muito volume concentra esse poder **Previsto no procedimento:** o mesário libera com a própria digital o eleitor cuja digital falhou 4 vezes ou que não tem biometria cadastrada. |
| 20 | Mesmo título de mesário liberando eleitores em duas seções, a < 60 min | O mesmo título libera eleitores em seções diferentes com menos de 60 min entre uma liberação e outra | O mesário teria saído da própria seção, ou o cadastro de locais diverge |
| 21 | Mesário aprova a liberação em ≤ 3 s (mediana da seção) | Tempo entre o pedido da digital do mesário e a habilitação: mediana ≤ 3 s, com ≥ 5 aprovações na seção | Aprovação automática, sem conferir o eleitor |
| 22 | Mais liberações manuais ou sem biometria na última hora | ≥ 20 eleitores na última hora antes do encerramento da seção (17h, ou 19h nas postergadas), com z > Z de manuais ou de eleitores sem biometria | Conferir no caderno de votação se os eleitores compareceram. Fila de fim de dia produz o mesmo sinal |
| 23 | Urna pronta > 45 min depois do horário de abertura | Urna pronta > 45 min depois do horário | Eleitores perdidos, ou urna substituída |
| 24 | Mais de uma urna ou log arquivado na seção (contingência) | Mais de uma urna, ou logs arquivados com eleitor no dia da eleição | Procedimento de contingência: deve constar na ata **Previsto no procedimento:** a substituição de urna, com o arquivamento do log da urna original, é a contingência prevista pelo TSE. |
| 25 | 1% das seções com mais eleitores habilitados após as 17h | Eleitores habilitados depois das 17h (1% das seções com a maior proporção; no 2º turno, só entre as não postergadas) | Normal com fila; suspeito sem fila **Previsto no procedimento:** quem está na fila às 17h recebe senha e vota (Código Eleitoral, art. 153). |
| 26 | Eleitor habilitado após as 19h (2º turno) | Qualquer eleitor habilitado depois das 19h | Depois do fim da postergação, mesmo com fila, é raro |
| 27 | Comparecimento muito acima ou abaixo do padrão da UF | \|z\| > Z do comparecimento da urna | Alto: votos a mais. Baixo: o local, como presídio ou zona rural |
| 28 | Muitos eleitores sem biometria no cadastro | Proporção com z > Z | Perfil do cadastro, não da seção: serve para explicar os outros sinais **Previsto no procedimento:** o eleitor sem biometria é habilitado pelo mesário, com o ano de nascimento ou só a confirmação, conforme a parametrização da urna. |

**Procedimento da seção**

Eventos do aplicativo de votação no dia da eleição: zerésima, reinícios, erros, encerramento. São extraídos pelo parser (cache v6) e verificados em `tse_parser_logs.procedimento` (o número está em `tse_parser_logs.PROC_N`). Aparecem nos notebooks por turno (seção 6.5), no comparativo (persistência) e no resumo (`procedimento` e `proc_graves`). Não somam eleitores em pontos de verificação: a unidade é a seção. As **graves** precisam de explicação na ata da seção.

| # | Suspeita | Critério | Por que importa |
|---:|---|---|---|
| 29 | **Sem zerésima no dia da eleição** | Nenhum *Gerando relatório [ZERÉSIMA]* no dia da eleição. Não conta quando o BU mostra que falta parte do log | A zerésima prova que a urna começou sem votos |
| 30 | **Zerésima emitida mais de uma vez pela mesma urna** | Mais de uma zerésima da mesma urna no dia (a de uma urna substituta não é repetição) | O aplicativo de votação foi iniciado de novo do zero |
| 31 | **Zerésima emitida depois do 1º eleitor** | Zerésima posterior à primeira habilitação | Votos antes da prova de urna vazia |
| 32 | **Zerésima gerada, mas não impressa** | Gerada, mas sem *Imprimindo relatório [ZERÉSIMA]* | Falta a prova em papel afixada na seção |
| 33 | **Erro da urna impede gravar o voto de um eleitor** | *Erro inesperado durante a votação — o voto do eleitor NÃO foi registrado* | Um eleitor saiu sem o voto gravado |
| 34 | Zerésima emitida depois das 8h | Zerésima depois das 8h (Brasília) | Abertura atrasada; o normal é cerca de 30 min antes de *Urna pronta* |
| 35 | Teste de teclado da urna não feito | *Teste de Teclado do TE não executado*, sem teste com sucesso | Etapa da preparação da urna pulada |
| 36 | Nenhum mesário registrado antes da abertura | Nenhum *Mesário registrado* antes de *Urna pronta* | Sem mesário registrado, as liberações por digital de mesário ficam sem identificação **Previsto no procedimento:** o registro de mesários pode ser dispensado ou feito depois da votação, no encerramento. |
| 37 | Votação reiniciada ou urna desligada durante a votação | *Mesário confirmou o reinício da votação* ou urna desligada durante a votação | Interrupção da urna: deve constar na ata **Previsto no procedimento:** a própria urna orienta desligar e religar em caso de erro, e o mesário confirma o reinício. |
| 38 | Três ou mais erros de equipamento no log (leitor, teclado, impressora) | ≥ 3 linhas de nível ERRO | Falha de equipamento: leitor biométrico, teclado, impressora |
| 39 | Urna operando na bateria (falta de energia) | ≥ 3 avisos de *Urna operando na bateria* durante a votação | Queda de energia no local; ajuda a explicar interrupções **Previsto no procedimento:** a urna funciona na bateria interna quando falta energia. |
| 40 | Tentativa de suspender eleitor com título que não é de mesário | *Título … é inválido para suspender a votação* | Alguém que não é mesário da seção tentou suspender um eleitor |
| 41 | Limite de mesários registrados na urna atingido | *Limite de mesários registrados atingido* | Muitas pessoas registradas como mesário na urna |
| 42 | Tentativa de encerrar a votação antes do horário | *Encerramento só pode ser solicitado após as …* | Tentativa de fechar a seção com a votação em curso |
| 43 | Encerramento com título de quem não é mesário registrado | O título digitado para encerrar não é de mesário registrado na seção | Quem encerrou não está registrado na urna. Serve de contexto. **Previsto no procedimento:** a urna registra o título digitado no encerramento sem conferi-lo contra os mesários registrados, e o encerramento sem registro de mesários é um fluxo previsto. |
| 44 | Boletim de Urna reimpresso | *Mesário indicou reimprimir Boletim de Urna* | Problema na impressão do resultado **Previsto no procedimento:** depois da impressão, a urna pergunta ao mesário se o BU saiu legível e permite reimprimir. |

**Comparação entre turnos**

Notebook `tse-cmp-turnos`. O eleitorado da seção é o mesmo, quase sempre o local e a urna também, e em geral a equipe de mesários.

| # | Suspeita | Critério | Por que importa |
|---:|---|---|---|
| 45 | Comparecimento sobe do 1º para o 2º turno, fora do padrão | Variação 2T − 1T com z > Z | O eleitorado é o mesmo; um salto isolado numa seção não tem explicação natural |
| 46 | Biometria cai do 1º para o 2º turno, fora do padrão | Queda da proporção biométrica com z < −Z, já descontada a variação da zona | Mesmos eleitores, mesmo cadastro: a queda vem do leitor ou de liberações manuais forçadas |
| 47 | Liberações por mesário sobem do 1º para o 2º turno, fora do padrão | Variação com z > Z | Mais votos dependendo só do mesário no 2º turno |
| 48 | Mais eleitores após o fim da votação no 2º turno que no 1º | Proporção de eleitores depois do encerramento da própria seção (17h, ou 19h nas postergadas): z > Z e mais de 3 pontos percentuais | No 2º turno a cédula é curta, então a fila deveria diminuir. A seção postergada não é sinalizada só por ter votado até as 19h |
| 49 | Tempo por cargo cai do 1º para o 2º turno, fora do padrão | Razão 2T/1T com z < −Z | Votos mais rápidos que o esperado para a mesma seção |
| 50 | Abertura > 45 min atrasada só no 2º turno | Atraso > 45 min no 2º turno | Mudança de procedimento ou de urna entre os turnos |
| 51 | Equipe de mesários toda nova ou urna trocada entre os turnos | Sobreposição dos títulos de mesário (Jaccard) e troca de urna entre os turnos. Na resposta percentual: equipe toda nova (Jaccard 0) ou nenhuma urna em comum | Separa o que segue a equipe do que segue o equipamento: um leitor que falhou e não foi trocado, por exemplo **Previsto no procedimento:** a troca de urna (contingência). |

**Indicadores derivados, fora da numeração.** Dois indicadores somam os outros sinais e por isso não são critérios. A *persistência* marca a seção com o mesmo sinal de procedimento nos dois turnos (inclui zerésima, voto não registrado, reinício, tentativa de encerramento e encerramento por não mesário), comparada ao esperado se os turnos fossem independentes (*lift*): repetido, o sinal aponta para a equipe ou para a urna. O *painel de prioridade de conferência* soma os sinais (1º turno + 2º turno + 2 × persistentes + variações) e marca a pontuação ≥ 3; ordena as seções para verificação na ata e testa, por local, se os sinais se concentram (teste binomial). Ficam em `entre_turnos.persistencia`, `entre_turnos.painel` e `entre_turnos.qualquer`, no `resumo_{UF}.json`. Os dois não contam o fuso (#8), a operação e o perfil (#17–#19, #24) nem a rotina de mesa ou energia (#36, #37, #39–#44). Cada um continua calculado e com a própria persistência (`tse_criterios.CONTEXTO`).

**Boletim de Urna × log**

Função `tse_criterios.bu`. O BU é o resultado que a urna imprime e transmite, e o log registra cada eleitor. Na mesma seção, os dois precisam fechar.
- #52–#57 são de integridade e devem dar zero.
- #58 é de perfil.

| # | Suspeita | Critério | Por que importa |
|---:|---|---|---|
| 52 | BU: comparecimento fora do intervalo dado pelo log | O comparecimento do BU na eleição geral fica fora do intervalo do log: de quem votou (voto computado ou parcial) até esse número mais os habilitados sem fim de voto | Haveria votos no resultado sem eleitor no log, ou eleitor no log sem voto no resultado |
| 53 | BU: habilitações por tipo diferem do log em > 2 | Diferença > 2 eleitores em algum tipo de habilitação: biométrica, manual após falha da digital ou sem biometria | Confere a base dos critérios #2, #18, #19 e #28 com o número oficial da urna |
| 54 | BU: emitido por urna diferente da do log | O nº interno da urna no BU não é o da última urna do log da seção | O resultado viria de outra urna que não a do log |
| 55 | BU: horários fora da janela de votação do log | Qualquer um destes:<br>BU emitido antes do último voto do log;<br>abertura do BU depois do 1º eleitor, sem que o log mostre a urna pronta antes dele;<br>encerramento do BU antes do último voto | O resultado não cobriria a votação inteira |
| 56 | BU: os totais do próprio BU não fecham | Qualquer um destes:<br>soma dos votos de um cargo ≠ comparecimento × votos por eleitor (2 no Senado em 2026);<br>habilitações por tipo ≠ total;<br>comparecimento ≠ habilitados;<br>comparecimento > aptos.<br>Uma eleição local no mesmo BU é conferida à parte | O próprio BU não fecha |
| 57 | BU: seção sem BU ou sem log, ou aptos ≠ cadastro | Seção com log e sem BU, ou com BU e sem log. Também: aptos do BU diferentes do cadastro de locais do TSE | Falta um resultado, ou o eleitorado difere do publicado |
| 58 | BU: votos distribuídos de outro modo que nas seções do mesmo local | Os votos da seção para Presidente ou Governador se distribuem de forma diferente das outras seções do mesmo local. Precisa das duas condições:<br>qui-quadrado com p < 1% / nº de seções (Bonferroni);<br>diferença > 15 pontos percentuais (distância de variação total).<br>Opções comparadas: os votáveis com ≥ 5% dos votos da UF, "outros" e brancos + nulos | Seções do mesmo prédio têm eleitorado parecido. Uma diferença que se repete nos dois turnos é perfil (aldeia, assentamento). Uma que aparece num turno só pede a ata |

**Resposta percentual por critério**

O `tse_resumo.py` grava, para cada critério, o nº de seções sinalizadas e a fração do total:
- #1–#44 e #52–#58 ficam em `criterios`, no `resumo_{UF}.json`;
- #45–#51 ficam em `entre_turnos.criterios`, junto com o 2º turno; a persistência e o painel, em `entre_turnos.persistencia` e `entre_turnos.painel`.

O `extras/tse_tabela_criterios.py` junta tudo em `results/figs/criterios.md`. As definições de #12–#28 seguem as dos notebooks.

Dois números pedem cuidado na leitura:
- **#25** marca, por construção, o 1% das seções com mais eleitores pós-17h. A fração de seções com algum eleitor pós-17h fica em `criterios_info.pos17_any`.
- A **persistência** conta as seções com o mesmo sinal de procedimento nos dois turnos. O *lift* global fica em `entre_turnos.qualquer`.
