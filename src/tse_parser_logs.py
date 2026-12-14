"""
Parser dos logs de urna (logd.dat) dos ZIPs oficiais do TSE baixados por tse_dw_zips.py
(data/logs/zips/arqurna_2026_{1|2}t_{UF}_log.zip: um "-log.jez" por seção).

Formato (docs/log-do-ecossistema.md):
    [DD/MM/AAAA HH:MM:SS]\t[severidade]\t[UEUEUEUE]\t[aplicativo]\t[mensagem]\t[autenticador]

Para cada seção gera:
  * eleitores  — uma linha por "Eleitor foi habilitado" (habilitação + votação)
  * seção      — resumo (pronta, encerramento, justificativas, ...)
  * mesários   — eventos com título de mesário (registro, habilitação de eleitor, ...)

Logs arquivados por contingência / sobreposição de carga ([UE][data][hora]-[seq].jez dentro
do pacote) são lidos antes do logd.dat corrente, na ordem de arquivamento. A ordem de
gravação é preservada (o relógio pode voltar entre linhas).

Uso (da raiz do projeto):
    import src.tse_parser_logs as tse_parser_logs
    voters, sections, mesarios = tse_parser_logs.load(tse_parser_logs.zip_log('DF', 1))
    log = tse_parser_logs.read_section_log(tse_parser_logs.zip_log('DF', 1), '0010', '0115')
"""
from __future__ import annotations

import io
import os
import re
import zipfile
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

import pandas as pd

ENC = 'latin-1'
VERSION = 6   # muda -> cache refeito (6: eventos de procedimento da seção: zerésima, reinício, erros, encerramento)

# pastas do projeto (relativas à raiz, independentes do diretório de execução)
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
ZIPS = DATA / 'logs' / 'zips'
CACHE = DATA / 'logs' / 'cache'
LOCATIONS = DATA / 'eleitorado_local_votacao_2026'
RESULTS = ROOT / 'results'


def zip_log(uf: str, turno: int) -> Path:
    """ZIP oficial de logs de uma UF e turno (baixado por tse_dw_zips.py)."""
    return ZIPS / f'arqurna_2026_{turno}t_{uf.upper()}_log.zip'

VOTER_COLS = [
    'zona', 'secao', 'ix', 'arq', 'urna', 'data',
    't_ident',           # 1º "Identificador do eleitor digitado pelo mesário"
    't_manual',          # "Solicitação de dado pessoal do eleitor para habilitação manual"
    't_mes_req',         # "Solicita digital do mesário"
    't_hab',             # "Eleitor foi habilitado"
    't_end',             # "O voto do eleitor foi computado" / "Eleitor foi suspenso e não confirmou..."
    'desfecho',          # computado | parcial | suspenso | aberto
    'tipo_hab',          # texto entre [] de "Tipo de habilitação do eleitor [...]"
    'manual_req',        # pediu dado pessoal p/ habilitação manual
    'mesario_hab',       # habilitação autorizada por digital de mesário
    'mesario_id',        # título do mesário em "Mesário # habilitou o eleitor"
    'mesario_fonte',     # biometria do mesário encontrada em: 'coletados' | 'eleitores' | 'pos_registro'
    'n_mes_falha',       # "Biometria coletada não é do mesário #"
    'ano_nasc',          # "Ano de nascimento digitado é igual ao do cadastro"
    'n_digital',         # nº de "Solicita digital. Tentativa"
    'n_ident',           # nº de identificadores digitados até habilitar
    'n_conf',            # nº de "Voto confirmado para [...]"
    'conf_cargos',       # cargos confirmados, em ordem, separados por '|'
    'n_corrigiu',        # "Eleitor corrigiu na tela de confirmação de candidato"
    'n_tecla',           # "Tecla indevida pressionada"
    'inativo',           # "Eleitor sem atividade por 45 segundos"
]
MAX_CONF = 6             # cédula mais longa (eleições gerais); dt1..dt6 = s de t_hab até a k-ésima confirmação
DT_COLS = [f'dt{k}' for k in range(1, MAX_CONF + 1)]
VOTER_COLS += DT_COLS
MES_COLS = ['zona', 'secao', 't', 'mesario_id', 'evento']
T_COLS = ('t_ident', 't_manual', 't_mes_req', 't_hab', 't_end')
# colunas de texto lidas como dicionário (strings repetidas compartilhadas na memória)
STR_COLS = ('sec', 'zona', 'secao', 'municipio', 'urna', 'data', 'desfecho', 'tipo_hab', 'mesario_id',
            'mesario_fonte', 'conf_cargos', 'evento', 'urnas', 'erro', 'dia')


def _epoch(ts: str, _cache={}) -> int:
    """'DD/MM/AAAA HH:MM:SS' -> segundos 'naive' (pd.to_datetime(unit='s') devolve o horário da urna)."""
    d = ts[:10]
    base = _cache.get(d)
    if base is None:
        base = _cache[d] = (datetime.strptime(d, '%d/%m/%Y').toordinal() - 719163) * 86400
    return base + int(ts[11:13]) * 3600 + int(ts[14:16]) * 60 + int(ts[17:19])


def _log_texts(conteudo: bytes, depth: int = 0) -> list[str]:
    """logd.dat de logs arquivados (.jez internos, em ordem) + logd.dat corrente."""
    out = []
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        names = z.namelist()
        for n in sorted(x for x in names if x.lower().endswith('.jez')):
            if depth < 3:
                try:
                    out += _log_texts(z.read(n), depth + 1)
                except zipfile.BadZipFile:
                    pass
        for n in names:
            if n.endswith('logd.dat'):
                out.append(z.read(n).decode(ENC, errors='replace'))
    return out


# "data hora\tnível\turna\tVOTA\t...": campos delimitados, sem retrocesso do regex
_PRE = r'^(\d\d/\d\d/\d{4}) [^\t\n]*\t[^\t\n]*\t[^\t\n]*\tVOTA\t'
_RE_HAB = re.compile(_PRE + 'Eleitor foi habilitado\t', re.M)
_RE_PRONTA = re.compile(_PRE + 'Urna pronta', re.M)


def _new_pend(t=None, nid=0):
    return dict(t_ident=t, t_manual=None, t_mes_req=None, tipo=None, manual=False, mes=False,
                mes_id=None, mes_fonte=None, mes_falha=0, ano=False, ndig=0, nid=nid)


def _second_word(m):
    p = m.split(' ', 2)
    return p[1] if len(p) > 1 else None


def parse_section(zona: str, secao: str, conteudo: bytes, municipio: str | None = None):
    voters, mes = [], []
    sec = dict(zona=zona, secao=secao, municipio=municipio, n_arq=0, urnas='', t_pronta=None, t_encerr=None,
               n_justif=0, n_ja_votou=0, n_impedido=0, n_suspensa=0, n_dup=0, erro=None, dia=None, n_dias=0,
               # procedimento da seção, no dia da eleição (ver PROC_COLS)
               t_zer=None, n_zer=0, n_zer_impr=0, n_zer_indag=0, teclado_ok=0, teclado_nao=0, n_reinicio=0, n_deslig=0,
               n_bateria=0, n_erro=0, n_erro_voto=0, n_encerr_tent=0, n_encerr_cancel=0, n_susp_invalida=0,
               n_bu_reimpr=0, lim_mes=0)
    try:
        texts = _log_texts(conteudo)
    except Exception as e:  # pacote corrompido
        sec['erro'] = repr(e)
        return voters, sec, mes
    sec['n_arq'] = len(texts)
    # o log da urna é cumulativo: no 2º turno ele traz também o dia do 1º turno (e eventuais testes).
    # Só o último dia com eleitor habilitado é lido, para eleitores, mesários e totais da seção.
    dias = ({d for t in texts for d in _RE_HAB.findall(t)}
            or {d for t in texts for d in _RE_PRONTA.findall(t)})
    dia =max(dias, key=lambda d: (d[6:], d[3:5], d[:2])) if dias else None
    sec['dia'], sec['n_dias'] = dia, len(dias)
    urnas = []
    ix = 0
    vistos = set()   # autenticadores já lidos: logs arquivados (ex.: cópias MI/ME) repetem as mesmas linhas
    dedup = len(texts) > 1

    def emit(cur, t_end, desfecho):
        nonlocal ix
        dt = (cur['dt'] + [None] * MAX_CONF)[:MAX_CONF]
        voters.append((
            zona, secao, ix, cur['arq'], cur['urna'], cur['data'],
            cur['t_ident'], cur['t_manual'], cur['t_mes_req'], cur['t_hab'], t_end, desfecho,
            cur['tipo'], cur['manual'], cur['mes'], cur['mes_id'], cur['mes_fonte'], cur['mes_falha'],
            cur['ano'], cur['ndig'], cur['nid'], len(cur['dt']), '|'.join(cur['cargos']),
            cur['corr'], cur['tecla'], cur['inat'], *dt))
        ix += 1

    for arq, txt in enumerate(texts):
        pend = None   # habilitação em andamento
        cur = None    # eleitor habilitado, votando
        if dia:   # pula de uma vez os dias anteriores (no 2º turno, ~metade do texto)
            if not txt.startswith(dia):
                k = txt.find('\n' + dia)
                txt = txt[k + 1:] if k >= 0 else ''
        for line in txt.splitlines():
            if '\tVOTA\t' not in line or (dia and not line.startswith(dia)):
                continue
            p = line.split('\t')
            if len(p) < 6 or p[3] != 'VOTA':   # formato completo: data, nível, urna, aplicativo, mensagem, autenticador
                continue
            if dedup:
                if p[5] in vistos:
                    sec['n_dup'] += 1
                    continue
                vistos.add(p[5])
            ts, urna, m = p[0], p[2], p[4]
            if p[1] == 'ERRO':
                sec['n_erro'] += 1
            votando = sec['t_pronta'] is not None and sec['t_encerr'] is None
            if urna not in urnas:
                urnas.append(urna)
            c = m[:12]
            if c == 'Identificado':
                if m.startswith('Identificador do eleitor digitado pelo mes'):
                    if pend is None:
                        pend = _new_pend(_epoch(ts), 1)
                    else:
                        pend['nid'] += 1
            elif c == 'Solicita dig':
                if pend is not None:
                    if m.startswith('Solicita digital. Tentativa'):
                        pend['ndig'] += 1
                    elif m.startswith('Solicita digital do mes') and pend['t_mes_req'] is None:
                        pend['t_mes_req'] = _epoch(ts)
            elif c == 'Tipo de habi':
                if pend is not None:
                    i = m.find('[')
                    pend['tipo'] = m[i + 1:m.find(']', i)] if i >= 0 else m
            elif c.startswith('Solicita'):
                if pend is not None and 'habilita' in m and 'manual' in m:
                    pend['manual'] = True
                    if pend['t_manual'] is None:
                        pend['t_manual'] = _epoch(ts)
            elif c.startswith('Mes'):
                mid = _second_word(m)
                if m.endswith('habilitou o eleitor'):
                    if pend is not None:
                        pend['mes'] = True
                        pend['mes_id'] = mid
                    mes.append((zona, secao, _epoch(ts), mid, 'habilitou'))
                elif m.endswith(' registrado'):
                    mes.append((zona, secao, _epoch(ts), mid,
                                'ja_registrado' if m.endswith('j\xe1 registrado') else 'registrado'))
                elif m.endswith('eleitor da se\xe7\xe3o'):
                    mes.append((zona, secao, _epoch(ts), mid,
                                'nao_eleitor_secao' if ' n\xe3o ' in m else 'eleitor_secao'))
                elif 'rein\xedcio da vota' in m:            # "Mesário confirmou o reinício da votação"
                    sec['n_reinicio'] += m.startswith('Mes\xe1rio confirmou')
                elif 'reimprimir Boletim' in m:
                    sec['n_bu_reimpr'] += 1
                elif 'imprimir a zer' in m:                 # "Mesário indagado se quer imprimir a zerésima"
                    sec['n_zer_indag'] += 1
            elif c == 'Biometria do':
                # "Biometria do mesário # encontrada nos arquivos coletados (#)" / "... encontrada em eleitores"
                if pend is not None:
                    pend['mes_fonte'] = 'coletados' if 'coletados' in m else 'eleitores' if 'eleitores' in m else m
            elif c == 'Biometria co':
                # "Biometria coletada não é do mesário #"
                if pend is not None and 'mes' in m:
                    pend['mes_falha'] += 1
            elif c == 'Digital cole':
                # "Digital coletada bate com uma digital gravada após o registro inicial de mesário"
                if pend is not None and 'registro inicial de mes' in m:
                    pend['mes'] = True
                    pend['mes_fonte'] = 'pos_registro'
            elif c == 'Ano de nasci':
                if pend is not None and ' igual ' in m:
                    pend['ano'] = True
            elif c == 'Eleitor foi ':
                if m == 'Eleitor foi habilitado':
                    if cur is not None:   # anterior sem desfecho
                        emit(cur, None, 'aberto')
                    cur = dict(arq=arq, urna=urna, data=ts[:10], t_hab=_epoch(ts), cargos=[], dt=[],
                               corr=0, tecla=0, inat=False, parcial=False, **(pend or _new_pend()))
                    pend = None
                elif m.startswith('Eleitor foi suspenso e n'):
                    if cur is not None:
                        emit(cur, _epoch(ts), 'suspenso')
                        cur = None
            elif c == 'Voto confirm':
                if cur is not None:
                    i = m.find('[')
                    cur['cargos'].append(m[i + 1:m.find(']', i)] if i >= 0 else m)
                    cur['dt'].append(_epoch(ts) - cur['t_hab'])
            elif c == 'Tecla indevi':
                if cur is not None:
                    cur['tecla'] += 1
            elif c == 'Eleitor corr':
                if cur is not None:
                    cur['corr'] += 1
            elif c == 'Eleitor sem ':
                if cur is not None:
                    cur['inat'] = True
            elif c == 'Eleitor voto':
                if cur is not None:
                    cur['parcial'] = True
            elif c == 'O voto do el':
                if cur is not None:
                    emit(cur, _epoch(ts), 'parcial' if cur['parcial'] else 'computado')
                    cur = None
            elif c.startswith('Habilita'):
                if 'cancelada' in m:
                    pend = None
            elif c == 'O eleitor id':     # já votou
                sec['n_ja_votou'] += 1
                pend = None
            elif c == 'Eleitor impe':
                sec['n_impedido'] += 1
                pend = None
            elif c == 'Justificativ':
                if m == 'Justificativa recebida':
                    sec['n_justif'] += 1
                pend = None
            elif c == 'Urna pronta ':
                if sec['t_pronta'] is None:
                    sec['t_pronta'] = _epoch(ts)
            elif c == 'Inicio do En':
                sec['t_encerr'] = _epoch(ts)
            elif m == 'Vota\xe7\xe3o suspensa':
                sec['n_suspensa'] += 1
            # ---- procedimento da seção
            elif c == 'Gerando rela':
                if m.startswith('Gerando relat\xf3rio [ZER\xc9SIMA] [IN'):
                    sec['n_zer'] += 1
                    if sec['t_zer'] is None:
                        sec['t_zer'] = _epoch(ts)
            elif c == 'Imprimindo r':
                if m.startswith('Imprimindo relat\xf3rio [ZER\xc9SIMA]'):
                    sec['n_zer_impr'] += 1
            elif c == 'Teste de Tec':
                sec['teclado_nao'] += 1                     # "Teste de Teclado do TE não executado"
            elif c == 'Fim do teste':
                sec['teclado_ok'] += 'Sucesso' in m
            elif c == 'Urna operand':
                if votando and 'bateria' in m:             # "Urna operando na bateria interna/externa"
                    sec['n_bateria'] += 1
            elif c == 'Desligando a':
                if votando:
                    sec['n_deslig'] += 1
            elif c == 'Erro inesper':                        # "Erro inesperado durante a votação | O voto do eleitor NÃO foi registrado"
                sec['n_erro_voto'] += 1
            elif c == 'Encerramento':                        # "Encerramento só pode ser solicitado após as hh:mm:ss horas"
                sec['n_encerr_tent'] += 1
            elif c == 'Procedimento' or c == 'Operador can':
                if 'encerramento' in m and ('abortado' in m or 'cancelou' in m):
                    sec['n_encerr_cancel'] += 1
            elif c.startswith('T\xedtulo '):
                if m.startswith('T\xedtulo digitado para encerramento'):
                    mes.append((zona, secao, _epoch(ts), m.rsplit(' ', 1)[-1], 'encerrou'))
                elif 'inv\xe1lido para suspender' in m:
                    sec['n_susp_invalida'] += 1
            elif c == 'Limite de me':
                sec['lim_mes'] = 1
        if cur is not None:
            emit(cur, None, 'aberto')
    sec['urnas'] = ','.join(urnas)
    return voters, sec, mes


# ---- ZIP oficial do TSE (arqurnatot / tse_dw_zips.py): um "-log.jez" por seção
#      nome: o{pleito:5}{uf:2}{municipio:5}{zona:4}{secao:4}-log.jez
_ZIP_NOME = re.compile(r'^[a-z](\d{5})([a-z]{2})(\d{5})(\d{4})(\d{4})-log\.jez$', re.I)


def _zip_members(path):
    """[(nome, zona, secao, municipio)] dos -log.jez do ZIP, na ordem do índice."""
    out = []
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            m = _ZIP_NOME.match(Path(n).name)
            if m:
                out.append((n, m.group(4), m.group(5), m.group(3)))
    return out


def zip_tipo(uf: str, turno: int, tipo: str) -> Path:
    """ZIP oficial de um tipo de arquivo ('log', 'bu', 'rdv') de uma UF e turno, em data/logs/zips/."""
    return ZIPS / f'arqurna_2026_{turno}t_{uf.upper()}_{tipo}.zip'


def em_ordem_fisica(z: zipfile.ZipFile, path) -> list:
    """_zip_members na ordem física do arquivo, para ler o ZIP sequencialmente."""
    return sorted(_zip_members(path), key=lambda r: z.getinfo(r[0]).header_offset)


def mapear(ex, fn, tarefas, limite: int):
    """fn(tarefa) no executor ex, com no máximo `limite` pendentes; devolve os resultados conforme ficam prontos.
    `tarefas` é consumido aos poucos, então pode ler do disco sob demanda."""
    from concurrent.futures import FIRST_COMPLETED, wait
    pend = set()
    for t in tarefas:
        pend.add(ex.submit(fn, t))
        while len(pend) >= limite:
            prontos, pend = wait(pend, return_when=FIRST_COMPLETED)
            yield from (f.result() for f in prontos)
    yield from (f.result() for f in pend)


def _frames(voters, secs, mes):
    vdf = pd.DataFrame(voters, columns=VOTER_COLS)
    for c in T_COLS:
        vdf[c] = pd.to_datetime(vdf[c], unit='s')
    for c in DT_COLS:
        vdf[c] = pd.to_numeric(vdf[c]).astype('float32')
    for c in ('ix', 'arq', 'n_mes_falha', 'n_digital', 'n_ident', 'n_conf', 'n_corrigiu', 'n_tecla'):
        vdf[c] = vdf[c].astype('int32')
    vdf.insert(0, 'sec', vdf.zona + '-' + vdf.secao)
    sdf = pd.DataFrame(secs)
    for c in ('t_pronta', 't_encerr', 't_zer'):
        sdf[c] = pd.to_datetime(sdf[c], unit='s')
    sdf.insert(0, 'sec', sdf.zona + '-' + sdf.secao)
    mdf = pd.DataFrame(mes, columns=MES_COLS)
    mdf['t'] = pd.to_datetime(mdf['t'], unit='s')
    mdf.insert(0, 'sec', mdf.zona + '-' + mdf.secao)
    for df in (vdf, sdf, mdf):   # tipo texto explícito: uma parte sem nenhum valor não pode virar coluna "null"
        for c in STR_COLS:
            if c in df:
                df[c] = df[c].astype('string')
    return vdf, sdf, mdf


def _work(args):
    """Processa um lote de seções (bytes já lidos) e grava parte-NNNNN.parquet em cada subpasta de `out`."""
    itens, out, k = args
    voters, secs, mes = [], [], []
    for zona, secao, mun, conteudo in itens:
        v, s, m = parse_section(zona, secao, conteudo, mun)
        voters += v
        secs.append(s)
        mes += m
    for name, df in zip(KINDS, _frames(voters, secs, mes)):
        df.to_parquet(Path(out) / name / f'parte-{k:05d}.parquet', index=False)
    return len(voters), len(secs), len(mes)


KINDS = ('voters', 'sections', 'mesarios')


def parse_zip(path, out, workers=None, chunk=100):
    """Lê um ZIP oficial de logs (tse_dw_zips.py) em paralelo, gravando partes parquet em `out`.

    Um único leitor (este processo) lê os arquivos na ordem física do ZIP, sequencialmente, e entrega
    os bytes aos processos de parse. Com 16 processos lendo regiões diferentes de um ZIP de vários GB,
    um HD mecânico passa o tempo trocando de posição (o parse ficava 5–20× mais lento).
    """
    from concurrent.futures import FIRST_COMPLETED, wait
    path, out = Path(path), Path(out)
    mem = _zip_members(path)
    if not mem:
        raise ValueError(f'nenhum "-log.jez" em {path}')
    for name in KINDS:
        (out / name).mkdir(parents=True, exist_ok=True)
    workers = workers or os.cpu_count()
    n_lotes = (len(mem) + chunk - 1) // chunk
    tot, feitos, pend = [0, 0, 0], 0, set()

    def colher(bloquear):
        nonlocal tot, feitos, pend
        prontos, pend = wait(pend, return_when=FIRST_COMPLETED) if bloquear else ({f for f in pend if f.done()}, pend)
        pend = pend - prontos
        for f in prontos:
            tot = [a + b for a, b in zip(tot, f.result())]
            feitos += 1
            if feitos % 50 == 0 or feitos == n_lotes:
                print(f'\r{feitos}/{n_lotes} lotes — {tot[1]:,} seções, {tot[0]:,} eleitores', end='', flush=True)

    with zipfile.ZipFile(path) as z, ProcessPoolExecutor(workers) as ex:
        info = {i.filename: i for i in z.infolist()}
        mem.sort(key=lambda r: info[r[0]].header_offset)            # ordem física no disco
        for k, s in enumerate(range(0, len(mem), chunk)):
            itens = [(zona, secao, mun, z.read(nome)) for nome, zona, secao, mun in mem[s:s + chunk]]
            pend.add(ex.submit(_work, (itens, str(out), k)))
            colher(False)
            while len(pend) >= 2 * workers:                         # limita lotes em memória
                colher(True)
        while pend:
            colher(True)
    print()
    return tot


def _read_parts(d: Path) -> pd.DataFrame:
    """Lê as partes parquet; textos repetidos viram objetos compartilhados (8 bytes/linha)."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    pa.set_memory_pool(pa.system_memory_pool())   # mimalloc retém a memória já liberada (RSS 2× maior após a leitura)
    names = pq.read_schema(next(d.glob('*.parquet'))).names
    df = pq.read_table(d, read_dictionary=[c for c in STR_COLS if c in names]).to_pandas()
    for c in df.columns:
        if isinstance(df[c].dtype, pd.CategoricalDtype):
            df[c] = df[c].astype(object)
    return df


def read_section_log(path, zona: str, secao: str) -> pd.DataFrame:
    """Log bruto (todas as linhas, todos os aplicativos) de uma seção, como DataFrame.

    Colunas: arq (0.. = arquivados primeiro, último = logd.dat corrente), linha, data_hora,
    nivel, urna, aplicacao, mensagem, hash. Ordem de gravação preservada.
    """
    hit = [n for n, z, s, _ in _zip_members(path) if z == zona and s == secao]
    if not hit:
        raise KeyError(f'seção {zona}-{secao} não encontrada em {path}')
    with zipfile.ZipFile(path) as zf:
        conteudo = zf.read(hit[0])
    rows = []
    for arq, txt in enumerate(_log_texts(conteudo)):
        for k, line in enumerate(txt.splitlines()):
            p = line.split('\t')
            if len(p) >= 6:
                rows.append((arq, k, p[0], p[1], p[2], p[3], p[4], p[5]))
    df = pd.DataFrame(rows, columns=['arq', 'linha', 'data_hora', 'nivel', 'urna', 'aplicacao', 'mensagem', 'hash'])
    df['data_hora'] = pd.to_datetime(df.data_hora, format='%d/%m/%Y %H:%M:%S', errors='coerce')
    return df


def load(path, cache_dir=CACHE, workers=None, refresh=False):
    """(eleitores, seções, eventos de mesário) de um ZIP oficial de logs, com cache em parquet.

    Cache: {cache_dir}/{zip}_v{VERSION}/{voters,sections,mesarios}/parte-*.parquet. Refeito se o ZIP
    for mais novo, se a versão do parser mudar ou se a execução anterior não terminou.
    """
    import shutil
    path = Path(path)
    out = Path(cache_dir) / f'{path.stem}_v{VERSION}'      # partes parquet + marcador _ok
    ok = out / '_ok'
    if refresh or not ok.exists() or ok.stat().st_mtime < path.stat().st_mtime:
        if out.exists():
            shutil.rmtree(out)                              # cache incompleto ou desatualizado
        parse_zip(path, out, workers)
        ok.touch()
    return tuple(_read_parts(out / k) for k in KINDS)


# ---- helpers de análise, usados pelos notebooks (build_tse_log_nb.py / build_tse_cmp_nb.py)
HAB_CATS = ['Biométrica', 'Manual – falha biométrica', 'Manual – sem biometria']
Z_FLAG = 3.5            # limiar de z robusto dos sinais por seção (era 4)
FAST_CARGO = 3.0        # s por cargo: voto "rápido demais" (18 s na cédula de 6 cargos; era 2,5)
H_FIM, H_FIM_POST = 17, 19          # fim da votação (Brasília); no 2º turno parte das seções foi postergada até 19h
POST_MIN = 15           # seção postergada: "Inicio do Encerramento" a ≤ 15 min das 19h, ou depois


def hora_abertura(sec: pd.DataFrame, h_abre: int) -> pd.Series:
    """Hora local em que a votação abre (8h de Brasília) em cada seção: a moda da hora de "Urna pronta" no município.
    A UF não basta: o oeste do AM está uma hora atrás de Manaus, e Fernando de Noronha, uma à frente do Recife.
    Sem a coluna 'municipio' ou sem "Urna pronta" no município, vale h_abre (moda da UF)."""
    if 'municipio' not in sec:
        return pd.Series(h_abre, index=sec.index)
    h = sec.t_pronta.dt.hour.groupby(sec.municipio.astype(str)).transform(
        lambda x: x.mode().iloc[0] if x.notna().any() else h_abre)
    return h.fillna(h_abre).astype(int)


def horarios(sec: pd.DataFrame, d0, h_abre: int, turno: int):
    """Horários de fim da votação, em hora local: (T17, T19, postergada, fim), todos Series com o índice de sec.

    postergada (Series bool, índice de sec): só no 2º turno, encerramento iniciado a partir de 18h45 locais.
    O log não registra a postergação; a seção que encerra perto das 19h é tratada como postergada.
    fim (Series de datas): 19h nas postergadas, 17h nas demais."""
    off = pd.to_timedelta(hora_abertura(sec, h_abre) - 8, unit='h')   # urnas em hora local; a votação segue Brasília
    t17 = d0 + pd.Timedelta(hours=H_FIM) + off
    t19 = d0 + pd.Timedelta(hours=H_FIM_POST) + off
    post = (sec.t_encerr >= t19 - pd.Timedelta(minutes=POST_MIN)) if turno == 2 else pd.Series(False, index=sec.index)
    post = post.fillna(False).astype(bool)
    fim = t17.where(~post, t19)
    return t17, t19, post, fim


def hab_cat(v: pd.DataFrame):
    """Categoria de habilitação de cada eleitor (array de texto; 'Outro' fora das três)."""
    import numpy as np
    return np.select([v.tipo_hab.str.contains('biom', na=False),
                      (v.manual_req | v.mesario_hab) & (v.n_digital > 0),
                      v.ano_nasc | (v.n_digital == 0)], HAB_CATS, 'Outro')


# verificações de procedimento da seção (parser VERSION ≥ 6). grave = deve ser explicado pela ata da seção
PROC_GRAVE = ['zer_ausente', 'zer_repetida', 'zer_apos_voto', 'zer_nao_impressa', 'erro_voto']
PROC_OUTROS = ['zer_apos_abertura', 'teclado_nao', 'sem_mesario_antes', 'reinicio', 'erros', 'bateria',
               'susp_invalida', 'lim_mesarios', 'encerr_tentativa', 'encerr_nao_mesario', 'bu_reimpresso']
PROC_N = {c: 29 + i for i, c in enumerate(PROC_GRAVE + PROC_OUTROS)}   # nº da suspeita em docs/criterios.md (#29–#44)


def procedimento(sec: pd.DataFrame, mes: pd.DataFrame, v: pd.DataFrame, d0, h_abre: int) -> pd.DataFrame:
    """Verificações de procedimento por seção (DataFrame bool, índice = sec com índice 'zona-secao').

    Abertura: zerésima ausente, repetida, não impressa, emitida depois do 1º eleitor ou depois da abertura (8h Brasília),
    teste de teclado não feito, nenhum mesário registrado antes de "Urna pronta".
    Votação: reinício da votação / urna desligada, erro que impediu o registro de um voto, ≥ 3 erros, ≥ 3 avisos de
    urna na bateria, título inválido para suspender, limite de mesários registrados atingido.
    Encerramento: tentativa antes da hora, título de encerramento que não é de mesário registrado na seção, BU reimpresso."""
    P = pd.DataFrame(index=sec.index)
    if 'n_zer' not in sec:                                   # cache de parser antigo (VERSION < 6)
        return P
    first = v.groupby('sec').t_hab.min().reindex(sec.index)
    abre = d0 + pd.to_timedelta(hora_abertura(sec, h_abre), unit='h')
    reg = mes[mes.evento.isin(['registrado', 'ja_registrado'])]
    antes = reg[reg.t < reg.sec.map(sec.t_pronta)].groupby('sec').size().reindex(sec.index, fill_value=0)
    # o registro grava o título com 12 dígitos; o título digitado no encerramento vem muitas vezes sem os zeros à esquerda
    sem_zeros = lambda s: s.astype(str).str.lstrip('0')
    regset = set(zip(reg.sec, sem_zeros(reg.mesario_id)))
    enc = mes[mes.evento == 'encerrou']
    enc_nao = enc[[k not in regset for k in zip(enc.sec, sem_zeros(enc.mesario_id))]].groupby('sec').size().reindex(sec.index, fill_value=0)
    P['zer_ausente'] = sec.n_zer == 0
    P['zer_repetida'] = sec.n_zer > 1
    P['zer_apos_voto'] = (sec.t_zer > first).fillna(False)
    P['zer_nao_impressa'] = (sec.n_zer > 0) & (sec.n_zer_impr == 0)
    P['erro_voto'] = sec.n_erro_voto > 0
    P['zer_apos_abertura'] = (sec.t_zer > abre).fillna(False)
    P['teclado_nao'] = (sec.teclado_nao > 0) & (sec.teclado_ok == 0)
    P['sem_mesario_antes'] = antes == 0
    P['reinicio'] = (sec.n_reinicio + sec.n_deslig) > 0
    P['erros'] = sec.n_erro >= 3
    P['bateria'] = sec.n_bateria >= 3
    P['susp_invalida'] = sec.n_susp_invalida > 0
    P['lim_mesarios'] = sec.lim_mes > 0
    P['encerr_tentativa'] = sec.n_encerr_tent > 0
    P['encerr_nao_mesario'] = enc_nao > 0
    P['bu_reimpresso'] = sec.n_bu_reimpr > 0
    return P.astype(bool)


def robust_z(x):
    """z robusto (mediana/MAD). Métricas infladas de zeros (MAD = 0) usam o desvio absoluto médio. Mantém o índice."""
    import numpy as np
    x = pd.Series(x, dtype=float)
    med = x.median(); dev = (x - med).abs()
    s = dev.median() * 1.4826
    if not s > 0:
        s = dev.mean() * 1.2533
    return (x - med) / (s if s > 0 else np.nan)


def load_locais(uf: str, turno: int, pasta=LOCATIONS) -> pd.DataFrame:
    """Cadastro de locais de votação do TSE, uma linha por seção do turno.

    sec, sec_urna (seção agregada -> urna da principal), agregada, aptos, local_id, lat, lon + colunas originais.
    aptos = QT_ELEITOR_ELEICAO_FEDERAL: inclui eleitores em trânsito (com QT_ELEITOR_SECAO, seções que recebem
    voto em trânsito passam de 100% de comparecimento).
    """
    import numpy as np
    loc = pd.read_csv(Path(pasta) / f'eleitorado_local_votacao_2026_{uf}.csv', sep=';', encoding='latin-1', dtype=str)
    loc = loc[loc.NR_TURNO == str(turno)].copy()
    z4 = lambda s: s.str.zfill(4)
    loc['sec'] = z4(loc.NR_ZONA) + '-' + z4(loc.NR_SECAO)
    loc['agregada'] = loc.DS_TIPO_SECAO_AGREGADA.str.startswith('Agreg')
    loc['sec_urna'] = np.where(loc.agregada, z4(loc.NR_ZONA) + '-' + z4(loc.NR_SECAO_PRINCIPAL), loc.sec)
    loc['aptos'] = pd.to_numeric(loc.QT_ELEITOR_ELEICAO_FEDERAL)
    loc['local_id'] = loc.CD_MUNICIPIO + '-' + z4(loc.NR_ZONA) + '-' + loc.NR_LOCAL_VOTACAO   # NR_LOCAL_VOTACAO só é único em município + zona
    for c, col, lim in (('lat', 'NR_LATITUDE', 90), ('lon', 'NR_LONGITUDE', 180)):
        x = pd.to_numeric(loc[col].str.replace(',', '.'), errors='coerce')
        loc[c] = x.where((x.abs() <= lim) & (x != 0) & (x != -1))
    return loc


def style():
    """Estilo dos gráficos e de exibição dos notebooks. Devolve (PAL, GREY, HIST)."""
    import matplotlib.pyplot as plt
    from cycler import cycler
    pd.set_option('display.width', 200, 'display.max_columns', 40, 'display.float_format', '{:,.2f}'.format)
    pal = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647']
    plt.rcParams.update({
        'figure.figsize': (11, 4), 'figure.dpi': 100, 'axes.prop_cycle': cycler(color=pal),
        'axes.spines.top': False, 'axes.spines.right': False, 'axes.edgecolor': '#b0b0b0',
        'axes.grid': True, 'grid.color': '#ececec', 'grid.linewidth': 0.6, 'axes.axisbelow': True,
        'text.color': '#191919', 'axes.labelcolor': '#191919', 'xtick.color': '#666666', 'ytick.color': '#666666',
        'axes.titleweight': 'bold', 'axes.titlesize': 11, 'axes.titlelocation': 'left', 'legend.frameon': False,
    })
    return pal, '#9c9c9c', dict(color=pal[0], edgecolor='white', linewidth=0.4)