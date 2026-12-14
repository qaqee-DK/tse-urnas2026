"""Indicadores e pontos fora do padrão por UF × turno, com critérios únicos (alimenta results/conclusoes-log-urnas.md).

uso (da raiz do projeto): python -m src.tse_resumo RR          -> results/RR/resumo_RR.json
                          python -m src.tse_resumo DF PE MG    -> um results/{UF}/resumo_{UF}.json por UF
                          python -m src.tse_resumo --sem-bu MG -> sem o cruzamento com os Boletins de Urna (#52–#58)
Lê o cache do parser de logs (tse_parser_logs.load) e, se houver o ZIP de BUs da UF, o do parser de BU (tse_parser_bu.load).
Grava também, por turno, as métricas (secoes_{UF}_{T}T.parquet) e os sinais #1–#58 por seção (sinais_{UF}_{T}T.parquet),
e a comparação entre turnos, #45–#51 (sinais_{UF}_entre.parquet), sem dados pessoais.
"""
import sys, json, gc
from pathlib import Path
import numpy as np
import pandas as pd
import src.tse_parser_logs as tse_parser_logs
import src.tse_parser_bu as tse_parser_bu
import src.tse_criterios as tse_criterios
import src.tse_integridade as tse_integridade
import src.tse_horarios as tse_horarios
from src.tse_parser_logs import H_FIM, H_FIM_POST

CAT = ['Biométrica', 'Manual – falha biométrica', 'Manual – sem biometria']
OUT = {}
# critérios dos pontos em aberto; o número (#) é o da tabela docs/criterios.md
SEM_ID = 30          # #1: > 30 liberações por digital de mesário sem identificação
FALHA = .30          # #2: > 30% dos eleitores liberados à mão após falha da digital
JA_VOTOU = 30        # #3: > 30 eleitores habilitados logo após um alerta "eleitor já votou" ...
JA_VOTOU_FRAC = .10  #     ... ou esses eleitores > 10% da seção (tentativas repetidas sem habilitação não contam)
TARDIA_H = 2.0       # #4: último voto > 2 h após as 17h (1º turno e seções não postergadas do 2º)
TARDIA_VIZ_H = 1.0   #     ... e ≥ 1 h depois da seção vizinha mais tardia do mesmo local (fila atinge o local inteiro)
TARDIA_ABS_H = 4.0   #     ... ou, sempre, ≥ 4 h após as 17h
TARDIA_ZONA_Q = .90  #     seção única no local: a referência é este quantil das demais da zona no município
TARDIA_19_H = .5     # #5: 2º turno, último voto ≥ 30 min após as 19h (fim das seções postergadas)
CRIT = {'sem_id': 1, 'leitor': 2, 'ja_votou': 3, 'tardia': 4, 'tardia_19': 5}


def aptos(uf, turno):
    loc = pd.read_csv(tse_parser_logs.LOCATIONS / f'eleitorado_local_votacao_2026_{uf}.csv', sep=';', encoding='latin-1', dtype=str,
                      usecols=['NR_TURNO', 'NR_ZONA', 'NR_SECAO', 'DS_TIPO_SECAO_AGREGADA', 'NR_SECAO_PRINCIPAL', 'QT_ELEITOR_ELEICAO_FEDERAL', 'NM_MUNICIPIO', 'NM_LOCAL_VOTACAO', 'NR_LOCAL_VOTACAO'])
    loc = loc[loc.NR_TURNO == str(turno)]
    z4 = lambda s: s.str.zfill(4)
    ag = loc.DS_TIPO_SECAO_AGREGADA.str.startswith('Agreg')
    su = np.where(ag, z4(loc.NR_ZONA) + '-' + z4(loc.NR_SECAO_PRINCIPAL), z4(loc.NR_ZONA) + '-' + z4(loc.NR_SECAO))
    a = pd.to_numeric(loc.QT_ELEITOR_ELEICAO_FEDERAL).groupby(su).sum()
    nm = loc[~ag].assign(sec=z4(loc.NR_ZONA) + '-' + z4(loc.NR_SECAO)).set_index('sec')[['NM_MUNICIPIO', 'NM_LOCAL_VOTACAO', 'NR_LOCAL_VOTACAO']]
    return a, nm


def ja_votou_eleitores(arq, sec, dia):
    L = tse_parser_logs.read_section_log(arq, *sec.split('-'))
    L = L[(L.aplicacao == 'VOTA') & (L.data_hora.dt.strftime('%d/%m/%Y') == dia)].reset_index(drop=True)
    m = L.mensagem
    seg = (m == 'O voto do eleitor foi computado').cumsum()
    per = pd.DataFrame({'seg': seg, 'jv': m.str.startswith('O eleitor identificado j'), 'hab': m == 'Eleitor foi habilitado'}).groupby('seg').sum()
    per = per[per.hab > 0]
    jv_t = L.loc[m.str.startswith('O eleitor identificado j'), 'data_hora']
    return int((per.jv > 0).sum()), int(jv_t.size), f'{jv_t.min():%H:%M}', f'{jv_t.max():%H:%M}'


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    com_bu = '--sem-bu' not in sys.argv
    for uf in args:
        uf = uf.upper()
        TR = {}
        for turno in (1, 2):
            arq = tse_parser_logs.zip_log(uf, turno)
            v, sec, mes = tse_parser_logs.load(arq)
            DIA = v.data.mode()[0]
            if (v.data != DIA).any():
                v = v[v.data == DIA]
            D0 = pd.to_datetime(DIA, format='%d/%m/%Y')
            sec = sec.assign(sec=sec.zona + '-' + sec.secao).set_index('sec')
            sec = tse_horarios.corrigir(arq, DIA, sec)             # seções com mais de uma urna ou log
            H = int(sec.t_pronta.dt.hour.mode()[0])
            T17, T19, POST, FIM = tse_parser_logs.horarios(sec, D0, H, turno)    # FIM: 17h, ou 19h nas seções postergadas (2º turno)
            cat = pd.Series(np.select([v.tipo_hab.str.contains('biom', na=False), (v.manual_req | v.mesario_hab) & (v.n_digital > 0),
                                       v.ano_nasc | (v.n_digital == 0)], CAT, 'Outro'), index=v.index)
            s = v.sec
            ok = v.desfecho == 'computado'
            FULL = v.loc[ok, 'conf_cargos'].value_counts().index[0]; NC = FULL.count('|') + 1
            vc = v.loc[ok & (v.conf_cargos == FULL)]
            dur = (vc.t_end - vc.t_hab).dt.total_seconds()
            FAST = tse_parser_logs.FAST_CARGO * NC
            robo = 0
            if NC >= 2:
                dt = vc[tse_parser_logs.DT_COLS[:NC]].to_numpy(float)
                robo = int((np.nanmax(np.diff(dt, axis=1), axis=1) <= 2).sum())
            iv = v.groupby(['sec', 'arq'], sort=False).t_hab.diff().dt.total_seconds()
            pos17 = v.t_hab >= s.map(T17)
            pos19 = v.t_hab >= s.map(T19)
            h_sec = tse_parser_logs.hora_abertura(sec, H)                        # hora local de abertura, por município
            abre = D0 + pd.to_timedelta(h_sec, unit='h')
            pos_fim = v.t_hab >= s.map(FIM)
            a, nm = aptos(uf, turno)
            E = s.value_counts()
            comp = (E / a.reindex(E.index)).dropna()
            pr = (v.mesario_fonte == 'pos_registro')
            # registered-elsewhere check
            reg = mes[mes.evento.isin(['registrado', 'ja_registrado', 'eleitor_secao', 'nao_eleitor_secao'])]
            reg = pd.DataFrame({'sec': reg.zona + '-' + reg.secao, 'mesario_id': reg.mesario_id}).drop_duplicates()
            mi = v.loc[v.mesario_hab & v.mesario_id.notna(), ['sec', 'mesario_id']].merge(reg.assign(ok=True), how='left', on=['sec', 'mesario_id'])
            ind = {
                'eleitores': len(v), 'secoes': len(sec), 'cedula': FULL.replace('|', ' → '), 'ncargos': NC, 'dia': DIA,
                'dur_med': float(dur.median()), 'dur_min': float(dur.min()), 'fast': int((dur < FAST).sum()), 'FAST': FAST, 'robo': robo,
                'int_med': float(iv[iv > 0].median()), 'int_min': float(iv[iv > 0].min()), 'relogio_volta': int((iv < 0).sum()),
                'antes_8h': int((v.t_hab < s.map(abre)).sum()), 'antes_pronta': int((v.t_hab < s.map(sec.t_pronta)).sum()),
                'encerr_cedo': int((sec.t_encerr < T17).sum()),
                'pos17_n': int(pos17.sum()), 'pos17_pct': float(pos17.mean()), 'pos17_secoes': float(pos17.groupby(s).any().mean()),
                'postergadas': int(POST.sum()), 'pos17_postergadas_n': int((pos17 & s.map(POST).fillna(False).astype(bool)).sum()),
                'pos_fim_n': int(pos_fim.sum()), 'pos_fim_pct': float(pos_fim.mean()),
                'pos19_n': int(pos19.sum()), 'pos19_pct': float(pos19.mean()), 'pos19_secoes': int(pos19.groupby(s).any().sum()),
                'ultimo': f'{v.t_end.max():%H:%M}',
                'biom': float((cat == CAT[0]).mean()), 'falha': float((cat == CAT[1]).mean()), 'sem_biom': float((cat == CAT[2]).mean()),
                'mes_n': int(v.mesario_hab.sum()), 'mes_pct': float(v.mesario_hab.mean()),
                'aprov_med': float(((v.t_hab - v.t_mes_req).dt.total_seconds())[v.mesario_hab].median()),
                'sem_id_n': int(pr.sum()), 'sem_id_pct': float(pr.mean()), 'mes_nao_reg': int(mi.ok.isna().sum()),
                'comp_med': float(comp.median()), 'comp_min': float(comp.min()), 'comp_max': float(comp.max()), 'comp_100': int((comp > 1).sum()),
                'troca_urna': int((sec.urnas.fillna('').str.count(',') > 0).sum()), 'n_arq': int((v.arq.groupby(s).nunique() > 1).sum()),
                'abert_30': int(((sec.t_pronta - abre).dt.total_seconds() > 1800).sum()),
                'abert_60': int(((sec.t_pronta - abre).dt.total_seconds() > 3600).sum()),
            }
            # ---- pontos fora do padrão (critérios únicos)
            P = pd.DataFrame({'eleitores': E})
            P['sem_id'] = pr.groupby(s).sum()
            P['mes'] = v.mesario_hab.groupby(s).sum()
            P['biom'] = (cat == CAT[0]).groupby(s).mean()
            P['falha'] = (cat == CAT[1]).groupby(s).mean()
            mtop = v[v.mesario_hab & v.mesario_id.notna()].groupby(['sec', 'mesario_id']).size().groupby('sec').max()
            P['mes_top'] = mtop
            P['pos17'] = pos17.groupby(s).sum()
            P['pos19'] = pos19.groupby(s).sum()
            P['ultimo_h'] = (v.t_end.groupby(s).max() - T17).dt.total_seconds() / 3600
            P['ultimo_h19'] = P.ultimo_h - (H_FIM_POST - H_FIM)
            P['postergada'] = POST.reindex(P.index).fillna(False).astype(bool)
            # vizinha mais tardia do mesmo local de votação (fila real costuma atrasar o local inteiro)
            local = nm.NM_MUNICIPIO + '|' + nm.index.str[:4] + '|' + nm.NR_LOCAL_VOTACAO     # o nome se repete entre escolas
            lv = local.reindex(P.index)
            gu = P.ultimo_h.groupby(lv)
            seg = gu.transform(lambda x: x.nlargest(2).iloc[-1] if len(x) > 1 else np.nan)   # 2ª maior do local
            P['viz_h'] = np.where(P.ultimo_h >= seg, seg, gu.transform('max'))                 # a mais tardia entre as outras
            # seção única no local: compara com as demais da mesma zona no município (sozinha ela seria a própria vizinha)
            unica = lv.map(lv.value_counts()) == 1
            zm = nm.NM_MUNICIPIO.reindex(P.index) + '|' + P.index.str[:4]
            for _, g in P.ultimo_h.groupby(zm):
                for k in g.index[unica.reindex(g.index).to_numpy()]:
                    P.loc[k, 'viz_h'] = g.drop(k).quantile(TARDIA_ZONA_Q)
            P['gap_viz'] = (P.ultimo_h - P.viz_h).fillna(np.inf)                               # sem nenhuma comparação
            P['unica'] = unica
            P['abertura'] = sec.t_pronta.dt.strftime('%H:%M')
            P['n_ja_votou'] = sec.n_ja_votou
            P['urnas'] = sec.urnas.fillna('').str.count(',') + 1
            P = P.fillna({'sem_id': 0, 'mes': 0, 'mes_top': 0, 'pos17': 0, 'pos19': 0, 'n_ja_votou': 0})
            P['jv_frac'] = P.n_ja_votou / P.eleitores
            pts = []
            for k, r in P[P.sem_id > SEM_ID].iterrows():
                pts.append(dict(sec=k, tipo='sem_id', susp=int(r.sem_id), txt=f'{int(r.sem_id)} liberações por digital de mesário sem identificação; biométrica {r.biom:.0%}' + (f'; {int(r.urnas)} urnas' if r.urnas > 1 else '')))
            # a seção pode cair também no #1: no total ela conta uma vez só, pelo maior número de eleitores
            for k, r in P[P.falha > FALHA].iterrows():
                pts.append(dict(sec=k, tipo='leitor', susp=int(r.mes), txt=f'leitor falhou para {r.falha:.0%} dos eleitores; {int(r.mes)} liberações por mesário, {int(r.mes_top)} pelo mesmo título'))
            # votação tardia, critério 17h (no 2º turno só nas seções não postergadas)
            tardia = ((P.ultimo_h > TARDIA_H) & (P.gap_viz >= TARDIA_VIZ_H) & ~P.postergada) | (P.ultimo_h >= TARDIA_ABS_H)
            for k, r in P[tardia].iterrows():
                viz = ('sem seção de comparação' if not np.isfinite(r.gap_viz)
                       else f'única do local; p90 da zona no município: {r.viz_h:.1f} h' if r.unica
                       else f'vizinha mais tardia do local: {r.viz_h:.1f} h')
                pts.append(dict(sec=k, tipo='tardia', susp=int(r.pos17), txt=f'abriu {r.abertura}; último voto {r.ultimo_h:.1f} h após as 17h ({viz}); {int(r.pos17)} eleitores após as 17h'))
            if turno == 2:   # critério 19h: depois do fim das seções postergadas, em qualquer seção
                for k, r in P[P.ultimo_h19 >= TARDIA_19_H].iterrows():
                    pts.append(dict(sec=k, tipo='tardia_19', susp=int(r.pos19), txt=f'abriu {r.abertura}; {"postergada; " if r.postergada else ""}último voto {r.ultimo_h19 * 60:.0f} min após as 19h; {int(r.pos19)} eleitores após as 19h'))
            # candidatas pelo nº de alertas (cache); o critério vale sobre os eleitores habilitados após alerta, que são ≤ alertas
            for k, r in P[(P.n_ja_votou > JA_VOTOU) | (P.jv_frac > JA_VOTOU_FRAC)].iterrows():
                n_el, n_al, t0, t1 = ja_votou_eleitores(arq, k, DIA)
                if not (n_el > JA_VOTOU or n_el / r.eleitores > JA_VOTOU_FRAC):
                    continue
                pts.append(dict(sec=k, tipo='ja_votou', susp=n_el, txt=f'{n_al} alertas "eleitor já votou" ({t0}–{t1}); {n_el} eleitores habilitados logo após um alerta ({n_el / r.eleitores:.0%} da seção)'))
            for p in pts:
                p['crit'] = CRIT[p['tipo']]
                p['eleitores'] = int(P.loc[p['sec'], 'eleitores'])
                p['local'] = (nm.NM_MUNICIPIO.get(p['sec'], '') + ' — ' + nm.NM_LOCAL_VOTACAO.get(p['sec'], '')) if p['sec'] in nm.index else ''
            # no double count per section: max susp per section
            dfp = pd.DataFrame(pts)
            tot = int(dfp.groupby('sec').susp.max().sum()) if len(dfp) else 0
            # ---- procedimento da seção (zerésima, reinício, erros, encerramento): seções, sem contar eleitores suspeitos
            PR = tse_parser_logs.procedimento(sec, mes, v, D0, H)
            proc = {c: int(PR[c].sum()) for c in PR.columns}
            graves = []
            for k, r in PR[PR[[c for c in tse_parser_logs.PROC_GRAVE if c in PR]].any(axis=1)].iterrows() if len(PR.columns) else []:
                graves.append(dict(sec=k, sinais=[c for c in PR.columns if r[c]], eleitores=int(E.get(k, 0)), urnas=int(P.urnas.get(k, 1)),
                                   local=(nm.NM_MUNICIPIO.get(k, '') + ' — ' + nm.NM_LOCAL_VOTACAO.get(k, '')) if k in nm.index else ''))
            for g in graves:
                g['crit'] = [tse_parser_logs.PROC_N[c] for c in g['sinais'] if c in tse_parser_logs.PROC_N]
            # ---- informação (não é suspeita): seções postergadas e métricas por seção para os histogramas
            ind['postergadas_pct'] = float(POST.mean())
            ind['postergadas_eleitores'] = int(E.reindex(POST.index[POST]).fillna(0).sum())
            dc = dur / NC
            ind['dur_cargo_hist'] = np.histogram(dc.clip(upper=60), bins=np.arange(0, 61, 1))[0].tolist()   # 1 s por bin; o último inclui ≥ 60 s
            M = P[['eleitores', 'sem_id', 'falha', 'biom', 'n_ja_votou', 'jv_frac', 'pos17', 'pos19', 'ultimo_h', 'ultimo_h19',
                   'gap_viz', 'postergada', 'urnas']].copy()
            M['mes_pct'] = P.mes / P.eleitores
            M['comparecimento'] = comp.reindex(M.index)
            M['abertura_min'] = ((sec.t_pronta - abre).dt.total_seconds() / 60).reindex(M.index)
            M['encerr_h'] = ((sec.t_encerr - D0).dt.total_seconds() / 3600 - (h_sec - 8)).reindex(M.index)   # horário de Brasília
            M['gap_max_min'] = (iv.groupby(s).max() / 60).reindex(M.index)
            M['dur_cargo_med'] = dc.groupby(vc.sec).median().reindex(M.index)
            M['fast_n'] = (dur < FAST).groupby(vc.sec).sum().reindex(M.index).fillna(0)
            M['zer_pronta_min'] = ((sec.t_pronta - sec.t_zer).dt.total_seconds() / 60).reindex(M.index)
            for c in ('n_erro', 'n_bateria', 'n_reinicio', 'n_deslig'):
                M[c] = sec[c].reindex(M.index)
            M = M.assign(uf=uf, turno=turno).rename_axis('sec').reset_index()
            (tse_parser_logs.RESULTS / uf).mkdir(parents=True, exist_ok=True)
            ptmp = tse_parser_logs.RESULTS / uf / f'.secoes_{uf}_{turno}T.tmp'
            M.to_parquet(ptmp, index=False)
            ptmp.replace(tse_parser_logs.RESULTS / uf / f'secoes_{uf}_{turno}T.parquet')
            # ---- os critérios #1–#44 (e #52–#58 com o BU) por seção: resposta percentual de cada um
            INT = tse_integridade.load(arq, DIA)
            F, O, EQ, cinfo = tse_criterios.turno(v, sec, mes, D0, H, turno, cat, pts, a, corrompidas=INT.sec)
            cinfo['log_corrompido'] = {c: int((INT[c] > 0).sum()) for c in ('linha_invalida', 'msg_alterada', 'arquivo_corrompido')}
            binfo = None
            if com_bu and tse_parser_bu.zip_bu(uf, turno).exists():
                bdf, votos = tse_parser_bu.load(uf, turno)
                FB, binfo, comp_ok, incompleto = tse_criterios.bu(bdf.set_index('sec'), votos, v, sec, cat, a, local)
                F = F.join(FB, how='outer').fillna(False).astype(bool)
                F.loc[F.index.isin(comp_ok), 9] = False           # #9: o BU não confirma o excesso
                F.loc[F.index.isin(incompleto), 29] = False   # #29: falta parte do log, não dá para afirmar
                del bdf, votos
            TR[turno] = (F, O, EQ)
            stmp = tse_parser_logs.RESULTS / uf / f'.sinais_{uf}_{turno}T.tmp'
            F.rename(columns=str).rename_axis('sec').reset_index().to_parquet(stmp, index=False)
            stmp.replace(tse_parser_logs.RESULTS / uf / f'sinais_{uf}_{turno}T.parquet')
            OUT[f'{uf}{turno}'] = dict(ind=ind, pontos=pts, total_susp=tot, procedimento=proc, proc_graves=graves,
                                       criterios=tse_criterios.resumo(F), criterios_info=cinfo, bu=binfo)
            print(uf, turno, len(v), 'pontos', len(pts), 'susp', tot, 'proc graves', len(graves), flush=True)
            del v, vc, cat, s, iv, pos17, pos19, pos_fim; gc.collect()
        # ---- comparação entre turnos (#45–#51), gravada junto com o 2º turno
        (F1, O1, E1), (F2, O2, E2) = TR[1], TR[2]
        G, ginfo, _ = tse_criterios.entre_turnos(F1, F2, O1, O2, E1, E2, local)
        OUT[f'{uf}2']['entre_turnos'] = dict(criterios=tse_criterios.resumo(G), **ginfo)
        etmp = tse_parser_logs.RESULTS / uf / f'.sinais_{uf}_entre.tmp'
        G.rename(columns=str).rename_axis('sec').reset_index().to_parquet(etmp, index=False)
        etmp.replace(tse_parser_logs.RESULTS / uf / f'sinais_{uf}_entre.parquet')
        print(uf, 'entre turnos', {k: v_['secoes'] for k, v_ in tse_criterios.resumo(G).items()}, flush=True)
        del TR, F1, F2, O1, O2, E1, E2, G; gc.collect()

    for uf in dict.fromkeys(u.upper() for u in args):   # um arquivo por UF, mesmo com várias UFs na linha de comando
        saida = tse_parser_logs.RESULTS / uf / f'resumo_{uf}.json'
        saida.parent.mkdir(parents=True, exist_ok=True)
        tmp = saida.with_suffix('.tmp')                      # grava inteiro antes de substituir (execução sem supervisão)
        json.dump({k: v for k, v in OUT.items() if k[:-1] == uf}, open(tmp, 'w', encoding='utf8'), ensure_ascii=False, indent=1, default=str)
        tmp.replace(saida)
        print('gravado', saida)


if __name__ == '__main__':   # o parse usa processos (spawn no Windows): o script não pode rodar ao ser importado
    main()
