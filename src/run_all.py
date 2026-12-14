"""Unattended run of the whole pipeline for many UFs (default: all 27), resumable.

    python -m src.run_all                          # all 27 UFs (add ZZ for abroad), run from the project root
    python -m src.run_all --ufs RR AC DF           # a subset
    python -m src.run_all --dry-run                # show the plan and the memory estimates
    python -m src.run_all --force                  # redo every notebook/summary (caches are kept)
    python -m src.run_all --changed                # also redo steps older than the code (src/*.py edited since)
    python -m src.run_all --sem-bu                 # skip the Boletins de Urna (criteria #52–#58)

Per UF and round it builds the parser caches (log and, when its ZIP exists, BU), then executes the notebooks
and the summary:

    data/logs/cache/{zip}_v{VERSION}/          log parser cache (tse_parser_logs.load)
    data/logs/cache/{zip}_bu_v{VERSION}/       BU parser cache (tse_parser_bu.load), optional
    results/{UF}/sinais_{UF}_{T}T.parquet      per-section flags of criteria #1–#58 (tse_resumo.py)
    results/{UF}/tse-log-analise-1T.ipynb      executed per-round notebooks
    results/{UF}/tse-log-analise-2T.ipynb
    results/{UF}/tse-cmp-turnos.ipynb          executed 1st x 2nd round comparison
    results/{UF}/resumo_{UF}.json              indicators and open points (tse_resumo.py)
    results/resumo_brasil.json / .csv          consolidation of every UF summary that exists
    results/figs/                              figures and criterios.md / .json (% of sections per criterion)
    results/_run/                              run log, one log file per step, state.json

Scheduling:
* parsing reads the ZIPs from a spinning disk, so it runs one ZIP at a time (each log parse already uses every core),
  smallest UF first, so problems show up early and the largest UF (SP) comes last; the BU ZIP of a round is
  parsed right after its log ZIP. A BU that fails to parse does not stop the UF: its summary runs with --sem-bu;
* notebooks and summaries are single-threaded: they run in parallel (--slots) as soon as their caches exist,
  gated by a memory budget. The estimate per job comes from the number of voters in the cache
  (measured on DF: ~0.65 GB per million voters for a per-round notebook);
* a job estimated above the budget (SP) runs alone, after parsing has finished;
* resumable: a step whose output exists and is newer than its cache is skipped, so an interrupted run (Ctrl+C, reboot)
  continues where it stopped and never repeats finished UFs. Editing the code does not redo finished steps
  (use --changed for that); a new parser VERSION makes new caches, so everything after it is redone.
  A summary written before the criteria table existed (no 'criterios' in its JSON) is always redone;
  An interrupted parse leaves no `_ok` marker and that ZIP is parsed again from the start;
  an interrupted notebook is left as `_tmp_*.ipynb` and redone;
* a failed step is retried once, then logged; the run goes on with the other UFs;
* Windows is kept awake while the run lasts.
"""
import argparse
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # raiz do projeto, para 'import src.…'
import src.tse_parser_logs as tse_parser_logs  # noqa: E402
import src.tse_parser_bu as tse_parser_bu  # noqa: E402

ROOT, SRC = tse_parser_logs.ROOT, tse_parser_logs.ROOT / 'src'
EXTRAS = SRC / 'extras'   # build_tse_*_nb.py, tse_figuras.py, verificar_dados.py
RUN = tse_parser_logs.RESULTS / '_run'
UFS = 'AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO'.split()
PY = sys.executable

# GB per million voters (peak RSS, measured on DF 1T after the memory fixes) and fixed overhead
GB_PER_MVOTER = {'nb': 0.65, 'cmp': 0.62, 'resumo': 0.65}   # resumo: + votos dos BUs (~0.07)
GB_BASE = 0.4
GB_PARSE = 4.0          # memory held while a ZIP is being parsed (BU of SP 1T: ~25 M vote rows)
SAFETY = 1.15

_lock = threading.Lock()
_parse_proc = {}        # the running parse subprocess, so an interruption can kill it
USE_BU = True           # False with --sem-bu
_bu_failed = set()      # (uf, turno) whose BU parse failed: the summary runs without BU


def kill_tree(proc):
    """Kill a process and its children (nbconvert -> kernel, parse -> pool workers)."""
    try:
        p = psutil.Process(proc.pid)
        for c in p.children(recursive=True):
            c.kill()
        p.kill()
    except psutil.NoSuchProcess:
        pass


def log(msg):
    line = f'{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}'
    with _lock:
        print(line, flush=True)
        with open(RUN / 'run.log', 'a', encoding='utf8') as f:
            f.write(line + '\n')


def keep_awake(on=True):
    if os.name == 'nt':   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))


def cache_dir(uf, turno):
    return tse_parser_logs.CACHE / f'{tse_parser_logs.zip_log(uf, turno).stem}_v{tse_parser_logs.VERSION}'


def cache_ok(uf, turno):
    ok = cache_dir(uf, turno) / '_ok'
    return ok.exists() and ok.stat().st_mtime >= tse_parser_logs.zip_log(uf, turno).stat().st_mtime


def bu_cache_dir(uf, turno):
    return tse_parser_bu.CACHE / f'{tse_parser_bu.zip_bu(uf, turno).stem}_v{tse_parser_bu.VERSION}'


def bu_wanted(uf, turno):
    return USE_BU and tse_parser_bu.zip_bu(uf, turno).exists()


def bu_cache_ok(uf, turno):
    ok = bu_cache_dir(uf, turno) / '_ok'
    return ok.exists() and ok.stat().st_mtime >= tse_parser_bu.zip_bu(uf, turno).stat().st_mtime


def bu_ready(uf, turno):
    """The summary can start: no BU wanted, BU cache built, or its parse failed (then it runs without BU)."""
    return not bu_wanted(uf, turno) or bu_cache_ok(uf, turno) or (uf, turno) in _bu_failed


def mtime(p):
    return Path(p).stat().st_mtime if Path(p).exists() else 0


def voters_m(uf, turno):
    """Million voters in the cache (parquet metadata only)."""
    import pyarrow.parquet as pq
    d = cache_dir(uf, turno) / 'voters'
    return sum(pq.read_metadata(f).num_rows for f in d.glob('*.parquet')) / 1e6


class Job:
    def __init__(self, uf, kind, turno=None):
        self.uf, self.kind, self.turno = uf, kind, turno
        self.tries, self.proc, self.t0, self.gb = 0, None, None, 0.0
        self.name = f'{uf}_{kind}' + (f'{turno}T' if turno else '')

    # inputs: caches + generator script; output: notebook or json
    @property
    def turnos(self):
        return (self.turno,) if self.turno else (1, 2)

    @property
    def out(self):
        d = tse_parser_logs.RESULTS / self.uf
        return {'nb': d / f'tse-log-analise-{self.turno}T.ipynb', 'cmp': d / 'tse-cmp-turnos.ipynb',
                'resumo': d / f'resumo_{self.uf}.json'}[self.kind]

    @property
    def script(self):
        return {'nb': EXTRAS / 'build_tse_log_nb.py', 'cmp': EXTRAS / 'build_tse_cmp_nb.py', 'resumo': SRC / 'tse_resumo.py'}[self.kind]

    def ready(self):
        return all(cache_ok(self.uf, t) and (self.kind != 'resumo' or bu_ready(self.uf, t)) for t in self.turnos)

    def sem_bu(self):
        return self.kind == 'resumo' and any(not bu_wanted(self.uf, t) or (self.uf, t) in _bu_failed for t in self.turnos)

    def up_to_date(self, code_too=False):
        """Output exists and is newer than its caches (and, with code_too, than the generator and the parser)."""
        if not self.out.exists() or not self.ready():
            return False
        inputs = [cache_dir(self.uf, t) / '_ok' for t in self.turnos]
        if self.kind == 'resumo':
            inputs += [bu_cache_dir(self.uf, t) / '_ok' for t in self.turnos if bu_wanted(self.uf, t)]
            try:                                   # resumo antigo, sem a tabela de critérios: refazer
                r = json.load(open(self.out, encoding='utf8'))
                if not all('criterios' in d and ('bu' in d or not bu_wanted(self.uf, int(k[-1]))) for k, d in r.items()):
                    return False
            except (OSError, ValueError):
                return False
        if code_too:
            inputs += [self.script, SRC / 'tse_parser_logs.py'] + ([SRC / 'tse_criterios.py', SRC / 'tse_parser_bu.py'] if self.kind == 'resumo' else [])
        return mtime(self.out) > max(mtime(p) for p in inputs)

    def estimate(self):
        mv = max(voters_m(self.uf, t) for t in self.turnos)
        self.gb = (GB_BASE + GB_PER_MVOTER[self.kind] * mv) * SAFETY
        return self.gb

    def start(self, env):
        self.tries += 1
        self.out.parent.mkdir(parents=True, exist_ok=True)
        logf = open(RUN / 'logs' / f'{self.name}.log', 'a', encoding='utf8')
        logf.write(f'\n===== {datetime.now():%Y-%m-%d %H:%M:%S} try {self.tries}\n')
        logf.flush()
        if self.kind == 'resumo':
            cmd = [PY, '-m', 'src.tse_resumo', self.uf] + (['--sem-bu'] if self.sem_bu() else [])   # roda da raiz (cwd=ROOT)
        else:
            # build into a temporary name, execute, then rename: a failed run never leaves a "finished" notebook
            self.tmp = self.out.with_name('_tmp_' + self.out.name)
            args = [str(self.tmp), self.uf] + ([str(self.turno)] if self.turno else [])
            build = subprocess.run([PY, str(self.script), *args], cwd=ROOT, env=env, stdout=logf, stderr=subprocess.STDOUT)
            if build.returncode:
                cmd = [PY, '-c', 'raise SystemExit("notebook generator failed")']
            else:
                cmd = [PY, '-m', 'nbconvert', '--to', 'notebook', '--execute', '--inplace',
                       '--ExecutePreprocessor.timeout=-1', '--ExecutePreprocessor.kernel_name=python3', str(self.tmp)]
        self.proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=logf, stderr=subprocess.STDOUT)
        self.logf, self.t0 = logf, time.time()

    def finish(self):
        """True if succeeded."""
        self.logf.close()
        ok = self.proc.returncode == 0
        if ok and self.kind != 'resumo':
            os.replace(self.tmp, self.out)
        return ok


def _parse(name, z, code_for, ok, state, stop):
    """Runs one parse in a subprocess (retried once); True if its cache is ready."""
    for attempt in (1, 2):
        log(f'parse  start {name} ({z.stat().st_size / 1e9:.1f} GB){" retry" if attempt > 1 else ""}')
        t0 = time.time()
        with open(RUN / 'logs' / f'{name}.log', 'a', encoding='utf8') as lf:
            lf.write(f'\n===== {datetime.now():%Y-%m-%d %H:%M:%S} try {attempt}\n'); lf.flush()
            pr = subprocess.Popen([PY, '-c', code_for(attempt)], cwd=ROOT, stdout=lf, stderr=subprocess.STDOUT)
            _parse_proc['p'] = pr
            rc = pr.wait()
            _parse_proc.pop('p', None)
        if stop.is_set():
            return False
        dt = time.time() - t0
        if rc == 0 and ok():
            log(f'parse  done  {name} in {dt / 60:.1f} min')
            state[name] = {'status': 'ok', 'min': round(dt / 60, 1)}
            return True
        log(f'parse  FAIL  {name} (rc {rc}, see results/_run/logs/{name}.log)')
        state[name] = {'status': 'failed', 'rc': rc}
    return False


def parse_worker(plan, state, stop):
    """Builds the caches one ZIP at a time (sequential disk reads): the log of a round, then its BU."""
    for uf, turno in plan:
        if stop.is_set():
            return
        if not cache_ok(uf, turno):
            _parse(f'{uf}_cache{turno}T', tse_parser_logs.zip_log(uf, turno),
                   lambda att: (f'import src.tse_parser_logs as t; '
                                f't.load(t.zip_log("{uf}", {turno})' + (', workers=8)' if att > 1 else ')')),
                   lambda: cache_ok(uf, turno), state, stop)
        if stop.is_set():
            return
        if bu_wanted(uf, turno) and not bu_cache_ok(uf, turno):
            if not _parse(f'{uf}_bu{turno}T', tse_parser_bu.zip_bu(uf, turno),
                          lambda att: f'import src.tse_parser_bu as b; b.load("{uf}", {turno}, refresh=True)',
                          lambda: bu_cache_ok(uf, turno), state, stop) and not stop.is_set():
                _bu_failed.add((uf, turno))
                log(f'parse  {uf}_bu{turno}T failed: the {uf} summary runs without BU (--sem-bu)')
    state['_parse_done'] = True


def consolidate(ufs, figs=False):
    """results/resumo_brasil.json + .csv with every UF summary available."""
    allr, rows = {}, []
    for uf in ufs:
        f = tse_parser_logs.RESULTS / uf / f'resumo_{uf}.json'
        if not f.exists():
            continue
        r = json.load(open(f, encoding='utf8'))
        allr.update(r)
        for k, d in r.items():
            ind = d['ind']
            rows.append(dict(uf=uf, turno=int(k[-1]), secoes=ind['secoes'], eleitores=ind['eleitores'],
                             pontos=len(d['pontos']), suspeitos=d['total_susp'],
                             pct_suspeitos=d['total_susp'] / ind['eleitores'] if ind['eleitores'] else None,
                             secoes_proc_graves=len(d.get('proc_graves', [])),
                             **{f'proc_{k}': n for k, n in d.get('procedimento', {}).items()},
                             **{f'bu_{k}': d['bu'].get(k) for k in ('bu', 'log', 'comparecimento_igual', 'hab_exata',
                                                                    'hab_dif_max', 'contingencia_bu', 'contingencia_log')
                                if 'bu' in d}))
    if not rows:
        return
    import pandas as pd
    df = pd.DataFrame(rows).sort_values(['uf', 'turno'])
    num = ['secoes', 'eleitores', 'pontos', 'suspeitos'] + [c for c in df if c.startswith(('proc_', 'secoes_proc'))] \
        + [c for c in ('bu_bu', 'bu_log', 'bu_contingencia_bu', 'bu_contingencia_log') if c in df]
    tot = df.groupby('turno')[num].sum().reset_index().assign(uf='TOTAL')
    tot['pct_suspeitos'] = tot.suspeitos / tot.eleitores
    df = pd.concat([df, tot], ignore_index=True)
    df.to_csv(tse_parser_logs.RESULTS / 'resumo_brasil.csv', index=False, encoding='utf-8-sig', sep=';', decimal=',')
    json.dump(allr, open(tse_parser_logs.RESULTS / 'resumo_brasil.json', 'w', encoding='utf8'), ensure_ascii=False, indent=1, default=str)
    log(f'consolidated {df.uf.nunique() - 1} UFs -> results/resumo_brasil.csv / .json')
    if not figs:
        return
    try:                                     # histogramas e métricas dos critérios (informação para as conclusões)
        sys.path.insert(0, str(EXTRAS))
        import tse_figuras
        tse_figuras.main(sorted(u for u in df.uf.unique() if u != 'TOTAL'))
        import tse_tabela_criterios
        tse_tabela_criterios.main(sorted(u for u in df.uf.unique() if u != 'TOTAL'))
        log('figures -> results/figs/')
    except Exception as e:                   # noqa: BLE001  (figuras não devem derrubar a execução)
        log(f'figures FAILED: {e!r}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ufs', nargs='+', type=str.upper, default=UFS)
    ap.add_argument('--slots', type=int, default=4, help='notebooks/summaries running at the same time (default 4)')
    ap.add_argument('--mem-gb', type=float, default=None, help='memory budget for jobs (default: RAM − 3 GB)')
    ap.add_argument('--force', action='store_true', help='redo every notebook/summary (caches are kept)')
    ap.add_argument('--changed', action='store_true', help='also redo steps older than their generator or the parser')
    ap.add_argument('--sem-bu', action='store_true', help='do not parse nor cross the Boletins de Urna (#52–#58)')
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    global USE_BU
    USE_BU = not a.sem_bu

    RUN.mkdir(parents=True, exist_ok=True); (RUN / 'logs').mkdir(exist_ok=True)
    total_gb = psutil.virtual_memory().total / 2**30
    budget = a.mem_gb or total_gb - 3
    missing = [f'{uf} {t}T' for uf in a.ufs for t in (1, 2) if not tse_parser_logs.zip_log(uf, t).exists()]
    if missing:
        sys.exit(f'missing ZIPs: {", ".join(missing)}  (python -m src.extras.verificar_dados)')
    sem_bu = [f'{uf} {t}T' for uf in a.ufs for t in (1, 2) if USE_BU and not tse_parser_bu.zip_bu(uf, t).exists()]

    # parse order: smallest UF first (both rounds of a UF together)
    by_size = sorted(a.ufs, key=lambda uf: sum(tse_parser_logs.zip_log(uf, t).stat().st_size for t in (1, 2)))
    parse_plan = [(uf, t) for uf in by_size for t in (1, 2)]
    jobs = [Job(uf, k, t) for uf in by_size for k, t in (('nb', 1), ('nb', 2), ('cmp', None), ('resumo', None))]
    if not a.force:
        jobs = [j for j in jobs if not j.up_to_date(code_too=a.changed)]
    complete = [uf for uf in by_size if not any(j.uf == uf for j in jobs) and all(cache_ok(uf, t) for t in (1, 2))]

    todo_parse = [f'{uf} {t}T' for uf, t in parse_plan if not cache_ok(uf, t)]
    todo_bu = [f'{uf} {t}T' for uf, t in parse_plan if bu_wanted(uf, t) and not bu_cache_ok(uf, t)]
    log(f'run start: {len(a.ufs)} UFs; {len(todo_parse)} log caches + {len(todo_bu)} BU caches to build; '
        f'{len(jobs)} notebooks/summaries; slots {a.slots}; memory budget {budget:.0f} GB of {total_gb:.0f} GB'
        + ('' if USE_BU else '; without BU (--sem-bu)'))
    if sem_bu:
        log(f'no BU ZIP (summary without #52–#58): {", ".join(sem_bu)}')
    if complete:
        log(f'complete UFs, skipped: {" ".join(complete)}')
    if a.dry_run:
        print('log caches to build (in order):', ', '.join(todo_parse) or '-')
        print('BU caches to build:', ', '.join(todo_bu) or '-')
        for j in jobs:
            est = f'{j.estimate():5.1f} GB' if j.ready() else '  (cache pending)'
            print(f'  {j.name:18s} {est}{"  -> runs alone" if j.ready() and j.gb > budget else ""}')
        return

    keep_awake(True)
    env = dict(os.environ, TSE_ROOT=str(ROOT), PYTHONIOENCODING='utf8', MPLBACKEND='Agg',
               OMP_NUM_THREADS='2', MKL_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2')
    state, stop = {}, threading.Event()
    th = threading.Thread(target=parse_worker, args=(parse_plan, state, stop), daemon=True)
    th.start()
    running, failed, done, t_start = [], [], [], time.time()
    try:
        while jobs or running:
            # collect finished jobs
            for j in [j for j in running if j.proc.poll() is not None]:
                running.remove(j)
                dt = (time.time() - j.t0) / 60
                if j.finish():
                    done.append(j.name); state[j.name] = {'status': 'ok', 'min': round(dt, 1), 'est_gb': round(j.gb, 1)}
                    log(f'job    done  {j.name} in {dt:.1f} min')
                    if j.kind == 'resumo':
                        consolidate(a.ufs)
                elif j.tries < 2:
                    log(f'job    FAIL  {j.name} (rc {j.proc.returncode}) — will retry'); jobs.insert(0, j)
                else:
                    failed.append(j.name); state[j.name] = {'status': 'failed', 'rc': j.proc.returncode}
                    log(f'job    FAIL  {j.name} (rc {j.proc.returncode}), giving up; see results/_run/logs/{j.name}.log')
            parsing = th.is_alive()
            # jobs whose cache failed to build will never become ready
            if not parsing:
                for j in [j for j in jobs if not j.ready()]:
                    jobs.remove(j); failed.append(j.name); state[j.name] = {'status': 'skipped: cache missing'}
                    log(f'job    SKIP  {j.name}: cache not available')
            # start what fits
            used = sum(j.gb for j in running) + (GB_PARSE if parsing else 0)
            for j in [j for j in jobs if j.ready()]:
                if len(running) >= a.slots:
                    break
                gb = j.gb or j.estimate()
                alone = gb > budget - (GB_PARSE if parsing else 0)
                if alone and (running or parsing):
                    continue                                      # big job: wait until the machine is free
                if not alone and used + gb > budget:
                    continue
                if psutil.virtual_memory().available / 2**30 < min(gb, budget) * 0.8 and running:
                    continue                                      # real memory lower than accounted
                jobs.remove(j); j.start(env); running.append(j); used += gb
                log(f'job    start {j.name} (est. {gb:.1f} GB{", alone" if alone else ""}; running {len(running)})')
                if alone:
                    break
            json.dump(dict(state), open(RUN / 'state.json', 'w', encoding='utf8'), indent=1)
            time.sleep(3)
        th.join()
    except KeyboardInterrupt:
        stop.set()
        log('interrupted: stopping running jobs; run again to resume')
        if 'p' in _parse_proc:
            kill_tree(_parse_proc['p'])
        for j in running:
            kill_tree(j.proc)
        raise
    finally:
        keep_awake(False)
        json.dump(dict(state), open(RUN / 'state.json', 'w', encoding='utf8'), indent=1)
    consolidate(a.ufs, figs=True)
    pf = [k for k, v in state.items() if isinstance(v, dict) and v.get('status') == 'failed' and 'cache' in k]
    log(f'run end in {(time.time() - t_start) / 3600:.1f} h: {len(done)} jobs ok, {len(failed)} failed/skipped'
        + (f' ({", ".join(failed + pf)})' if failed or pf else ''))


if __name__ == '__main__':
    main()
