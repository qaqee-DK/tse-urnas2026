"""#11 Log corrompido: procura, no texto cru do log de cada seção, o que o parser descartaria em silêncio.

  linha_invalida   linha que não segue o formato "data hora, nível, urna, aplicativo, mensagem, autenticador"
  msg_alterada     mensagem a 1 ou 2 caracteres de uma das que o parser conta ("Eleitor foi ha`ilitado")
  arquivo_corrompido  a própria urna arquivou o log por corrupção ("... referente ao log corrompido")

Só as linhas do dia da eleição (o log é cumulativo); a linha com a data ilegível vale o dia da linha anterior. O autenticador (SipHash) não é
conferido: a chave não é pública.

Cache próprio, separado do cache do parser: {CACHE}/{zip}_integridade_v{VERSION}.parquet.

  python -m src.tse_integridade RR AC                    # UFs inteiras, os dois turnos
  python -m src.tse_integridade RJ --secao 0008-0061     # uma seção, sem cache
"""
import argparse
import os
import re
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

import src.tse_parser_logs as tse_parser_logs

VERSION = 1
DIAS = {1: '04/10/2026', 2: '25/10/2026'}
_DATA = re.compile(r'\d\d/\d\d/20\d\d \d\d:\d\d:\d\d\t')
_LINHA = re.compile(r'\d\d/\d\d/20\d\d \d\d:\d\d:\d\d\t(?:INFO|ALERTA|ERRO|EXTERNO|TRACE|WHAT)\t\d{8,}\t[A-Z]+\t[^\t]*\t[0-9A-F]{16}')
CHAVES = ('Eleitor foi habilitado', 'O voto do eleitor foi computado', 'O eleitor identificado já votou',
          'Identificador do eleitor digitado pelo mesário', 'Aguardando digitação do identificador do eleitor')
_POR_TAMANHO = {}
for _m in CHAVES:
    _POR_TAMANHO.setdefault(len(_m), []).append(_m)
_EXATAS = frozenset(CHAVES)


def alterada(msg: str) -> bool:
    """Mesmo tamanho de uma mensagem-chave e só 1 ou 2 caracteres diferentes."""
    if msg in _EXATAS:                      # o caso comum, milhões de vezes
        return False
    return any(0 < sum(a != b for a, b in zip(msg, k)) <= 2 for k in _POR_TAMANHO.get(len(msg), ()))


def examinar(conteudo: bytes, dia: str) -> dict:
    """Contagens de um -log.jez; 'exemplo' é o primeiro achado (títulos mascarados)."""
    r = dict(linha_invalida=0, msg_alterada=0, arquivo_corrompido=0, exemplo='')
    try:
        textos = tse_parser_logs._log_texts(conteudo)
    except Exception:                                      # pacote ilegível: já é sec.erro no parser
        return r
    vistas = set()                                         # o mesmo log arquivado pode vir em duas mídias
    for txt in textos:
        no_dia = True
        for linha in txt.split('\n'):                      # split, e não splitlines: byte corrompido não quebra a linha
            linha = linha.rstrip('\r')
            if _DATA.match(linha):
                no_dia = linha.startswith(dia)
            if not linha or not no_dia or linha in vistas:
                continue
            vistas.add(linha)
            p = linha.split('\t')
            if len(p) == 4 and p[1].lower().startswith('rotacionado'):
                continue
            achou = None
            if len(p) >= 5 and 'log corrompido' in p[4]:
                achou = 'arquivo_corrompido'
            elif len(p) >= 5 and alterada(p[4]):
                achou = 'msg_alterada'
            elif not _LINHA.fullmatch(linha):
                achou = 'linha_invalida'
            if achou:
                r[achou] += 1
                r['exemplo'] = r['exemplo'] or re.sub(r'\d{9,}', '<id>', linha)[:200]
    return r


def _lote(args):
    itens, dia = args
    out = []
    for sec, conteudo in itens:
        r = examinar(conteudo, dia)
        if r['linha_invalida'] or r['msg_alterada'] or r['arquivo_corrompido']:
            out.append(dict(sec=sec, **r))
    return out


def varrer(path, dia: str, workers=None, chunk=200) -> pd.DataFrame:
    """Seções com achado num ZIP de logs; um leitor só, na ordem física do arquivo (como o parser)."""
    workers = workers or os.cpu_count()
    with zipfile.ZipFile(path) as z, ProcessPoolExecutor(workers) as ex:
        mem = tse_parser_logs.em_ordem_fisica(z, path)
        lotes = (([(f'{zona}-{secao}', z.read(nome)) for nome, zona, secao, _ in mem[s:s + chunk]], dia)
                 for s in range(0, len(mem), chunk))
        out = [x for r in tse_parser_logs.mapear(ex, _lote, lotes, 2 * workers) for x in r]
    cols = ['sec', 'linha_invalida', 'msg_alterada', 'arquivo_corrompido', 'exemplo']
    return pd.DataFrame(out, columns=cols).sort_values('sec', ignore_index=True)


def load(path, dia: str, refresh=False) -> pd.DataFrame:
    """Como varrer(), com cache; refeito se o ZIP for mais novo ou a versão mudar."""
    path = Path(path)
    out = tse_parser_logs.CACHE / f'{path.stem}_integridade_v{VERSION}.parquet'
    if refresh or not out.exists() or out.stat().st_mtime < path.stat().st_mtime:
        out.parent.mkdir(parents=True, exist_ok=True)
        varrer(path, dia).to_parquet(out, index=False)
    return pd.read_parquet(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('ufs', nargs='+')
    ap.add_argument('--secao', help='zona-seção, ex.: 0008-0061')
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    for uf in (u.upper() for u in a.ufs):
        for turno in (1, 2):
            path = tse_parser_logs.zip_log(uf, turno)
            if a.secao:
                zona, secao = a.secao.split('-')
                nome = next(n for n, z, s, _ in tse_parser_logs._zip_members(path) if (z, s) == (zona, secao))
                with zipfile.ZipFile(path) as z:
                    print(uf, turno, a.secao, examinar(z.read(nome), DIAS[turno]))
                continue
            d = load(path, DIAS[turno])
            print(f'{uf} {turno}T: {len(d)} seções com achado')
            if len(d):
                print(d.head(20).to_string(index=False))


if __name__ == '__main__':
    main()
