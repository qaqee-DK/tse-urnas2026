"""Resposta percentual de cada critério (#1–#58): % das seções sinalizadas, por UF e turno (para as conclusões).

uso (da raiz do projeto): python -m src.extras.tse_tabela_criterios              (todas as UFs com resumo)
                          python -m src.extras.tse_tabela_criterios RR AC DF PE MG

Lê results/{UF}/resumo_{UF}.json (campo 'criterios', gravado por tse_resumo.py) e grava results/figs/criterios.md e .json.
Resumos de antes do campo 'criterios' (tse_resumo.py sem tse_criterios.py): os critérios de definição idêntica são
recalculados de secoes_{UF}_{T}T.parquet e de 'ind'/'pontos'/'procedimento'; os outros ficam "—" até a UF ser refeita.
"""
import json
import sys

import numpy as np
import pandas as pd

import src.tse_parser_logs as tse_parser_logs

NOMES = {
    1: 'Liberações pela digital de um mesário que a urna não identifica',
    2: 'Leitor biométrico inoperante: > 30% liberados à mão após 4 falhas de digital',
    3: 'Habilitação logo após o alerta "eleitor já votou"',
    4: 'Último voto > 2 h após as 17h, bem depois das vizinhas do local',
    5: 'Último voto ≥ 30 min após as 19h (2º turno)',
    6: 'Relógio da urna voltando no tempo entre eleitores',
    7: 'Eleitor antes da abertura ou depois do encerramento da urna',
    8: 'Urna encerrada antes das 17h',
    9: 'Mais votantes que eleitores aptos, confirmado no BU',
    10: 'Liberação por mesário que não está registrado na seção',
    11: 'Log ilegível ou corrompido, inclusive o que a própria urna arquivou assim',
    12: 'Dois ou mais votos com menos de 3 s por cargo',
    13: 'Votos com todos os cargos digitados a ≤ 2 s um do outro',
    14: 'Seção que vota mais rápido que o padrão da UF',
    15: 'Cinco ou mais eleitores habilitados em sequência muito curta',
    16: 'Intervalos entre eleitores regulares demais',
    17: 'Mais de 45 min sem eleitor durante a votação',
    18: 'Falhas de digital acima do padrão da UF',
    19: 'Liberações por mesário acima do padrão da UF',
    20: 'Mesmo título de mesário liberando eleitores em duas seções, a < 60 min',
    21: 'Mesário aprova a liberação em ≤ 3 s (mediana da seção)',
    22: 'Mais liberações manuais ou sem biometria na última hora',
    23: 'Urna pronta > 45 min depois do horário de abertura',
    24: 'Mais de uma urna ou log arquivado na seção (contingência)',
    25: '1% das seções com mais eleitores habilitados após as 17h',
    26: 'Eleitor habilitado após as 19h (2º turno)',
    27: 'Comparecimento muito acima ou abaixo do padrão da UF',
    28: 'Muitos eleitores sem biometria no cadastro',
    29: 'Sem zerésima no dia da eleição',
    30: 'Zerésima emitida mais de uma vez pela mesma urna',
    31: 'Zerésima emitida depois do 1º eleitor',
    32: 'Zerésima gerada, mas não impressa',
    33: 'Erro da urna impede gravar o voto de um eleitor',
    34: 'Zerésima emitida depois das 8h',
    35: 'Teste de teclado da urna não feito',
    36: 'Nenhum mesário registrado antes da abertura',
    37: 'Votação reiniciada ou urna desligada durante a votação',
    38: 'Três ou mais erros de equipamento no log (leitor, teclado, impressora)',
    39: 'Urna operando na bateria (falta de energia)',
    40: 'Tentativa de suspender eleitor com título que não é de mesário',
    41: 'Limite de mesários registrados na urna atingido',
    42: 'Tentativa de encerrar a votação antes do horário',
    43: 'Encerramento com título de quem não é mesário registrado',
    44: 'Boletim de Urna reimpresso',
    45: 'Comparecimento sobe do 1º para o 2º turno, fora do padrão',
    46: 'Biometria cai do 1º para o 2º turno, fora do padrão',
    47: 'Liberações por mesário sobem do 1º para o 2º turno, fora do padrão',
    48: 'Mais eleitores após o fim da votação no 2º turno que no 1º',
    49: 'Tempo por cargo cai do 1º para o 2º turno, fora do padrão',
    50: 'Abertura > 45 min atrasada só no 2º turno',
    51: 'Equipe de mesários toda nova ou urna trocada entre os turnos',
    52: 'BU: comparecimento fora do intervalo dado pelo log',
    53: 'BU: habilitações por tipo diferem do log em > 2',
    54: 'BU: emitido por urna diferente da do log',
    55: 'BU: horários fora da janela de votação do log',
    56: 'BU: os totais do próprio BU não fecham',
    57: 'BU: seção sem BU ou sem log, ou aptos ≠ cadastro',
    58: 'BU: votos distribuídos de outro modo que nas seções do mesmo local',
}
CMP = range(45, 52)
BU = range(52, 59)
Z = tse_parser_logs.Z_FLAG


def legado(uf, t, r):
    """{nº: (seções, N)} dos critérios que dá para tirar de um resumo antigo (mesma definição de tse_criterios)."""
    f = tse_parser_logs.RESULTS / uf / f'secoes_{uf}_{t}T.parquet'
    if not f.exists():
        return {}
    M = pd.read_parquet(f).set_index('sec')
    N = len(M)
    z = tse_parser_logs.robust_z
    out = {}
    pts = pd.DataFrame(r['pontos']) if r['pontos'] else pd.DataFrame(columns=['sec', 'crit'])
    for c in (1, 2, 3, 4, 5):
        out[c] = pts.loc[pts.crit == c, 'sec'].nunique()
    ind = r['ind']
    out[6] = 0 if ind['relogio_volta'] == 0 else None
    out[8] = ind['encerr_cedo']
    out[9] = int((M.comparecimento > 1).sum())
    out[10] = 0 if ind['mes_nao_reg'] == 0 else None
    out[12] = int((M.fast_n >= 2).sum())
    out[17] = int((M.gap_max_min > 45).sum())
    out[19] = int((z(M.mes_pct) > Z).sum())
    out[23] = int((M.abertura_min > 45).sum())
    p17 = (M.pos17 / M.eleitores).where(~M.postergada.astype(bool))
    out[25] = int((p17 > p17.quantile(.99)).sum())
    out[26] = int((M.pos19 > 0).sum()) if t == 2 else 0
    out[27] = int((z(M.comparecimento).abs() > Z).sum())
    for c, n in tse_parser_logs.PROC_N.items():
        if c in r.get('procedimento', {}):
            out[n] = r['procedimento'][c]
    return {k: (v, N) for k, v in out.items() if v is not None}


def pct(k, n):
    if k is None or not n:
        return '—'
    if k == 0:
        return '0'
    p = 100 * k / n
    s = f'{p:.2f}' if p >= .1 else f'{p:.3f}' if p >= .001 else f'{p:.4f}'
    return s.replace('.', ',') + '%'


def main(ufs=None):
    ufs = ufs or sorted(p.name for p in tse_parser_logs.RESULTS.iterdir() if p.is_dir() and (p / f'resumo_{p.name}.json').exists())
    V = {}                                   # (uf, t) -> {nº: (seções, N)}
    for uf in ufs:
        f = tse_parser_logs.RESULTS / uf / f'resumo_{uf}.json'
        if not f.exists():
            continue
        R = json.load(open(f, encoding='utf8'))
        for t in (1, 2):
            r = R.get(f'{uf}{t}')
            if not r:
                continue
            if 'criterios' in r:
                V[uf, t] = {int(k): (d['secoes'], d['N']) for k, d in r['criterios'].items()}
                if t == 2 and 'entre_turnos' in r:
                    V[uf, 'C'] = {int(k): (d['secoes'], d['N']) for k, d in r['entre_turnos']['criterios'].items()}
            else:
                V[uf, t] = legado(uf, t, r)
    ufs = [u for u in ufs if (u, 1) in V]
    linhas = ['| # | Critério | ' + ' | '.join(ufs) + ' | Total |', '|---:|---|' + '---:|' * (len(ufs) + 1)]
    js = {}
    for c, nome in NOMES.items():
        cel, tot = [], {1: [0, 0, True], 2: [0, 0, True], 'C': [0, 0, True]}
        for uf in ufs:
            if c in CMP:
                k, n = V.get((uf, 'C'), {}).get(c, (None, None))
                cel.append(pct(k, n))
                ts = ['C']; vals = {'C': (k, n)}
            else:
                vals = {t: V.get((uf, t), {}).get(c, (None, None)) for t in (1, 2)}
                if c in (5, 26) and vals[1][0] is not None:       # critérios só do 2º turno
                    cel.append(pct(*vals[2]))
                else:
                    cel.append(f'{pct(*vals[1])} / {pct(*vals[2])}')
                ts = [1, 2]
            for t in ts:
                k, n = vals[t]
                if k is None:
                    tot[t][2] = False
                else:
                    tot[t][0] += k; tot[t][1] += n
            js.setdefault(c, {})[uf] = {str(t): dict(secoes=vals[t][0], N=vals[t][1]) for t in ts}
        f = lambda t: pct(tot[t][0], tot[t][1]) if tot[t][2] and tot[t][1] else '—'
        total = f('C') if c in CMP else f(2) if c in (5, 26) else f'{f(1)} / {f(2)}'
        linhas.append(f'| {c} | {nome} | ' + ' | '.join(cel) + f' | {total} |')
    figs = tse_parser_logs.RESULTS / 'figs'
    figs.mkdir(parents=True, exist_ok=True)
    cab = ('% das seções sinalizadas por critério: 1º / 2º turno (#5 e #26 só no 2º; #45–#51 sobre as seções dos dois turnos). '
           '"—" = ainda não calculado para a UF (refazer com `python -m src.tse_resumo UF`). Total só quando todas as UFs têm o número.\n\n')
    (figs / 'criterios.md').write_text(cab + '\n'.join(linhas) + '\n', encoding='utf8')
    json.dump(js, open(figs / 'criterios.json', 'w', encoding='utf8'), ensure_ascii=False, indent=1)
    print('gravado', figs / 'criterios.md')


if __name__ == '__main__':
    main([u.upper() for u in sys.argv[1:]] or None)
