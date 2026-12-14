"""Corrige abertura, encerramento e zerésima das seções com mais de uma urna ou log.

O parser lê os logs do pacote na ordem em que vêm, que nem sempre é a do tempo: a "Urna pronta" da urna substituta
podia valer como abertura da seção, e a zerésima de cada urna contava como zerésima repetida. Aqui, para essas seções:

  t_pronta  a primeira "Urna pronta" do dia, entre todos os logs
  t_encerr  o último "Inicio do Encerramento"
  t_zer     a primeira zerésima
  n_zer     o maior número de zerésimas de uma mesma urna

Cache próprio ({CACHE}/{zip}_horarios_v{VERSION}.parquet); o cache do parser não muda.
"""
import zipfile
from pathlib import Path

import pandas as pd

import src.tse_parser_logs as tse_parser_logs

VERSION = 1
COLS = ['t_pronta', 't_encerr', 't_zer', 'n_zer']


def examinar(conteudo: bytes, dia: str) -> dict:
    pronta, encerr, zer, vistas = [], [], {}, set()
    for txt in tse_parser_logs._log_texts(conteudo):
        for linha in txt.splitlines():
            if not linha.startswith(dia):
                continue
            p = linha.split('\t')
            if len(p) < 6 or p[3] != 'VOTA' or p[5] in vistas:
                continue
            vistas.add(p[5])
            ts, urna, m = p[0], p[2], p[4]
            if m.startswith('Urna pronta '):
                pronta.append(ts)
            elif m.startswith('Inicio do En'):
                encerr.append(ts)
            elif m.startswith('Gerando relatório [ZERÉSIMA] [IN'):
                zer.setdefault(urna, []).append(ts)
    t = lambda x, f: f(pd.to_datetime(x, format='%d/%m/%Y %H:%M:%S')) if x else pd.NaT
    return dict(t_pronta=t(pronta, min), t_encerr=t(encerr, max), t_zer=t([a for z in zer.values() for a in z], min),
                n_zer=max(map(len, zer.values()), default=0))


def load(path, dia: str, sec: pd.DataFrame, refresh=False) -> pd.DataFrame:
    """Linhas (índice = 'zona-secao') das seções de `sec` com mais de uma urna ou log, com cache."""
    path = Path(path)
    out = tse_parser_logs.CACHE / f'{path.stem}_horarios_v{VERSION}.parquet'
    if refresh or not out.exists() or out.stat().st_mtime < path.stat().st_mtime:
        multi = sec.index[sec.urnas.fillna('').str.contains(',') | (sec.n_arq > 1)]
        nomes = {f'{z}-{s}': n for n, z, s, _ in tse_parser_logs._zip_members(path)}
        with zipfile.ZipFile(path) as z:
            membros = sorted((z.getinfo(nomes[k]).header_offset, k) for k in multi)   # ordem física do arquivo
            linhas = [dict(sec=k, **examinar(z.read(nomes[k]), dia)) for _, k in membros]
        pd.DataFrame(linhas, columns=['sec', *COLS]).to_parquet(out, index=False)
    return pd.read_parquet(out).set_index('sec')


def corrigir(path, dia: str, sec: pd.DataFrame) -> pd.DataFrame:
    """Cópia de `sec` (índice 'zona-secao') com as colunas de COLS corrigidas."""
    H = load(path, dia, sec)
    sec = sec.copy()
    for c in COLS:
        sec.loc[H.index, c] = H[c].astype(sec[c].dtype)
    return sec
