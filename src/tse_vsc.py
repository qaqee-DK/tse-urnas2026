"""Confere os arquivos das seções sinalizadas contra o SHA-512 gravado no -vota.vsc de cada uma.

Só o -vota.vsc é baixado (cerca de 60 kB por seção), por HTTP Range, do ZIP oficial da UF; os demais arquivos
vêm dos ZIPs já baixados (log, bu, rdv: os que houver). "Confere" = o hash do arquivo local consta no vsc.
A assinatura digital do vsc NÃO é validada (exige o certificado da urna).

Seções sinalizadas: pontos em aberto do resumo_{UF}.json e os critérios de --crit (padrão #9, #11 e #52–#57)
em sinais_{UF}_{T}T.parquet. Rode depois do tse_resumo.

  python -m src.tse_vsc RR AC
  python -m src.tse_vsc RJ ES --secao 0008-0061      # só essa seção
  python -m src.tse_vsc SP --crit 52 56 --listar     # só lista as seções, sem baixar

Saída: results/{UF}/vsc_{UF}.csv; os vsc baixados ficam em data/logs/vsc/{T}t_{UF}/.
"""
import argparse
import hashlib
import io
import json
import re
import sys
import time
import urllib.request
import zipfile

import pandas as pd

import src.tse_parser_logs as tse_parser_logs
import src.tse_dw_zips as tse_dw_zips

CRIT = [9, 11, 52, 53, 54, 55, 56, 57]
TIPOS = {'log': '-log.jez', 'bu': '-bu.dat', 'rdv': '-rdv.dat'}
_NOME = re.compile(r'^[a-z](\d{5})([a-z]{2})(\d{5})(\d{4})(\d{4})-')


def remoto(url: str) -> tse_dw_zips.ArquivoRemoto:
    """O ZIP remoto como arquivo, para o zipfile ler o índice e um membro por vez."""
    req = urllib.request.Request(url, method='HEAD', headers={'User-Agent': tse_dw_zips.USER_AGENT})
    for t in range(tse_dw_zips.TENTATIVAS):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return tse_dw_zips.ArquivoRemoto(url, int(r.headers['Content-Length']))
        except OSError:
            if t == tse_dw_zips.TENTATIVAS - 1:
                raise
            time.sleep(tse_dw_zips.espera_retry(t))


def sinalizadas(uf, turno, crit):
    pasta = tse_parser_logs.RESULTS / uf
    R = json.loads((pasta / f'resumo_{uf}.json').read_text(encoding='utf-8'))
    secs = {p['sec']: {p['crit']} for p in R[f'{uf}{turno}']['pontos']}
    S = pd.read_parquet(pasta / f'sinais_{uf}_{turno}T.parquet').set_index('sec')
    for c in crit:
        for s in S.index[S[str(c)]]:
            secs.setdefault(s, set()).add(c)
    return secs


def por_secao(z, sufixo):
    """{zona-secao: membro} dos arquivos do tipo num zipfile aberto."""
    out = {}
    for i in z.infolist():
        nome = i.filename.rsplit('/', 1)[-1].lower()
        m = _NOME.match(nome)
        if m and nome.endswith(sufixo):
            out[f'{m.group(4)}-{m.group(5)}'] = i
    return out


def conferir(uf, turno, secs):
    locais = {}
    for tipo, suf in TIPOS.items():
        path = tse_parser_logs.zip_tipo(uf, turno, tipo)
        if path.exists():
            z = zipfile.ZipFile(path)
            locais[tipo] = (z, por_secao(z, suf))
    pasta = tse_parser_logs.ROOT / 'data' / 'logs' / 'vsc' / f'{turno}t_{uf}'
    pasta.mkdir(parents=True, exist_ok=True)
    faltam = [s for s in secs if not (pasta / f'{s}.vsc').exists()]
    if faltam:
        with zipfile.ZipFile(io.BufferedReader(remoto(tse_dw_zips.url_de(turno, uf)), 1 << 16)) as z:
            vsc = por_secao(z, '-vota.vsc')
            for k, s in enumerate(sorted((s for s in faltam if s in vsc), key=lambda s: vsc[s].header_offset), 1):
                (pasta / f'{s}.vsc').write_bytes(z.read(vsc[s]))
                if k % 100 == 0:
                    print(f'  {uf} {turno}T: {k}/{len(faltam)} vsc baixados', flush=True)
    rows = []
    for s in sorted(secs):
        arq = pasta / f'{s}.vsc'
        r = dict(uf=uf, turno=turno, sec=s, criterios=' '.join(map(str, sorted(secs[s]))), vsc=arq.exists())
        d = arq.read_bytes() if arq.exists() else b''
        for tipo in TIPOS:
            z, membros = locais.get(tipo, (None, {}))
            r[tipo] = ('sem arquivo' if not d or s not in membros
                       else 'confere' if hashlib.sha512(z.read(membros[s])).digest() in d else 'DIFERE')
        rows.append(r)
    for z, _ in locais.values():
        z.close()
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('ufs', nargs='+')
    ap.add_argument('--crit', nargs='*', type=int, default=CRIT)
    ap.add_argument('--secao', help='confere só esta zona-seção')
    ap.add_argument('--listar', action='store_true', help='só conta as seções, sem baixar')
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    for uf in (u.upper() for u in a.ufs):
        rows = []
        for turno in (1, 2):
            secs = {a.secao: set()} if a.secao else sinalizadas(uf, turno, a.crit)
            if a.listar:
                print(f'{uf} {turno}T: {len(secs)} seções sinalizadas')
            elif secs:
                rows += conferir(uf, turno, secs)
        if not rows:
            continue
        d = pd.DataFrame(rows)
        if not a.secao:
            out = tse_parser_logs.RESULTS / uf / f'vsc_{uf}.csv'
            d.to_csv(out, index=False)
            print('gravado', out)
        for tipo in TIPOS:
            print(f'{uf} {tipo}: ' + ', '.join(f'{n} {k}' for k, n in d[tipo].value_counts().items()))
        ruim = d[(d[list(TIPOS)] == 'DIFERE').any(axis=1)]
        if len(ruim):
            print(ruim.to_string(index=False))


if __name__ == '__main__':
    main()
