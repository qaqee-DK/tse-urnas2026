#!/usr/bin/env python3
"""
Download dos ZIPs oficiais "Arquivos transmitidos para totalização" das
Eleições 2026 (Portal de Dados Abertos do TSE), um por UF e turno:

  https://cdn.tse.jus.br/estatistica/sead/eleicoes/eleicoes2026/arqurnatot/
      bu_imgbu_logjez_rdv_vscmr_2026_{1t|2t}_{UF}.zip

Cada ZIP traz, por seção (apenas as "Totalizado"): -bu.dat, -imgbu, -log.jez,
-rdv.dat e -vota.vsc. Ex.: AC 1º turno = 394 MB (log 53%, vota 35%, bu 5%,
imgbu 5%, rdv 0,5%), SP 2º turno = 25,8 GB.

Dois modos:

  --tipos log [rdv ...]  (padrão: só log)
      Lê só o índice (central directory) de cada ZIP remoto e baixa apenas os
      arquivos dos tipos pedidos, com requisições HTTP multi-range (várias
      faixas por requisição, para não esbarrar no limite de requisições/s do
      CDN). O resultado é um ZIP menor, só com esses arquivos:
        data/logs/zips/arqurna_2026_{1|2}t_{UF}_{tipos}.zip
      Cada arquivo tem o CRC conferido. Se cair no meio, aquele ZIP recomeça
      do zero na próxima execução (os já concluídos são pulados).

  --tipos todos
      Baixa o ZIP original inteiro em blocos (HTTP Range) por várias conexões,
      com retomada bloco a bloco ({nome}.zip.part + .part.json):
        data/logs/zips/bu_imgbu_logjez_rdv_vscmr_2026_{1|2}t_{UF}.zip

ZIPs de saída já completos são pulados (a não ser que o TSE tenha republicado o
original depois — Last-Modified mais novo).

Uso:
  pip install aiohttp
  python src/tse_dw_zips.py                   # logs de tudo: 28 UFs x 2 turnos
  python src/tse_dw_zips.py --tipos bu         # só os BUs
  python src/tse_dw_zips.py --tipos log rdv --ufs sp mg --turnos 1
  python src/tse_dw_zips.py --tipos todos --menores-primeiro -n 16 -p 3
"""
import argparse
import asyncio
import io
import json
import random
import re
import struct
import sys
import time
import urllib.request
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from pathlib import Path

import aiohttp

BASE = "https://cdn.tse.jus.br/estatistica/sead/eleicoes/eleicoes2026/arqurnatot"
UFS = ("ac al am ap ba ce df es go ma mg ms mt pa pb pe pi pr rj rn ro rr "
       "rs sc se sp to zz").split()  # zz = exterior
TIPOS_CONHECIDOS = ("bu", "imgbu", "log", "rdv", "vota")
DESTINO = Path(__file__).resolve().parents[1] / "data" / "logs" / "zips"
USER_AGENT = "baixar-zips-urnas-2026/1.0 (pesquisa)"
BLOCO = 32 * 2**20          # modo todos: tamanho de cada pedaço (Range)
BUF = 4 * 2**20             # modo todos: grava no disco a cada 4 MB recebidos
GRUPO_BYTES = 32 * 2**20    # modo tipos: máx. de bytes por requisição multi-range
TENTATIVAS = 8


def url_de(turno, uf):
    return f"{BASE}/bu_imgbu_logjez_rdv_vscmr_2026_{turno}t_{uf.upper()}.zip"


def tipo_de(nome):
    """o03220ac0101500020088-log.jez -> log; leiame.pdf -> pdf"""
    base, _, ext = nome.lower().rpartition(".")
    return base.rsplit("-", 1)[-1] if "-" in base else (ext or nome)


def desatualizado(caminho, modificado):
    """True se o TSE publicou o original depois de `caminho` ter sido gravado."""
    try:
        return parsedate_to_datetime(modificado).timestamp() > caminho.stat().st_mtime
    except (TypeError, ValueError):
        return False


class Progresso:
    def __init__(self):
        self.bytes = 0          # baixados nesta execução
        self.total = 0          # a baixar nesta execução
        self.inicio = time.time()
        self.ativos = {}        # nome -> objeto com .nome_curto, .feito, .tamanho

    def linha(self):
        dt = max(time.time() - self.inicio, 1e-6)
        vel = self.bytes / dt
        falta = self.total - self.bytes
        eta = f"{falta / vel / 60:,.0f} min" if vel > 0 else "?"
        arqs = "  ".join(f"{a.nome_curto} {100 * a.feito / max(a.tamanho, 1):.0f}%"
                         for a in self.ativos.values())
        return (f"{self.bytes / 1e9:,.2f}/{self.total / 1e9:,.2f} GB  "
                f"{vel / 1e6:,.1f} MB/s  ETA {eta}  | {arqs}")


async def head(session, turno, uf):
    url = url_de(turno, uf)
    for t in range(TENTATIVAS):
        try:
            async with session.head(url, allow_redirects=True) as r:
                if r.status == 404:
                    return None
                r.raise_for_status()
                if r.headers.get("Accept-Ranges", "").lower() != "bytes":
                    print(f"[aviso] {url}: servidor não anunciou suporte a Range",
                          file=sys.stderr)
                return (int(r.headers["Content-Length"]),
                        r.headers.get("Last-Modified", ""))
        except (aiohttp.ClientError, asyncio.TimeoutError):
            if t == TENTATIVAS - 1:
                raise
            await asyncio.sleep(min(30, 2 ** t) + random.random())


def espera_retry(t):
    return min(60, 2 ** t) + random.random()


# ---------------------------------------------------------------------------
# Modo "todos": ZIP inteiro, em blocos, com retomada
# ---------------------------------------------------------------------------

class Arquivo:
    def __init__(self, turno, uf, tamanho, modificado):
        self.turno, self.uf = turno, uf
        self.url = url_de(turno, uf)
        self.nome = self.url.rsplit("/", 1)[1]
        self.nome_curto = f"{turno}T-{uf.upper()}"
        self.tamanho, self.modificado = tamanho, modificado
        self.final = DESTINO / self.nome
        self.part = self.final.with_suffix(".zip.part")
        self.estado = self.final.with_suffix(".zip.part.json")
        self.n_blocos = (tamanho + BLOCO - 1) // BLOCO
        self.prontos = set()
        self.feito = 0

    def intervalo(self, i):
        ini = i * BLOCO
        return ini, min(ini + BLOCO, self.tamanho) - 1

    def carregar_estado(self):
        """Retomada: aproveita os blocos já gravados se o arquivo no servidor
        não mudou desde então."""
        try:
            e = json.loads(self.estado.read_text())
            if (e["tamanho"] == self.tamanho and e["modificado"] == self.modificado
                    and self.part.is_file() and self.part.stat().st_size == self.tamanho):
                self.prontos = set(e["prontos"])
        except (FileNotFoundError, ValueError, KeyError):
            pass
        self.feito = sum(self.intervalo(i)[1] - self.intervalo(i)[0] + 1
                         for i in self.prontos)

    def salvar_estado(self):
        tmp = self.estado.with_suffix(".tmp")
        tmp.write_text(json.dumps({"url": self.url, "tamanho": self.tamanho,
                                   "modificado": self.modificado,
                                   "prontos": sorted(self.prontos)}))
        tmp.replace(self.estado)

    def preparar(self):
        DESTINO.mkdir(parents=True, exist_ok=True)
        if not self.prontos or not self.part.is_file():
            self.prontos.clear()
            self.feito = 0
            with open(self.part, "wb") as f:   # já com o tamanho final
                f.truncate(self.tamanho)


def gravar(caminho, pos, dados):
    with open(caminho, "r+b") as f:
        f.seek(pos)
        f.write(dados)


async def baixar_bloco(session, conexoes, arq, i, prog):
    ini, fim = arq.intervalo(i)
    for t in range(TENTATIVAS):
        recebidos = 0
        try:
            async with conexoes, session.get(
                    arq.url, headers={"Range": f"bytes={ini}-{fim}"}) as r:
                if r.status in (429, 500, 502, 503, 504):
                    raise aiohttp.ClientResponseError(
                        r.request_info, r.history, status=r.status)
                r.raise_for_status()
                if r.status != 206:
                    raise RuntimeError(f"servidor ignorou Range (HTTP {r.status})")
                pos, buf = ini, bytearray()
                async for pedaco in r.content.iter_chunked(1 << 20):
                    buf += pedaco
                    recebidos += len(pedaco)
                    prog.bytes += len(pedaco)
                    arq.feito += len(pedaco)
                    if len(buf) >= BUF:
                        await asyncio.to_thread(gravar, arq.part, pos, bytes(buf))
                        pos += len(buf)
                        buf.clear()
                if buf:
                    await asyncio.to_thread(gravar, arq.part, pos, bytes(buf))
                    pos += len(buf)
                if pos != fim + 1:
                    raise RuntimeError(f"bloco {i} incompleto: {pos - ini} de "
                                       f"{fim - ini + 1} bytes")
            arq.prontos.add(i)
            arq.salvar_estado()   # JSON pequeno; no loop para não haver corrida
            return
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as e:
            prog.bytes -= recebidos      # o bloco recomeça do início
            arq.feito -= recebidos
            if t == TENTATIVAS - 1:
                raise RuntimeError(f"{arq.nome} bloco {i}: {e!r}") from e
            espera = espera_retry(t)
            print(f"[retry] {arq.nome_curto} bloco {i}: {e!r} — de novo em "
                  f"{espera:.0f}s", file=sys.stderr, flush=True)
            await asyncio.sleep(espera)


def verificar(arq):
    """Tamanho certo e índice do ZIP legível (não descompacta o conteúdo)."""
    if arq.part.stat().st_size != arq.tamanho:
        raise RuntimeError("tamanho final diferente do anunciado")
    with zipfile.ZipFile(arq.part) as z:
        return len(z.infolist())


async def cancelar_se_falhar(tarefas):
    """gather que cancela as irmãs se uma falhar (compatível com Python 3.10)."""
    try:
        return await asyncio.gather(*tarefas)
    except BaseException:
        for t in tarefas:
            t.cancel()
        await asyncio.gather(*tarefas, return_exceptions=True)
        raise


async def baixar_inteiro(session, conexoes, arq, prog):
    t0 = time.time()
    await asyncio.to_thread(arq.preparar)
    prog.ativos[arq.nome] = arq
    try:
        faltam = [i for i in range(arq.n_blocos) if i not in arq.prontos]
        await cancelar_se_falhar([
            asyncio.create_task(baixar_bloco(session, conexoes, arq, i, prog))
            for i in faltam])
        n = await asyncio.to_thread(verificar, arq)
        arq.part.replace(arq.final)
        arq.estado.unlink(missing_ok=True)
        print(f"[ok] {arq.nome} {arq.tamanho / 1e9:,.2f} GB, {n:,} arquivos no zip, "
              f"{(time.time() - t0) / 60:,.1f} min", flush=True)
    finally:
        prog.ativos.pop(arq.nome, None)


# ---------------------------------------------------------------------------
# Modo "tipos": só as entradas escolhidas, via multi-range
# ---------------------------------------------------------------------------

class ArquivoRemoto(io.RawIOBase):
    """Arquivo HTTP somente-leitura (Range), para o zipfile ler o índice."""

    def __init__(self, url, tamanho):
        self.url, self.tamanho, self.pos = url, tamanho, 0

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos

    def seek(self, off, whence=0):
        self.pos = {0: off, 1: self.pos + off, 2: self.tamanho + off}[whence]
        return self.pos

    def readinto(self, b):
        n = min(len(b), self.tamanho - self.pos)
        if n <= 0:
            return 0
        req = urllib.request.Request(self.url, headers={
            "Range": f"bytes={self.pos}-{self.pos + n - 1}", "User-Agent": USER_AGENT})
        for t in range(TENTATIVAS):
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    if r.status != 206:
                        raise RuntimeError(f"servidor ignorou Range (HTTP {r.status})")
                    dados = r.read()
                break
            except (OSError, RuntimeError):
                if t == TENTATIVAS - 1:
                    raise
                time.sleep(espera_retry(t))
        b[:len(dados)] = dados
        self.pos += len(dados)
        return len(dados)


class Entrada:
    __slots__ = ("nome", "ini", "fim", "csize", "usize", "crc", "metodo", "data")

    def __init__(self, zi, fim):
        self.nome, self.ini, self.fim = zi.filename, zi.header_offset, fim
        self.csize, self.usize, self.crc = zi.compress_size, zi.file_size, zi.CRC
        self.metodo, self.data = zi.compress_type, zi.date_time


def ler_indice(url, tamanho, tipos):
    """Lê só o central directory do ZIP remoto e devolve as entradas dos tipos
    pedidos, cada uma com o intervalo exato [ini, fim) que ocupa no arquivo
    (cabeçalho local + dados + data descriptor), e a contagem por tipo."""
    rf = io.BufferedReader(ArquivoRemoto(url, tamanho), buffer_size=1 << 20)
    with zipfile.ZipFile(rf) as z:
        infos = sorted(z.infolist(), key=lambda zi: zi.header_offset)
        fim_dados = getattr(z, "start_dir", tamanho)
    contagem = {}
    entradas = []
    for k, zi in enumerate(infos):
        tp = tipo_de(zi.filename)
        contagem[tp] = contagem.get(tp, 0) + 1
        if tp in tipos:
            fim = infos[k + 1].header_offset if k + 1 < len(infos) else fim_dados
            entradas.append(Entrada(zi, fim))
    return entradas, contagem


def agrupar(entradas, max_faixas):
    """Junta entradas contíguas numa faixa só e agrupa as faixas em requisições
    de até `max_faixas` faixas / GRUPO_BYTES bytes.
    Devolve [[(ini, fim, [entradas]), ...], ...]."""
    faixas = []
    for e in entradas:
        if faixas and faixas[-1][1] == e.ini and e.fim - faixas[-1][0] <= GRUPO_BYTES:
            ini, _, es = faixas[-1]
            faixas[-1] = (ini, e.fim, es + [e])
        else:
            faixas.append((e.ini, e.fim, [e]))
    grupos, atual, nbytes = [], [], 0
    for f in faixas:
        tam = f[1] - f[0]
        if atual and (len(atual) >= max_faixas or nbytes + tam > GRUPO_BYTES):
            grupos.append(atual)
            atual, nbytes = [], 0
        atual.append(f)
        nbytes += tam
    if atual:
        grupos.append(atual)
    return grupos


class RangeRecusado(Exception):
    """O servidor respondeu à requisição multi-range com algo que não é 206."""


def inicio_content_range(valor):
    m = re.match(r"bytes (\d+)-(\d+)/", valor or "")
    if not m:
        raise RuntimeError(f"Content-Range inválido: {valor!r}")
    return int(m.group(1))


class Extracao:
    def __init__(self, turno, uf, tamanho, modificado, tipos):
        self.turno, self.uf = turno, uf
        self.url = url_de(turno, uf)
        self.modificado = modificado
        self.tamanho_zip = tamanho
        self.nome_curto = f"{turno}T-{uf.upper()}"
        sufixo = "_".join(sorted(tipos))
        self.final = DESTINO / f"arqurna_2026_{turno}t_{uf.upper()}_{sufixo}.zip"
        self.part = self.final.with_suffix(".zip.part")
        self.entradas = []
        self.tamanho = 0     # bytes a baixar (soma das faixas)
        self.feito = 0
        self.gravados = 0


def gravar_entradas(zout, grupo, partes):
    """Roda na thread do ZIP de saída: recorta cada entrada das partes
    recebidas, descompacta, confere o CRC e grava no ZIP novo."""
    partes.sort(key=lambda p: p[0])
    n = 0
    for _, _, entradas in grupo:
        for e in entradas:
            buf = None
            for p_ini, dados in partes:
                if p_ini <= e.ini and e.fim <= p_ini + len(dados):
                    buf = memoryview(dados)[e.ini - p_ini:e.fim - p_ini]
                    break
            if buf is None:
                raise RuntimeError(f"{e.nome}: faixa não veio na resposta")
            if bytes(buf[:4]) != b"PK\x03\x04":
                raise RuntimeError(f"{e.nome}: cabeçalho local inválido")
            nlen, xlen = struct.unpack_from("<HH", buf, 26)
            ini = 30 + nlen + xlen
            bruto = bytes(buf[ini:ini + e.csize])
            if e.metodo == zipfile.ZIP_DEFLATED:
                conteudo = zlib.decompress(bruto, -15)
            elif e.metodo == zipfile.ZIP_STORED:
                conteudo = bruto
            else:
                raise RuntimeError(f"{e.nome}: método de compressão {e.metodo}")
            if len(conteudo) != e.usize or zlib.crc32(conteudo) != e.crc:
                raise RuntimeError(f"{e.nome}: CRC/tamanho não conferem")
            zi = zipfile.ZipInfo(e.nome, e.data)
            # .jez já vem comprimido: armazena sem recomprimir
            zi.compress_type = (zipfile.ZIP_STORED if e.csize >= 0.98 * e.usize
                                else zipfile.ZIP_DEFLATED)
            zout.writestr(zi, conteudo, compresslevel=6)
            n += 1
    return n


async def baixar_grupo(session, conexoes, ext, grupo, prog, escrever):
    """Uma requisição multi-range; se o servidor recusar, divide em duas."""
    hdr = "bytes=" + ",".join(f"{a}-{b - 1}" for a, b, _ in grupo)
    for t in range(TENTATIVAS):
        recebidos = 0
        try:
            partes = []
            async with conexoes, session.get(ext.url, headers={"Range": hdr}) as r:
                if r.status in (429, 500, 502, 503, 504):
                    raise aiohttp.ClientResponseError(
                        r.request_info, r.history, status=r.status)
                if r.status != 206:
                    raise RangeRecusado(r.status)  # não lê o corpo (seria o ZIP todo)
                if r.headers.get("Content-Type", "").startswith("multipart/byteranges"):
                    leitor = aiohttp.MultipartReader.from_response(r)
                    while True:
                        parte = await leitor.next()
                        if parte is None:
                            break
                        ini = inicio_content_range(parte.headers.get("Content-Range"))
                        dados = await parte.read()
                        recebidos += len(dados)
                        partes.append((ini, dados))
                else:  # uma faixa só (ou o servidor juntou tudo numa)
                    ini = inicio_content_range(r.headers.get("Content-Range"))
                    dados = await r.read()
                    recebidos += len(dados)
                    partes.append((ini, dados))
            prog.bytes += recebidos
            ext.feito += recebidos
            await escrever(grupo, partes)
            return
        except RangeRecusado as e:
            if len(grupo) == 1:
                raise RuntimeError(f"servidor recusou Range (HTTP {e.args[0]}); "
                                   "use --tipos todos") from None
            meio = len(grupo) // 2
            await cancelar_se_falhar([
                asyncio.create_task(baixar_grupo(session, conexoes, ext, g, prog, escrever))
                for g in (grupo[:meio], grupo[meio:])])
            return
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            if t == TENTATIVAS - 1:
                raise RuntimeError(f"{ext.nome_curto}: {e!r}") from e
            espera = espera_retry(t)
            print(f"[retry] {ext.nome_curto}: {e!r} — de novo em {espera:.0f}s",
                  file=sys.stderr, flush=True)
            await asyncio.sleep(espera)


async def baixar_tipos(session, conexoes, n_conexoes, ext, prog, max_faixas):
    t0 = time.time()
    DESTINO.mkdir(parents=True, exist_ok=True)
    grupos = agrupar(ext.entradas, max_faixas)
    escritor = ThreadPoolExecutor(1, thread_name_prefix=f"zip-{ext.nome_curto}")
    loop = asyncio.get_running_loop()
    zout = await loop.run_in_executor(
        escritor, lambda: zipfile.ZipFile(ext.part, "w", allowZip64=True))
    # limita grupos baixados aguardando gravação (memória)
    memoria = asyncio.Semaphore(max(4, n_conexoes * 2))

    async def escrever(grupo, partes):
        n = await loop.run_in_executor(escritor, gravar_entradas, zout, grupo, partes)
        ext.gravados += n   # depois do await: senão atualizações concorrentes se perdem

    async def um(grupo):
        async with memoria:
            await baixar_grupo(session, conexoes, ext, grupo, prog, escrever)

    prog.ativos[ext.nome_curto] = ext
    ok = False
    try:
        await cancelar_se_falhar([asyncio.create_task(um(g)) for g in grupos])
        ok = True
    finally:
        prog.ativos.pop(ext.nome_curto, None)
        await loop.run_in_executor(escritor, zout.close)
        escritor.shutdown()
        if not ok:
            ext.part.unlink(missing_ok=True)
    ext.part.replace(ext.final)
    print(f"[ok] {ext.final.name}: {ext.gravados:,} arquivos, "
          f"{ext.final.stat().st_size / 1e9:,.2f} GB ({len(grupos):,} requisições, "
          f"{(time.time() - t0) / 60:,.1f} min)", flush=True)


# ---------------------------------------------------------------------------

async def main(args):
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=120)
    conn = aiohttp.TCPConnector(limit=args.conexoes + 4, ttl_dns_cache=300)
    prog = Progresso()
    erros = 0
    todos = args.tipos is None

    async with aiohttp.ClientSession(timeout=timeout, connector=conn,
                                     headers={"User-Agent": USER_AGENT}) as session:
        pares = [(t, uf) for t in args.turnos for uf in args.ufs]
        infos = await asyncio.gather(*(head(session, t, uf) for t, uf in pares))

        fila = []
        for (t, uf), info in zip(pares, infos):
            if info is None:
                print(f"[aviso] {t}T {uf.upper()}: não encontrado (404)", file=sys.stderr)
                continue
            if todos:
                arq = Arquivo(t, uf, *info)
                if (arq.final.is_file() and arq.final.stat().st_size == arq.tamanho
                        and not desatualizado(arq.final, arq.modificado)):
                    continue
                arq.carregar_estado()
            else:
                arq = Extracao(t, uf, *info, args.tipos)
                if arq.final.is_file() and not desatualizado(arq.final, arq.modificado):
                    continue
            fila.append(arq)

        if not fila:
            print("Nada a baixar: tudo já está em", DESTINO)
            return

        if not todos:
            # índices dos ZIPs remotos (só o central directory de cada um)
            print(f"Lendo o índice de {len(fila)} ZIP(s)...", flush=True)
            sem = asyncio.Semaphore(8)

            async def indice(ext):
                async with sem:
                    return await asyncio.to_thread(ler_indice, ext.url,
                                                   ext.tamanho_zip, args.tipos)
            res = await asyncio.gather(*(indice(e) for e in fila), return_exceptions=True)
            vazios = []
            for ext, r in zip(fila, res):
                if isinstance(r, Exception):
                    erros += 1
                    print(f"[erro] índice de {ext.nome_curto}: {r!r}", file=sys.stderr)
                    vazios.append(ext)
                    continue
                ext.entradas, contagem = r
                ext.tamanho = sum(e.fim - e.ini for e in ext.entradas)
                if not ext.entradas:
                    print(f"[aviso] {ext.nome_curto}: nenhum arquivo dos tipos "
                          f"{sorted(args.tipos)} (o ZIP tem: {contagem})", file=sys.stderr)
                    vazios.append(ext)
            fila = [e for e in fila if e not in vazios]
            if not fila:
                return

        if args.menores_primeiro:
            fila.sort(key=lambda a: a.tamanho)
        prog.total = sum(a.tamanho - a.feito for a in fila)
        print(f"{len(fila)} ZIP(s), {prog.total / 1e9:,.1f} GB a baixar "
              f"(tipos: {'todos' if todos else ', '.join(sorted(args.tipos))}); "
              f"{args.conexoes} conexões, {args.paralelos} ZIP(s) por vez -> "
              f"{DESTINO.resolve()}", flush=True)

        conexoes = asyncio.Semaphore(args.conexoes)
        vez = asyncio.Semaphore(args.paralelos)

        async def mostrar():
            while True:
                await asyncio.sleep(5)
                print(prog.linha(), flush=True)
        mostrador = asyncio.create_task(mostrar())

        async def um(arq):
            nonlocal erros
            async with vez:
                try:
                    if todos:
                        await baixar_inteiro(session, conexoes, arq, prog)
                    else:
                        await baixar_tipos(session, conexoes, args.conexoes, arq, prog,
                                           args.faixas)
                except Exception as e:
                    erros += 1
                    print(f"[erro] {arq.nome_curto}: {e} (rode de novo para continuar)",
                          file=sys.stderr, flush=True)

        try:
            await asyncio.gather(*(um(a) for a in fila))
        finally:
            mostrador.cancel()

    print(("Concluído. " if not erros else f"Terminado com {erros} erro(s). ")
          + prog.linha().split("|")[0], flush=True)


def parse_args():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tipos", nargs="+", default=["log"], type=str.lower,
                   help=f"tipos a baixar: {', '.join(TIPOS_CONHECIDOS)} ou 'todos' "
                        "(ZIP original inteiro). Padrão: log")
    p.add_argument("--ufs", nargs="+", default=UFS, type=str.lower,
                   help="UFs (padrão: todas + zz/exterior)")
    p.add_argument("--turnos", type=int, nargs="+", choices=[1, 2], default=[1, 2])
    p.add_argument("-n", "--conexoes", type=int, default=12,
                   help="conexões HTTP simultâneas no total (padrão: 12)")
    p.add_argument("-p", "--paralelos", type=int, default=2,
                   help="ZIPs baixados ao mesmo tempo (padrão: 2)")
    p.add_argument("--faixas", type=int, default=100,
                   help="modo tipos: máx. de faixas por requisição multi-range "
                        "(padrão: 100)")
    p.add_argument("--menores-primeiro", action="store_true",
                   help="começa pelos ZIPs menores")
    a = p.parse_args()
    if "todos" in a.tipos:
        a.tipos = None
    else:
        a.tipos = set(a.tipos)
        desconhecidos = a.tipos - set(TIPOS_CONHECIDOS)
        if desconhecidos:
            print(f"[aviso] tipos desconhecidos: {sorted(desconhecidos)} "
                  f"(conhecidos: {', '.join(TIPOS_CONHECIDOS)})", file=sys.stderr)
    return a


if __name__ == "__main__":
    try:
        asyncio.run(main(parse_args()))
    except KeyboardInterrupt:
        print("\nInterrompido — rode de novo para continuar de onde parou.")
