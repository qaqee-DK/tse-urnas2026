"""O que mudou do 1º para o 2º turno nos sinais de cada seção.

Compara as seções presentes nos dois turnos e conta, para cada critério medido por turno, as seções sinalizadas
no 1º, no 2º, nos dois, só no 1º e só no 2º. Faz o mesmo para o grupo de integridade (identificação do eleitor
e do mesário, erro, log e BU).

  python -m src.tse_turnos RR AC
  python -m src.tse_turnos --todas

Lê os caches do parser de BU e as saídas do tse_resumo (sinais_ em results/{UF}/).
"""
import argparse
import sys

import pandas as pd

import src.tse_diferencial as tse_diferencial

RESULTS = tse_diferencial.RESULTS
INTEGRIDADE = [1, 2, 3, 10, 11, 20, 30, 33, 52, 53, 54]     # identificação do eleitor e do mesário, erro, log e BU
CRITERIOS = [*range(1, 45), *range(52, 59)]                 # os que são medidos em cada turno
LOCAL = ['estado', 'municipio', 'local']


def ler(ufs):
    """{turno: uma linha por seção comum aos dois turnos, com local, aptos e critérios}."""
    linhas = {1: [], 2: []}
    for uf in ufs:
        for t in (1, 2):
            bu, _ = tse_diferencial.votos_bu(uf, t)
            s = pd.read_parquet(RESULTS / uf / f'sinais_{uf}_{t}T.parquet').set_index('sec')
            d = bu.set_index('sec').join(s, how='inner').rename_axis('sec').reset_index()
            linhas[t].append(d.assign(estado=uf))
        print('lido', uf, flush=True)
    T = {t: pd.concat(x, ignore_index=True).set_index(['estado', 'sec']) for t, x in linhas.items()}
    comuns = T[1].index.intersection(T[2].index)
    return {t: x.loc[comuns] for t, x in T.items()}


def marcadas(d, criterios):
    return d[[str(c) for c in criterios if str(c) in d]].eq(True).any(axis=1)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('ufs', nargs='*')
    ap.add_argument('--todas', action='store_true', help='todas as UFs com sinais em results/')
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    ufs = [u.upper() for u in args.ufs]
    if args.todas:
        ufs = sorted(p.parent.name for p in RESULTS.glob('*/sinais_*_entre.parquet'))
    if not ufs:
        ap.error('informe as UFs ou --todas')
    T = ler(ufs)
    T1, T2 = T[1], T[2]
    print(f'\nSeções comuns aos dois turnos: {len(T1)}')

    print('\ncritério |     1º |     2º | nos dois | só no 1º | só no 2º')
    for c in CRITERIOS:
        x, y = marcadas(T1, [c]), marcadas(T2, [c])
        if x.any() or y.any():
            print(f'{c:>8} | {x.sum():6} | {y.sum():6} | {(x & y).sum():8} | {(x & ~y).sum():8} | {(y & ~x).sum():8}')

    x, y = marcadas(T1, INTEGRIDADE), marcadas(T2, INTEGRIDADE)
    print(f'\nSinal de integridade: {x.sum()} seções no 1º turno, {y.sum()} no 2º, {(x & y).sum()} nos dois, '
          f'{(y & ~x).sum()} só no 2º ({int(T2.aptos[y & ~x].sum())} aptos)')


if __name__ == '__main__':
    main()
