"""RDV × BU: reconta o Registro Digital do Voto de cada seção e compara, votável por votável, com o Boletim de Urna.

Compara, por seção e cargo, os votos nominais (por número), de legenda (por partido), brancos e nulos.
Precisa dos ZIPs _rdv.zip (tse_dw_zips.py --tipos rdv) e _bu.zip.

  python -m src.tse_rdv RR AC

Saída: results/{UF}/rdv_{UF}.csv (só as diferenças) e results/{UF}/rdv_{UF}.json (contagens por turno).
"""
import json
import os
import sys
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

import src.tse_parser_bu as tse_parser_bu
import src.tse_parser_logs as tse_parser_logs
from src.tse_vsc import por_secao

# TipoVoto do RDV: 1 legenda, 2 nominal, 3 branco, 4 nulo; 5 = branco e 6–8 = nulos após suspensão, repetição ou sem candidato
CLASSE = {1: 'legenda', 2: 'nominal', 3: 'branco', 4: 'nulo', 5: 'branco', 6: 'nulo', 7: 'nulo', 8: 'nulo'}
BU_CLASSE = tse_parser_bu.TIPO_VOTO


def contar(raw: bytes) -> Counter:
    """Counter de (cargo, classe, número ou partido) de um -rdv.dat."""
    c = Counter()

    def anda(no):
        _, cons, _, v = no
        if not cons:
            return
        # nó de um cargo: [código do cargo (tag de contexto), votos por eleitor, lista de votos]
        if len(v) == 3 and v[0][0] == 2 and not v[0][1] and v[1][0] == 0 and not v[1][1] and v[2][1]:
            cargo = tse_parser_bu._int(v[0])
            for voto in v[2][3]:
                tipo, *resto = voto[3]
                classe = CLASSE.get(tse_parser_bu._int(tipo), f'tipo {tse_parser_bu._int(tipo)}')
                chave = 0
                if classe in ('nominal', 'legenda'):
                    digitos = resto[0][3].decode()
                    chave = int(digitos[:2] if classe == 'legenda' else digitos)
                c[cargo, classe, chave] += 1
            return
        for f in v:
            anda(f)

    for no in tse_parser_bu._decode(raw):
        anda(no)
    return c


def _lote(itens):
    """itens: (sec, bytes do rdv, {chave: votos do BU}) -> diferenças."""
    out, n_votos = [], 0
    for sec, raw, bu in itens:
        try:
            rdv = contar(raw)
        except Exception as e:                             # RDV ilegível: registra e segue
            out.append(dict(sec=sec, cargo=0, classe='ilegível', numero=0, rdv=0, bu=0, erro=repr(e)[:200]))
            continue
        n_votos += sum(rdv.values())
        for k in sorted(set(rdv) | set(bu), key=str):
            if rdv.get(k, 0) != bu.get(k, 0):
                out.append(dict(sec=sec, cargo=k[0], classe=k[1], numero=k[2], rdv=rdv.get(k, 0), bu=bu.get(k, 0), erro=''))
    return out, n_votos


def do_bu(votos: pd.DataFrame) -> dict:
    """{sec: {(cargo, classe, número ou partido): votos}} a partir de tse_parser_bu.load."""
    d = votos.assign(classe=votos.tipo_voto.map(BU_CLASSE))
    d['chave'] = d.numero.where(d.classe == 'nominal', d.partido.where(d.classe == 'legenda', 0)).fillna(0).astype(int)
    out = {}
    for (sec, cargo, classe, chave), n in d.groupby(['sec', 'cargo', 'classe', 'chave']).votos.sum().items():
        if n:
            out.setdefault(sec, {})[int(cargo), classe, int(chave)] = int(n)
    return out


def conferir(uf: str, turno: int, workers=None, chunk=100):
    bu_df, votos = tse_parser_bu.load(uf, turno)
    bu = do_bu(votos)
    del votos
    workers = workers or os.cpu_count()
    difs, n_votos = [], 0
    with zipfile.ZipFile(tse_parser_logs.zip_tipo(uf, turno, 'rdv')) as z, ProcessPoolExecutor(workers) as ex:
        membros = por_secao(z, '-rdv.dat')
        ordem = sorted(membros, key=lambda s: membros[s].header_offset)
        lotes = ([(s, z.read(membros[s]), bu.get(s, {})) for s in ordem[i:i + chunk]] for i in range(0, len(ordem), chunk))
        for d, n in tse_parser_logs.mapear(ex, _lote, lotes, 2 * workers):
            difs.extend(d)
            n_votos += n
    secs_bu = set(bu_df.sec)
    info = dict(secoes_rdv=len(membros), secoes_bu=len(secs_bu), sem_rdv=sorted(secs_bu - set(membros)),
                sem_bu=sorted(set(membros) - secs_bu), votos_rdv=n_votos,
                secoes_com_diferenca=len({d['sec'] for d in difs}))
    return info, [dict(uf=uf, turno=turno, **d) for d in difs]


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    for uf in (u.upper() for u in sys.argv[1:]):
        infos, difs = {}, []
        for turno in (1, 2):
            infos[turno], d = conferir(uf, turno)
            difs += d
            i = infos[turno]
            print(f'{uf} {turno}T: {i["secoes_rdv"]} RDV, {i["secoes_bu"]} BU, {i["votos_rdv"]:,} votos, '
                  f'{i["secoes_com_diferenca"]} seções com diferença, {len(i["sem_rdv"])} sem RDV, {len(i["sem_bu"])} sem BU', flush=True)
        pasta = tse_parser_logs.RESULTS / uf
        pasta.mkdir(parents=True, exist_ok=True)
        cols = ['uf', 'turno', 'sec', 'cargo', 'classe', 'numero', 'rdv', 'bu', 'erro']
        pd.DataFrame(difs, columns=cols).to_csv(pasta / f'rdv_{uf}.csv', index=False)
        (pasta / f'rdv_{uf}.json').write_text(json.dumps(infos, ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
