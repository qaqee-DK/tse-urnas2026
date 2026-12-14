"""Para uma UF: o log do 2º turno de cada seção contém todas as linhas do log do 1º turno?
uso: python src/extras/check_1t_in_2t.py RR
Compara as linhas (texto completo) de todos os logd.dat (inclusive arquivados) de cada seção.
"""
import sys, zipfile, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # raiz do projeto, para 'import src.…'
import src.tse_parser_logs as tse_parser_logs

uf = sys.argv[1]


def secoes(path):
    return {(z, s): n for n, z, s, _ in tse_parser_logs._zip_members(path)}


def linhas(zf, nome):
    out = set()
    for txt in tse_parser_logs._log_texts(zf.read(nome)):
        out.update(l for l in txt.splitlines() if l.count('\t') >= 5)
    return out


p1, p2 = tse_parser_logs.zip_log(uf, 1), tse_parser_logs.zip_log(uf, 2)
s1, s2 = secoes(p1), secoes(p2)
print(f'seções 1T={len(s1)} 2T={len(s2)} só 1T={len(s1.keys() - s2.keys())} só 2T={len(s2.keys() - s1.keys())}')

res = collections.Counter()
falta = []
with zipfile.ZipFile(p1) as z1, zipfile.ZipFile(p2) as z2:
    for k in sorted(s1.keys() & s2.keys()):
        a, b = linhas(z1, s1[k]), linhas(z2, s2[k])
        miss = a - b
        # linhas do dia do 1º turno (VOTA) que faltam
        miss_vota = {l for l in miss if l.split('\t')[3] == 'VOTA' and 'Eleitor foi habilitado' in l}
        if not miss:
            res['completo'] += 1
        elif not miss_vota:
            res['faltam linhas, nenhuma habilitação'] += 1
            falta.append((k, len(a), len(miss), 0))
        else:
            res['faltam habilitações do 1T'] += 1
            falta.append((k, len(a), len(miss), len(miss_vota)))
print(dict(res))
for k, na, nm, nv in sorted(falta, key=lambda r: -r[3])[:25]:
    print(f'  {k[0]}-{k[1]}: linhas 1T={na} faltam={nm} habilitações faltando={nv}')
print('total habilitações 1T ausentes do 2T:', sum(r[3] for r in falta))
