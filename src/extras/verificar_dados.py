"""Confere se os dados de todas as UFs estão em data/: ZIP de logs dos dois turnos (íntegro, com -log.jez)
e CSV de locais de votação com os dois turnos.

uso: python src/extras/verificar_dados.py [UF ...]     (padrão: as 27 UFs + ZZ)
"""
import sys
import zipfile

import pandas as pd
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # raiz do projeto, para 'import src.…'
import src.tse_parser_logs as tse_parser_logs  # noqa: E402

UFS = ('AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO ZZ').split()


def checar(uf):
    out = {'uf': uf}
    for t in (1, 2):
        z = tse_parser_logs.zip_log(uf, t)
        part = list(z.parent.glob(z.name + '.part*'))
        if not z.exists():
            out[f'zip{t}'] = 'FALTA' + (' (download incompleto: .part)' if part else '')
            continue
        try:
            with zipfile.ZipFile(z) as f:
                n = sum(1 for x in f.namelist() if x.endswith('-log.jez'))
            out[f'zip{t}'] = f'{n} seções, {z.stat().st_size / 1e9:.1f} GB' + (' + .part!' if part else '')
            out[f'n{t}'] = n
        except zipfile.BadZipFile as e:
            out[f'zip{t}'] = f'CORROMPIDO ({e})'
    csv = tse_parser_logs.LOCATIONS / f'eleitorado_local_votacao_2026_{uf}.csv'
    if not csv.exists():
        out['locais'] = 'FALTA'
    else:
        loc = pd.read_csv(csv, sep=';', encoding='latin-1', dtype=str, usecols=['NR_TURNO', 'DS_TIPO_SECAO_AGREGADA'])
        nt = loc.NR_TURNO.value_counts().to_dict()
        prin = loc[~loc.DS_TIPO_SECAO_AGREGADA.str.startswith('Agreg')].NR_TURNO.value_counts().to_dict()
        out['locais'] = ' / '.join(f'{t}T {nt.get(t, 0)}' for t in ('1', '2'))
        for t in (1, 2):
            out[f'urnas{t}'] = prin.get(str(t), 0)
    return out


ufs = [u.upper() for u in sys.argv[1:]] or UFS
rows = [checar(uf) for uf in ufs]
df = pd.DataFrame(rows).set_index('uf')
for t in (1, 2):   # seções com urna própria (não agregadas) no cadastro × logs no ZIP
    if f'n{t}' in df and f'urnas{t}' in df:
        df[f'logs/urnas {t}T'] = (df[f'n{t}'] / df[f'urnas{t}']).map(lambda x: f'{x:.1%}' if pd.notna(x) else '')
cols = [c for c in ('zip1', 'zip2', 'locais', 'logs/urnas 1T', 'logs/urnas 2T') if c in df]
pd.set_option('display.width', 250)
print(df[cols].to_string())
falta = df[cols[:3]].apply(lambda s: s.astype(str).str.contains('FALTA|CORROMPIDO|part')).any(axis=1)
print('\nOK: todas as UFs completas.' if not falta.any() else f'\nPROBLEMAS: {", ".join(df.index[falta])}')
