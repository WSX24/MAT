"""一键下载知识库原料（data/）并校验 sha256。

    python tools/fetch_data.py          # 缺的下载，已有的校验
    python tools/fetch_data.py --check  # 只校验，不下载
    python tools/fetch_data.py --force  # 重新下载

为什么数据不进 git
------------------
data/ 约 41 MB，且 cn-taxonomy 是 CC BY-NC 4.0、K12-KGraph 许可未确认可再分发。
所以仓库里只放这份脚本 + docs/data-manifest.md；clone 后跑本脚本即可复原同一份数据，
再用 build_kb.py / import_questions.py 重建知识库与题库。

网络：huggingface.co 与 raw.githubusercontent.com 不可用，K12-KGraph 走 hf-mirror.com。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
import urllib.request
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

K12_BASE = ("https://hf-mirror.com/datasets/lhpku20010120/K12-KGraph/resolve/main/"
            "K12-KGraph/subject_specific_KG/")
K12_FILES = {
    "math.json": "00ed25179bb4ad096c53b3965fe84a32afa708850de85db5ea4c9e0bacec8f14",
    "physics.json": "2108bcb685554ecb9e9cf61234d45c8accc9416624b8e52819d1ca7583055766",
    "chemistry.json": "6441ec8e247f85350c0b3f594cde65ac9511e8b280ae7f8e093a1d59c82f3059",
    "biology.json": "c775d68709aaca2c40dbb50fad1e8e9374ac192302fa3856c76b022c012a8996",
}

CN_ZIP = ("https://github.com/xiaoyang111222/cn-math-taxonomy/releases/download/"
          "v2026.11.27/cn-math-taxonomy-data-v2026.11.27.zip")
CN_FILES = {
    "data/topics.json": "2ce7712008ac987e03c8b12d1a0ef6347ec18d07f31699beb49c3ac72ee7bfcb",
    "data/dependencies.json": "6bda15891144cb00d32d3b8837ebf3bd1b7816caf40a9921cc8115c9953e2ac9",
}


def say(text: str) -> None:
    print(text.encode("ascii", "replace").decode("ascii"))


def sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: pathlib.Path, *, timeout: int = 300) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    say(f"[get] {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "mat-repo-fetch/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as fh:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
    tmp.replace(dest)


def ensure(url: str, dest: pathlib.Path, expected: str, *, force: bool, check: bool) -> bool:
    if dest.is_file() and not force:
        got = sha256(dest)
        if got == expected:
            say(f"[ok] {dest.relative_to(ROOT)}")
            return True
        say(f"[bad] {dest.relative_to(ROOT)} sha256 不匹配（要 {expected[:16]}，得 {got[:16]}）")
        if check:
            return False
    if check:
        say(f"[miss] {dest.relative_to(ROOT)}")
        return False
    download(url, dest)
    got = sha256(dest)
    if got != expected:
        raise SystemExit(f"[FATAL] 下载后 sha256 不匹配：{dest}（{got[:16]} != {expected[:16]}）")
    say(f"[ok] {dest.relative_to(ROOT)}（已下载并校验）")
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只校验已有文件，不下载")
    ap.add_argument("--force", action="store_true", help="强制重新下载")
    a = ap.parse_args()

    ok = True
    # 1) K12-KGraph 四科
    for name, expected in K12_FILES.items():
        ok &= ensure(K12_BASE + name, DATA / "k12kgraph" / name, expected,
                     force=a.force, check=a.check)

    # 2) cn-taxonomy（zip 解压后校验两个关键文件）
    cn_root = DATA / "cn-taxonomy"
    if not (cn_root / "data" / "topics.json").is_file() and not a.check:
        zip_path = DATA / "cn-taxonomy.zip"
        download(CN_ZIP, zip_path)
        cn_root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(cn_root)
        zip_path.unlink()
        say(f"[ok] data/cn-taxonomy/ 已解压")
    for rel, expected in CN_FILES.items():
        ok &= ensure("", cn_root / rel, expected, force=False, check=a.check)

    if not ok:
        say("[x] 有文件缺失或校验不通过；重跑 `python tools/fetch_data.py`（不带 --check）")
        sys.exit(1)
    say("[ok] 数据齐全。下一步：python tools/build_kb.py && python tools/import_questions.py")


if __name__ == "__main__":
    main()
