"""As seções sinalizadas têm mais comparecimento que as outras do mesmo local de votação?

Compara, dentro de cada local (UF, município, nº do local), as seções com e sem cada critério. Três testes:

  local   sinalizadas − não sinalizadas do mesmo local, no mesmo turno
  dose    variação do resultado a cada +10 pontos percentuais do sinal na seção (#1–#4), dentro do local
  turnos  seções sinalizadas em um só turno: quanto o resultado muda entre os turnos, contra as vizinhas sem sinal
          em nenhum dos dois; o sinal é sempre "turno com o critério − turno sem"
  persistentes  como o teste local, só com as seções sinalizadas nos dois turnos contra as sem sinal em nenhum

Resultados (em pontos percentuais):

  comparecimento  comparecimento / aptos (BU, Presidente)
  branco_nulo     brancos e nulos / comparecimento, Presidente

A divisão dos votos entre candidatos não é medida: o objetivo é verificar erros e suspeitas, não o resultado.

O intervalo é de 95%, com os locais como conglomerados. Diferença perto de zero não descarta caso isolado, e
diferença diferente de zero não prova fraude: as seções de um mesmo prédio podem ter eleitorados diferentes
(idade, cadastro biométrico).

  python -m src.tse_diferencial RR AC
  python -m src.tse_diferencial --todas            -> results/diferencial_brasil.csv

Lê os caches do parser de BU e as saídas do tse_resumo (secoes_ e sinais_ em results/{UF}/).
"""
import argparse
import sys

import numpy as np
import pandas as pd

import src.tse_parser_logs as tse_parser_logs
import src.tse_parser_bu as tse_parser_bu

RESULTS = tse_parser_logs.RESULTS
DESFECHOS = ['comparecimento', 'branco_nulo']
CHAVE = ['uf', 'municipio', 'local']
MIN_LOCAIS = 10      # com menos locais comparáveis o intervalo não é informado
# sinal contínuo (fração da seção) para o teste de dose, a partir de secoes_{UF}_{T}T.parquet
DOSE = {1: lambda M: M.sem_id / M.eleitores, 2: lambda M: M.falha, 3: lambda M: M.jv_frac, 4: lambda M: M.pos17 / M.eleitores}


def votos_bu(uf, turno):
    """(bu, votos de Presidente e Governador) do cache do parser de BU."""
    out = tse_parser_bu.pasta_cache(uf, turno)
    v = pd.read_parquet(out / 'votos.parquet', columns=['sec', 'cargo', 'comparecimento', 'tipo_voto', 'votos', 'numero'],
                        filters=[('cargo', 'in', [1, 3])])
    return pd.read_parquet(out / 'bu.parquet', columns=['sec', 'municipio', 'local', 'aptos']), v


def ler_uf(uf):
    """Uma linha por (seção, turno): local, desfechos, critérios e doses."""
    linhas = []
    entre = pd.read_parquet(RESULTS / uf / f'sinais_{uf}_entre.parquet').set_index('sec')
    for turno in (1, 2):
        bu, v = votos_bu(uf, turno)
        d = bu.set_index('sec')
        p = v[v.cargo == 1]
        comp = p.groupby('sec').comparecimento.first()
        d['comparecimento'] = 100 * comp / d.aptos
        d['branco_nulo'] = 100 * p[p.tipo_voto.isin([2, 3])].groupby('sec').votos.sum().reindex(comp.index, fill_value=0) / comp
        S = pd.read_parquet(RESULTS / uf / f'sinais_{uf}_{turno}T.parquet').set_index('sec')
        S = S[[c for c in S.columns if int(c) <= 44]].join(entre, how='left')
        S.columns = [f'c{c}' for c in S.columns]
        M = pd.read_parquet(RESULTS / uf / f'secoes_{uf}_{turno}T.parquet').set_index('sec')
        D = pd.DataFrame({f'd{c}': f(M) for c, f in DOSE.items()})
        d = d.join([S, D], how='inner')
        linhas.append(d.assign(uf=uf, turno=turno).reset_index())
    return pd.concat(linhas, ignore_index=True)


def carregar(ufs):
    X = []
    for uf in ufs:
        X.append(ler_uf(uf))
        print('lido', uf, len(X[-1]), flush=True)
    X = pd.concat(X, ignore_index=True)
    sinais = list(X.filter(regex=r'^c\d+$').columns)
    X[sinais] = X[sinais].eq(True)
    X['lid'] = X.groupby(CHAVE, sort=False).ngroup()
    return X


def media_locais(d, w):
    """(estimativa, meia largura do IC 95%) da média ponderada das diferenças por local."""
    n = len(d)
    if n < 1:
        return np.nan, np.nan
    est = float((w * d).sum() / w.sum())
    if n < MIN_LOCAIS:
        return est, np.nan
    ep = np.sqrt((w ** 2 * (d - est) ** 2).sum() * n / (n - 1)) / w.sum()
    return est, float(1.96 * ep)


def por_local(lid, y, flag):
    """(diferença sinalizadas − demais, peso n1·n0 / (n1 + n0), sinalizadas comparadas), por local com os dois grupos."""
    ok = y.notna()
    g = pd.DataFrame({'lid': lid[ok], 'f': flag[ok], 'y': y[ok]}).groupby(['lid', 'f']).y.agg(['mean', 'size']).unstack('f')
    if ('mean', True) not in g or ('mean', False) not in g:
        return None
    g = g.dropna()
    n1, n0 = g[('size', True)], g[('size', False)]
    return g[('mean', True)] - g[('mean', False)], n1 * n0 / (n1 + n0), int(n1.sum())


def entre_grupos(lid, y, flag):
    """Diferença (sinalizadas − demais) dentro de cada local, ponderada por n1·n0 / (n1 + n0)."""
    r = por_local(lid, y, flag)
    if r is None:
        return np.nan, np.nan, 0, 0
    d, w, n = r
    return (*media_locais(d, w), n, len(d))


def inclinacao(lid, y, x):
    """Coeficiente de y em x com efeito fixo de local, erro padrão por conglomerado."""
    ok = y.notna() & x.notna()
    d = pd.DataFrame({'lid': lid[ok], 'x': x[ok].astype(float), 'y': y[ok].astype(float)})
    d[['x', 'y']] -= d.groupby('lid')[['x', 'y']].transform('mean')
    sxx = (d.x ** 2).sum()
    if not sxx > 1e-12:
        return np.nan, np.nan, 0, 0
    b = float((d.x * d.y).sum() / sxx)
    u = (d.x * (d.y - b * d.x)).groupby(d.lid).sum()
    n = int((d.x.abs() > 1e-9).groupby(d.lid).any().sum())
    return b, float(1.96 * np.sqrt((u ** 2).sum()) / sxx) if n >= MIN_LOCAIS else np.nan, len(d), n


def analisar(X, crit):
    R = []
    par = X.set_index(['uf', 'sec', 'turno'])
    T1, T2 = par.xs(1, level='turno'), par.xs(2, level='turno')
    com = T1.index.intersection(T2.index)
    T1, T2 = T1.loc[com], T2.loc[com]
    por_turno = {t: X[X.turno == t] for t in (1, 2)}        # fora do laço: são cópias de um quadro grande
    for c in crit:
        col = f'c{c}'
        for turno in (1, 2):
            S = por_turno[turno]
            if not S[col].any():
                continue
            for y in DESFECHOS:
                R.append((c, 'local', turno, y, *entre_grupos(S.lid, S[y], S[col])))
                if c in DOSE:
                    b, ic, n, nl = inclinacao(S.lid, S[y], S[f'd{c}'])
                    R.append((c, 'dose', turno, y, b / 10, ic / 10, n, nl))      # por +10 pp de sinal
        a, b = T1[col], T2[col]
        if c <= 44 and (a & b).any():
            use = (a & b) | (~a & ~b)
            for turno, T in ((1, T1), (2, T2)):
                for y in DESFECHOS:
                    R.append((c, 'persistentes', turno, y, *entre_grupos(T.lid[use], T[y][use], (a & b)[use])))
        if c > 44 or not (a ^ b).any():
            continue
        for y in DESFECHOS:
            delta = T2[y] - T1[y]
            d, w, n, nl = [], [], 0, 0
            for so, sinal in ((b & ~a, 1), (a & ~b, -1)):
                use = (so | (~a & ~b)) & delta.notna()
                r = por_local(T1.lid[use], delta[use], so[use])
                if r is None:
                    continue
                d.append(sinal * r[0]); w.append(r[1])
                n, nl = n + r[2], nl + len(r[0])
            if d:
                R.append((c, 'turnos', 0, y, *media_locais(pd.concat(d), pd.concat(w)), n, nl))
    return pd.DataFrame(R, columns=['crit', 'teste', 'turno', 'desfecho', 'dif_pp', 'ic95', 'secoes', 'locais'])


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('ufs', nargs='*')
    ap.add_argument('--todas', action='store_true', help='todas as UFs com sinais em results/')
    ap.add_argument('--crit', nargs='*', type=int, help='critérios (padrão: todos de #1 a #51 com alguma seção)')
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    ufs = [u.upper() for u in a.ufs]
    if a.todas:
        ufs = sorted(p.parent.name for p in RESULTS.glob('*/sinais_*_entre.parquet'))
    if not ufs:
        ap.error('informe as UFs ou --todas')
    X = carregar(ufs)
    crit = a.crit or sorted(int(c[1:]) for c in X.filter(regex=r'^c\d+$').columns)
    R = analisar(X, crit)
    out = RESULTS / f'diferencial_{"brasil" if a.todas else "-".join(ufs)}.csv'
    R.to_csv(out, index=False, float_format='%.3f')
    print(f'Seções × turno: {len(X)}')
    print('gravado', out)


if __name__ == '__main__':
    main()
