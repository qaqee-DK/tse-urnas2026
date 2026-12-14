"""#1 e #22: de onde vem a digital sem identificação e como é o ritmo das liberações manuais.

Quando a urna não reconhece a digital de quem libera o eleitor, ela grava "Não encontrou digital coletada em
nenhum dos arquivos, vai salvar a digital em novo arquivo"; nas liberações seguintes com o mesmo dedo aparece
"Digital coletada bate com uma digital gravada após o registro inicial de mesário" (#1). Dois testes:

  captura   toda liberação do #1 tem antes, no log da seção, uma gravação de digital nova?
  ritmo     tentativas de biometria antes de cada liberação, segundos entre o identificador e a habilitação,
            entre o voto anterior e o identificador, e duração do voto, por grupo de liberação

A leitura dos logs crus (só para as gravações) tem cache próprio: {CACHE}/{zip}_liberacoes_v{VERSION}/. O resto
vem do cache do parser e de sinais_{UF}_{T}T.parquet (tse_resumo).

  python -m src.tse_liberacoes RR AC
  python -m src.tse_liberacoes --todas        -> results/liberacoes_brasil_{captura,ritmo}.csv
  python -m src.tse_liberacoes --todas --so-1 -> só as seções do #1 (minutos, sem cache): ..._1_{captura,ritmo}.csv
  python -m src.tse_liberacoes --todas --so-22 -> só o ritmo do #22, sem ler os logs crus: ..._22_ritmo.csv
"""
import argparse
import os
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

import src.tse_parser_logs as tse_parser_logs
from src.tse_integridade import DIAS

VERSION = 1
RESULTS = tse_parser_logs.RESULTS
SEC_COLS = ['sec', 'habilitados', 'gravadas', 'sem_id', 'sem_id_antes_de_gravar', 'sem_captura', 'urnas']
EV_COLS = ['sec', 't_hab', 'tipo']
MAX_S = 900                       # histogramas de 1 s; o último inclui o que passar disso
GRUPOS = ['biometrica', 'mesario_identificado', 'digital_nova', 'sem_id', 'sem_id_secoes_1', 'c22_manual_ultima_hora',
          'c22_manual_antes', 'demais_manual_ultima_hora']
MEDIDAS = ['ident_hab', 'fim_ident', 'voto']


def examinar(sec: str, conteudo: bytes, dia: str):
    """(linha da seção, eventos de digital nova ou sem identificação) de um -log.jez."""
    r = dict.fromkeys(SEC_COLS, 0)
    r['sec'] = sec
    ev, urnas, vistos = [], set(), set()
    try:
        textos = tse_parser_logs._log_texts(conteudo)
    except Exception:
        r['urnas'] = 0
        return r, ev
    for txt in textos:
        sol = cap = 0
        tipo = None
        if not txt.startswith(dia):
            k = txt.find('\n' + dia)
            txt = txt[k + 1:] if k >= 0 else ''
        for linha in txt.split('\n'):
            if '\tVOTA\t' not in linha or not linha.startswith(dia):
                continue
            p = linha.rstrip('\r').split('\t')
            if len(p) < 6 or p[5] in vistos:
                continue
            vistos.add(p[5])
            urnas.add(p[2])
            m = p[4]
            if m.startswith('Identificador do eleitor digitado pelo mes'):
                sol = cap = 0
                tipo = None
            elif m.startswith('Solicita digital. Tentativa'):
                sol += 1
            elif m.startswith('Capturada a digital. Tentativa'):
                cap += 1
            elif m.startswith('N\xe3o encontrou digital coletada'):
                r['gravadas'] += 1
                tipo = 'digital_nova'
            elif m.startswith('Digital coletada bate') and 'registro inicial de mes' in m:
                r['sem_id'] += 1
                r['sem_id_antes_de_gravar'] += r['gravadas'] == 0
                tipo = 'sem_id'
            elif m == 'Eleitor foi habilitado':
                r['habilitados'] += 1
                r['sem_captura'] += bool(sol and not cap)
                if tipo:
                    ev.append((sec, tse_parser_logs._epoch(p[0]), tipo))
                sol = cap = 0
                tipo = None
    r['urnas'] = len(urnas)
    return r, ev


def _lote(args):
    itens, dia = args
    secs, evs = [], []
    for sec, conteudo in itens:
        r, ev = examinar(sec, conteudo, dia)
        secs.append(r)
        evs += ev
    return secs, evs


def ler_logs(uf, turno, alvo=None, chunk=200):
    """(seções, eventos) de uma UF e turno, com cache; um leitor só, na ordem física do ZIP. Com alvo (conjunto de
    seções) e sem cache, lê só elas e não grava cache."""
    path = tse_parser_logs.zip_log(uf, turno)
    out = tse_parser_logs.CACHE / f'{path.stem}_liberacoes_v{VERSION}'
    ok = out / '_ok'
    if not ok.exists() or ok.stat().st_mtime < path.stat().st_mtime:
        secs, evs = [], []
        workers = os.cpu_count()
        with zipfile.ZipFile(path) as z, ProcessPoolExecutor(workers) as ex:
            mem = tse_parser_logs.em_ordem_fisica(z, path)
            if alvo is not None:
                mem = [r for r in mem if f'{r[1]}-{r[2]}' in alvo]
            lotes = (([(f'{zona}-{secao}', z.read(nome)) for nome, zona, secao, _ in mem[i:i + chunk]], DIAS[turno])
                     for i in range(0, len(mem), chunk))
            for s, e in tse_parser_logs.mapear(ex, _lote, lotes, 2 * workers):
                secs.extend(s)
                evs.extend(e)
        E = pd.DataFrame(evs, columns=EV_COLS)
        E['t_hab'] = pd.to_datetime(E.t_hab, unit='s')
        if alvo is not None:
            return pd.DataFrame(secs, columns=SEC_COLS), E
        out.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(secs, columns=SEC_COLS).to_parquet(out / 'secoes.parquet', index=False)
        E.to_parquet(out / 'eventos.parquet', index=False)
        ok.touch()
    S, E = pd.read_parquet(out / 'secoes.parquet'), pd.read_parquet(out / 'eventos.parquet')
    if alvo is not None:
        S, E = S[S.sec.isin(alvo)].reset_index(drop=True), E[E.sec.isin(alvo)].reset_index(drop=True)
    return S, E


def eleitores(uf, turno):
    """Do cache do parser, só as colunas usadas aqui e só o dia da eleição."""
    path = tse_parser_logs.zip_log(uf, turno)
    d = tse_parser_logs.CACHE / f'{path.stem}_v{tse_parser_logs.VERSION}'
    cols = ['sec', 'arq', 'data', 't_ident', 't_hab', 't_end', 'tipo_hab', 'manual_req', 'mesario_hab', 'mesario_fonte',
            'ano_nasc', 'n_digital']
    v = pq.read_table(d / 'voters', columns=cols).to_pandas()
    v = v[v.data.astype(str) == DIAS[turno]].reset_index(drop=True)
    sec = pq.read_table(d / 'sections', columns=['sec', 't_pronta', 't_encerr']).to_pandas()
    sec['sec'] = sec.sec.astype(str)
    v['sec'] = v.sec.astype(str)
    return v, sec.set_index('sec')


def hist(x):
    x = x.dropna()
    x = x[x >= 0]
    return np.bincount(np.minimum(x.to_numpy().astype(int), MAX_S), minlength=MAX_S + 1)


def uma_uf(uf, turno, so_1=False, so_22=False):
    """(linha por seção, contagens e histogramas por grupo de liberação)."""
    F = pd.read_parquet(RESULTS / uf / f'sinais_{uf}_{turno}T.parquet').set_index('sec')
    s1, s22 = F.index[F['1']], F.index[F['22']]
    alvo = set(s1) if so_1 else None
    if so_1 and not alvo:
        return None
    if so_22:           # os grupos do #22 saem do cache do parser; os logs crus só servem ao #1
        S, E = None, pd.DataFrame({'sec': pd.Series(dtype=str), 't_hab': pd.Series(dtype='datetime64[ns]'), 'tipo': pd.Series(dtype=str)})
    else:
        S, E = ler_logs(uf, turno, alvo)
    v, sec = eleitores(uf, turno)
    if so_1:
        v = v[v.sec.isin(alvo)].reset_index(drop=True)
    D0 = pd.to_datetime(DIAS[turno], format='%d/%m/%Y')
    H = int(sec.t_pronta.dt.hour.mode()[0])
    FIM = tse_parser_logs.horarios(sec, D0, H, turno)[3]
    if S is not None:
        S['c1'], S['c22'] = S.sec.isin(s1), S.sec.isin(s22)
    cat = tse_parser_logs.hab_cat(v)
    fim_ant = v.groupby(['sec', 'arq'], sort=False).t_end.shift()
    X = pd.DataFrame({'ident_hab': (v.t_hab - v.t_ident).dt.total_seconds(),
                      'fim_ident': (v.t_ident - fim_ant).dt.total_seconds(),
                      'voto': (v.t_end - v.t_hab).dt.total_seconds()})
    ev = E.drop_duplicates(['sec', 't_hab']).set_index(['sec', 't_hab']).tipo
    tipo = pd.Series(ev.reindex(pd.MultiIndex.from_arrays([v.sec, v.t_hab])).to_numpy(), index=v.index)
    biom = pd.Series(cat == tse_parser_logs.HAB_CATS[0], index=v.index)
    manual = ~biom
    c1, c22 = v.sec.isin(s1), v.sec.isin(s22)
    ult = v.t_hab >= v.sec.map(FIM) - pd.Timedelta(hours=1)
    semid = tipo == 'sem_id'
    masc = {'biometrica': biom,
            'mesario_identificado': v.mesario_hab & (v.mesario_fonte.astype(str) != 'pos_registro'),
            'digital_nova': tipo == 'digital_nova',
            'sem_id': semid,
            'sem_id_secoes_1': semid & c1,
            'c22_manual_ultima_hora': manual & c22 & ult,
            'c22_manual_antes': manual & c22 & ~ult,
            'demais_manual_ultima_hora': manual & ~c22 & ult}
    G = {}
    if so_1:
        grupos = GRUPOS[:5]
    elif so_22:                                             # sem os logs crus não há digital nova nem sem_id
        grupos = [g for g in GRUPOS if g not in ('digital_nova', 'sem_id', 'sem_id_secoes_1')]
    else:
        grupos = GRUPOS
    for g in grupos:
        m = masc[g].fillna(False).to_numpy(dtype=bool)
        w = v[m]
        sem = w.n_digital == 0
        G[g] = dict(n=int(m.sum()), tentou=int((~sem).sum()), quatro=int((w.n_digital >= 4).sum()),
                    sem_tentativa_cadastro=int((sem & w.ano_nasc).sum()), sem_tentativa_outros=int((sem & ~w.ano_nasc).sum()),
                    **{k: hist(X.loc[m, k]) for k in MEDIDAS})
    return (None if S is None else S.assign(uf=uf, turno=turno)), G


def quantil(h, q):
    n = h.sum()
    return int(np.searchsorted(h.cumsum(), q * n)) if n else None


def resumo_captura(S):
    R = []
    for turno, T in S.groupby('turno'):
        for nome, g in (('com sem_id', T[T.sem_id > 0]), ('#1 (> 30)', T[T.c1]), ('sem sem_id', T[T.sem_id == 0])):
            com = g[g.sem_id > 0]
            R.append(dict(turno=turno, secoes_grupo=nome, secoes=len(g), pct_com_gravacao=100 * (g.gravadas > 0).mean(),
                          liberacoes_sem_id=int(g.sem_id.sum()), antes_de_gravar=int(g.sem_id_antes_de_gravar.sum()),
                          secoes_antes_de_gravar=int((g.sem_id_antes_de_gravar > 0).sum()),
                          dessas_com_2_urnas=int(((g.sem_id_antes_de_gravar > 0) & (g.urnas > 1)).sum()),
                          gravadas_mediana=float(g.gravadas.median()),
                          sem_id_por_gravada=float(com.sem_id.sum() / com.gravadas.sum()) if com.gravadas.sum() else None,
                          solicitou_sem_capturar=int(g.sem_captura.sum()), habilitados=int(g.habilitados.sum())))
    return pd.DataFrame(R)


def resumo_ritmo(TOT):
    R = []
    for (turno, g), t in TOT.items():
        n = t['n']
        r = dict(turno=turno, grupo=g, liberacoes=n)
        for k in ('tentou', 'quatro', 'sem_tentativa_cadastro', 'sem_tentativa_outros'):
            r[f'pct_{k}'] = 100 * t[k] / n if n else None
        r['sem_tentativa_outros'] = t['sem_tentativa_outros']
        for k in MEDIDAS:
            for nome, q in (('p1', .01), ('mediana', .5), ('p99', .99)):
                r[f'{k}_{nome}'] = quantil(t[k], q)
        R.append(r)
    return pd.DataFrame(R)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('ufs', nargs='*')
    ap.add_argument('--todas', action='store_true')
    ap.add_argument('--so-1', action='store_true', help='só as seções do critério #1')
    ap.add_argument('--so-22', action='store_true', help='só o ritmo do critério #22 (não lê os logs crus)')
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    ufs = [u.upper() for u in a.ufs]
    if a.todas:
        ufs = sorted(p.parent.name for p in RESULTS.glob('*/sinais_*_entre.parquet'))
    if not ufs:
        ap.error('informe as UFs ou --todas')
    secs, TOT = [], {}
    for uf in ufs:
        for turno in (1, 2):
            r = uma_uf(uf, turno, a.so_1, a.so_22)
            if r is None:
                continue
            S, G = r
            if S is not None:
                secs.append(S)
            for g, d in G.items():
                t = TOT.setdefault((turno, g), {k: 0 for k in d})
                for k, x in d.items():
                    t[k] = t[k] + x
            if S is not None:
                print(uf, turno, len(S), 'seções', int(S.sem_id.sum()), 'sem_id', int(S.sem_id_antes_de_gravar.sum()), 'antes de gravar', flush=True)
    nome = ('brasil' if a.todas else '-'.join(ufs)) + ('_1' if a.so_1 else '_22' if a.so_22 else '')
    saidas = [] if a.so_22 else [('captura', resumo_captura(pd.concat(secs, ignore_index=True)))]
    for sufixo, d in saidas + [('ritmo', resumo_ritmo(TOT))]:
        out = RESULTS / f'liberacoes_{nome}_{sufixo}.csv'
        d.to_csv(out, index=False, float_format='%.3f')
        print('gravado', out)
        print(d.T.to_string() if sufixo == 'captura' else d.to_string(index=False))


if __name__ == '__main__':   # processos (spawn no Windows): o script não pode rodar ao ser importado
    main()
