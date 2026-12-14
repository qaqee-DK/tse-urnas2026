"""Histogramas e métricas dos critérios, para as conclusões (informação, não suspeita).

uso (da raiz do projeto): python -m src.extras.tse_figuras          (todas as UFs com resultado em results/{UF}/)
                          python -m src.extras.tse_figuras RR AC    (só essas UFs)

Lê results/{UF}/secoes_{UF}_{T}T.parquet e resumo_{UF}.json (gravados por tse_resumo.py) e grava em results/figs/:
  hist_{métrica}.png   distribuição por seção, 1º e 2º turno, com o limiar do critério
  metricas.md / .json  mediana, p90, p99, máximo e seções acima do limiar, por métrica e turno
  postergadas.md       seções do 2º turno com votação postergada (até 19h), por UF e no Brasil
O nº entre colchetes (#n) é o de docs/criterios.md.
"""
import json
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # raiz do projeto, para 'import src.…'
import src.tse_parser_logs as tse_parser_logs  # noqa: E402

FIGS = tse_parser_logs.RESULTS / 'figs'
COR = {1: '#257de0', 2: '#f47230'}            # slots 1 e 2 da paleta categórica validada
TXT, TXT2, GRID = '#191919', '#666666', '#e7e7e7'

# col, título, unidade, limiar, regra (texto), nº do critério, bins, filtro, escala (multiplica o valor), turnos
M = [
    dict(col='sem_id', tit='Liberações por digital de mesário sem identificação', un='liberações por seção', thr=30, op='>',
         n=1, bins=np.arange(0, 61, 1)),
    dict(col='falha', tit='Eleitores liberados à mão após falha da digital', un='% dos eleitores da seção', thr=30, op='>',
         n=2, bins=np.arange(0, 101, 2), k=100),
    dict(col='n_ja_votou', tit='Alertas "eleitor já votou" (triagem; o #3 conta os eleitores habilitados após alerta)', un='alertas por seção', thr=30, op='>', n=3,
         bins=np.arange(0, 101, 1)),
    dict(col='jv_frac', tit='Alertas "eleitor já votou" / eleitores (triagem do #3)', un='% dos eleitores da seção', thr=10, op='>', n=3,
         bins=np.arange(0, 51, 1), k=100),
    dict(col='ultimo_h', tit='Último voto em relação às 17h (seções não postergadas)', un='horas depois das 17h', thr=2,
         op='>', n=4, bins=np.arange(-3, 6.01, .25), filt=lambda d: ~d.postergada),
    dict(col='gap_viz', tit='Atraso do último voto sobre a referência do local ou da zona (voto após 18h)',
         un='horas', thr=1, op='≥', n=4, bins=np.arange(-3, 4.01, .25), filt=lambda d: (d.ultimo_h > 1) & np.isfinite(d.gap_viz)),
    dict(col='ultimo_h19', tit='Último voto em relação às 19h (2º turno)', un='minutos depois das 19h', thr=30, op='≥', n=5,
         bins=np.arange(-240, 121, 10), k=60, turnos=(2,)),
    dict(col='encerr_h', tit='Início do encerramento da urna', un='hora do dia, horário de Brasília', thr=18.75, op='≥', n=None,
         bins=np.arange(16, 24.01, 1 / 6), rotulo='18:45: seção postergada (só no 2º turno)', hm=True),
    dict(col='fast_n', tit='Votos rápidos demais (< 3 s por cargo)', un='votos por seção', thr=2, op='≥', n=12,
         bins=np.arange(0, 21, 1)),
    dict(col='dur_cargo_med', tit='Tempo de voto por cargo, mediana da seção', un='segundos por cargo', thr=None, n=14,
         bins=np.arange(0, 40.01, .5)),
    dict(col='gap_max_min', tit='Maior intervalo entre eleitores', un='minutos', thr=45, op='>', n=17, bins=np.arange(0, 181, 5)),
    dict(col='mes_pct', tit='Eleitores liberados por mesário', un='% dos eleitores da seção', thr=None, n=19,
         bins=np.arange(0, 101, 2), k=100),
    dict(col='abertura_min', tit='"Urna pronta" em relação ao horário de abertura', un='minutos de atraso', thr=45, op='>',
         n=23, bins=np.arange(-60, 181, 5)),
    dict(col='comparecimento', tit='Comparecimento (habilitados / aptos)', un='%', thr=100, op='>', n=9,
         bins=np.arange(0, 121, 2), k=100),
    dict(col='zer_pronta_min', tit='Da zerésima a "Urna pronta"', un='minutos', thr=None, n=34, bins=np.arange(0, 121, 2)),
    dict(col='n_erro', tit='Linhas de erro no log', un='erros por seção', thr=3, op='≥', n=38, bins=np.arange(0, 21, 1)),
    dict(col='n_bateria', tit='Avisos de urna na bateria durante a votação', un='avisos por seção', thr=3, op='≥', n=39,
         bins=np.arange(0, 21, 1)),
]


def acima(x, m):
    return (x > m['thr']) if m['op'] == '>' else (x >= m['thr'])


def stats(x, m):
    d = dict(secoes=int(x.size), mediana=float(np.median(x)), p90=float(np.quantile(x, .9)), p99=float(np.quantile(x, .99)),
             max=float(x.max()))
    if m.get('thr') is not None:
        a = acima(x, m)
        d.update(acima=int(a.sum()), acima_pct=float(a.mean()))
    return d


def eixo(ax):
    ax.set_facecolor('white')
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)
    for s in ('left', 'bottom'):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=TXT2, labelsize=9)
    ax.grid(axis='y', color=GRID, lw=.8)
    ax.set_axisbelow(True)


def br(v, d=None):
    """Número no formato brasileiro (1.234,5). d=None: até 2 casas, sem zeros à direita."""
    s = f'{v:,.{2 if d is None else d}f}'
    if d is None and '.' in s:
        s = s.rstrip('0').rstrip('.')
    return s.replace(',', 'X').replace('.', ',').replace('X', '.')


def pct(v, d=2):
    return br(100 * v, d) + '%'


def fmt(v, m=None):
    if m and m.get('hm'):                      # hora do dia -> hh:mm
        return f'{int(v):02d}:{round(v % 1 * 60):02d}'.replace(':60', ':59')
    return br(v, 0) if abs(v) >= 10 or float(v).is_integer() else br(v)


def hist(m, D, dur_hist):
    fig, ax = plt.subplots(figsize=(8, 4.4), dpi=110)
    eixo(ax)
    res = {}
    lo, hi = m['bins'][0], m['bins'][-1]
    for t in m.get('turnos', (1, 2)):
        d = D[D.turno == t]
        if 'filt' in m:
            d = d[m['filt'](d)]
        x = (d[m['col']].astype(float) * m.get('k', 1)).replace([np.inf, -np.inf], np.nan).dropna().to_numpy()
        if not x.size:
            continue
        res[t] = stats(x, m)
        h, _ = np.histogram(np.clip(x, lo, hi - 1e-9), bins=m['bins'])
        ax.stairs(h, m['bins'], color=COR[t], lw=2, label=f'{t}º turno — {br(x.size, 0)} seções; mediana {fmt(res[t]["mediana"], m)}, '
                  f'p99 {fmt(res[t]["p99"], m)}, máx. {fmt(res[t]["max"], m)}')
    if m.get('thr') is not None:
        txt = m.get('rotulo') or ('limiar ' + m['op'] + ' ' + fmt(m['thr']) + '; além dele: ' +
                                  ' / '.join(f'{t}º turno {br(r["acima"], 0)} ({pct(r["acima_pct"])})' for t, r in res.items()))
        ax.axvline(m['thr'], color=TXT, ls='--', lw=1.2, label=txt)
    ax.set_yscale('symlog', linthresh=1)
    ax.set_ylim(0, None)
    ax.set_ylabel('seções (escala log)', color=TXT2, fontsize=9)
    ax.set_xlabel(m['un'] + f'   (último intervalo inclui os valores ≥ {fmt(hi, m)}; abaixo de {fmt(lo, m)} vão para o primeiro)',
                  color=TXT2, fontsize=8.5)
    ax.set_title(('#%d  ' % m['n'] if m['n'] else '') + m['tit'], loc='left', fontsize=11, color=TXT)
    ax.legend(frameon=False, fontsize=8.5, loc='upper left', bbox_to_anchor=(0, -0.2), labelcolor=TXT)   # abaixo do eixo, sem cobrir as curvas
    fig.tight_layout()
    fig.savefig(FIGS / f'hist_{m["col"]}.png', bbox_inches='tight')
    plt.close(fig)
    return res


def hist_dur(R):
    """Tempo de voto por eleitor (não por seção), a partir dos histogramas de 1 s gravados no resumo."""
    fig, ax = plt.subplots(figsize=(8, 4.4), dpi=110)
    eixo(ax)
    bins = np.arange(0, 61, 1)
    res = {}
    for t in (1, 2):
        h = np.sum([np.array(r['ind']['dur_cargo_hist']) for k, r in R.items() if k.endswith(str(t)) and 'dur_cargo_hist' in r['ind']], axis=0)
        if not np.size(h):
            continue
        c = np.cumsum(h) / h.sum()
        med = float(bins[np.searchsorted(c, .5)])
        res[t] = dict(eleitores=int(h.sum()), mediana_aprox=med, abaixo_3s=int(h[:3].sum()), abaixo_3s_pct=float(h[:3].sum() / h.sum()))
        ax.stairs(h, bins, color=COR[t], lw=2, label=f'{t}º turno — {br(h.sum(), 0)} eleitores; mediana ≈ {med:.0f} s; '
                  f'< 3 s: {br(h[:3].sum(), 0)} ({pct(h[:3].sum() / h.sum(), 3)})')
    ax.axvline(3, color=TXT, ls='--', lw=1.2, label='limiar < 3 s por cargo')
    ax.set_yscale('symlog', linthresh=1)
    ax.set_ylim(0, None)
    ax.set_ylabel('eleitores (escala log)', color=TXT2, fontsize=9)
    ax.set_xlabel('segundos por cargo, da habilitação ao fim do voto   (último intervalo inclui ≥ 60 s; resolução do log: 1 s)',
                  color=TXT2, fontsize=8.5)
    ax.set_title('#12  Tempo de voto por cargo, por eleitor', loc='left', fontsize=11, color=TXT)
    ax.legend(frameon=False, fontsize=8.5, loc='upper left', bbox_to_anchor=(0, -0.2), labelcolor=TXT)   # abaixo do eixo, sem cobrir as curvas
    fig.tight_layout()
    fig.savefig(FIGS / 'hist_dur_voto.png', bbox_inches='tight')
    plt.close(fig)
    return res


def postergadas(R, ufs):
    rows = []
    for uf in ufs:
        r = R.get(f'{uf}2')
        if not r:
            continue
        i = r['ind']
        rows.append(dict(uf=uf, secoes=i['secoes'], postergadas=i.get('postergadas', 0), eleitores=i['eleitores'],
                         eleit_post=i.get('postergadas_eleitores', 0), pos19=i.get('pos19_n', 0)))
    df = pd.DataFrame(rows)
    if df.empty:
        return df, ''
    tot = df.sum(numeric_only=True)
    df = pd.concat([df, pd.DataFrame([dict(uf='**Brasil**' if len(df) == 27 else f'**Total ({len(df)} UFs)**', **tot)])], ignore_index=True)
    pc = lambda a, b: pct(a / b) if b else '—'
    md = ['| UF | Seções | Postergadas | % das seções | Eleitores nas postergadas | % dos eleitores | Habilitados após 19h |',
          '|---|---:|---:|---:|---:|---:|---:|']
    for r in df.itertuples():
        md.append(f'| {r.uf} | {br(r.secoes, 0)} | {br(r.postergadas, 0)} | {pc(r.postergadas, r.secoes)} | {br(r.eleit_post, 0)} | '
                  f'{pc(r.eleit_post, r.eleitores)} | {br(r.pos19, 0)} |')
    return df, '\n'.join(md) + '\n'


def main(ufs=None):
    FIGS.mkdir(parents=True, exist_ok=True)
    ufs = ufs or sorted(p.name for p in tse_parser_logs.RESULTS.iterdir() if p.is_dir() and (p / f'resumo_{p.name}.json').exists())
    R, parts = {}, []
    for uf in ufs:
        f = tse_parser_logs.RESULTS / uf / f'resumo_{uf}.json'
        if f.exists():
            R.update(json.load(open(f, encoding='utf8')))
        parts += [pd.read_parquet(p) for p in sorted((tse_parser_logs.RESULTS / uf).glob(f'secoes_{uf}_*T.parquet'))]
    if not parts:
        print('nenhum secoes_*.parquet: rode tse_resumo.py antes')
        return
    D = pd.concat(parts, ignore_index=True)
    ufs = sorted(D.uf.unique())
    out = {'ufs': ufs, 'dur_voto': hist_dur(R)}
    for m in M:
        out[m['col']] = dict(criterio=m['n'], limiar=m.get('thr'), regra=m.get('op'), unidade=m['un'], por_turno=hist(m, D, R))
    json.dump(out, open(FIGS / 'metricas.json', 'w', encoding='utf8'), ensure_ascii=False, indent=1)
    # tabela de métricas
    md = [f'UFs: {", ".join(ufs)}. Valores por seção; o limiar é o do critério (#n de docs/criterios.md).', '',
          '| # | Métrica | Turno | Seções | Mediana | p90 | p99 | Máximo | Limiar | Seções além do limiar |',
          '|---:|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for m in M:
        for t, s in out[m['col']]['por_turno'].items():
            v = (lambda x: fmt(x, m)) if m.get('hm') else br
            lim = f'{m["op"]} {v(m["thr"])}' if m.get('thr') is not None else '—'
            ac = f'{br(s["acima"], 0)} ({pct(s["acima_pct"])})' if 'acima' in s else '—'
            n_sec = br(s['secoes'], 0)
            md.append(f'| {m["n"] or ""} | {m["tit"]} ({m["un"]}) | {t}º | {n_sec} | {v(s["mediana"])} | {v(s["p90"])} | '
                      f'{v(s["p99"])} | {v(s["max"])} | {lim} | {ac} |')
    for t, s in out['dur_voto'].items():
        md.append(f'| 12 | Tempo de voto por cargo, por eleitor (segundos) | {t}º | {br(s["eleitores"], 0)} eleitores | ≈ {s["mediana_aprox"]:.0f} | | | | '
                  f'< 3 | {br(s["abaixo_3s"], 0)} votos ({pct(s["abaixo_3s_pct"], 3)}) |')
    (FIGS / 'metricas.md').write_text('\n'.join(md) + '\n', encoding='utf8')
    _, pmd = postergadas(R, ufs)
    (FIGS / 'postergadas.md').write_text(pmd, encoding='utf8')
    print(f'figuras e métricas de {len(ufs)} UFs em {FIGS}')


if __name__ == '__main__':
    main([u.upper() for u in sys.argv[1:]] or None)
