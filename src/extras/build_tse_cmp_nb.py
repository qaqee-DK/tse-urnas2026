"""Gera o notebook comparativo 1º × 2º turno de uma UF.

uso: python src/extras/build_tse_cmp_nb.py results/<UF>/tse-cmp-turnos.ipynb [UF]   -> UF vira a opção hardcoded do notebook
"""
import nbformat as nbf
import sys

cells = []
md = lambda s: cells.append(nbf.v4.new_markdown_cell(s.strip()))
code = lambda s: cells.append(nbf.v4.new_code_cell(s.strip()))

md(r"""
# Urna logs — 1st × 2nd round comparison (one UF)

**Set `UF` in the first code cell.** Both rounds are read from the parser cache (`tse_log.load`; built on first use from
`data/logs/zips/arqurna_2026_{1|2}t_{UF}_log.zip`). Per-round detail: `tse-log-analise-1T.ipynb` / `tse-log-analise-2T.ipynb` (set the same `UF`). Conclusions: [conclusoes-log-urnas.md](../conclusoes-log-urnas.md).

A section (zona + seção) has the same electorate, usually the same polling place and often the same urna and mesários in both rounds.
So **each section is its own control**: what changes between rounds, and what repeats, separates structural causes from incidents.

1. Per-round section metrics and flags (same definitions in both rounds), including new checks:
   * **bursts** (*rajadas*): runs of ≥ `RUN` consecutive voters enabled at intervals ≤ the UF's 1st percentile, and how many of them were manual;
   * **voters without biometrics on file** (the log has no age, only *birth year matches the registry*): concentration, end-of-day share, share inside bursts;
   * **integrity**: urna swap, archived/corrupted logs, clock going backwards between voters, votes before *Urna pronta* / after
     *Início do encerramento*, closing before the official time;
   * end-of-day surge of manual enabling (last hour + after closing time vs the rest of the day).
2. Round-level comparison.
3. **Persistence**: flags seen in both rounds, vs what chance alone would give (hypergeometric).
4. **Deltas** per section: turnout, biometric share (zona-adjusted), mesário share, post-closing share, time per office, opening delay.
5. Mesário team and urna changes vs behaviour changes.
6. **Risk panel**: combined score per section.

> Mesário *títulos* are used only as set overlaps (team change). No ID is printed.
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
import warnings; warnings.filterwarnings('ignore', category=FutureWarning); warnings.filterwarnings('ignore', category=RuntimeWarning)

# ===== options =====
UF = '__UF__'   # zips of both rounds must exist in data/logs/zips
# ===================
FAST_CARGO = tse_log.FAST_CARGO   # s per office: "very fast" vote (= 18 s on the 6-office ballot)
Z = tse_log.Z_FLAG                # robust-z threshold of the flags (3.5)
ROBO = 2              # s: every office→office step ≤ ROBO = "robotic" vote
RUN = 5               # burst = ≥ RUN consecutive intervals ≤ UF 1st percentile
PAL, GREY, HIST = tse_log.style()
robust_z = tse_log.robust_z
""")

md(r"""
## 1. Per-round section metrics

`carregar(turno)` loads one round, computes one row per section and frees the voter table (MG has ~13 M voters per round).
Eligible voters per urna come from the TSE *local de votação* file for that round (`QT_ELEITOR_ELEICAO_FEDERAL`, principal + agregadas).
""")

code(r"""
APTOS, LOCAL = {}, None
for t_ in (1, 2):
    loc = tse_log.load_locais(UF, t_)
    APTOS[t_] = loc.groupby('sec_urna').aptos.sum()
    if t_ == 1:
        LOCAL = loc[~loc.agregada].set_index('sec')[['local_id', 'NM_MUNICIPIO', 'NM_LOCAL_VOTACAO']]
del loc
CAT = tse_log.HAB_CATS

def carregar(turno):
    v, sec, mes = tse_log.load(tse_log.zip_log(UF, turno))
    DIA = v.data.mode()[0]
    v = v[v.data == DIA]                                # safety net: the parser already keeps one day per section
    D0 = pd.to_datetime(DIA, format='%d/%m/%Y')
    H_ABRE = int(sec.t_pronta.dt.hour.mode()[0])
    sec = sec.set_index('sec')
    T17, T19, POST, FIM = tse_log.horarios(sec, D0, H_ABRE, turno)   # FIM: 17h, or 19h in sections extended in 2T
    cat = pd.Series(tse_log.hab_cat(v), index=v.index)
    s = v.sec
    share = lambda x, w: x.where(w).groupby(s).mean()   # share of x among voters where w (NaN if none)
    O = sec[['municipio', 'urnas', 'n_ja_votou', 'n_suspensa', 'n_dias']].copy()
    O['eleitores'] = s.value_counts()
    O['n_arq'] = v.arq.groupby(s).nunique()   # logs with voters on the election day only
    O['aptos'] = APTOS[turno].reindex(O.index)
    O['comp'] = O.eleitores / O.aptos

    # enabling
    hc = pd.crosstab(s, cat, normalize='index').reindex(columns=CAT, fill_value=0)
    O['biom_share'], O['falha_share'], O['sem_biom_share'] = hc[CAT[0]], hc[CAT[1]], hc[CAT[2]]
    O['dig_med'] = v.n_digital.where(cat == CAT[0]).groupby(s).mean()
    O['mes_share'] = v.mesario_hab.groupby(s).mean()
    O['mes_sem_id'] = (v.mesario_fonte == 'pos_registro').groupby(s).sum()
    reg = mes[mes.evento.isin(['registrado', 'ja_registrado', 'eleitor_secao', 'nao_eleitor_secao'])]
    mi = v.loc[v.mesario_hab & v.mesario_id.notna(), ['sec', 'mesario_id']]
    mi = mi.merge(reg[['sec', 'mesario_id']].drop_duplicates().assign(ok=True), how='left', on=['sec', 'mesario_id'])
    O['mes_nao_reg'] = mi.ok.isna().groupby(mi.sec).sum()
    equipe = reg[reg.evento.isin(['registrado', 'ja_registrado'])].groupby('sec').mesario_id.agg(frozenset)

    # timing
    pos17 = v.t_hab >= s.map(T17)
    pos_fim = v.t_hab >= s.map(FIM)                     # after the section's own closing (17h, or 19h if postergada)
    pos19 = v.t_hab >= s.map(T19)
    O['postergada'] = POST
    O['pos17_share'] = pos17.groupby(s).mean()
    O['pos_fim_share'] = pos_fim.groupby(s).mean()
    O['pos19_n'] = pos19.groupby(s).sum()
    # opening hour per municipality (Fernando de Noronha runs one hour ahead of Brasília)
    O['abertura_min'] = (sec.t_pronta - D0 - pd.to_timedelta(tse_log.hora_abertura(sec, H_ABRE), unit='h')).dt.total_seconds() / 60
    ok = v.desfecho == 'computado'
    FULL = v.loc[ok, 'conf_cargos'].value_counts().index[0]; NCONF = FULL.count('|') + 1
    vc = v.loc[ok & (v.conf_cargos == FULL), ['sec', 't_hab', 't_end'] + tse_log.DT_COLS[:NCONF]]   # only the columns used
    tc = (vc.t_end - vc.t_hab).dt.total_seconds() / NCONF
    O['t_cargo_med'] = tc.groupby(vc.sec).median()
    O['rapido_n'] = (tc < FAST_CARGO).groupby(vc.sec).sum()
    if NCONF >= 2:
        dt = vc[tse_log.DT_COLS[:NCONF]].to_numpy(dtype=float)
        robo = pd.Series(np.nanmax(np.diff(dt, axis=1), axis=1) <= ROBO, index=vc.index)
    else:
        robo = pd.Series(False, index=vc.index)
    O['robo_n'] = robo.groupby(vc.sec).sum(); O['robo_share'] = robo.groupby(vc.sec).mean()

    # cadence + bursts (item 3)
    iv = v.groupby(['sec', 'arq'], sort=False).t_hab.diff().dt.total_seconds()
    pos = iv[iv > 0]
    gi = pos.groupby(s.loc[pos.index]).agg(['median', 'std', 'mean', 'max'])
    O['int_med'], O['int_cv'], O['gap_max_min'] = gi['median'], gi['std'] / gi['mean'], gi['max'] / 60
    P1 = pos.quantile(.01)
    curto = (iv >= 0) & (iv <= P1)                     # first voter of each section/log has NaN -> breaks the run
    runlen = curto.groupby((~curto).cumsum()).transform('sum')
    em_rajada = curto & (runlen >= RUN)
    manual = cat != CAT[0]
    O['rajada_n'] = em_rajada.groupby(s).sum()
    O['rajada_manual_n'] = (em_rajada & manual).groupby(s).sum()

    # end-of-day surge (item 2) and no-biometrics voters (item 5 proxy)
    ult = v.t_hab >= s.map(FIM) - pd.Timedelta(hours=1)  # last hour before the section's own closing
    sb = cat == CAT[2]
    O['n_ult'] = ult.groupby(s).sum()
    O['man_ult'], O['man_antes'] = share(manual, ult), share(manual, ~ult)
    O['surto'] = O.man_ult - O.man_antes
    O['sem_biom_surto'] = share(sb, ult) - share(sb, ~ult)

    # integrity (item 7)
    O['n_urnas'] = sec.urnas.fillna('').str.split(',').map(lambda a: len([x for x in a if x]))
    O['relogio_volta'] = (iv < 0).groupby(s).sum()
    O['antes_pronta'] = (v.t_hab < s.map(sec.t_pronta)).groupby(s).sum()
    O['apos_encerr'] = (v.t_hab > s.map(sec.t_encerr)).groupby(s).sum()
    O['encerr_cedo'] = sec.t_encerr < T17
    O['corrompido'] = sec.erro.notna()
    # section procedure (zerésima, restarts, closing; parser v6)
    PR = tse_log.procedimento(sec, mes, v, D0, H_ABRE)
    for c in PR.columns:
        O['proc_' + c] = PR[c]

    O = O.fillna({c: 0 for c in ['eleitores', 'mes_sem_id', 'mes_nao_reg', 'rapido_n', 'robo_n', 'rajada_n',
                                 'rajada_manual_n', 'relogio_volta', 'antes_pronta', 'apos_encerr', 'n_ult', 'pos19_n']})
    O['postergada'] = O.postergada.fillna(False).astype(bool)
    head = {'dia': DIA, 'abertura local': f'{H_ABRE}h', 'cédula': FULL.replace('|', ' → '), 'seções (logs)': len(O),
            'eleitores habilitados': len(v), 'comparecimento': O.eleitores.sum() / O.aptos.sum(),
            'biométrica': (cat == CAT[0]).mean(), 'manual – falha biométrica': (cat == CAT[1]).mean(),
            'manual – sem biometria': sb.mean(), 'liberação por mesário': v.mesario_hab.mean(),
            'mesário sem ID': (v.mesario_fonte == 'pos_registro').mean(), 'pós-17h': pos17.mean(),
            'seções postergadas (19h)': int(POST.sum()), 'pós-encerramento próprio (17h/19h)': pos_fim.mean(), 'pós-19h': pos19.mean(),
            'tempo por cargo, mediana (s)': tc.median(), 'intervalo p1 (s) — limiar de rajada': P1,
            'eleitores em rajada': em_rajada.mean(), 'seções com troca de urna': (O.n_urnas > 1).mean()}
    print(f'{UF} {turno}T: {len(v):,} voters, {len(O):,} sections, ballot {FULL}')
    return O, equipe, head

O1, EQ1, H1 = carregar(1)
O2, EQ2, H2 = carregar(2)
""")

md(r"""
## 2. Round-level comparison
""")

code(r"""
HD = pd.DataFrame({'1º turno': H1, '2º turno': H2})
def fmt(x):
    if isinstance(x, float):
        return f'{x:.2%}' if x < 1 else f'{x:,.1f}'
    return f'{x:,}' if isinstance(x, int) else x
HD.map(fmt)
""")

code(r"""
so1, so2 = O1.index.difference(O2.index), O2.index.difference(O1.index)
COM = O1.index.intersection(O2.index)
print(f'sections in both rounds: {len(COM):,}; only 1T: {len(so1)}; only 2T: {len(so2)}')
for nome, ix, O in (('only 1T', so1, O1), ('only 2T', so2, O2)):
    if len(ix):
        print(f'{nome}:'); display(O.loc[ix, ['municipio', 'eleitores', 'aptos', 'urnas', 'n_arq']].head(10))
""")

md(r"""
## 3. Flags per round and persistence

Same flag definitions in both rounds, each relative to its own round (robust z across sections). Two families (persistence sections and the risk panel use only the subset `SCORE`):

* **procedure / integrity** — what an incident or a manipulation would move: fast or robotic votes, bursts, regular cadence, long gaps,
  biometric failure, mesário share, unidentified or unregistered mesário, *já votou* alerts, end-of-day manual surge, manual voters in bursts,
  urna swap, clock going back, votes outside the *pronta → encerramento* window, voter after 19h (2T), late opening, corrupted log,
  section procedure: zerésima missing / repeated / after the first voter / not printed, vote lost by an error, voting restarted,
  closing attempted before the time, closing título not of a registered mesário;
* **profile** — driven by the electorate and the place: time per office, post-closing queue, voters without biometrics, turnout.
  These are expected to repeat, because the electorate is the same.

For each flag, *expected* is what independent rounds would give (`n1 · n2 / N`). **Lift** = observed / expected, with a hypergeometric p-value.
""")

code(r"""
PROCED = ['voto_rapido', 'robotico', 'rajada', 'rajada_manual', 'cadencia_regular', 'gap_45min', 'biometria_falha', 'mesario_share',
          'mesario_sem_id', 'mesario_nao_reg', 'ja_votou', 'surto_manual_final', 'sem_biom_final', 'troca_urna', 'relogio_volta',
          'fora_janela', 'pos19', 'abertura_tardia', 'log_corrompido',
          'zeresima', 'erro_voto', 'reinicio', 'encerr_tentativa', 'encerr_nao_mesario']
PERFIL = ['tempo_cargo', 'pos17', 'sem_biometria', 'comparecimento']
# persistence and risk panel leave out operation, profile and polling-station routine (same as tse_criterios.SCORE)
SCORE = [c for c in PROCED if c not in ('gap_45min', 'biometria_falha', 'mesario_share', 'troca_urna', 'reinicio',
                                        'encerr_tentativa', 'encerr_nao_mesario')]

def sinais(O, turno):
    z = lambda c: robust_z(O[c])
    F = pd.DataFrame(index=O.index)
    F['voto_rapido'] = O.rapido_n >= 2
    F['robotico'] = (O.robo_n >= 3) & (z('robo_share') > Z)
    F['rajada'] = (O.rajada_n >= RUN) & (z('rajada_n') > Z)
    F['rajada_manual'] = (O.rajada_manual_n >= 3) & (z('rajada_manual_n') > Z)
    F['cadencia_regular'] = z('int_cv') < -Z
    F['gap_45min'] = O.gap_max_min > 45
    F['biometria_falha'] = (z('falha_share') > Z) | (z('dig_med') > Z)   # reader / capture (low biometric share alone = registry profile)
    F['mesario_share'] = z('mes_share') > Z
    F['mesario_sem_id'] = O.mes_sem_id >= 8
    F['mesario_nao_reg'] = O.mes_nao_reg >= 3
    F['ja_votou'] = (O.n_ja_votou >= 8) & (z('n_ja_votou') > Z)
    F['surto_manual_final'] = (O.n_ult >= 20) & (z('surto') > Z)
    F['sem_biom_final'] = (O.n_ult >= 20) & (z('sem_biom_surto') > Z)
    F['troca_urna'] = O.n_urnas > 1
    F['relogio_volta'] = O.relogio_volta > 0
    F['fora_janela'] = (O.antes_pronta > 0) | (O.apos_encerr > 0)   # early closing is a time-zone artefact (western AM)
    F['pos19'] = (O.pos19_n > 0) & (turno == 2)        # 2T: voter after the extended closing (19h); 1T: 17h only
    F['abertura_tardia'] = O.abertura_min > 45
    F['log_corrompido'] = O.corrompido
    pc = lambda c: O[c].fillna(False).astype(bool) if c in O else pd.Series(False, index=O.index)
    F['zeresima'] = pc('proc_zer_ausente') | pc('proc_zer_repetida') | pc('proc_zer_apos_voto') | pc('proc_zer_nao_impressa')
    F['erro_voto'] = pc('proc_erro_voto')
    F['reinicio'] = pc('proc_reinicio')
    F['encerr_tentativa'] = pc('proc_encerr_tentativa')
    F['encerr_nao_mesario'] = pc('proc_encerr_nao_mesario')
    F['tempo_cargo'] = z('t_cargo_med').abs() > Z
    p17 = O.pos17_share.where(~O.postergada)            # 17h criterion: sections not extended to 19h
    F['pos17'] = p17 > p17.quantile(.99)
    F['sem_biometria'] = (z('sem_biom_share') > Z) | (z('biom_share') < -Z)
    F['comparecimento'] = z('comp').abs() > Z
    return F.fillna(False).astype(bool)

F1, F2 = sinais(O1, 1), sinais(O2, 2)
f1, f2 = F1.loc[COM], F2.loc[COM]
N = len(COM)
rows = []
g1, g2 = f1.assign(qualquer=f1[SCORE].any(axis=1)), f2.assign(qualquer=f2[SCORE].any(axis=1))
for c in PROCED + PERFIL + ['qualquer']:
    a, b = g1[c], g2[c]
    K, n, k = int(a.sum()), int(b.sum()), int((a & b).sum())
    esp = K * n / N
    rows.append(dict(sinal=c, familia='perfil' if c in PERFIL else 'procedimento', T1=K, T2=n, ambos=k, esperado=esp,
                     lift=k / esp if esp > 0 else np.nan, p=stats.hypergeom.sf(k - 1, N, K, n) if k > 0 else 1.0))
PERS = pd.DataFrame(rows).set_index('sinal')
PERS.style.format({'esperado': '{:.2f}', 'lift': '{:.1f}', 'p': '{:.1e}'})
""")

code(r"""
pp = PERS[(PERS.T1 > 0) & (PERS.T2 > 0) & (PERS.index != 'qualquer')].sort_values('lift')
fig, ax = plt.subplots(figsize=(10, 0.32 * len(pp) + 1))
cores = [PAL[1] if f == 'procedimento' else GREY for f in pp.familia]
ax.barh(pp.index, pp.lift.fillna(0), color=cores, height=.6)
ax.axvline(1, color='#191919', lw=1, ls='--')
for i, (l, k, e) in enumerate(zip(pp.lift, pp.ambos, pp.esperado)):
    ax.text((l if l == l else 0) + .3, i, f'{k} vs {e:.1f} expected', va='center', fontsize=8)
ax.set(title='Persistence 1T → 2T: observed / expected sections flagged in both rounds (orange = procedure, grey = profile)', xlabel='lift')
ax.set_xscale('symlog'); ax.grid(axis='y', visible=False)
plt.tight_layout(); plt.show()
""")

md(r"""
### 3.1 Sections with the same procedure flag in both rounds
""")

code(r"""
nomes = lambda F: F.dot(F.columns + ', ').str.rstrip(', ')
pers_p = (f1[SCORE] & f2[SCORE])
N1, N2 = nomes(f1[SCORE]), nomes(f2[SCORE])
PS = pd.DataFrame({'mesmo_sinal': nomes(pers_p), 'sinais_1T': N1, 'sinais_2T': N2,
                   'eleitores_1T': O1.loc[COM, 'eleitores'], 'eleitores_2T': O2.loc[COM, 'eleitores']})
PS = PS[pers_p.any(axis=1)].join(LOCAL[['NM_MUNICIPIO', 'NM_LOCAL_VOTACAO']])
print(f'sections with the same procedure flag in both rounds: {len(PS):,}')
print(pers_p.sum().loc[lambda s: s > 0].sort_values(ascending=False).to_string())
with pd.option_context('display.max_colwidth', 70):
    display(PS.assign(k=pers_p.sum(axis=1)).sort_values(['k', 'eleitores_2T'], ascending=False).drop(columns='k').head(40))
""")

md(r"""
### 3.2 New checks — bursts, voters without biometrics, integrity (per round)
""")

code(r"""
def resumo(O, F):
    return pd.Series({
        'voters in bursts': O.rajada_n.sum(), 'of which manual': O.rajada_manual_n.sum(),
        'sections with a burst': (O.rajada_n > 0).sum(), 'flag rajada': F.rajada.sum(), 'flag rajada_manual': F.rajada_manual.sum(),
        'sem biometria: mediana seção (%)': O.sem_biom_share.median() * 100, 'sem biometria: p99 seção (%)': O.sem_biom_share.quantile(.99) * 100,
        'flag sem_biom_final': F.sem_biom_final.sum(), 'flag surto_manual_final': F.surto_manual_final.sum(),
        'troca de urna (seções)': (O.n_urnas > 1).sum(), 'log com dias anteriores (seções)': (O.n_dias > 1).sum(), 'log arquivado (seções)': (O.n_arq > 1).sum(),
        'relógio volta (seções)': (O.relogio_volta > 0).sum(), 'relógio volta (eventos)': O.relogio_volta.sum(),
        'voto antes de "pronta" (eleitores)': O.antes_pronta.sum(), 'voto após encerramento (eleitores)': O.apos_encerr.sum(),
        'encerramento antes da hora (seções)': O.encerr_cedo.fillna(False).sum(), 'log corrompido (seções)': O.corrompido.sum(),
        'votação suspensa (seções)': (O.n_suspensa > 0).sum()})
pd.DataFrame({'1º turno': resumo(O1, F1), '2º turno': resumo(O2, F2)}).map(lambda x: '' if pd.isna(x) else f'{x:,.0f}' if abs(x) >= 10 or x == int(x) else f'{x:.2f}')
""")

code(r"""
fig, axs = plt.subplots(1, 3, figsize=(14, 3.6))
for O, t, col in ((O1, '1T', PAL[0]), (O2, '2T', PAL[1])):
    axs[0].hist((O.rajada_n / O.eleitores * 100).dropna(), bins=np.linspace(0, 30, 61), histtype='step', lw=2, color=col, label=t)
    axs[1].hist((O.sem_biom_share * 100).dropna(), bins=np.linspace(0, 40, 81), histtype='step', lw=2, color=col, label=t)
    axs[2].hist(O.surto.dropna() * 100, bins=np.linspace(-40, 60, 101), histtype='step', lw=2, color=col, label=t)
axs[0].set(title='Voters in bursts per section', xlabel='% of voters', ylabel='sections'); axs[0].set_yscale('log')
axs[1].set(title='Voters without biometrics on file', xlabel='% of voters'); axs[1].set_yscale('log')
axs[2].set(title='Manual share: last hour − rest of day', xlabel='percentage points'); axs[2].set_yscale('log')
for a in axs: a.legend()
plt.tight_layout(); plt.show()
""")

code(r"""
cols = ['eleitores', 'rajada_n', 'rajada_manual_n', 'int_med', 'man_ult', 'man_antes', 'sem_biom_share', 'n_urnas', 'relogio_volta', 'antes_pronta', 'apos_encerr']
for t, O, F in (('1T', O1, F1), ('2T', O2, F2)):
    x = O[F.rajada | F.rajada_manual | F.surto_manual_final | F.sem_biom_final]
    print(f'{t}: sections flagged for bursts / end-of-day surge: {len(x)}')
    display(x.sort_values('rajada_manual_n', ascending=False)[cols].head(12))
""")

md(r"""
## 4. Deltas per section (2T − 1T)

Only sections present in both rounds. Robust z of each delta across sections. **Suspicious direction** flags:

| delta | flag | why |
|---|---|---|
| turnout (pp) | z > Z (3.5) | turnout rising much more than the UF |
| biometric share (pp, minus the zona median) | z < −Z | same electorate and reader → should be stable; zona median removed so a zona-wide equipment change does not flag |
| mesário-enabling share (pp) | z > Z | more poll-worker authorisations than before |
| post-closing share (pp), after each section's own closing (17h, or 19h if extended in 2T) | z > Z and +3 pp | late voting only in one round |
| time per office (log2 ratio) | z < −Z | much faster voting than the same electorate in the other round |
| opening delay (min) | > 45 | late opening only in 2T |
""")

code(r"""
J = O1.loc[COM].add_suffix('_1').join(O2.loc[COM].add_suffix('_2'))
DL = pd.DataFrame(index=COM)
DL['d_comp'] = (J.comp_2 - J.comp_1) * 100
DL['d_biom'] = (J.biom_share_2 - J.biom_share_1) * 100
DL['d_biom_aj'] = DL.d_biom - DL.d_biom.groupby(COM.str[:4]).transform('median')
DL['d_mes'] = (J.mes_share_2 - J.mes_share_1) * 100
DL['d_pos_fim'] = (J.pos_fim_share_2 - J.pos_fim_share_1) * 100
DL['r_tcargo'] = np.log2(J.t_cargo_med_2 / J.t_cargo_med_1)
DL['d_abertura'] = J.abertura_min_2 - J.abertura_min_1
for c in ['d_comp', 'd_biom_aj', 'd_mes', 'd_pos_fim', 'r_tcargo']:
    DL['z_' + c] = robust_z(DL[c])
FD = pd.DataFrame(index=COM)
FD['comp_sobe'] = DL.z_d_comp > Z
FD['biom_cai'] = DL.z_d_biom_aj < -Z
FD['mesario_sobe'] = DL.z_d_mes > Z
FD['pos_fim_sobe'] = (DL.z_d_pos_fim > Z) & (DL.d_pos_fim > 3)
FD['tempo_cai'] = DL.z_r_tcargo < -Z
FD['abertura_atrasa'] = DL.d_abertura > 45
print(DL[['d_comp', 'd_biom', 'd_biom_aj', 'd_mes', 'd_pos_fim', 'r_tcargo', 'd_abertura']].describe(percentiles=[.01, .05, .5, .95, .99]).T.to_string())
print('\ndelta flags:'); print(FD.sum().to_string())
""")

code(r"""
fig, axs = plt.subplots(2, 3, figsize=(15, 6.5))
spec = [('d_comp', 'Turnout 2T − 1T', 'pp', 'z_d_comp', 1), ('d_biom_aj', 'Biometric share 2T − 1T (zona-adjusted)', 'pp', 'z_d_biom_aj', -1),
        ('d_mes', 'Mesário-enabling share 2T − 1T', 'pp', 'z_d_mes', 1), ('d_pos_fim', 'Post-closing share 2T − 1T (own closing)', 'pp', 'z_d_pos_fim', 1),
        ('r_tcargo', 'Time per office, log2(2T / 1T)', 'log2 ratio', 'z_r_tcargo', -1), ('d_abertura', 'Opening delay 2T − 1T', 'minutes', None, 1)]
for ax, (c, tit, xl, zc, sgn) in zip(axs.flat, spec):
    x = DL[c].dropna()
    lo, hi = x.quantile(.001), x.quantile(.999)
    ax.hist(x.clip(lo, hi), bins=80, **HIST); ax.set_yscale('log'); ax.set(title=tit, xlabel=xl)
    if zc:
        thr = DL.loc[(DL[zc] * sgn) > Z, c]
        if len(thr):
            edge = thr.min() if sgn > 0 else thr.max()
            ax.axvline(edge, color=PAL[1], lw=1.2); ax.text(edge, ax.get_ylim()[1] * .5, f' |z|>{Z}: {len(thr)}', color='#191919', fontsize=8)
axs[0, 0].set_ylabel('sections'); axs[1, 0].set_ylabel('sections')
plt.tight_layout(); plt.show()
""")

code(r"""
fig, axs = plt.subplots(1, 2, figsize=(13, 5))
for ax, (a, b, tit, fl) in zip(axs, [('comp_1', 'comp_2', 'Turnout per urna', FD.comp_sobe), ('biom_share_1', 'biom_share_2', 'Biometric share per section', FD.biom_cai)]):
    ax.scatter(J[a] * 100, J[b] * 100, s=4, color=GREY, alpha=.3, lw=0, label='sections')
    ax.scatter(J.loc[fl, a] * 100, J.loc[fl, b] * 100, s=22, color=PAL[1], edgecolor='white', lw=.5, label='delta flag')
    lim = [np.nanmin(J[[a, b]].to_numpy()) * 100, np.nanmax(J[[a, b]].to_numpy()) * 100]
    ax.plot(lim, lim, color='#191919', lw=.8, ls='--')
    ax.set(title=tit, xlabel='1T (%)', ylabel='2T (%)'); ax.legend(loc='upper left')
plt.tight_layout(); plt.show()
""")

code(r"""
cols = ['comp_1', 'comp_2', 'biom_share_1', 'biom_share_2', 'mes_share_1', 'mes_share_2', 'pos_fim_share_1', 'pos_fim_share_2',
        't_cargo_med_1', 't_cargo_med_2', 'abertura_min_1', 'abertura_min_2']
X = J.loc[FD.any(axis=1), cols].join(nomes(FD).rename('delta_flags')).join(LOCAL[['NM_MUNICIPIO', 'NM_LOCAL_VOTACAO']])
print(f'sections with a delta flag: {len(X)}')
with pd.option_context('display.max_colwidth', 40):
    display(X.sort_values('delta_flags').head(40))
""")

code(r"""
# biometric drop by zona: equipment / process change across a whole zona (removed from the section flag above)
zb = DL.groupby(COM.str[:4]).agg(secoes=('d_biom', 'size'), d_biom_mediana=('d_biom', 'median'))
zb['z'] = robust_z(zb.d_biom_mediana)
print('zonas with the largest biometric-share change (median of sections, pp):')
pd.concat([zb.sort_values('d_biom_mediana').head(8), zb.sort_values('d_biom_mediana').tail(5)])
""")

md(r"""
## 5. Mesário team and urna changes

* **team overlap** = Jaccard index of the títulos registered as mesário on the section's urna in 1T and 2T (1 = same team, 0 = all new);
* **same urna** = at least one urna serial in common.

A behaviour change (delta flag) that comes with a full team change points to the people. With the same team and a new urna, it points to the equipment.
""")

code(r"""
e1, e2 = EQ1.reindex(COM), EQ2.reindex(COM)
DL['equipe_jaccard'] = [len(a & b) / len(a | b) if isinstance(a, frozenset) and isinstance(b, frozenset) and (a | b) else np.nan
                        for a, b in zip(e1, e2)]
u1 = O1.loc[COM, 'urnas'].fillna('').str.split(',').map(set); u2 = O2.loc[COM, 'urnas'].fillna('').str.split(',').map(set)
DL['mesma_urna'] = [bool((a & b) - {''}) for a, b in zip(u1, u2)]
DL['equipe'] = pd.cut(DL.equipe_jaccard, [-.01, 0, .5, .999, 1], labels=['all new', 'mostly new', 'mostly same', 'same'])
print(DL.equipe.value_counts(dropna=False).to_string()); print(f'\nsame urna in both rounds: {DL.mesma_urna.mean():.1%}')
T = FD.assign(any_delta=FD.any(axis=1), proced_2T=f2[SCORE].any(axis=1)).groupby([DL.equipe, DL.mesma_urna], observed=True).mean() * 100
T.insert(0, 'sections', DL.groupby(['equipe', 'mesma_urna'], observed=True).size())
print('\n% of sections with each flag, by team change and urna:')
T.style.format('{:.1f}').format('{:,}', subset=['sections'])
""")

md(r"""
## 6. Risk panel

Per section:

`score = procedure flags 1T + procedure flags 2T + 2 × same procedure flag in both rounds + delta flags`

Profile flags are left out of the score and shown for context. So are long gaps, biometric failure, mesário share, urna swap,
restarts and closing events (operation and routine).
""")

code(r"""
R = pd.DataFrame(index=COM)
R['proc_1T'] = f1[SCORE].sum(axis=1); R['proc_2T'] = f2[SCORE].sum(axis=1)
R['persistente'] = pers_p.sum(axis=1); R['delta'] = FD.sum(axis=1)
R['score'] = R.proc_1T + R.proc_2T + 2 * R.persistente + R.delta
R['perfil'] = nomes(f1[PERFIL] | f2[PERFIL])
R['sinais_1T'] = N1; R['sinais_2T'] = N2; R['delta_flags'] = nomes(FD)
R['eleitores_1T'] = O1.loc[COM, 'eleitores']; R['eleitores_2T'] = O2.loc[COM, 'eleitores']
R['equipe'] = DL.equipe; R['mesma_urna'] = DL.mesma_urna
R = R.join(LOCAL)
print('sections by score:'); print(R.score.value_counts().sort_index().to_string())
with pd.option_context('display.max_colwidth', 60):
    display(R[R.score >= 3].sort_values(['score', 'persistente'], ascending=False).drop(columns='local_id').head(40))
""")

code(r"""
# do high-score sections cluster by polling place or municipality?
base = (R.score >= 3).mean()
FF = (f1[SCORE].astype(int) + f2[SCORE].astype(int)).join(FD.astype(int)).join(R[['local_id', 'NM_MUNICIPIO']])
CL = {}
for key in ['local_id', 'NM_MUNICIPIO']:
    g = R.groupby(key).agg(secoes=('score', 'size'), alto=('score', lambda s: (s >= 3).sum()), score=('score', 'sum'),
                           eleitores_2T=('eleitores_2T', 'sum'))
    g['p_binom'] = stats.binom.sf(g.alto - 1, g.secoes, base)
    sig = FF.groupby(key)[SCORE + list(FD.columns)].sum()
    g['sinais (1T+2T+delta)'] = sig.apply(lambda r: ', '.join(f'{k}={int(x)}' for k, x in r.sort_values(ascending=False).items() if x > 0), axis=1)
    CL[key] = g
    print(f'{key}: groups with p < 0.001: {(g.p_binom < 1e-3).sum()}')
    with pd.option_context('display.max_colwidth', 110):
        display(g[g.alto > 0].sort_values('p_binom').head(12))
""")

code(r"""
# profile of the most clustered municipalities vs the rest of the UF, both rounds (voter-weighted)
top_m = CL['NM_MUNICIPIO'].query('p_binom < 1e-3').sort_values('p_binom').index[:6]
def perfil(O, mask):
    S = O[mask]; w = S.eleitores
    f = lambda c: np.average(S[c].fillna(0), weights=w) * 100
    return {'seções': len(S), 'biométrica %': f('biom_share'), 'falha biom. %': f('falha_share'), 'sem biometria %': f('sem_biom_share'),
            'mesário %': f('mes_share'), 'mesário sem ID %': S.mes_sem_id.sum() / w.sum() * 100,
            'tentativas digital': np.average(S.dig_med.fillna(1), weights=w), 'comparecimento %': w.sum() / S.aptos.sum() * 100}
rows = {}
for t, O in (('1T', O1), ('2T', O2)):
    mun = LOCAL.NM_MUNICIPIO.reindex(O.index)
    for m_ in top_m:
        rows[(m_, t)] = perfil(O, mun == m_)
    rows[(f'resto de {UF}', t)] = perfil(O, ~mun.isin(top_m))
pd.DataFrame(rows).T
""")

md(r"""
**How to read.**
* **Persistence:** profile flags repeat because the electorate is the same, so a lift well above 1 is expected there.
  For **procedure** flags, a high lift means the same urna, team or place reproduced the anomaly. Those sections (3.1) are the strongest leads.
  A procedure flag seen in only one round is more likely a one-off incident.
* **Deltas:** turnout usually falls in the 2nd round. A section where it rises, or where biometric enabling collapses while its zona does not,
  is worth checking against the *ata*. Look at the team and urna columns: a new team or a new urna often explains a behaviour change.
* **Bursts:** short intervals come from queues and from voters with biometrics recognised at the first try. *Manual* voters inside bursts are the
  unusual part, because a manual enabling takes much longer.
* **Integrity:** an urna swap or an archived log is a contingency procedure, recorded in the *ata*. The clock going back between voters, or voters outside the
  *pronta → encerramento* window, should be zero or explained by a contingency urna.
""")

UF_OPT = (sys.argv[2] if len(sys.argv) > 2 else 'DF').upper()
for c in cells:
    if c.cell_type == 'code' and '__UF__' in c.source:
        c.source = c.source.replace('__UF__', UF_OPT)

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
