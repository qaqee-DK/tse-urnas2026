import nbformat as nbf
import sys

cells = []
md = lambda s: cells.append(nbf.v4.new_markdown_cell(s.strip()))
code = lambda s: cells.append(nbf.v4.new_code_cell(s.strip()))

md(r"""
# Urna log analysis — one UF / turno

**Set `UF` and `TURNO` in the first code cell** (hardcoded options). Election day, local opening/closing time and the ballot
(offices confirmed) are derived from the data. One notebook per round (`tse-log-analise-1T.ipynb`, `tse-log-analise-2T.ipynb`); all conclusions in [conclusoes-log-urnas.md](../conclusoes-log-urnas.md).

Analyses of the voting-machine event logs (`logd.dat`) from the official TSE zips `data/logs/zips/arqurna_*_log.zip` (downloaded by `src/tse_dw_zips.py`).
Event semantics follow the official format description in [log-do-ecossistema.md](../docs/log-do-ecossistema.md)
(section **VOTA**: *Habilitação de eleitor*, *Votação do eleitor*, *Suspensão*, *Encerramento*).

Parsing lives in [tse_parser_logs.py](../../src/tse_parser_logs.py) (parallel, cached to `data/logs/cache/*.parquet`). One row per voter enabled:

| column | log event(s) |
|---|---|
| `t_ident` | first *Identificador do eleitor digitado pelo mesário* of that voter |
| `t_hab` | *Eleitor foi habilitado* |
| `t_conf1` | first *Voto confirmado para [cargo]* |
| `t_end` | *O voto do eleitor foi computado* (or *Eleitor foi suspenso e não confirmou nenhum voto*) |
| `tipo_hab` | *Tipo de habilitação do eleitor [biométrica]* |
| `manual_req` | *Solicitação de dado pessoal do eleitor para habilitação manual* |
| `mesario_hab` | *Mesário … habilitou o eleitor* / *Digital coletada bate com uma digital gravada após o registro inicial de mesário* |
| `ano_nasc` | *Ano de nascimento digitado é igual ao do cadastro* (voter without biometrics on file) |
| `n_digital` | count of *Solicita digital. Tentativa [n] de [4]* |

Archived logs from contingency / overlapping loads (`[UE][data][hora]-[seq].jez` inside the package) are read before
the current `logd.dat`, keeping record order (the doc warns the clock may go backwards between lines).

**Goal:** find and quantify potentially *suspicious* votes / sections: very fast votes, very short gaps between voters,
off-pattern distributions, excessive non-biometric enabling, poll-worker (mesário) approval behaviour, and the same mesário
approving voters in different sections (especially far apart or very close in time).

Analyses:
1. Voting time — stats, histogram, sections with unusual distributions
2. Post-closing voting (17h; in 2T also 19h)
3. Time between voters
4. Voter enabling (habilitação): biometric vs manual
5. Time between candidate confirmations (per office)
6. Mesário approvals — approval time, same mesário across sections
6.5 Section procedure — zerésima, restarts, closing
7. Summary of flags

> ⚠️ Section 6 contains mesário *títulos de eleitor* (personal identifiers). Strip ID outputs before sharing the notebook.
""")

code(r"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from scipy import stats
import os, sys   # src/ = TSE_ROOT/src (run_all.py) ou a 1ª pasta acima com src/tse_parser_logs.py
_root = os.environ.get('TSE_ROOT') or next(str(p) for p in [Path.cwd(), *Path.cwd().parents] if (p / 'src' / 'tse_parser_logs.py').exists())
sys.path.insert(0, os.path.join(_root, 'src'))
import tse_parser_logs as tse_log   # o parser (src/tse_parser_logs.py); o nome curto fica só no notebook

# ===== options =====
UF = '__UF__'   # 'DF', 'MG', 'PE', ... (zip must exist in data/logs/zips)
TURNO = __TURNO__   # 1 or 2
# ===================
ARQ = tse_log.zip_log(UF, TURNO)          # official TSE zip in data/logs/zips (tse_dw_zips.py)
FAST_CARGO = tse_log.FAST_CARGO          # s per office — "very fast" vote: FAST = FAST_CARGO × offices (18 s on 6 offices)
Z = tse_log.Z_FLAG                       # robust-z threshold of the section flags (3.5)
import warnings; warnings.filterwarnings('ignore', category=FutureWarning)

PAL, GREY, HIST = tse_log.style()
robust_z = tse_log.robust_z              # median/MAD; zero-inflated metrics fall back to mean abs. deviation

def describe(s, pct=(.01, .05, .1, .25, .5, .75, .9, .95, .99)):
    return s.describe(percentiles=list(pct)).to_frame().T
""")

code(r"""
v_all, sec, mes = tse_log.load(ARQ)       # first run parses the zip (DF ~30 s, MG ~ minutes), then reads the parquet cache
print(f'{UF} {TURNO}º turno: {len(v_all):,} enabled voters in {len(sec):,} sections; dates: {v_all.data.value_counts().to_dict()}')

DIA = v_all.data.mode()[0]                                   # election day (DD/MM/AAAA, as in the log)
v = v_all[v_all.data == DIA] if (v_all.data != DIA).any() else v_all
del v_all
D0 = pd.to_datetime(DIA, format='%d/%m/%Y')
# urnas run on local time; voting is 8h–17h Brasília time -> local opening hour gives the offset
H_ABRE = int(sec.t_pronta.dt.hour.mode()[0])
v['dur'] = (v.t_end - v.t_hab).dt.total_seconds()          # voting time: enabled -> computed
v['dur_hab'] = (v.t_hab - v.t_ident).dt.total_seconds()    # enabling time: id typed -> enabled
v['hora'] = v.t_hab.dt.hour

v['hab_cat'] = tse_log.hab_cat(v)          # Biométrica / Manual – falha biométrica / Manual – sem biometria / Outro

sec['sec'] = sec.zona + '-' + sec.secao
sec['contingencia'] = sec.n_arq > 1
sec = sec.set_index('sec')
sec['eleitores'] = v.groupby('sec').size()
# closing: 17h Brasília; in 2T part of the sections was extended to 19h (postergada = closing started from 18:45 local)
T17, T19, sec['postergada'], sec['fim'] = tse_log.horarios(sec, D0, H_ABRE, TURNO)
v['pos17'] = v.t_hab >= v.sec.map(T17)
v['pos19'] = v.t_hab >= v.sec.map(T19)
v['pos_fim'] = v.t_hab >= v.sec.map(sec.fim)                 # after the section's own closing (17h, or 19h if postergada)
print(f'election day {DIA}; local opening {H_ABRE}h -> closing {T17.mode()[0]:%H:%M} local time'
      + (f'; extended to {T19.mode()[0]:%H:%M} in {sec.postergada.sum():,} sections (postergadas)' if TURNO == 2 else ''))

print(v.desfecho.value_counts().to_string(), '\n')
print('confirmations per computed vote:', v.loc[v.desfecho == 'computado', 'n_conf'].value_counts().to_dict())
print('ballot (offices confirmed):'); print(v.conf_cargos.value_counts().head(6).to_string())
print(f"sections with archived logs (contingency / overlapping load): {sec.contingencia.sum()}")
sec[['eleitores', 'n_justif', 'n_ja_votou', 'n_impedido', 'n_suspensa', 'n_arq']].describe().T
""")

# ---------------------------------------------------------------- 1. voting time
md(r"""
## 1. Voting time

`dur = t_end − t_hab`: from *Eleitor foi habilitado* to *O voto do eleitor foi computado*.
Only fully computed **full ballots** (all offices of the UF's ballot, the most frequent `conf_cargos`) are used.
Suspended and partial votes are excluded, and so are Presidente-only ballots (voto em trânsito), which are shown separately.
""")

code(r"""
FULL = v.loc[v.desfecho == 'computado', 'conf_cargos'].value_counts().index[0]     # the full ballot of this UF/turno
CARGOS = FULL.split('|'); NCONF = len(CARGOS)
FAST = FAST_CARGO * NCONF
print('full ballot:', ' → '.join(CARGOS))
ok_full = (v.desfecho == 'computado') & (v.conf_cargos == FULL)
vc = v.loc[ok_full, ['sec', 'zona', 'hora', 'dur', 'hab_cat', 't_hab'] + tse_log.DT_COLS[:NCONF]]
vt = v[(v.desfecho == 'computado') & (v.conf_cargos == 'Presidente') & (FULL != 'Presidente')]
pd.concat([describe(vc.dur).rename(index={'dur': 'full ballot (s)'}),
           describe(vt.dur).rename(index={'dur': 'Presidente only (s)'})])
""")

code(r"""
fig, (a1, a2) = plt.subplots(1, 2, figsize=(13, 4), gridspec_kw=dict(width_ratios=[3, 2]))
med = vc.dur.median()
a1.hist(vc.dur.clip(upper=300), bins=np.arange(0, 302, 2), **HIST)
a1.axvline(med, color='#191919', lw=1, ls='--'); a1.text(med + 3, a1.get_ylim()[1] * .92, f'median {med:.0f} s', fontsize=9)
a1.axvline(FAST, color=PAL[7], lw=1); a1.text(FAST + 2, a1.get_ylim()[1] * .8, f'<{FAST} s', color='#191919', fontsize=9)
a1.set(title='Voting time (computed votes, clipped at 300 s)', xlabel='seconds', ylabel='voters')
a2.hist(vc.dur, bins=np.arange(0, vc.dur.max() + 10, 10), color=PAL[0], histtype='stepfilled')
a2.set_yscale('log'); a2.set(title='Full range, log scale', xlabel='seconds')
plt.tight_layout(); plt.show()

n_fast = (vc.dur < FAST).sum()
print(f'votes under {FAST}s: {n_fast:,} ({n_fast / len(vc):.3%}); under 10s: {(vc.dur < 10).sum():,}; '
      f'over 5 min: {(vc.dur > 300).sum():,}; negative (clock adjust): {(vc.dur < 0).sum():,}')
""")

code(r"""
# hour of day: median and IQR of voting time, and voters per hour (separate panels — never a dual axis)
h = vc.groupby('hora').dur.quantile([.25, .5, .75]).unstack()
cnt = v.groupby('hora').size()
fig, (a1, a2) = plt.subplots(1, 2, figsize=(13, 3.6))
a1.fill_between(h.index, h[.25], h[.75], color=PAL[0], alpha=.18, lw=0, label='IQR')
a1.plot(h.index, h[.5], color=PAL[0], lw=2, marker='o', ms=5, label='median')
a1.set(title='Voting time by hour enabled', xlabel='hour', ylabel='seconds'); a1.legend()
a2.bar(cnt.index, cnt.values, width=.8, color=PAL[0], edgecolor='white')
a2.set(title='Voters enabled per hour', xlabel='hour')
plt.tight_layout(); plt.show()
""")

md(r"""
### 1.1 Sections with unusual voting-time distributions

Per-section statistics, compared with the whole UF using three independent flags:

* **median shift** — robust z-score (median/MAD across sections) of the section median, `|z| > Z` (3.5);
* **shape** — Kolmogorov–Smirnov distance `D` between the section's distribution and the pooled UF distribution.
  Durations are whole seconds, so both ECDFs are computed on a 0–900 s integer grid (one matrix, vectorised).
  p-value from the asymptotic Kolmogorov distribution, Bonferroni-corrected over all sections (α = 0.01). Because sections
  genuinely differ, a section is flagged only if it is significant **and** its `D` is an outlier (robust z > Z);
* **fast votes** — at least 2 full ballots under `FAST` seconds (almost every section has none, so a count works better than a z-score).
""")

code(r"""
g = vc.groupby('sec').dur
S = pd.DataFrame({'n': g.size(), 'mediana': g.median(), 'media': g.mean(),
                  'p10': g.quantile(.1), 'p90': g.quantile(.9), 'max': g.max()})
S['fast_share'] = (vc.dur < FAST).groupby(vc.sec).mean()
S['z_mediana'] = robust_z(S.mediana).values
S['fast_n'] = (vc.dur < FAST).groupby(vc.sec).sum()

# KS distance vs pooled distribution on an integer-second grid
GRID = 901
codes, uniq = pd.factorize(vc.sec)
x = vc.dur.clip(0, GRID - 1).astype(int).to_numpy()
M = np.zeros((len(uniq), GRID), dtype=np.float32); np.add.at(M, (codes, x), 1)
Fs = M.cumsum(1) / M.sum(1, keepdims=True)
Fp = M.sum(0).cumsum() / M.sum()
D = np.abs(Fs - Fp).max(1)
ks = pd.DataFrame({'ks_D': D}, index=uniq)
S = S.join(ks)
S['ks_p'] = stats.kstwobign.sf(S.ks_D * np.sqrt(S.n))
alpha = 0.01 / len(S)

S['flag_mediana'] = S.z_mediana.abs() > Z
S['z_ks'] = robust_z(S.ks_D).values
S['flag_forma'] = (S.ks_p < alpha) & (S.z_ks > Z)    # significant AND an outlier among sections
print(f'KS significant (Bonferroni): {(S.ks_p < alpha).sum():,} sections — sections legitimately differ '
      f'(voter profile, polling place), so only KS-distance outliers are flagged')
S['flag_fast'] = S.fast_n >= 2
S['n_flags'] = S[['flag_mediana', 'flag_forma', 'flag_fast']].sum(1)
print(f'{len(S):,} sections; section median of medians {S.mediana.median():.0f}s, MAD-sd {(S.mediana - S.mediana.median()).abs().median() * 1.4826:.1f}s')
print(S[['flag_mediana', 'flag_forma', 'flag_fast']].sum().to_string())
print('any flag:', (S.n_flags > 0).sum())
del g, M, Fs, x, codes                                # free memory (SP: ~30 M voters)
S[['n', 'mediana', 'p10', 'p90', 'fast_share', 'ks_D']].describe().T
""")

code(r"""
fig, axs = plt.subplots(1, 3, figsize=(14, 3.8))
axs[0].hist(S.mediana, bins=60, **HIST); axs[0].set(title='Section median voting time', xlabel='seconds', ylabel='sections')
axs[1].hist(S.fast_share * 100, bins=60, **HIST); axs[1].set(title=f'Share of votes < {FAST}s per section', xlabel='%')
axs[1].set_yscale('log')
ok, fl = S[S.n_flags == 0], S[S.n_flags > 0]
axs[2].scatter(ok.n, ok.mediana, s=8, color=GREY, alpha=.4, lw=0, label='normal')
axs[2].scatter(fl.n, fl.mediana, s=18, color=PAL[1], edgecolor='white', lw=.5, label='flagged')
axs[2].set(title='Median vs voters per section', xlabel='computed votes', ylabel='median (s)'); axs[2].legend()
plt.tight_layout(); plt.show()
""")

code(r"""
cols = ['n', 'mediana', 'p10', 'p90', 'fast_n', 'z_mediana', 'ks_D', 'z_ks', 'ks_p', 'n_flags']
odd = S[S.n_flags > 0].sort_values(['n_flags', 'ks_D'], ascending=False)
odd[cols].join(sec[['urnas', 'n_arq', 'n_suspensa']]).head(30)
""")

code(r"""
# small multiples: the 8 most unusual sections (largest KS distance) vs the UF-wide distribution
top = S.sort_values('ks_D', ascending=False).head(8).index
bins = np.arange(0, 302, 6)
pool, _ = np.histogram(vc.dur.clip(upper=300), bins=bins, density=True)
fig, axs = plt.subplots(2, 4, figsize=(15, 6), sharex=True)
for ax, s in zip(axs.flat, top):
    d = vc.loc[vc.sec == s, 'dur'].clip(upper=300)
    ax.hist(d, bins=bins, density=True, **HIST)
    ax.step(bins[:-1], pool, where='post', color='#191919', lw=1.2)
    r = S.loc[s]
    ax.set_title(f'{s}  n={r.n:.0f}  med={r.mediana:.0f}s  D={r.ks_D:.2f}', fontsize=9)
axs[0, 0].legend([f'{UF} pooled', 'section'], fontsize=8)
for ax in axs[1]: ax.set_xlabel('seconds (clipped at 300)')
plt.suptitle('Most unusual sections — voting-time distribution', x=0.01, ha='left', fontweight='bold')
plt.tight_layout(); plt.show()
""")

code(r"""
# by electoral zone: spread of section medians
zs = S.assign(zona=S.index.str[:4])
order = zs.groupby('zona').mediana.median().sort_values().index
if len(order) > 30:
    order = order[:15].append(order[-15:])                  # 15 fastest + 15 slowest zonas
fig, ax = plt.subplots(figsize=(13, 3.8))
ax.boxplot([zs.loc[zs.zona == z, 'mediana'] for z in order], tick_labels=order, showfliers=True,
           flierprops=dict(marker='o', ms=3, markerfacecolor=PAL[1], markeredgecolor='white'),
           medianprops=dict(color=PAL[0], lw=2), boxprops=dict(color=GREY), whiskerprops=dict(color=GREY), capprops=dict(color=GREY))
ax.set(title='Section median voting time by zona' + (' (15 lowest + 15 highest)' if zs.zona.nunique() > 30 else ''), xlabel='zona', ylabel='seconds')
ax.tick_params(axis='x', rotation=90)
plt.tight_layout(); plt.show()
""")

# ---------------------------------------------------------------- 2. post-17h
md(r"""
## 2. Post-closing voting (17h; in 2T also 19h)

Voting officially ends at 17:00, but voters already in line still vote. A voter counts as **post-17h** if *Eleitor foi habilitado*
is at or after 17:00:00. Section closing time is *Inicio do Encerramento*.

**2nd round: voting extended to 19h.** Part of the sections stayed open until 19:00. The log does not record the extension, so a section
counts as **postergada** when its closing started at 18:45 or later (local time). Both criteria are reported in 2T:

* **17h** — as in 1T, applied to the sections that were *not* extended (for postergadas, voters 17h–19h are expected);
* **19h** — voters enabled at or after 19:00, in any section: after the extended closing only the queue may still vote.
""")

code(r"""
p17 = v[v.pos17]
sec['pos17'] = p17.groupby('sec').size().reindex(sec.index, fill_value=0)
sec['pos17_share'] = sec.pos17 / sec.eleitores
sec['ultimo_voto'] = v.groupby('sec').t_end.max()
sec['min_ultimo'] = (sec.ultimo_voto - T17).dt.total_seconds() / 60
sec['min_encerr'] = (sec.t_encerr - T17).dt.total_seconds() / 60

print(f'post-17h voters: {len(p17):,} = {len(p17) / len(v):.2%} of {len(v):,}')
print(f'sections with any post-17h voter: {(sec.pos17 > 0).sum():,} / {len(sec):,} ({(sec.pos17 > 0).mean():.1%})')
print(f'voters enabled before 08:00: {(v.t_hab < D0 + pd.Timedelta(hours=8)).sum()} | '
      f'before the section was ready ("Urna pronta"): {(v.t_hab < v.sec.map(sec.t_pronta)).sum()}')
print(f'sections closed (Inicio do Encerramento) before closing time: {(sec.t_encerr < T17).sum()}')
antes = v.t_hab < v.sec.map(sec.t_pronta)
if antes.any():
    # t_pronta = first "Urna pronta" of the section; voters before it usually come from an archived log (contingency urna)
    print('sections with voters enabled before "Urna pronta":')
    display(antes.groupby(v.sec).sum().loc[lambda s: s > 0].rename('eleitores_antes').to_frame()
            .join(sec[['t_pronta', 'n_arq', 'urnas', 'eleitores']]).sort_values('eleitores_antes', ascending=False).head(15))
sec[['pos17', 'pos17_share', 'min_ultimo', 'min_encerr']].describe(percentiles=[.25, .5, .75, .9, .95, .99]).T
""")

code(r"""
# 2nd round: 17h criterion only on sections not extended, 19h criterion on all sections
sec['pos19'] = v[v.pos19].groupby('sec').size().reindex(sec.index, fill_value=0)
sec['min_ultimo19'] = sec.min_ultimo - 120
if TURNO == 2:
    np_ = ~sec.postergada
    print(f'sections extended to 19h (closing started ≥ 18:45): {sec.postergada.sum():,} of {len(sec):,}; '
          f'their voters after 17h: {sec.loc[sec.postergada, "pos17"].sum():,}')
    print(f'17h criterion, sections not extended: {sec.loc[np_, "pos17"].sum():,} voters after 17h in {(sec.loc[np_, "pos17"] > 0).sum():,} sections; '
          f'last vote ≥ 1 h after 17h: {(sec.loc[np_, "min_ultimo"] >= 60).sum()}')
    print(f'19h criterion, all sections: {sec.pos19.sum():,} voters after 19h in {(sec.pos19 > 0).sum():,} sections; '
          f'last vote ≥ 30 min after 19h: {(sec.min_ultimo19 >= 30).sum()}')
    if sec.postergada.any():
        display(sec[sec.postergada].groupby('municipio').agg(secoes=('eleitores', 'size'), pos17=('pos17', 'sum'), pos19=('pos19', 'sum'))
                .sort_values('secoes', ascending=False).head(15))
    display(sec[sec.pos19 > 0].sort_values('pos19', ascending=False)[['eleitores', 'postergada', 'pos17', 'pos19', 'ultimo_voto', 'min_ultimo19', 't_encerr']].head(20))
else:
    print('1st round: single 17h closing (no extension)')
""")

code(r"""
fig, axs = plt.subplots(1, 3, figsize=(14, 3.8))
axs[0].hist(sec.pos17, bins=np.arange(0, sec.pos17.max() + 2), **HIST)
axs[0].set(title='Post-17h voters per section', xlabel='voters', ylabel='sections'); axs[0].set_yscale('log')
axs[1].hist(sec.min_ultimo.dropna(), bins=np.arange(-60, sec.min_ultimo.max() + 2, 2), **HIST)
axs[1].set(title='Last vote computed (min after 17:00)', xlabel='minutes'); axs[1].set_yscale('log')
axs[2].hist(sec.min_encerr.dropna(), bins=np.arange(0, sec.min_encerr.max() + 2, 2), **HIST)
axs[2].set(title='Closing started (min after 17:00)', xlabel='minutes'); axs[2].set_yscale('log')
plt.tight_layout(); plt.show()

# UF-wide: voters enabled per minute around closing time
m = ((v.t_hab - v.sec.map(T17)).dt.total_seconds() // 60)
m = m[(m >= -60) & (m <= 90)].value_counts().sort_index()
fig, ax = plt.subplots(figsize=(13, 3.4))
ax.bar(m.index, m.values, width=.9, color=[PAL[1] if i >= 0 else PAL[0] for i in m.index], edgecolor='white', lw=.3)
ax.set(title=f'Voters enabled per minute around closing time {T17.mode()[0]:%H:%M} (orange = after closing)', xlabel='minutes from closing', ylabel='voters')
plt.tight_layout(); plt.show()
""")

code(r"""
# pre vs post 17h: voting time, enabling time, interval between voters
cmp = v[v.desfecho == 'computado'].groupby('pos17')[['dur', 'dur_hab']].median()
cmp.index = cmp.index.map({False: 'before 17h', True: 'after 17h'})
print('medians (s):'); print(cmp.to_string())
print('\nenabling type share:'); print(pd.crosstab(v.pos17, v.hab_cat, normalize='index').rename(index={False: 'before 17h', True: 'after 17h'}).to_string(float_format='{:.2%}'.format))
""")

code(r"""
# unusual post-17h tails: many post-17h voters, or a high post-17h share, or very late last vote
sec['z_pos17'] = robust_z(sec.pos17_share).values
cols = ['eleitores', 'pos17', 'pos17_share', 'z_pos17', 't_pronta', 'ultimo_voto', 'min_ultimo', 't_encerr', 'n_suspensa', 'n_arq']
sec.sort_values('pos17', ascending=False)[cols].head(20)
""")

code(r"""
print('sections with last vote > 30 min after 17:00:', (sec.min_ultimo > 30).sum())
print('sections with closing > 60 min after 17:00:', (sec.min_encerr > 60).sum())
sec[(sec.min_encerr > 60)].sort_values('min_encerr', ascending=False)[cols + ['min_encerr']].head(20)
""")

# ---------------------------------------------------------------- 3. time between voters
md(r"""
## 3. Time between voters

Within each section (and each log file, so a contingency urna switch does not create a fake gap), in record order:

* **interval** = `t_hab[i] − t_hab[i−1]`: time between consecutive voters being enabled (the throughput cadence);
* **idle** = `t_hab[i] − t_end[i−1]`: from the previous vote being computed to the next voter being enabled
  (poll-worker turnaround + empty queue).

All enabled voters are used, including suspended ones.
""")

code(r"""
grp = v.groupby(['sec', 'arq'], sort=False)
v['intervalo'] = grp.t_hab.diff().dt.total_seconds()
v['ocioso'] = (v.t_hab - grp.t_end.shift()).dt.total_seconds()
del grp
iv = v.intervalo.dropna()
print(f'intervals: {len(iv):,}; negative (clock moved back): {(iv < 0).sum()}; zero: {(iv == 0).sum()}; '
      f'> 30 min: {(iv > 1800).sum():,}; > 1 h: {(iv > 3600).sum():,}')
pd.concat([describe(iv).rename(index={'intervalo': 'interval (s)'}),
           describe(v.ocioso.dropna()).rename(index={'ocioso': 'idle (s)'})])
""")

code(r"""
fig, (a1, a2) = plt.subplots(1, 2, figsize=(13, 4))
pos = iv[iv > 0]
a1.hist(pos, bins=np.logspace(0, np.log10(pos.max()), 90), **HIST); a1.set_xscale('log')
for q, lab in [(.5, 'median'), (.9, 'p90')]:
    x_ = pos.quantile(q); a1.axvline(x_, color='#191919', lw=1, ls='--'); a1.text(x_ * 1.08, a1.get_ylim()[1] * .9, f'{lab} {x_:.0f}s', fontsize=9)
a1.set(title='Interval between consecutive voters (log x)', xlabel='seconds', ylabel='intervals')
idle = v.ocioso.dropna()
a2.hist(idle.clip(-10, 600), bins=np.arange(-10, 602, 5), **HIST)
a2.set(title='Idle: previous vote computed → next enabled (clipped 600 s)', xlabel='seconds')
plt.tight_layout(); plt.show()
del pos, idle, iv
""")

code(r"""
h = v.groupby('hora').intervalo.quantile([.25, .5, .75]).unstack()
fig, ax = plt.subplots(figsize=(11, 3.5))
ax.fill_between(h.index, h[.25], h[.75], color=PAL[0], alpha=.18, lw=0, label='IQR')
ax.plot(h.index, h[.5], color=PAL[0], lw=2, marker='o', ms=5, label='median')
ax.set(title='Interval between voters by hour', xlabel='hour', ylabel='seconds'); ax.set_yscale('log'); ax.legend()
plt.tight_layout(); plt.show()
""")

md(r"""
### 3.1 Sections with unusual cadence

* **longest gap**: largest interval inside a section during voting hours (possible interruption, machine swap, empty section);
* **regularity**: coefficient of variation of intervals. Human queues are irregular, so a very low CV is unusual;
* **median interval** robust z.
""")

code(r"""
gi = v[v.intervalo > 0].groupby('sec').intervalo
C = pd.DataFrame({'n': gi.size(), 'med_int': gi.median(), 'max_int_min': gi.max() / 60,
                  'cv': gi.std() / gi.mean()})
C['z_med_int'] = robust_z(C.med_int).values
C['z_cv'] = robust_z(C.cv).values
C = C.join(sec[['n_suspensa', 'n_arq', 'eleitores']])
print(C[['med_int', 'max_int_min', 'cv']].describe().T.to_string())

fig, axs = plt.subplots(1, 3, figsize=(14, 3.6))
axs[0].hist(C.med_int, bins=60, **HIST); axs[0].set(title='Section median interval', xlabel='seconds', ylabel='sections')
axs[1].hist(C.max_int_min, bins=60, **HIST); axs[1].set(title='Section longest gap', xlabel='minutes'); axs[1].set_yscale('log')
axs[2].hist(C.cv, bins=60, **HIST); axs[2].set(title='Section CV of intervals', xlabel='CV')
plt.tight_layout(); plt.show()
del gi
""")

code(r"""
print('longest gaps:')
display(C.sort_values('max_int_min', ascending=False).head(12))
print('most regular cadence (lowest CV, ≥ 50 voters):')
display(C[C.n >= 50].sort_values('cv').head(12))
""")

# ---------------------------------------------------------------- 4. habilitação
md(r"""
## 4. Voter enabling (habilitação): biometric vs manual

Categories, from the events of each voter between the identifier being typed and *Eleitor foi habilitado*:

* **Biométrica** — *Tipo de habilitação do eleitor [biométrica]*;
* **Manual – falha biométrica** — fingerprint attempted (`n_digital > 0`) then *habilitação manual* (personal data checked)
  and/or a poll worker enabled the voter with their own fingerprint;
* **Manual – sem biometria** — no fingerprint requested: voter without biometrics on file (birth year checked, *Ano de nascimento … igual ao do cadastro*).
""")

code(r"""
cat_order = tse_log.HAB_CATS + ['Outro']
t = v.hab_cat.value_counts().reindex(cat_order, fill_value=0)
tab = pd.DataFrame({'voters': t, 'share': t / t.sum()})
tab['median enabling time (s)'] = v.groupby('hab_cat').dur_hab.median()
tab['median voting time (s)'] = v[v.desfecho == 'computado'].groupby('hab_cat').dur.median()
tab['mesário fingerprint'] = v.groupby('hab_cat').mesario_hab.mean()
display(tab.style.format({'voters': '{:,}', 'share': '{:.2%}', 'mesário fingerprint': '{:.1%}',
                          'median enabling time (s)': '{:.0f}', 'median voting time (s)': '{:.0f}'}))

fig, ax = plt.subplots(figsize=(10, 2.6))
tt = tab[tab.voters > 0].iloc[::-1]
ax.barh(tt.index, tt.share * 100, color=PAL[0], height=.6)
for i, (s_, n_) in enumerate(zip(tt.share, tt.voters)):
    ax.text(s_ * 100 + .8, i, f'{s_:.1%}  ({n_:,})', va='center', fontsize=9)
ax.set(title='Enabling type — share of voters', xlabel='%'); ax.set_xlim(0, 105); ax.grid(axis='y', visible=False)
plt.tight_layout(); plt.show()
""")

code(r"""
fig, (a1, a2) = plt.subplots(1, 2, figsize=(13, 4))
bins = np.arange(0, 182, 3)
for c, col in zip(cat_order[:3], PAL):
    d = v.loc[v.hab_cat == c, 'dur_hab'].dropna().clip(0, 180)
    a1.hist(d, bins=bins, density=True, histtype='step', lw=2, color=col, label=c)
a1.set(title='Enabling time: identifier typed → enabled (clipped 180 s)', xlabel='seconds', ylabel='density'); a1.legend(fontsize=8)
nd = v.loc[v.hab_cat == 'Biométrica', 'n_digital'].clip(upper=6).value_counts(normalize=True).sort_index()
a2.bar(nd.index.astype(str), nd.values * 100, color=PAL[0], width=.6)
for i, val in enumerate(nd.values): a2.text(i, val * 100 + 1, f'{val:.1%}', ha='center', fontsize=9)
a2.set(title='Biometric voters: fingerprint requests until match', xlabel='requests (6 = 6+)', ylabel='%')
plt.tight_layout(); plt.show()
""")

code(r"""
# by hour: does manual enabling grow with fatigue / queues?
hh = pd.crosstab(v.hora, v.hab_cat, normalize='index')[[c for c in cat_order if c in v.hab_cat.unique()]]
fig, ax = plt.subplots(figsize=(11, 3.4))
for c, col in zip(hh.columns[1:], PAL[1:]):
    ax.plot(hh.index, hh[c] * 100, lw=2, marker='o', ms=5, color=col, label=c)
ax.set(title='Manual enabling share by hour', xlabel='hour', ylabel='% of voters'); ax.legend(fontsize=8)
plt.tight_layout(); plt.show()
""")

md(r"""
### 4.1 Sections with unusual enabling profiles

Per section: share of biometric enabling, share of manual after biometric failure (high values may mean a faulty reader or
low-quality fingerprints), share of manual enabling done with a poll worker's fingerprint. Flags use robust z with `|z| > Z` (3.5).
""")

code(r"""
H = pd.crosstab(v.sec, v.hab_cat)
H = H.reindex(columns=[c for c in cat_order if c in H.columns], fill_value=0)
Hs = H.div(H.sum(1), axis=0)
E = pd.DataFrame({'eleitores': H.sum(1),
                  'biom_share': Hs.get('Biométrica', 0),
                  'falha_share': Hs.get('Manual – falha biométrica', 0),
                  'sem_biom_share': Hs.get('Manual – sem biometria', 0),
                  'mesario_n': v.groupby('sec').mesario_hab.sum(),
                  'dig_med': v[v.hab_cat == 'Biométrica'].groupby('sec').n_digital.mean()})
for c in ['biom_share', 'falha_share', 'sem_biom_share', 'dig_med']:
    E['z_' + c] = robust_z(E[c]).values
E['flag'] = (E.z_biom_share < -Z) | (E.z_falha_share > Z) | (E.z_sem_biom_share > Z) | (E.z_dig_med > Z)
print(E[['biom_share', 'falha_share', 'sem_biom_share', 'dig_med']].describe(percentiles=[.01, .05, .5, .95, .99]).T.to_string())
print('\nflagged sections:', E.flag.sum())

fig, axs = plt.subplots(1, 3, figsize=(14, 3.6))
axs[0].hist(E.biom_share * 100, bins=60, **HIST); axs[0].set(title='Biometric share per section', xlabel='%', ylabel='sections')
axs[1].hist(E.falha_share * 100, bins=60, **HIST); axs[1].set(title='Manual after biometric failure', xlabel='%'); axs[1].set_yscale('log')
axs[2].hist(E.dig_med.dropna(), bins=60, **HIST); axs[2].set(title='Mean fingerprint requests (biometric voters)', xlabel='requests'); axs[2].set_yscale('log')
plt.tight_layout(); plt.show()
""")

code(r"""
E.sort_values('falha_share', ascending=False).head(20)
""")

code(r"""
# by zona
zE = E.assign(zona=E.index.str[:4])
order = zE.groupby('zona').biom_share.median().sort_values().index
if len(order) > 30:
    order = order[:15].append(order[-15:])                  # 15 lowest + 15 highest biometric share
fig, ax = plt.subplots(figsize=(13, 3.8))
ax.boxplot([zE.loc[zE.zona == z, 'biom_share'] * 100 for z in order], tick_labels=order,
           flierprops=dict(marker='o', ms=3, markerfacecolor=PAL[1], markeredgecolor='white'),
           medianprops=dict(color=PAL[0], lw=2), boxprops=dict(color=GREY), whiskerprops=dict(color=GREY), capprops=dict(color=GREY))
ax.set(title='Biometric enabling share per section, by zona' + (' (15 lowest + 15 highest)' if zE.zona.nunique() > 30 else ''), xlabel='zona', ylabel='%')
ax.tick_params(axis='x', rotation=90)
plt.tight_layout(); plt.show()
""")

# ---------------------------------------------------------------- 5. between confirmations
md(r"""
## 5. Time between candidate confirmations

From `dt1..dt6` (seconds from *Eleitor foi habilitado* to each *Voto confirmado para [cargo]*), on full ballots.
Steps: enabled → 1st office, then each office → next. Log resolution is **1 second**, so 0 s means "same second".

A **"robotic" vote** has all office→office steps ≤ `ROBO` seconds: typing a number and confirming takes a human several
seconds per office, even with *voto nulo/branco*.
""")

code(r"""
ROBO = 2
dt = vc[tse_log.DT_COLS[:NCONF]].to_numpy(dtype=float)                # n × NCONF
steps = np.diff(np.hstack([np.zeros((len(dt), 1)), dt]), axis=1)
nome = []                                                             # 'Senador' twice -> 'Senador 1', 'Senador 2'
for i, c in enumerate(CARGOS):
    nome.append(f'{c} {CARGOS[:i + 1].count(c)}' if CARGOS.count(c) > 1 else c)
LAB = [f'enabled → {nome[0]}'] + [f'{a} → {b}' for a, b in zip(nome, nome[1:])]
ST = pd.DataFrame(steps, columns=LAB, index=vc.index)
ST.describe(percentiles=[.01, .05, .25, .5, .75, .95, .99]).T
""")

code(r"""
fig, axs = plt.subplots(int(np.ceil(NCONF / 3)), 3, figsize=(15, 3 * np.ceil(NCONF / 3)), sharex=True, squeeze=False)
for ax, c in zip(axs.flat, LAB):
    s_ = ST[c].clip(0, 60)
    ax.hist(s_, bins=np.arange(0, 62, 1), **HIST)
    ax.axvline(ST[c].median(), color='#191919', lw=1, ls='--')
    ax.set_title(f'{c}  (median {ST[c].median():.0f}s)', fontsize=9)
for ax in axs.flat[len(LAB):]: ax.set_visible(False)
for ax in axs[-1]: ax.set_xlabel('seconds (clipped at 60)')
plt.suptitle('Time between confirmations, full ballots', x=0.01, ha='left', fontweight='bold')
plt.tight_layout(); plt.show()

fig, ax = plt.subplots(figsize=(11, 3.4))
ax.hist((vt.t_end - vt.t_hab).dt.total_seconds().clip(0, 120), bins=np.arange(0, 122, 2), **HIST)
ax.set(title='Presidente-only ballots: enabled → computed (clipped 120 s)', xlabel='seconds', ylabel='voters')
plt.tight_layout(); plt.show()
del vt
""")

code(r"""
inter = ST[LAB[1:]]
vc = vc.assign(step_max=inter.max(1), step_min=inter.min(1), step_std=inter.std(1), first_step=ST[LAB[0]],
               robo=(inter.max(1) <= ROBO))
print(f'robotic votes (all office steps ≤ {ROBO}s): {vc.robo.sum():,} ({vc.robo.mean():.3%})')
print('distribution of the slowest office step per vote:')
print(vc.step_max.clip(upper=10).value_counts(normalize=True).sort_index().to_string(float_format='{:.3%}'.format))

R = pd.DataFrame({'n': vc.groupby('sec').size(), 'robo_n': vc.groupby('sec').robo.sum(),
                  'robo_share': vc.groupby('sec').robo.mean(), 'step_med': inter.median(1).groupby(vc.sec).median()})
R['z_robo'] = robust_z(R.robo_share).values
R['z_step'] = robust_z(R.step_med).values
R['flag_robo'] = (R.robo_n >= 3) & ((R.robo_share > R.robo_share.quantile(.999)) | (R.z_robo > Z))
R['flag_step'] = R.z_step < -Z
print(f"\nsections with ≥1 robotic vote: {(R.robo_n > 0).sum():,}; flagged (robotic share): {R.flag_robo.sum()}; flagged (fast median step): {R.flag_step.sum()}")
R.sort_values('robo_n', ascending=False).head(20)
""")

code(r"""
del ST, inter, steps, dt                                 # n × offices matrices, no longer needed
# robotic votes by hour and their enabling type: do they cluster?
print(pd.crosstab(vc.hab_cat, vc.robo, normalize='index').to_string(float_format='{:.3%}'.format))
rh = vc.groupby('hora').robo.mean() * 100
fig, ax = plt.subplots(figsize=(11, 3.2))
ax.bar(rh.index, rh.values, color=PAL[0], width=.8)
ax.set(title=f'Robotic-vote share by hour (all steps ≤ {ROBO}s)', xlabel='hour', ylabel='% of full ballots')
plt.tight_layout(); plt.show()
""")

# ---------------------------------------------------------------- 6. mesário
md(r"""
## 6. Mesário approvals

When biometric recognition fails (or the voter has no biometrics), a mesário authorises the enabling with their own fingerprint.
Events per voter:

* `t_manual` *Solicitação de dado pessoal … habilitação manual* → `t_mes_req` *Solicita digital do mesário* → `t_hab`;
* `mesario_id`: título in *Mesário # habilitou o eleitor*;
* `mesario_fonte`: where the mesário's fingerprint was matched: `coletados` (*encontrada nos arquivos coletados*: mesários registered on this urna),
  `eleitores` (*encontrada em eleitores*: the mesário votes in this section), `pos_registro`
  (*Digital coletada bate com uma digital gravada após o registro inicial de mesário. Não é possível associar …*: **no mesário ID**).

Mesário events from the section log (`mes` table): *Mesário # registrado*, *já registrado*, *é / não é eleitor da seção*, *habilitou o eleitor*.

**Distance.** The logs carry no geography. **zona** is used here as a first proxy for "far apart". For true distances, join `(zona, secao)` with the TSE
*local de votação* dataset (address / lat-lon).
""")

code(r"""
mh = v[v.mesario_hab].copy()
mh['aprov_mes'] = (mh.t_hab - mh.t_mes_req).dt.total_seconds()     # mesário fingerprint requested -> enabled
mh['aprov_manual'] = (mh.t_hab - mh.t_manual).dt.total_seconds()   # manual flow started -> enabled
print(f'voters enabled by a mesário fingerprint: {len(mh):,} ({len(mh) / len(v):.2%}); with mesário ID: {mh.mesario_id.notna().sum():,}')
print(mh.mesario_fonte.value_counts(dropna=False).to_string(), '\n')
pd.concat([describe(mh.aprov_mes.dropna()).rename(index={'aprov_mes': 'mesário request → enabled (s)'}),
           describe(mh.aprov_manual.dropna()).rename(index={'aprov_manual': 'manual start → enabled (s)'}),
           describe(mh.dur_hab.dropna()).rename(index={'dur_hab': 'identifier → enabled (s)'})])
""")

code(r"""
fig, (a1, a2) = plt.subplots(1, 2, figsize=(13, 3.8))
a1.hist(mh.aprov_mes.dropna().clip(0, 60), bins=np.arange(0, 62, 1), **HIST)
a1.set(title='Mesário approval: fingerprint requested → enabled (clipped 60 s)', xlabel='seconds', ylabel='voters')
a2.hist(mh.dur_hab.dropna().clip(0, 300), bins=np.arange(0, 302, 5), **HIST)
a2.set(title='Mesário-approved voters: identifier → enabled (clipped 300 s)', xlabel='seconds')
plt.tight_layout(); plt.show()
""")

code(r"""
# per section: how much enabling went through mesários, and how concentrated it is
mi = mh.dropna(subset=['mesario_id'])
reg = mes[mes.evento.isin(['registrado', 'ja_registrado', 'eleitor_secao', 'nao_eleitor_secao'])]
reg_keys = set(zip(reg.zona + '-' + reg.secao, reg.mesario_id))
mi = mi.assign(registrado_secao=[k in reg_keys for k in zip(mi.sec, mi.mesario_id)])

P = pd.DataFrame({'eleitores': v.groupby('sec').size(),
                  'mes_hab': mh.groupby('sec').size(),
                  'mes_sem_id': mh[mh.mesario_id.isna()].groupby('sec').size(),
                  'mesarios_distintos': mi.groupby('sec').mesario_id.nunique(),
                  'top_mesario_n': mi.groupby(['sec', 'mesario_id']).size().groupby('sec').max(),
                  'hab_por_nao_registrado': (~mi.registrado_secao).groupby(mi.sec).sum(),
                  'mesarios_registrados': mes[mes.evento == 'registrado'].assign(sec=lambda d: d.zona + '-' + d.secao).groupby('sec').mesario_id.nunique(),
                  }).fillna(0)
P['mes_share'] = P.mes_hab / P.eleitores
P['z_mes_share'] = robust_z(P.mes_share).values
print(f'enablings by a mesário NOT registered/known in that section: {(~mi.registrado_secao).sum():,} of {len(mi):,}')
print(P[['mes_share', 'mesarios_distintos', 'top_mesario_n', 'mesarios_registrados']].describe(percentiles=[.5, .9, .99]).T.to_string())

fig, axs = plt.subplots(1, 2, figsize=(13, 3.6))
axs[0].hist(P.mes_share * 100, bins=60, **HIST); axs[0].set(title='Share of voters enabled by mesário fingerprint, per section', xlabel='%', ylabel='sections'); axs[0].set_yscale('log')
axs[1].hist(P.top_mesario_n, bins=60, **HIST); axs[1].set(title='Enablings by the busiest mesário of each section', xlabel='voters'); axs[1].set_yscale('log')
plt.tight_layout(); plt.show()
P.sort_values('mes_share', ascending=False).head(15)
""")

md(r"""
### 6.1 Same mesário in different sections

Strongest signal: one título enabling voters in **two different sections within minutes**, especially in different zonas.
A mesário is assigned to one section, and the urna only matches mesários registered on it or voters of that section.
""")

code(r"""
M = mi.groupby('mesario_id').agg(habilitacoes=('sec', 'size'), secoes=('sec', 'nunique'), zonas=('zona', 'nunique'),
                                 primeira=('t_hab', 'min'), ultima=('t_hab', 'max'))
reg_m = reg[reg.evento.isin(['registrado', 'ja_registrado'])].assign(sec=lambda d: d.zona + '-' + d.secao)
M = M.join(reg_m.groupby('mesario_id').sec.nunique().rename('secoes_registrado'), how='outer').fillna({'habilitacoes': 0, 'secoes': 0, 'zonas': 0})
print(f'mesários with ≥1 enabling: {(M.habilitacoes > 0).sum():,}; registered somewhere: {M.secoes_registrado.notna().sum():,}')
print('sections where a mesário enabled voters:'); print(M.loc[M.habilitacoes > 0, 'secoes'].value_counts().sort_index().to_string())
print('sections where a mesário was registered:'); print(M.secoes_registrado.value_counts().sort_index().to_string())
multi = M[(M.secoes > 1) | (M.secoes_registrado > 1)].copy()
multi['secoes_lista'] = reg_m.groupby('mesario_id').sec.unique().reindex(multi.index).map(lambda a: ', '.join(sorted(a)) if isinstance(a, np.ndarray) else '')
multi.sort_values(['secoes_registrado', 'secoes', 'habilitacoes'], ascending=False).head(25)
""")

code(r"""
# consecutive enablings by the same mesário that switch section: time between them
e = mi.sort_values(['mesario_id', 't_hab'])[['mesario_id', 'sec', 'zona', 't_hab', 'mesario_fonte']].copy()
gm = e.groupby('mesario_id')
e['sec_ant'], e['zona_ant'], e['t_ant'] = gm.sec.shift(), gm.zona.shift(), gm.t_hab.shift()
X = e[e.sec_ant.notna() & (e.sec != e.sec_ant)].copy()
X['dt_min'] = (X.t_hab - X.t_ant).dt.total_seconds() / 60
X['outra_zona'] = X.zona != X.zona_ant
print(f'section switches by the same mesário: {len(X):,} (different zona: {X.outra_zona.sum():,}); '
      f'< 10 min apart: {(X.dt_min < 10).sum():,}; < 10 min & other zona: {((X.dt_min < 10) & X.outra_zona).sum():,}')
if len(X):
    fig, ax = plt.subplots(figsize=(11, 3.4))
    ax.hist(X.dt_min.clip(upper=600), bins=60, **HIST)
    ax.set(title='Same mesário, consecutive enablings in different sections: minutes apart (clipped 600)', xlabel='minutes', ylabel='switches')
    plt.tight_layout(); plt.show()
X.sort_values(['outra_zona', 'dt_min'], ascending=[False, True]).head(25)
""")

code(r"""
# título UF code (digits 9-10 of the 12-digit título). Caveat: the number keeps the issuing UF after a transfer.
UF_TIT = {'01': 'SP', '02': 'MG', '03': 'RJ', '04': 'RS', '05': 'BA', '06': 'PR', '07': 'CE', '08': 'PE', '09': 'SC', '10': 'GO',
          '11': 'MA', '12': 'PB', '13': 'PA', '14': 'ES', '15': 'PI', '16': 'RN', '17': 'AL', '18': 'MT', '19': 'MS', '20': 'DF',
          '21': 'SE', '22': 'AM', '23': 'RO', '24': 'AC', '25': 'AP', '26': 'RR', '27': 'TO', '28': 'ZZ'}
ids = pd.Series(M.index, index=M.index)
M['uf_titulo'] = ids.str[8:10].map(UF_TIT).fillna('?')
print(f'mesários with a título issued in {UF}: {(M.uf_titulo == UF).mean():.1%}')
print(M.uf_titulo.value_counts().head(10).to_string())
""")

code(r"""
# very fast mesário approvals (request → enabled ≤ 3 s) per mesário
fast_m = mi.assign(rap=mi.aprov_mes <= 3).groupby('mesario_id').agg(n=('rap', 'size'), rapidas=('rap', 'sum'),
                                                                     mediana_s=('aprov_mes', 'median'), secoes=('sec', 'nunique'))
print(f"approvals ≤ 3 s: {int(fast_m.rapidas.sum()):,} of {int(fast_m.n.sum()):,}")
fast_m[fast_m.n >= 10].sort_values('mediana_s').head(15)
""")

# ---------------------------------------------------------------- 6.5 section procedure
md(r"""
## 6.5 Section procedure — zerésima, restarts, closing

Events of the voting application on election day (`tse_log.procedimento`). **Serious** (must be explained by the section's *ata*):

| check | criterion | why |
|---|---|---|
| `zer_ausente` | no *Gerando relatório [ZERÉSIMA]* on election day | the zerésima proves the urna started with zero votes |
| `zer_repetida` | more than one zerésima | the voting application was started again from scratch |
| `zer_apos_voto` | zerésima after the first voter was enabled | votes before the proof of an empty urna |
| `zer_nao_impressa` | zerésima generated but not printed | the paper proof is missing |
| `erro_voto` | *Erro inesperado durante a votação — o voto NÃO foi registrado* | a voter left without the vote recorded |

**Other procedure checks**: zerésima after the official opening (8h Brasília); keyboard test not done; no mesário registered before
*Urna pronta*; voting restarted / urna switched off during voting; ≥ 3 ERRO lines; ≥ 3 *urna na bateria* during voting;
invalid título to suspend a voter; mesário registration limit reached; closing attempted before the time;
closing título not of a mesário registered in the section; BU reprinted.
""")

code(r"""
PR = tse_log.procedimento(sec, mes, v, D0, H_ABRE)
if PR.empty:
    print('cache built by a parser older than v6: no procedure events (rebuild the cache)')
else:
    troca = sec.urnas.fillna('').str.count(',') > 0
    tab = pd.DataFrame({'sections': PR.sum(), '% sections': PR.mean() * 100,
                        '% with urna swap': PR[troca].sum() / PR.sum().replace(0, np.nan) * 100})
    tab.insert(0, 'serious', tab.index.isin(tse_log.PROC_GRAVE))
    display(tab.style.format({'% sections': '{:.2f}', '% with urna swap': '{:.0f}'}))
    zm = (sec.t_pronta - sec.t_zer).dt.total_seconds() / 60
    print('minutes from zerésima to "Urna pronta":'); print(describe(zm.dropna()).to_string())
    fig, ax = plt.subplots(figsize=(11, 3.2))
    ax.hist(((sec.t_zer - D0).dt.total_seconds() / 3600).dropna(), bins=np.arange(4, 12.01, 1 / 12), **HIST)
    ax.set(title='Zerésima time (local)', xlabel='hour', ylabel='sections'); ax.set_yscale('log')
    plt.tight_layout(); plt.show()
    G_ = PR[PR[tse_log.PROC_GRAVE].any(axis=1)]
    print(f'sections with a serious procedure check: {len(G_)}')
    display(G_.apply(lambda r: ', '.join(c for c in PR.columns if r[c]), axis=1).rename('checks').to_frame()
            .join(sec[['eleitores', 't_zer', 't_pronta', 'n_zer', 'n_zer_impr', 'n_reinicio', 'n_erro', 'urnas', 'n_arq']]).head(30))
""")

# ---------------------------------------------------------------- summary
md(r"""
## 7. Summary — sections flagged in any analysis
""")

code(r"""
F = pd.DataFrame(index=sec.index)
F['voto_mediana'] = S.flag_mediana
F['voto_forma_KS'] = S.flag_forma
F['voto_rapido'] = S.flag_fast
p17_ = sec.pos17_share.where(~sec.postergada)                 # 17h criterion: sections not extended to 19h
F['pos17'] = p17_ > p17_.quantile(.99)                         # zero-inflated: top 1% share
if TURNO == 2:
    F['pos19'] = sec.pos19 > 0                                 # 19h criterion: any voter after the extended closing
F['gap_>45min'] = C.max_int_min > 45
F['cadencia_regular'] = C.z_cv < -Z
F['habilitacao'] = E.flag
F['voto_robotico'] = R.flag_robo
F['passo_cargo_rapido'] = R.flag_step
F['mesario_share'] = P.z_mes_share > Z
F['mesario_nao_registrado'] = P.hab_por_nao_registrado >= 3
F['mesario_outra_secao'] = F.index.isin(X.loc[X.dt_min < 60, 'sec']) | F.index.isin(X.loc[X.dt_min < 60, 'sec_ant'])
for c in tse_log.PROC_GRAVE + ['reinicio', 'encerr_tentativa', 'encerr_nao_mesario', 'susp_invalida']:
    if c in PR:
        F['proc_' + c] = PR[c]
F = F.fillna(False).astype(bool)
F['n'] = F.sum(1)
print(F.drop(columns='n').sum().to_string())
print('\nsections with ≥ 2 flags:', (F.n >= 2).sum())
F[F.n >= 2].join(sec[['eleitores', 'urnas', 'n_arq']]).sort_values('n', ascending=False).head(30)
""")

# ---------------------------------------------------------------- 8. investigations
md(r"""
## 8. Investigations

Follow-ups on the most out-of-pattern items above, using the **raw section log** (`tse_log.read_section_log`):

1. the section with the most *O eleitor identificado já votou* alerts;
2. títulos registered as mesário in several sections;
3. the section with the most enablings by an **unidentified mesário fingerprint** (tie → lowest biometric share): timeline of the failures.
""")

md(r"""
### 8.1 Section with the most "eleitor já votou" alerts

*O eleitor identificado já votou* (ALERTA) fires when the mesário types the identifier of someone already marked as having voted
in that section. A few per section are normal (typos, people coming back). Hundreds are not.
""")

code(r"""
print('top sections by "já votou" alerts:')
display(sec.sort_values('n_ja_votou', ascending=False)[['eleitores', 'n_ja_votou', 'n_justif', 'n_impedido', 'urnas', 'n_arq']].head(8))
S_JV = sec.n_ja_votou.idxmax()
L = tse_log.read_section_log(ARQ, *S_JV.split('-'))
LV = L[(L.aplicacao == 'VOTA') & (L.data_hora.dt.normalize() == D0)].reset_index(drop=True)
jv_mask = LV.mensagem.str.startswith('O eleitor identificado j')
jv = LV[jv_mask]
print(f'{S_JV}: {len(jv)} "já votou" alerts, {(LV.mensagem == "Eleitor foi habilitado").sum()} voters enabled; '
      f'first {jv.data_hora.min():%H:%M:%S}, last {jv.data_hora.max():%H:%M:%S}')

# identifier type typed right before each alert
idt = LV.mensagem.where(LV.mensagem.str.startswith('Identificador digitado pelo mes')).ffill()
print('identifier type before the alert:'); print(idt[jv_mask].str.extract(r'\((.*)\)')[0].value_counts().to_string())
gap = jv.data_hora.diff().dt.total_seconds()
print('seconds between consecutive alerts:'); print(gap.describe(percentiles=[.1, .25, .5, .75, .9]).to_string())
""")

code(r"""
b10 = lambda s: s.dt.floor('10min').value_counts().sort_index()
a = b10(jv.data_hora)
h = b10(LV.loc[LV.mensagem == 'Eleitor foi habilitado', 'data_hora'])
idx = a.index.union(h.index)
fig, ax = plt.subplots(figsize=(13, 3.6))
ax.plot(idx, h.reindex(idx, fill_value=0), color=PAL[0], lw=2, label='voters enabled')
ax.plot(idx, a.reindex(idx, fill_value=0), color=PAL[1], lw=2, label='"já votou" alerts')
ax.set(title=f'{S_JV}: events per 10 min', xlabel='time', ylabel='events'); ax.legend()
ax.xaxis.set_major_formatter(plt.matplotlib.dates.DateFormatter('%H:%M'))
plt.tight_layout(); plt.show()
""")

code(r"""
# raw context around the start of the largest burst of alerts
burst = (gap > 120).cumsum()
big = burst.value_counts().idxmax()
p0 = jv.index[burst == big][0]
print(f'largest burst: {(burst == big).sum()} alerts from {jv.data_hora[burst == big].min():%H:%M:%S} to {jv.data_hora[burst == big].max():%H:%M:%S}')
with pd.option_context('display.max_colwidth', 120):
    display(LV.loc[max(p0 - 12, 0):p0 + 18, ['data_hora', 'nivel', 'mensagem']])
""")

code(r"""
# one alert per voter? segment the log by "O voto do eleitor foi computado"
mm = LV.mensagem
segs = pd.DataFrame({'seg': (mm == 'O voto do eleitor foi computado').cumsum(),
                     'jv': mm.str.startswith('O eleitor identificado j'), 'hab': mm == 'Eleitor foi habilitado'})
per = segs.groupby('seg').agg(jv=('jv', 'sum'), hab=('hab', 'sum'))
per = per[per.hab > 0]
print(f'voters: {len(per)}; preceded by exactly one "já votou": {(per.jv == 1).sum()}; alerts per voter: {per.jv.value_counts().to_dict()}')
idt_hab = idt[segs.hab].str.extract(r'\((.*)\)')[0].value_counts()
print('identifier that finally enabled the voter:', idt_hab.to_dict())
""")

md(r"""
**How to read.** A few alerts per section are typos or people coming back. If almost every voter is preceded by **exactly one**
alert during the whole day, it is a systematic operating pattern (e.g. the previous voter's identifier retyped, a fixed identifier
typed first, a CPF lookup problem). The log does not record *which* identifier was typed, so only the section's *ata* / TRE can settle the cause.
Voters enabled normally afterwards means a procedure issue, not extra votes.
""")

md(r"""
### 8.2 Títulos registered as mesário in several sections

Each mesário should be registered (*Mesário # registrado*) on the urna of **one** section. For títulos found in ≥ 2 sections:
where, when, and how far apart in time the registrations in different sections happened.
Registrations minutes apart in different sections need the person to be physically at both urnas.
""")

code(r"""
regm = mes[mes.evento.isin(['registrado', 'ja_registrado'])].assign(sec=lambda d: d.zona + '-' + d.secao)
nsec = regm.groupby('mesario_id').sec.nunique()
print('títulos by number of sections registered:'); print(nsec.value_counts().sort_index().to_string())

r1 = regm.sort_values('t').groupby(['mesario_id', 'sec']).t.min().reset_index()     # first registration per section
r1 = r1[r1.mesario_id.isin(nsec[nsec >= 2].index)].sort_values(['mesario_id', 't'])
r1['sec_ant'] = r1.groupby('mesario_id').sec.shift()
r1['dt_min'] = r1.groupby('mesario_id').t.diff().dt.total_seconds() / 60
r1['outra_zona'] = r1.sec.str[:4] != r1.sec_ant.str[:4]
sw = r1.dropna(subset=['sec_ant'])
print(f'\nregistrations in a different section by the same título: {len(sw)}; different zona: {sw.outra_zona.sum()}; '
      f'< 5 min apart: {(sw.dt_min < 5).sum()}; < 30 min: {(sw.dt_min < 30).sum()}')
fig, ax = plt.subplots(figsize=(11, 3.2))
ax.hist(sw.dt_min.clip(upper=600), bins=60, **HIST)
ax.set(title='Same título, registration in another section: minutes after the previous one (clipped 600)', xlabel='minutes', ylabel='cases')
plt.tight_layout(); plt.show()
""")

code(r"""
# títulos in ≥ 3 sections: full picture per section
hab_n = mi.groupby(['mesario_id', 'sec']).size().rename('n_habilitou')
ev = mes.assign(sec=mes.zona + '-' + mes.secao)
ev_tab = ev.pivot_table(index=['mesario_id', 'sec'], columns='evento', values='t', aggfunc='min')   # first time of each event
top_ids = nsec[nsec >= 3].sort_values(ascending=False).index
T = ev_tab.loc[ev_tab.index.get_level_values(0).isin(top_ids)].join(hab_n).fillna({'n_habilitou': 0})
T = T.join(sec[['eleitores', 'urnas', 't_pronta']], on='sec')
T = T.reset_index().sort_values(['mesario_id', 'registrado'])
cols = [c for c in ['mesario_id', 'sec', 'registrado', 'ja_registrado', 'eleitor_secao', 'nao_eleitor_secao', 'n_habilitou', 'eleitores', 't_pronta', 'urnas'] if c in T]
T[cols]
""")

code(r"""
# the shortest cross-section re-registrations
sw.sort_values('dt_min').head(15)[['mesario_id', 'sec_ant', 'sec', 't', 'dt_min', 'outra_zona']]
""")

code(r"""
# the título registered in the most sections: full event trail
top1 = nsec.idxmax()
mes[mes.mesario_id == top1].sort_values('t').assign(sec=lambda d: d.zona + '-' + d.secao)[['t', 'sec', 'evento']]
""")

md(r"""
**How to read.** Adjacent sections registered 1–3 min apart fit a polling-place support person walking between rooms,
especially if the título never enabled a voter there. Whether a switch is physically plausible depends on the sections sharing a building:
section 8.4 adds the real distance and implied speed.
""")

md(r"""
### 8.3 Section with the most enablings by an unidentified mesário: timeline of biometric failures

Compared with the UF and with sections of the same zona. The question is whether the failures started at a given time
(reader/device problem) or run through the whole day (voter profile / reader quality), and who authorised the manual enablings.
""")

code(r"""
pr_n = v[v.mesario_fonte == 'pos_registro'].groupby('sec').size()
ALVO = E.assign(pr=pr_n.reindex(E.index, fill_value=0)).sort_values(['pr', 'biom_share'], ascending=[False, True]).index[0]
ZONA_ALVO = ALVO[:4]
print(f'target section: {ALVO} — {int(pr_n.get(ALVO, 0))} enablings without mesário ID, biometric share {E.loc[ALVO, "biom_share"]:.1%}')
va = v[v.sec == ALVO].copy()
print(sec.loc[ALVO, ['eleitores', 'urnas', 'n_arq', 't_pronta', 't_encerr', 'n_suspensa', 'n_ja_votou']].to_string())
print('\nenabling type:'); print(va.hab_cat.value_counts().to_string())
print('\nmesário fingerprint source:'); print(va.mesario_fonte.value_counts(dropna=False).to_string())
print('\nmesário IDs that enabled voters here:'); print(va.mesario_id.value_counts().to_string())
print('\nmesários registered on this urna:')
display(mes[(mes.zona + '-' + mes.secao) == ALVO].sort_values('t'))
""")

code(r"""
# rolling biometric share (window = 20 voters) over the day: target vs the 4 same-zona sections with highest failure share and UF level
viz = [ALVO] + [s for s in E[E.index.str.startswith(ZONA_ALVO)].sort_values('falha_share', ascending=False).index if s != ALVO][:4]
fig, (a1, a2) = plt.subplots(2, 1, figsize=(13, 7), sharex=True)
for s, col in zip(viz, PAL):
    d = v[v.sec == s].sort_values('t_hab')
    r = (d.hab_cat == 'Biométrica').rolling(20, min_periods=10).mean() * 100
    a1.plot(d.t_hab, r, lw=2.2 if s == ALVO else 1.3, color=col, label=s)
a1.axhline((v.hab_cat == 'Biométrica').mean() * 100, color=GREY, ls='--', lw=1, label=f'{UF} average')
a1.set(title='Biometric share, rolling 20 voters', ylabel='%'); a1.legend(fontsize=8, ncol=3)
c30 = pd.crosstab(va.t_hab.dt.floor('30min'), va.hab_cat.where(va.mesario_fonte != 'pos_registro', 'Manual – sem ID do mesário'))
bottom = np.zeros(len(c30))
for c, col in zip(c30.columns, PAL):
    a2.bar(c30.index, c30[c], width=pd.Timedelta(minutes=27), bottom=bottom, color=col, label=c, align='edge')
    bottom += c30[c].to_numpy()
a2.set(title=f'{ALVO}: voters per 30 min by enabling type', ylabel='voters'); a2.legend(fontsize=8)
a2.xaxis.set_major_formatter(plt.matplotlib.dates.DateFormatter('%H:%M'))
plt.tight_layout(); plt.show()
""")

code(r"""
# raw-log fingerprint evidence: match scores and capture errors, target vs 3 typical sections of the same zona
import re
typ = E[E.index.str.startswith(ZONA_ALVO) & (E.index != ALVO) & E.falha_share.between(E.falha_share.quantile(.4), E.falha_share.quantile(.6))].index[:3].tolist()
rows = []
for s in [ALVO] + typ:
    Ls = tse_log.read_section_log(ARQ, *s.split('-'))
    Ls = Ls[(Ls.aplicacao == 'VOTA') & (Ls.data_hora.dt.normalize() == D0)]
    m = Ls.mensagem
    sc = m.str.extract(r'Batimento de digitais retornou o score (\d+)')[0].dropna().astype(int)
    rows.append(dict(sec=s, linhas=len(Ls), score_n=len(sc), score_med=sc.median(), score_p10=sc.quantile(.1),
                     nao_corresponde=m.str.startswith('Digital capturada n').sum(),
                     timeout=m.str.startswith('Timeout de reconhecimento').sum(),
                     falha_captura=m.str.contains('Falha na captura').sum(),
                     erro=(Ls.nivel == 'ERRO').sum(), what=(Ls.nivel == 'WHAT').sum(),
                     tentativas=m.str.startswith('Solicita digital. Tentativa').sum(),
                     habilitados=(m == 'Eleitor foi habilitado').sum()))
    if s == ALVO:
        LA = Ls
pd.DataFrame(rows).set_index('sec')
""")

code(r"""
# when did the "no-ID" (pos_registro) mesário enablings happen, and what does the raw log show at the first one?
pr = va[va.mesario_fonte == 'pos_registro']
print(f'no-ID enablings: {len(pr)}' + (f', first {pr.t_hab.min():%H:%M:%S}, last {pr.t_hab.max():%H:%M:%S}' if len(pr) else ''))
LA = LA.reset_index(drop=True)
kk = LA.index[LA.mensagem.str.contains('registro inicial de mes', regex=False)]
if len(kk):
    with pd.option_context('display.max_colwidth', 140):
        display(LA.loc[max(kk[0] - 20, 0):kk[0] + 4, ['data_hora', 'nivel', 'mensagem']])
""")

md(r"""
**How to read.** Failures spread over the whole day point to the reader / capture quality. Failures starting at a given time point to an incident
(reader swap, contingency). No-ID enablings happen when, after the voter fails 4 times, the mesário's fingerprint **does not match any registered mesário**
(*Biometria coletada não é do mesário …*). The urna then stores it as a new file and later matches it
(*Digital coletada bate com uma digital gravada após o registro inicial de mesário …*). The authorising fingerprint then belongs to **no identified mesário**.
The urna keeps mesário fingerprints (`wsqmes.jez`), so the TRE can verify who it was.
""")

md(r"""
### 8.4 Physical distance between sections (TSE *local de votação*)

The logs carry no location. The TSE open-data file **eleitorado_local_votacao_2026.zip** has one row per *seção* in Brazil, with
polling-place name, address and latitude/longitude:

`https://cdn.tse.jus.br/estatistica/sead/odsele/eleitorado_locais_votacao/eleitorado_local_votacao_2026.zip` (~167 MB)

Catalogue page: https://dadosabertos.tse.jus.br/ (dataset *Eleitorado – local de votação*). Unzipped into `data/eleitorado_local_votacao_2026/`
(one CSV per UF + `_BRASIL`). One row per section **and turno**. *Agregada* sections vote on the urna of their `NR_SECAO_PRINCIPAL`,
which is why the CSV has more sections than there are logs.

Used for:
* real distance (haversine) and implied speed for the same título in different sections (6.1 enablings, 8.2 registrations);
* whether flagged sections cluster in the same polling place (a local cause: building, voter profile, equipment batch);
* **turnout** per urna = voters enabled / eligible (`QT_ELEITOR_SECAO` of principal + agregadas).
""")

code(r"""
# sec, sec_urna (agregada -> urna of its principal), aptos (QT_ELEITOR_ELEICAO_FEDERAL, incl. voters in transit), local_id, lat/lon
loc = tse_log.load_locais(UF, TURNO)
agreg = loc.agregada

# one row per urna (= per log): location of the principal, eligible voters summed over principal + agregadas
U = loc[~agreg].set_index('sec')[['local_id', 'NM_LOCAL_VOTACAO', 'DS_ENDERECO', 'NM_BAIRRO', 'DS_TIPO_LOCAL', 'lat', 'lon']]
U['aptos'] = loc.groupby('sec_urna').aptos.sum()
U['n_agregadas'] = agreg.groupby(loc.sec_urna).sum()
print(f'CSV sections (turno {TURNO}): {len(loc):,} — principal: {(~agreg).sum():,}, agregada: {agreg.sum():,}')
print(f'log sections matched: {sec.index.isin(U.index).sum():,} / {len(sec):,}; without coordinates: {U.loc[U.index.intersection(sec.index), "lat"].isna().sum()}')
print(f'polling places: {U.local_id.nunique():,}; sections per place (median): {U.groupby("local_id").size().median():.0f}')

def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * np.arcsin(np.sqrt(a))

def add_geo(df, a='sec_ant', b='sec', dt='dt_min'):
    # distance, same polling place and implied speed between two sections of the same título
    A, B = U.reindex(df[a]), U.reindex(df[b])
    df = df.copy()
    df['local_ant'] = A.NM_LOCAL_VOTACAO.to_numpy(); df['local'] = B.NM_LOCAL_VOTACAO.to_numpy()
    df['mesmo_local'] = A.local_id.to_numpy() == B.local_id.to_numpy()
    df['dist_km'] = haversine_km(A.lat.to_numpy(), A.lon.to_numpy(), B.lat.to_numpy(), B.lon.to_numpy())
    df['kmh'] = df.dist_km / (df[dt] / 60).clip(lower=1 / 60)
    return df

def speed_class(df):
    # travel needed between the two sections: same building / on foot / needs a vehicle (> 15 km/h) / implausible (> 100 km/h)
    return np.select([df.mesmo_local, df.kmh <= 6, df.kmh <= 15, df.kmh <= 100],
                     ['mesmo local', 'a pé (≤ 6 km/h)', 'bicicleta/veículo (6–15 km/h)', 'veículo (15–100 km/h)'],
                     'implausível (> 100 km/h)')
""")

code(r"""
# 8.2 registrations of the same título in different sections, now with distance
swg = add_geo(sw)
print(f'cross-section registrations: {len(swg)}; same polling place: {swg.mesmo_local.sum()}; different place: {(~swg.mesmo_local).sum()}')
print(swg.loc[~swg.mesmo_local, ['dist_km', 'dt_min', 'kmh']].describe(percentiles=[.5, .9]).T.to_string())
swg['deslocamento'] = speed_class(swg)
print('\nby required travel speed:'); print(swg.deslocamento.value_counts().to_string())
cols = ['mesario_id', 'sec_ant', 'sec', 't', 'dt_min', 'dist_km', 'kmh', 'deslocamento', 'local_ant', 'local']
with pd.option_context('display.max_colwidth', 45):
    display(swg[~swg.mesmo_local].sort_values('kmh', ascending=False)[cols].head(20))
""")

code(r"""
# the 6-section título: route with places
r6 = r1[r1.mesario_id == top1].copy()
r6 = add_geo(r6.assign(sec_ant=r6.sec_ant.fillna(r6.sec)))
with pd.option_context('display.max_colwidth', 50):
    display(r6[['sec', 't', 'dt_min', 'dist_km', 'kmh', 'mesmo_local', 'local']])
""")

code(r"""
# 6.1 enablings by the same mesário in different sections, with distance
if len(X):
    Xg = add_geo(X)
    Xg['deslocamento'] = speed_class(Xg)
    print(Xg.deslocamento.value_counts().to_string())
    with pd.option_context('display.max_colwidth', 45):
        display(Xg.sort_values('kmh', ascending=False)[['mesario_id', 'sec_ant', 'sec', 't_hab', 'dt_min', 'dist_km', 'kmh', 'deslocamento', 'local_ant', 'local']].head(25))
""")

code(r"""
# turnout per urna: voters enabled / eligible
sec['aptos'] = U.aptos.reindex(sec.index)
sec['comparecimento'] = sec.eleitores / sec.aptos
tq = sec.comparecimento.dropna()
print(describe(tq).to_string())
sec['z_comp'] = robust_z(sec.comparecimento).values
print(f"\nturnout > 100%: {(tq > 1).sum()}; > 95%: {(tq > .95).sum()}; |z| > {Z}: {(sec.z_comp.abs() > Z).sum()}")
if (tq > 1).any():
    print('turnout above 100% (voters enabled > eligible incl. transit):')
    display(sec.loc[tq[tq > 1].index, ['eleitores', 'aptos', 'comparecimento', 'n_arq', 'urnas']].join(U[['n_agregadas', 'DS_TIPO_LOCAL', 'NM_LOCAL_VOTACAO']]))
fig, ax = plt.subplots(figsize=(11, 3.4))
ax.hist(tq * 100, bins=80, **HIST)
ax.axvline(tq.median() * 100, color='#191919', lw=1, ls='--'); ax.text(tq.median() * 100 + .5, ax.get_ylim()[1] * .9, f'median {tq.median():.1%}', fontsize=9)
ax.set(title='Turnout per urna (voters enabled / eligible)', xlabel='%', ylabel='sections')
plt.tight_layout(); plt.show()
with pd.option_context('display.max_colwidth', 40):
    display(sec.join(U[['NM_LOCAL_VOTACAO', 'DS_TIPO_LOCAL', 'n_agregadas']]).loc[sec.z_comp.abs() > Z]
            .sort_values('comparecimento')[['eleitores', 'aptos', 'comparecimento', 'z_comp', 'n_agregadas', 'DS_TIPO_LOCAL', 'NM_LOCAL_VOTACAO']].head(25))
""")

code(r"""
# do flagged sections cluster by polling place?
F['comparecimento'] = (sec.z_comp.abs() > Z).reindex(F.index, fill_value=False)
F['n'] = F.drop(columns='n').sum(1)
flag_cols = [c for c in F.columns if c != 'n']
G = F.join(U[['local_id', 'NM_LOCAL_VOTACAO', 'NM_BAIRRO']])
byloc = G.groupby(['local_id', 'NM_LOCAL_VOTACAO', 'NM_BAIRRO']).agg(secoes=('n', 'size'), sinalizadas=('n', lambda s: (s > 0).sum()),
                                                                    sinais=('n', 'sum'))
byloc['share'] = byloc.sinalizadas / byloc.secoes
base = (G.n > 0).mean()
byloc['p_binom'] = stats.binom.sf(byloc.sinalizadas - 1, byloc.secoes, base)   # chance of ≥ this many flagged sections by luck
# which flags drive each place
fl_by = G.groupby(['local_id', 'NM_LOCAL_VOTACAO', 'NM_BAIRRO'])[flag_cols].sum()
byloc['sinais_por_tipo'] = fl_by.apply(lambda r: ', '.join(f'{k}={int(x)}' for k, x in r.items() if x > 0), axis=1)
print(f'{UF} share of flagged sections: {base:.2%}; places: {len(byloc):,}; places with p < 0.001: {(byloc.p_binom < 1e-3).sum()}')
print('flags in places with p < 0.001:'); print(fl_by[byloc.p_binom < 1e-3].sum().loc[lambda s: s > 0].to_string())
with pd.option_context('display.max_colwidth', 60):
    display(byloc.sort_values('p_binom').head(15))
""")

code(r"""
# map: all urnas, flagged ones highlighted
M_ = sec.join(U[['lat', 'lon']]).join(F[['n']])
ok_, fl_ = M_[M_.n.fillna(0) == 0], M_[M_.n.fillna(0) > 0]
fig, ax = plt.subplots(figsize=(9, 7))
ax.scatter(ok_.lon, ok_.lat, s=4, color=GREY, alpha=.35, lw=0, label='sections')
ax.scatter(fl_.lon, fl_.lat, s=14 + 10 * fl_.n, color=PAL[1], edgecolor='white', lw=.5, label='flagged (size = nº of flags)')
for s_ in [ALVO, S_JV]:
    if s_ in M_.index and pd.notna(M_.loc[s_, 'lat']):
        ax.annotate(s_, (M_.loc[s_, 'lon'], M_.loc[s_, 'lat']), xytext=(6, 6), textcoords='offset points', fontsize=9)
ax.set(title=f'{UF} sections — flagged in any analysis', xlabel='longitude', ylabel='latitude'); ax.set_aspect('equal'); ax.legend(loc='lower left')
plt.tight_layout(); plt.show()
""")

md(r"""
**How to read (8.4).**
* **Same título in different sections:** same polling place = support person walking between rooms. Different places → check the implied speed
  (`deslocamento`: on foot ≤ 6 km/h, vehicle 15–100 km/h, implausible > 100 km/h). Registrations before 8h by a support person driving between
  polling places are plausible. **Enablings** in two places during voting hours are not, because the mesário would have left their section.
* **Turnout:** eligible voters include voters in transit (`QT_ELEITOR_ELEICAO_FEDERAL`), so turnout should never exceed 100%. *High* outliers are the
  suspicious direction; *low* outliers usually reflect the place (periphery, rural areas).
* **Clustering by place:** look at `sinais_por_tipo`. If it is driven by voters **without biometrics on file** (voter-registry profile) with normal failure rates,
  the cause is the electorate, not mesário behaviour. Isolated sections that are not part of a cluster are the ones to investigate.
""")

# usage: python src/extras/build_tse_log_nb.py results/<UF>/tse-log-analise-<TURNO>T.ipynb [UF] [TURNO]  -> UF/TURNO become the hardcoded options of the notebook
UF_OPT = (sys.argv[2] if len(sys.argv) > 2 else 'MG').upper()
TURNO_OPT = int(sys.argv[3]) if len(sys.argv) > 3 else 1
for c in cells:
    if c.cell_type == 'code' and '__UF__' in c.source:
        c.source = c.source.replace('__UF__', UF_OPT).replace('__TURNO__', str(TURNO_OPT))


# links in markdown cells are written relative to the project root ('../x'); rewrite them for the output folder
import os
from pathlib import Path
_out = Path(sys.argv[1]).resolve(); _out.parent.mkdir(parents=True, exist_ok=True)
_rel = Path(os.path.relpath(Path(__file__).resolve().parents[2], _out.parent)).as_posix()
for c in cells:
    if c.cell_type == 'markdown':
        c.source = c.source.replace('](../', f']({_rel}/')

nb = nbf.v4.new_notebook(cells=cells, metadata={
    'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'},
    'language_info': {'name': 'python'}})
nbf.write(nb, sys.argv[1])
print('written', sys.argv[1], len(cells), 'cells')
