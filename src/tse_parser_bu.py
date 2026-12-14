"""
Parser dos Boletins de Urna (BU) dos ZIPs oficiais do TSE baixados por tse_dw_zips.py --tipos bu
(data/logs/zips/arqurna_2026_{1|2}t_{UF}_bu.zip: um "-bu.dat" por seção).

O -bu.dat é ASN.1 em DER: um envelope (EntidadeEnvelopeGenerico) cujo último campo, um OCTET STRING,
traz a EntidadeBoletimUrna. Não há biblioteca ASN.1 no ambiente, então o decodificador abaixo lê os TLV
diretamente, e os campos são tomados pela posição na estrutura. A estrutura foi deduzida dos arquivos e
conferida com o log da mesma seção (aptos, comparecimento, habilitações, urna, horários):

  BoletimUrna  = cabeçalho, fase, urna, identificação da seção, emissão, [abertura, encerramento],
                 habilitados, [hab. sem biometria (ano de nascimento), biométricas, manuais],
                 resultados por eleição, ...
  Urna         = tipo, versão, correspondência {identificação, carga {nº interno da urna, nº de série,
                 {código do cartão, hash, ...}, data/hora da carga, código da carga}}, ...
  Por eleição  = id, aptos, aptos (2ª contagem), 0, resultados por tipo de cargo
  Por tipo     = tipo (1 majoritário, 2 proporcional), comparecimento, totais por cargo
  Por cargo    = código (1 Presidente, 3 Governador, 5 Senador, 6 Dep. Federal, 7 Dep. Estadual, 8 Dep. Distrital),
                 ordem, votos {tipo de voto, quantidade, [partido, número], ...}
  Tipo de voto = 1 nominal, 2 branco, 3 nulo, 4 legenda (demais códigos ficam como estão)

Uso:
    import src.tse_parser_bu as tse_parser_bu
    bu, votos = tse_parser_bu.load('RR', 1)     # uma linha por seção; uma linha por (seção, cargo, tipo, votável)
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pandas as pd

import src.tse_parser_logs as tse_parser_logs

VERSION = 2   # muda -> cache refeito
CACHE = tse_parser_logs.CACHE
_NOME = re.compile(r'^[a-z](\d{5})([a-z]{2})(\d{5})(\d{4})(\d{4})-bu\.dat$', re.I)
CARGOS = {1: 'Presidente', 3: 'Governador', 5: 'Senador', 6: 'Deputado Federal', 7: 'Deputado Estadual', 8: 'Deputado Distrital'}
TIPO_VOTO = {1: 'nominal', 2: 'branco', 3: 'nulo', 4: 'legenda'}


def zip_bu(uf: str, turno: int) -> Path:
    """ZIP dos BUs de uma UF e turno, em data/logs/zips/ (baixado por tse_dw_zips.py --tipos bu)."""
    return tse_parser_logs.ZIPS / f'arqurna_2026_{turno}t_{uf.upper()}_bu.zip'


# ---- BER/DER mínimo: cada nó é (classe, construído, tag, valor), valor = bytes ou lista de nós
def _tlv(b: bytes, i: int):
    t = b[i]; i += 1
    cls, cons, num = t >> 6, (t >> 5) & 1, t & 31
    if num == 31:                                          # tag longa
        num = 0
        while True:
            x = b[i]; i += 1
            num = (num << 7) | (x & 127)
            if not x & 128:
                break
    n = b[i]; i += 1
    if n & 128:                                            # comprimento longo
        k = n & 127
        n = int.from_bytes(b[i:i + k], 'big'); i += k
    return cls, cons, num, b[i:i + n], i + n


def _decode(b: bytes):
    out, i = [], 0
    while i < len(b):
        cls, cons, num, v, i = _tlv(b, i)
        out.append((cls, cons, num, _decode(v) if cons else v))
    return out


def _int(n):
    return int.from_bytes(n[3], 'big', signed=True)


def _str(n):
    return n[3].decode('latin-1')


def _ts(n):
    return pd.Timestamp(_str(n))                            # 20261004T070035


def parse_bu(raw: bytes):
    """(campos da seção, [votos]) de um -bu.dat."""
    env = _decode(raw)[0][3]
    bu = _decode(env[-1][3])[0][3]                         # conteúdo do envelope = EntidadeBoletimUrna
    cab, fase, urna, ident, emissao, dados, hab = bu[:7]
    # contagem por tipo de habilitação é opcional (tag [1]): ausente no exterior (ZZ), onde não há biometria
    tem_ht = bu[7][0] == 2
    hab_tipo, res = (bu[7], bu[8]) if tem_ht else (None, bu[7])
    corr = urna[3][2][3]                                   # correspondência: identificação, carga
    carga = corr[1][3]
    mz, local, secao = ident[3][0][3], _int(ident[3][1]), _int(ident[3][2])
    r = dict(municipio=f'{_int(mz[0]):05d}', zona=f'{_int(mz[1]):04d}', secao=f'{secao:04d}', local=local,
             fase=_int(fase), tipo_urna=_int(urna[3][0]), versao=_str(urna[3][1]),
             urna=f'{_int(carga[0]):08d}', carga_data=_ts(carga[3]), carga_cod=_str(carga[4]),
             emissao=_ts(emissao), hab=_int(hab), extra=len(bu) - (9 if tem_ht else 8))
    dd = dados[3]
    r['abertura'], r['encerramento'] = (_ts(dd[0]), _ts(dd[1])) if len(dd) >= 2 else (pd.NaT, pd.NaT)
    ht = ([_int(x) for x in hab_tipo[3]] if tem_ht else []) + [float('nan')] * 3
    r['hab_ano'], r['hab_biom'], r['hab_manual'] = ht[:3]
    votos, eleicoes = [], []
    for el in res[3]:
        e = el[3]
        id_el, aptos, aptos2, x0 = (_int(x) for x in e[:4])
        eleicoes.append((id_el, aptos, aptos2, x0))
        for rv in e[4][3]:                                 # por tipo de cargo
            tipo_cargo, comp = _int(rv[3][0]), _int(rv[3][1])
            for tc in rv[3][2][3]:                         # por cargo
                c = tc[3]
                cargo = _int(c[0])
                for vv in c[2][3]:                         # por votável
                    f = {n[2]: n for n in vv[3] if n[0] == 2}   # campos com tag de contexto [1] tipo, [2] qtd, [3] votável
                    pc = f.get(3)
                    votos.append((id_el, tipo_cargo, comp, cargo, _int(f[1]), _int(f[2]),
                                  _int(pc[3][0]) if pc else None, _int(pc[3][1]) if pc else None))
    r['aptos'] = max(a for _, a, _, _ in eleicoes) if eleicoes else None
    r['aptos2'] = max(a for _, _, a, _ in eleicoes) if eleicoes else None
    r['eleicoes'] = len(eleicoes)
    return r, votos


VOTOS_COLS = ['eleicao', 'tipo_cargo', 'comparecimento', 'cargo', 'tipo_voto', 'votos', 'partido', 'numero']
_LOTE = 2000   # BUs por lote: os votos viram DataFrame a cada lote (SP 1T tem ~25 milhões de linhas)


def _votos_df(secs, vot):
    d = pd.DataFrame(vot, columns=VOTOS_COLS)
    d = d.astype({c: 'int32' for c in VOTOS_COLS[:6]} | {'partido': 'float32', 'numero': 'float32'})
    d.insert(0, 'sec', secs)
    return d


def parse_zip(path):
    """(bu, votos, erros) de um ZIP de BUs; votos tem uma linha por seção × cargo × votável (VOTOS_COLS)."""
    rows, erros, lotes, secs, vot = [], [], [], [], []
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            m = _NOME.match(Path(n).name)
            if not m:
                continue
            try:
                r, vs = parse_bu(z.read(n))
            except Exception as e:                         # BU ilegível: registra e segue
                erros.append(dict(arquivo=n, erro=repr(e)[:200]))
                continue
            if (r['zona'], r['secao']) != (m.group(4), m.group(5)):
                r['nome_diverge'] = f'{m.group(4)}-{m.group(5)}'
            sec = r['zona'] + '-' + r['secao']
            rows.append(dict(sec=sec, **r))
            secs += [sec] * len(vs)
            vot += vs
            if len(rows) % _LOTE == 0:
                lotes.append(_votos_df(secs, vot)); secs, vot = [], []
    lotes.append(_votos_df(secs, vot))
    bu = pd.DataFrame(rows)
    if 'nome_diverge' not in bu:
        bu['nome_diverge'] = None
    return bu, pd.concat(lotes, ignore_index=True), pd.DataFrame(erros, columns=['arquivo', 'erro'])


def pasta_cache(uf: str, turno: int, refresh=False) -> Path:
    """Pasta do cache parquet (data/logs/cache/{zip}_v{VERSION}/), refeito se faltar ou se o ZIP for mais novo."""
    path = zip_bu(uf, turno)
    out = CACHE / f'{path.stem}_v{VERSION}'
    ok = out / '_ok'
    if refresh or not ok.exists() or ok.stat().st_mtime < path.stat().st_mtime:
        out.mkdir(parents=True, exist_ok=True)
        bu, votos, erros = parse_zip(path)
        bu.to_parquet(out / 'bu.parquet', index=False)
        votos.to_parquet(out / 'votos.parquet', index=False)
        erros.to_parquet(out / 'erros.parquet', index=False)
        ok.touch()
    return out


def load(uf: str, turno: int, refresh=False):
    """(bu, votos) de uma UF e turno."""
    out = pasta_cache(uf, turno, refresh)
    return pd.read_parquet(out / 'bu.parquet'), pd.read_parquet(out / 'votos.parquet')


if __name__ == '__main__':
    import sys
    for uf in sys.argv[1:]:
        for t in (1, 2):
            bu, votos = load(uf, t, refresh=True)
            print(uf, t, len(bu), 'BUs', len(votos), 'linhas de votos')
