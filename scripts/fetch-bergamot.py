"""Fetch (or verify) the live translator's Bergamot engine and models.

    python -X utf8 scripts/fetch-bergamot.py

`docs/live-translator.md` 18.6.5. Writes, none of it in git:

- `models/bergamot/en-pt/`, `models/bergamot/pt-en/`: Mozilla's Firefox
  Translations models (base-memory, Release) from Mozilla's public model
  bucket, gzipped there and unzipped here;
- `models/bergamot/engine/`: `@browsermt/bergamot-translator@0.4.9`'s worker
  and wasm from the npm registry, with the ONE Node patch the desk child
  (`daemon/engines/bergamot/serve.mjs`) needs (`readFile(url.pathname)` ->
  `fileURLToPath(url)`, Windows paths) and a `package.json` that says
  `commonjs` (the package declares ESM; the worker uses require);
- `web/vendor/bergamot/`: the same three engine files UNPATCHED, for device
  mode (the page runs the engine itself).

The rules are `fetch-models.py`'s, none of them negotiable:

- present with the right hash: skipped ("ok");
- present with the WRONG hash: fail loudly and leave it alone (this script
  never overwrites);
- absent: written to `<name>.part`, hashed, then renamed. A mismatch deletes
  the part file and exits non-zero. A model download resumes an interrupted
  `<name>.gz.part` (HTTP Range); the hash of the unzipped file is the only
  gate, so a truncated or corrupt download cannot pass.

Exit 0 only when every file is present and verified.

Hash provenance:
- `models/bergamot/*`: 18.6.5's table, the sha256 of the spike's working copy
  [READ 2026-11-24]; the two model hashes are also the `uncompressedHash` in
  Mozilla's `models.json` registry (2026-11-24 copy).
- the npm tarball: its registry `integrity` (sha512), pinned here
  2026-11-24; the files inside are then checked by sha256. The unpatched
  `translator-worker.js` hash was read from that verified tarball
  2026-11-24.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import io
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MODELS = REPO / "models" / "bergamot"
WEB = REPO / "web" / "vendor" / "bergamot"

BUCKET = ("https://storage.googleapis.com/"
          "moz-fx-translations-data--303e-prod-translations-data/models")
# The model ids of section 17's bake (en-pt, pt-en), 18.6.11.
RUNS = {"en-pt": "retrain_hr_fix_names_Vnb0RUXTTd67hR-oLHM3eg",
        "pt-en": "retrain_hr_drxrs5bGSsOWvfK9lyZISw"}

NPM = ("https://registry.npmjs.org/@browsermt/bergamot-translator/-/"
       "bergamot-translator-0.4.9.tgz")
NPM_INTEGRITY = ("sha512-bNuuCwM/JnsIYQCKXcYKFT4Qc5vLMoB8Nbvz8ReIgs7xzebK8Sa+"
                 "R8iEK8mLvNBe/WaZ6zrPaUQilLsRT/ea8Q==")
PATCH = ("readFile(url.pathname)",
         "readFile(require('node:url').fileURLToPath(url))")
PACKAGE_JSON = b'{"type":"commonjs"}\n'

MODEL_HASHES = {
    "en-pt/model.enpt.intgemm.alphas.bin":
        "07892fd2544ee79dcb643615d8f2debb9793fae16842e87c328e27a3dd26a770",
    "en-pt/lex.50.50.enpt.s2t.bin":
        "ccb4c31c9e1899d77a200e71a86958e6ef6c8649627d0bbf3f873b57d9f236bd",
    "en-pt/vocab.enpt.spm":
        "d9f46182823d5bbc84201252b2dfcac28f63e561f0ec827ed858f241864c9def",
    "pt-en/model.pten.intgemm.alphas.bin":
        "7b854f1ec5a485dd33efd7c1bc01dd7d5a57f566957c5e47722af333f0ce9157",
    "pt-en/lex.50.50.pten.s2t.bin":
        "2685d8b6530be92a4db4cc61f15a097eb114552be15cb6c1699e9d2d99d24470",
    "pt-en/vocab.pten.spm":
        "d9f46182823d5bbc84201252b2dfcac28f63e561f0ec827ed858f241864c9def",
}
WORKER_JS = "748b2418418a2ffc6e70721aeb10098d8e6fb589ea156b91f4ae8bc3490d8f7a"
WORKER_WASM = "95a2b58dd6773bf1b3f345d71f9149928b9f75f4ec9c9064c0b3e42c298671b2"
# dest -> (path inside the npm tarball, or None for package.json; patched?; sha256)
ENGINE = {
    MODELS / "engine" / "bergamot-translator-worker.js":
        ("package/worker/bergamot-translator-worker.js", False, WORKER_JS),
    MODELS / "engine" / "bergamot-translator-worker.wasm":
        ("package/worker/bergamot-translator-worker.wasm", False, WORKER_WASM),
    MODELS / "engine" / "translator-worker.js":
        ("package/worker/translator-worker.js", True,
         "4a93b8cbf07b235fcda1ca274e0fc6878a4914ea2a66415099039283ccfa454a"),
    MODELS / "engine" / "package.json":
        (None, False,
         "dbf8353f77358bc12169b7bb7301e1978d5b503e002ee927229a8993672818fc"),
    WEB / "bergamot-translator-worker.js":
        ("package/worker/bergamot-translator-worker.js", False, WORKER_JS),
    WEB / "bergamot-translator-worker.wasm":
        ("package/worker/bergamot-translator-worker.wasm", False, WORKER_WASM),
    WEB / "translator-worker.js":
        ("package/worker/translator-worker.js", False,
         "90257af9ee0758983501bdce77ca7ec168cd7360d4689298c20a81b0251d6b62"),
}

CHUNK = 1 << 20


def rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def present(dest: Path, sha: str) -> bool | None:
    """True: verified. False: WRONG (left alone). None: absent."""
    if not dest.exists():
        return None
    got = sha256_of(dest)
    if got == sha:
        print(f"ok       {rel(dest)}")
        return True
    print(f"WRONG    {rel(dest)}: sha256 {got}, expected {sha}. "
          "Not overwriting; delete it yourself to re-fetch.")
    return False


def commit(dest: Path, body: bytes, sha: str, how: str) -> bool:
    """Write `body` to `<dest>.part`, check its hash, rename."""
    got = hashlib.sha256(body).hexdigest()
    if got != sha:
        print(f"BAD      {rel(dest)}: {how} sha256 {got}, expected {sha}.")
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    part.write_bytes(body)
    part.replace(dest)
    print(f"ok       {rel(dest)} ({how}, verified, {len(body)} bytes)")
    return True


def download_resumable(url: str, part: Path) -> None:
    """Stream `url` into `part`, continuing a partial file (curl -C -)."""
    have = part.stat().st_size if part.exists() else 0
    request = urllib.request.Request(url)
    if have:
        request.add_header("Range", f"bytes={have}-")
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416 and have:        # the part file is already whole
            return
        raise
    with response:
        mode = "ab" if have and response.status == 206 else "wb"
        with part.open(mode) as out:
            while chunk := response.read(CHUNK):
                out.write(chunk)


def fetch_model(name: str, sha: str) -> bool:
    dest = MODELS / name
    state = present(dest, sha)
    if state is not None:
        return state
    pair, file = name.split("/")
    url = f"{BUCKET}/{pair}/{RUNS[pair]}/exported/{file}.gz"
    gz_part = dest.with_name(dest.name + ".gz.part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"fetching {rel(dest)}  [{url}]")
    download_resumable(url, gz_part)
    try:
        body = gzip.decompress(gz_part.read_bytes())
    except (OSError, EOFError) as e:
        gz_part.unlink()
        print(f"BAD      {rel(dest)}: the download is not a whole gzip ({e}). "
              "Part file deleted.")
        return False
    ok = commit(dest, body, sha, "downloaded")
    gz_part.unlink()
    return ok


def engine_tarball() -> tarfile.TarFile:
    with urllib.request.urlopen(NPM, timeout=60) as response:
        data = response.read()
    got = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
    if got != NPM_INTEGRITY:
        raise SystemExit(f"{NPM}: integrity {got}, expected {NPM_INTEGRITY}; "
                         "refusing")
    print(f"fetched  {NPM} (integrity verified)")
    return tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")


def fetch_engine() -> list[str]:
    """Every engine file present and verified; returns the ones that are not."""
    failed, absent = [], []
    for dest, (_, _, sha) in ENGINE.items():
        state = present(dest, sha)
        if state is None:
            absent.append(dest)
        elif state is False:
            failed.append(rel(dest))
    if not absent:
        return failed
    tar = engine_tarball()
    for dest in absent:
        inner, patched, sha = ENGINE[dest]
        if inner is None:
            body, how = PACKAGE_JSON, "written"
        else:
            body, how = tar.extractfile(tar.getmember(inner)).read(), "npm"
        if patched:
            text = body.decode("utf-8")
            anchors = text.count(PATCH[0])
            if anchors != 1:
                print(f"BAD      {rel(dest)}: the Node patch anchor "
                      f"{PATCH[0]!r} appears {anchors} times, not once.")
                failed.append(rel(dest))
                continue
            body = text.replace(*PATCH).encode("utf-8")
            how = "npm, Node-patched"
        if not commit(dest, body, sha, how):
            failed.append(rel(dest))
    return failed


def main(argv: list[str]) -> int:
    if argv:
        print(f"unknown argument(s): {argv}; this script takes none")
        return 2
    failed = [n for n, sha in MODEL_HASHES.items() if not fetch_model(n, sha)]
    failed += fetch_engine()
    total = len(MODEL_HASHES) + len(ENGINE)
    if failed:
        print(f"{len(failed)} of {total} files NOT verified: {failed}")
        return 1
    print(f"{total} files present and verified")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
