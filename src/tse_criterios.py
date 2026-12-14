"""Os critérios #1–#58 por seção, num só lugar, para dar a cada um uma resposta percentual (chamado por tse_resumo.py).

Cada critério vira uma coluna booleana por seção (coluna = nº do critério, o mesmo da tabela "Suspeitas analisadas"
de docs/criterios.md). As definições seguem as dos notebooks (build_tse_log_nb.py, build_tse_cmp_nb.py); onde o notebook não
fixa um limiar, o limiar usado aqui está no comentário e em docs/criterios.md.

  turno(...)        #1–#44 de um turno (log)                          -> (F, O)
  bu(...)           #52–#58 de um turno (BU × log), se houver o ZIP de BUs -> (F, info)
  entre_turnos(...) #45–#51 (comparação dos dois turnos)              -> (dict, DataFrame por seção)
  resumo(F)         {nº: {'secoes', 'N', 'pct'}}
"""
import numpy as np
import pandas as pd
from scipy import stats

import src.tse_parser_logs as tse_parser_logs

Z = tse_parser_logs.Z_FLAG
robust_z = tse_parser_logs.robust_z
CAT = tse_parser_logs.HAB_CATS
ROBO, RUN = 2, 5          # #13: todos os passos entre cargos ≤ 2 s; #15: ≥ 5 intervalos seguidos ≤ p1 da UF
APROV_S, APROV_N = 3, 5   # #21: mediana da aprovação do mesário ≤ 3 s, com ≥ 5 aprovações na seção
DOIS_LOCAIS_MIN = 60      # #20: o mesmo título libera em seções diferentes com < 60 min entre as liberações
# famílias, para a persistência e o painel de prioridade (indicadores derivados, fora da numeração):
# procedimento/integridade e perfil do eleitorado
PERFIL = [14, 25, 27, 28]
PROCED = [1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 26] + list(range(29, 45))
# fora da persistência e do painel: fuso (8), operação e perfil (17–19, 24) e rotina de mesa ou energia (36, 37, 39–44)
CONTEXTO = [8, 17, 18, 19, 24, 36, 37, 39, 40, 41, 42, 43, 44]
SCORE = [c for c in PROCED if c not in CONTEXTO]


def resumo(F):
    N = len(F)
    return {int(c): dict(secoes=int(F[c].sum()), N=N, pct=float(F[c].mean()) if N else 0.0) for c in F.columns}


def turno(v, sec, mes, D0, H, turno_, cat, pts, aptos, corrompidas=()):
    """Sinais #1–#44 de um turno. v: eleitores do dia; sec: seções indexadas por 'zona-secao'; cat: categoria de habilitação
    de cada eleitor; pts: pontos em aberto de tse_resumo (#1–#5); aptos: aptos por urna (cadastro); corrompidas: seções
    com log danificado (tse_integridade), somadas no #11 às de pacote ilegível."""
    T17, T19, POST, FIM = tse_parser_logs.horarios(sec, D0, H, turno_)
    s = v.sec
    share = lambda x, w: x.where(w).groupby(s).mean()
    O = pd.DataFrame(index=sec.index)
    O['eleitores'] = s.value_counts()
    O['comp'] = O.eleitores / aptos.reindex(O.index)
    hc = pd.crosstab(s, cat, normalize='index').reindex(columns=CAT, fill_value=0)
    O['biom_share'], O['falha_share'], O['sem_biom_share'] = hc[CAT[0]], hc[CAT[1]], hc[CAT[2]]
    O['dig_med'] = v.n_digital.where(cat == CAT[0]).groupby(s).mean()
    O['mes_share'] = v.mesario_hab.groupby(s).mean()
    reg = mes[mes.evento.isin(['registrado', 'ja_registrado', 'eleitor_secao', 'nao_eleitor_secao'])]
    reg = reg.assign(sec=reg.zona + '-' + reg.secao)
    mi = v.loc[v.mesario_hab & v.mesario_id.notna(), ['sec', 'mesario_id', 't_hab']]
    regset = set(zip(reg.sec, reg.mesario_id))
    ok_reg = pd.Series([k in regset for k in zip(mi.sec, mi.mesario_id)], index=mi.index, dtype=bool)
    O['mes_nao_reg'] = (~ok_reg).groupby(mi.sec).sum()
    equipe = reg[reg.evento.isin(['registrado', 'ja_registrado'])].groupby('sec').mesario_id.agg(frozenset)

    pos17, pos19, pos_fim = v.t_hab >= s.map(T17), v.t_hab >= s.map(T19), v.t_hab >= s.map(FIM)
    O['postergada'] = POST.reindex(O.index).fillna(False).astype(bool)
    O['pos17_share'], O['pos_fim_share'], O['pos19_n'] = pos17.groupby(s).mean(), pos_fim.groupby(s).mean(), pos19.groupby(s).sum()
    abre = D0 + pd.to_timedelta(tse_parser_logs.hora_abertura(sec, H), unit='h')
    O['abertura_min'] = (sec.t_pronta - abre).dt.total_seconds() / 60

    ok = v.desfecho == 'computado'
    FULL = v.loc[ok, 'conf_cargos'].value_counts().index[0]; NC = FULL.count('|') + 1
    vc = v.loc[ok & (v.conf_cargos == FULL), ['sec', 't_hab', 't_end'] + tse_parser_logs.DT_COLS[:NC]]
    dur = (vc.t_end - vc.t_hab).dt.total_seconds()
    tc = dur / NC
    O['t_cargo_med'] = tc.groupby(vc.sec).median()
    O['rapido_n'] = (tc < tse_parser_logs.FAST_CARGO).groupby(vc.sec).sum()
    if NC >= 6:                                         # #13 só na cédula de 6 cargos
        dt = vc[tse_parser_logs.DT_COLS[:NC]].to_numpy(dtype=float)
        robo = pd.Series(np.nanmax(np.diff(dt, axis=1), axis=1) <= ROBO, index=vc.index)
    else:
        robo = pd.Series(False, index=vc.index)
    O['robo_n'], O['robo_share'] = robo.groupby(vc.sec).sum(), robo.groupby(vc.sec).mean()
    # #14 forma: distância KS da seção à distribuição da UF (grade de 1 s), Bonferroni e outlier de D. ks_rapido: o maior
    # desvio está do lado rápido (a distribuição acumulada da seção passa acima da da UF, isto é, sobram votos curtos)
    codes, uniq = pd.factorize(vc.sec)
    x = dur.clip(0, 900).astype(int).to_numpy()
    M = np.zeros((len(uniq), 901), dtype=np.float32); np.add.at(M, (codes, x), 1)
    n_ = M.sum(1)
    dif = M.cumsum(1) / n_[:, None] - M.sum(0).cumsum() / M.sum()
    del M
    D = np.abs(dif).max(1)
    ks = pd.DataFrame({'ks_D': D, 'ks_p': stats.kstwobign.sf(D * np.sqrt(n_)), 'ks_rapido': dif.max(1) >= -dif.min(1)},
                      index=uniq)
    del dif
    O = O.join(ks)

    iv = v.groupby(['sec', 'arq'], sort=False).t_hab.diff().dt.total_seconds()
    pos = iv[iv > 0]
    gi = pos.groupby(s.loc[pos.index]).agg(['median', 'std', 'mean', 'max'])
    O['int_cv'], O['gap_max_min'] = gi['std'] / gi['mean'], gi['max'] / 60
    P1 = pos.quantile(.01)
    curto = (iv >= 0) & (iv <= P1)
    runlen = curto.groupby((~curto).cumsum()).transform('sum')
    em_rajada = curto & (runlen >= RUN)
    manual = cat != CAT[0]
    O['rajada_n'], O['rajada_manual_n'] = em_rajada.groupby(s).sum(), (em_rajada & manual).groupby(s).sum()
    ult = v.t_hab >= s.map(FIM) - pd.Timedelta(hours=1)
    sb = cat == CAT[2]
    O['n_ult'] = ult.groupby(s).sum()
    O['surto'] = share(manual, ult) - share(manual, ~ult)
    O['sem_biom_surto'] = share(sb, ult) - share(sb, ~ult)
    # #21 aprovação do mesário (pedido da digital do mesário -> habilitação)
    ap = (v.t_hab - v.t_mes_req).dt.total_seconds().where(v.mesario_hab)
    O['aprov_n'], O['aprov_med'] = ap.groupby(s).count(), ap.groupby(s).median()
    # #20 o mesmo título liberando em seções diferentes a menos de 60 min
    e = mi.sort_values(['mesario_id', 't_hab'])
    gm = e.groupby('mesario_id')
    X = e.assign(sec_ant=gm.sec.shift(), t_ant=gm.t_hab.shift())
    X = X[X.sec_ant.notna() & (X.sec != X.sec_ant) & ((X.t_hab - X.t_ant).dt.total_seconds() / 60 < DOIS_LOCAIS_MIN)]
    dois = set(X.sec) | set(X.sec_ant)

    O['urnas'] = sec.urnas.reindex(O.index).fillna('')
    O['n_urnas'] = O.urnas.str.split(',').map(lambda a: len([u for u in a if u]))
    O['n_arq'] = v.arq.groupby(s).nunique()             # só os logs com eleitor no dia: sec.n_arq inclui os de dias anteriores
    O['relogio_volta'] = (iv < 0).groupby(s).sum()
    O['antes_pronta'] = (v.t_hab < s.map(sec.t_pronta)).groupby(s).sum()
    O['apos_encerr'] = (v.t_hab > s.map(sec.t_encerr)).groupby(s).sum()
    O = O.fillna({c: 0 for c in ['eleitores', 'mes_nao_reg', 'rapido_n', 'robo_n', 'rajada_n', 'rajada_manual_n', 'relogio_volta',
                                 'antes_pronta', 'apos_encerr', 'n_ult', 'pos19_n', 'aprov_n']})
    z = lambda c: robust_z(O[c])

    F = pd.DataFrame(index=O.index)
    tip = pd.DataFrame(pts) if pts else pd.DataFrame(columns=['sec', 'crit'])
    for c in (1, 2, 3, 4, 5):
        F[c] = O.index.isin(tip.loc[tip.crit == c, 'sec'])
    F[6] = O.relogio_volta > 0
    F[7] = (O.antes_pronta > 0) | (O.apos_encerr > 0)
    F[8] = (sec.t_encerr < T17).reindex(O.index).fillna(False)
    votou = v.desfecho.isin(['computado', 'parcial']).groupby(s).sum()   # habilitação sem voto não conta
    F[9] = votou.reindex(O.index) > aptos.reindex(O.index)
    F[10] = O.mes_nao_reg > 0
    F[11] = sec.erro.notna().reindex(O.index).fillna(False).astype(bool) | O.index.isin(list(corrompidas))
    F[12] = O.rapido_n >= 2
    F[13] = (O.robo_n >= 3) & (z('robo_share') > Z) if NC >= 6 else False
    # #14 só o lado rápido: mediana do tempo por cargo abaixo do padrão da UF, ou forma diferente com sobra de votos curtos
    F[14] = (z('t_cargo_med') < -Z) | ((O.ks_p < .01 / O.ks_p.notna().sum()) & (z('ks_D') > Z) & O.ks_rapido.eq(True))
    F[15] = ((O.rajada_n >= RUN) & (z('rajada_n') > Z)) | ((O.rajada_manual_n >= 3) & (z('rajada_manual_n') > Z))
    F[16] = z('int_cv') < -Z
    F[17] = O.gap_max_min > 45
    F[18] = (z('falha_share') > Z) | (z('dig_med') > Z)
    F[19] = z('mes_share') > Z
    F[20] = O.index.isin(dois)
    F[21] = (O.aprov_n >= APROV_N) & (O.aprov_med <= APROV_S)
    F[22] = (O.n_ult >= 20) & ((z('surto') > Z) | (z('sem_biom_surto') > Z))
    F[23] = O.abertura_min > 45
    F[24] = (O.n_urnas > 1) | (O.n_arq > 1)
    p17 = O.pos17_share.where(~O.postergada)
    F[25] = p17 > p17.quantile(.99)                     # por construção ≈ 1% das seções (ver 'pos17_any' no resumo)
    F[26] = (O.pos19_n > 0) & (turno_ == 2)
    F[27] = z('comp').abs() > Z
    F[28] = (z('sem_biom_share') > Z) | (z('biom_share') < -Z)
    PR = tse_parser_logs.procedimento(sec, mes, v, D0, H)
    for c, n in tse_parser_logs.PROC_N.items():
        F[n] = PR[c].reindex(O.index) if c in PR else False
    F = F.fillna(False).astype(bool)
    info = dict(pos17_any=float((O.pos17_share > 0).mean()), rajada_p1_s=float(P1), ncargos=NC,
                fast_votos=int((tc < tse_parser_logs.FAST_CARGO).sum()), fast_votos_pct=float((tc < tse_parser_logs.FAST_CARGO).mean()),
                robo_votos=int(robo.sum()), aprov_rapida_pct=float((ap <= APROV_S).sum() / ap.notna().sum()) if ap.notna().any() else 0.0)
    return F, O, equipe, info


def entre_turnos(F1, F2, O1, O2, EQ1, EQ2, local):
    """#45–#51 sobre as seções presentes nos dois turnos, mais a persistência e o painel de prioridade (indicadores
    derivados, que somam os outros sinais: vão para info, não para G). local: Series sec -> id do local de votação."""
    COM = O1.index.intersection(O2.index)
    f1, f2 = F1.loc[COM], F2.loc[COM]
    N = len(COM)
    J = O1.loc[COM].add_suffix('_1').join(O2.loc[COM].add_suffix('_2'))
    DL = pd.DataFrame(index=COM)
    DL['d_comp'] = (J.comp_2 - J.comp_1) * 100
    d_biom = (J.biom_share_2 - J.biom_share_1) * 100
    DL['d_biom_aj'] = d_biom - d_biom.groupby(COM.str[:4]).transform('median')
    DL['d_mes'] = (J.mes_share_2 - J.mes_share_1) * 100
    DL['d_pos_fim'] = (J.pos_fim_share_2 - J.pos_fim_share_1) * 100
    DL['r_tcargo'] = np.log2(J.t_cargo_med_2 / J.t_cargo_med_1)
    DL['d_abertura'] = J.abertura_min_2 - J.abertura_min_1
    G = pd.DataFrame(index=COM)
    pers = f1[SCORE] & f2[SCORE]
    G[45] = robust_z(DL.d_comp) > Z
    G[46] = robust_z(DL.d_biom_aj) < -Z
    G[47] = robust_z(DL.d_mes) > Z
    G[48] = (robust_z(DL.d_pos_fim) > Z) & (DL.d_pos_fim > 3)
    G[49] = robust_z(DL.r_tcargo) < -Z
    G[50] = DL.d_abertura > 45
    e1, e2 = EQ1.reindex(COM), EQ2.reindex(COM)
    jac = pd.Series([len(a & b) / len(a | b) if isinstance(a, frozenset) and isinstance(b, frozenset) and (a | b) else np.nan
                     for a, b in zip(e1, e2)], index=COM)
    u1, u2 = (O.loc[COM, 'urnas'].str.split(',').map(lambda a: set(a) - {''}) for O in (O1, O2))
    mesma_urna = pd.Series([bool(a & b) for a, b in zip(u1, u2)], index=COM)
    G[51] = (jac == 0) | ~mesma_urna                        # equipe toda nova ou urna trocada entre os turnos
    G = G.fillna(False).astype(bool)
    delta = G[[45, 46, 47, 48, 49, 50]].sum(axis=1)
    score = f1[SCORE].sum(axis=1) + f2[SCORE].sum(axis=1) + 2 * pers.sum(axis=1) + delta
    painel = (score >= 3).fillna(False)                    # painel de prioridade de conferência
    persiste = pers.any(axis=1).fillna(False)              # o mesmo sinal nos dois turnos
    # persistência por critério e global (lift = observado / esperado com turnos independentes)
    pc = {}
    for c in PROCED + PERFIL:
        K, n, k = int(f1[c].sum()), int(f2[c].sum()), int((f1[c] & f2[c]).sum())
        esp = K * n / N if N else 0
        pc[c] = dict(T1=K, T2=n, ambos=k, esperado=esp, lift=(k / esp) if esp > 0 else None)
    a, b = f1[SCORE].any(axis=1), f2[SCORE].any(axis=1)
    esp = a.sum() * b.sum() / N
    base = painel.mean()
    lv = local.reindex(COM)
    g = painel.groupby(lv).agg(['size', 'sum'])
    p_loc = stats.binom.sf(g['sum'] - 1, g['size'], base) if base > 0 else np.ones(len(g))
    info = dict(N=N, persist=pc, qualquer=dict(T1=int(a.sum()), T2=int(b.sum()), ambos=int((a & b).sum()), esperado=float(esp),
                                                lift=float((a & b).sum() / esp) if esp > 0 else None),
                equipe_nova=float((jac == 0).mean()), equipe_igual=float((jac == 1).mean()), urna_trocada=float((~mesma_urna).mean()),
                locais_p001=int((p_loc < 1e-3).sum()), locais=int(len(g)),
                persistencia=dict(secoes=int(persiste.sum()), N=N), painel=dict(secoes=int(painel.sum()), N=N))
    return G, info, jac


# ---- BU × log (#52–#58)
TOL_HAB = 2          # #53: diferença tolerada por tipo de habilitação (eleitores), por limitações conhecidas do parser
VIZ_TVD, VIZ_ALFA = .15, .01   # #58: distância de variação total > 15 pp e p < 1% / nº de seções (Bonferroni)


def destoa_do_local(votos, local, cargo):
    """#58: a distribuição dos votos da seção difere da das outras seções do mesmo local (qui-quadrado 2 × k).
    Opções: votáveis com ≥ 5% dos votos da UF, 'outros' e brancos + nulos. Devolve (flag, p, tvd) por seção."""
    p = votos[votos.cargo == cargo]
    if p.empty:
        return None
    op = np.where(p.tipo_voto == 1, p.numero.astype('Int64').astype(str), np.where(p.tipo_voto == 4, 'legenda', 'branco/nulo'))
    T = p.assign(op=op).pivot_table(index='sec', columns='op', values='votos', aggfunc='sum', fill_value=0)
    sh = T.sum() / T.values.sum()
    big = sh[sh >= .05].index
    T = pd.concat([T[big], T.drop(columns=big).sum(axis=1).rename('outros')], axis=1)
    n = T.sum(axis=1); lv = local.reindex(T.index)
    k = n.groupby(lv).transform('size')
    To = T.groupby(lv).transform('sum') - T; no = To.sum(axis=1)
    pool = (T + To).div(n + no, axis=0)
    Ex, Eo = pool.mul(n, axis=0), pool.mul(no, axis=0)
    with np.errstate(divide='ignore', invalid='ignore'):
        chi = (((T - Ex) ** 2 / Ex.where(Ex > 0)) + ((To - Eo) ** 2 / Eo.where(Eo > 0))).sum(axis=1)
        pv = pd.Series(stats.chi2.sf(chi, (pool > 0).sum(axis=1) - 1), index=T.index).where((k >= 2) & (no > 0))
        tvd = (T.div(n, axis=0) - To.div(no, axis=0)).abs().sum(axis=1) / 2
    flag = (pv < VIZ_ALFA / max(pv.notna().sum(), 1)) & (tvd > VIZ_TVD)
    return flag, pv, tvd


def bu(bu_df, votos, v, sec, cat, aptos, local):
    """Critérios #52–#58 de um turno: BU × log da mesma seção. bu_df indexado por 'zona-secao'.
    Devolve (F, info, comp_ok, log_incompleto): as duas últimas são as seções cujo #9 e #29 o BU desmente."""
    idx = sec.index.union(bu_df.index)
    F = pd.DataFrame(index=idx)
    vv = v[v.desfecho.isin(['computado', 'parcial'])]   # o BU conta quem votou, inclusive quem não terminou a cédula
    c = cat.loc[vv.index]
    L = pd.DataFrame({'votaram': vv.sec.value_counts(),
                      'biom': (c == CAT[0]).groupby(vv.sec).sum(), 'manual': (c == CAT[1]).groupby(vv.sec).sum(),
                      'sem_biom': (c == CAT[2]).groupby(vv.sec).sum(), 'ultimo_voto': v.groupby('sec').t_end.max(),
                      'primeiro': v.groupby('sec').t_hab.min(),
                      'abertos': (v.desfecho == 'aberto').groupby(v.sec).sum()}).reindex(idx)
    # eleição geral = a que tem Presidente; uma eleição local no mesmo BU tem aptos e comparecimento próprios
    comp = votos[votos.cargo == 1].groupby('sec').comparecimento.first().reindex(idx)
    B = bu_df.reindex(idx)
    tem = B.hab.notna() & L.votaram.notna()
    F[52] = tem & ((comp < L.votaram) | (comp > L.votaram + L.abertos.fillna(0)))   # o BU pode contar quem ficou sem fim de voto
    dh = pd.DataFrame({'biom': B.hab_biom - L.biom, 'manual': B.hab_manual - L.manual, 'sem_biom': B.hab_ano - L.sem_biom})
    F[53] = tem & (dh.abs() > TOL_HAB).any(axis=1)
    ult = sec.urnas.reindex(idx).fillna('').str.split(',').str[-1]
    F[54] = tem & (B.urna != ult)
    pronta = sec.t_pronta.reindex(idx)   # com troca de urna, a abertura do BU pode ser a da outra urna
    F[55] = tem & ((B.emissao < L.ultimo_voto) | ((B.abertura > L.primeiro) & ~(pronta <= L.primeiro))
                   | (B.encerramento < L.ultimo_voto))
    vc = votos.groupby(['sec', 'eleicao', 'cargo']).agg(v=('votos', 'sum'), c=('comparecimento', 'first'))
    vagas = (vc.v / vc.c).groupby('cargo').median().round()          # votos por eleitor no cargo (2 no Senado em 2026)
    inc = (vc.v != vc.c * vc.index.get_level_values('cargo').map(vagas)).groupby('sec').any().reindex(idx).fillna(False)
    F[56] = B.hab.notna() & (inc | (B.hab_biom.notna() & (B.hab != B.hab_ano + B.hab_biom + B.hab_manual)) |(B.hab != comp) | (comp > B.aptos))
    F[57] = B.hab.isna() | L.votaram.isna() | (B.aptos != aptos.reindex(idx))
    dest = {}
    f60 = pd.Series(False, index=idx)
    for cargo in sorted(votos.cargo.unique()):
        r = destoa_do_local(votos, local, cargo) if cargo in (1, 3) else None   # Presidente e Governador (majoritários)
        if r is not None:
            f60 |= r[0].reindex(idx).fillna(False)
            dest[tse_parser_bu_cargo(cargo)] = sorted(r[0][r[0]].index)
    F[58] = f60
    F = F.fillna(False).astype(bool)
    dht = dh[tem].dropna(how='all')                       # vazio no exterior (BU sem contagem por tipo)
    info = dict(bu=int(B.hab.notna().sum()), log=int(L.votaram.notna().sum()), comparecimento_igual=float((comp == L.votaram)[tem].mean()),
                hab_exata=float((dht == 0).all(axis=1).mean()) if len(dht) else None, hab_dif_max=int(dht.abs().max().max()) if len(dht) else None,
                contingencia_bu=int((B.tipo_urna == 4).sum()), contingencia_log=int(((sec.urnas.fillna('').str.count(',') > 0)).sum()),
                contingencia_ambos=int(((B.tipo_urna == 4) & (sec.urnas.reindex(idx).fillna('').str.count(',') > 0)).sum()),
                emissao_apos_ultimo_min=float(((B.emissao - L.ultimo_voto).dt.total_seconds() / 60)[tem].median()),
                votos_por_eleitor={int(k): float(x) for k, x in vagas.items()}, destoa=dest)
    return F, info, idx[comp <= aptos.reindex(idx)], idx[tem & (B.hab > L.votaram + L.abertos)]


def tse_parser_bu_cargo(c):
    import src.tse_parser_bu as tse_parser_bu
    return tse_parser_bu.CARGOS.get(int(c), str(c))
