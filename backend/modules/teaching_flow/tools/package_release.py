#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包教学流水线（TeachingFlow）成可上传的压缩包。

只带走「能让链路在别人机器上跑起来」的文件，绝不带：

  · runs/、state/、.work/、__pycache__      —— 运行产物
  · .env                                    —— API Key
  · ppt-master/**/projects、docs、_failed_run_backup —— 示例产物/文档

三档（`--profile`）：

  lite      我们的代码 + PromptTemplate + PPT-Agent 代码
            不含 ppt-master（对方自己 clone，并设 PPT_MASTER_SKILL_DIR）
  standard  再加 ppt-master 的 SKILL.md / scripts / workflows / 常用模板与 references
            （不含 icons、sounds、ai-image-comparison 这些大素材）
  full      standard + templates/icons + templates/sounds（离线图标/音效齐全）

用法::

    python tools/package_release.py                    # 默认 standard
    python tools/package_release.py --profile full
    python tools/package_release.py --out D:/dist
"""
from __future__ import annotations

# Support direct CLI execution while keeping engine imports namespaced.
import sys as _sys
from pathlib import Path as _Path
for _ancestor in _Path(__file__).resolve().parents:
    if (_ancestor / "backend" / "modules").is_dir():
        if str(_ancestor) not in _sys.path:
            _sys.path.insert(0, str(_ancestor))
        break


import argparse
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from backend.modules import paths

HERE = paths.TEACHING_FLOW_SOURCE
ROOT = paths.REPO_ROOT

#: 目录整体搬运时的排除项（相对该目录）
EXCLUDE_DIRS = {"runs", "state", ".work", "__pycache__", ".git", "projects",
                "_failed_run_backup", "recovered", "dist"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".log"}
EXCLUDE_NAMES = {".env", "~$", ".DS_Store", "last_report.json"}

REQUIREMENTS = """\
# 必需（链路本体）
openai>=1.30          # 调模型
PyYAML>=6.0           # 模板 / 蓝图 / sidecar
python-pptx>=0.6.21   # 导讲稿、页面说明（读 PPTX 备注/结构）
click>=8.1            # PPT-Agent/pipeline.py 的 CLI
requests>=2.31        # 联网取图
Pillow>=9.0           # 配图处理
# svg → pptx（ppt-master 的转换器；缺了会退化为只出 SVG）
XlsxWriter>=3.0
skia-pathops>=0.9.2
uharfbuzz>=0.50
numpy>=1.20
"""

README = """# MAT 教学引擎发行包

生成时间：{ts}；档位：{profile}。
源码在 backend/modules，配置只读取 backend/.env。
将 backend/.env.example 复制为 backend/.env 后填写模型配置。
安装根 requirements.txt，然后在发行包根目录运行：

    python -m backend.modules.teaching_flow.flow "我想学习高中物理" --no-input

离线检查：

    python -m backend.modules.teaching_flow.flow "我想学习高中物理" --mock --to plan

运行产物默认位于 backend/storage/teaching_flow/runs。
lite 档不带vendor，请自行准备根ppt-master/skills/ppt-master，
或设置PPT_MASTER_SKILL_DIR。发行包不包含密钥、数据库、运行产物和历史记录。
"""


def _skip(p: Path) -> bool:
    name = p.name
    if name in EXCLUDE_DIRS or name in EXCLUDE_NAMES:
        return True
    if name.startswith("~$") or name.startswith(".") and name not in (".env.example",):
        return True
    return p.suffix.lower() in EXCLUDE_SUFFIXES


def copy_tree(src: Path, dst: Path, *, skip_names: set[str] | None = None) -> int:
    """把目录按白名单规则拷进 dst（跳过 runs/env/缓存等）。返回文件数。"""
    dst.mkdir(parents=True, exist_ok=True)
    n = 0
    for item in sorted(src.iterdir()):
        if _skip(item):
            continue
        if skip_names and item.name in skip_names:
            continue
        target = dst / item.name
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            n += copy_tree(item, target, skip_names=skip_names)
        elif item.is_file():
            shutil.copy2(item, target)
            n += 1
    return n


def build(profile: str, out_dir: Path) -> Path:
    ts = datetime.now().strftime("%Y%m%d")
    name = f"TeachingFlow-{profile}-{ts}"
    out_dir = out_dir.resolve()
    stage = (out_dir / name).resolve()
    if not stage.is_relative_to(out_dir) or stage == out_dir:
        raise ValueError("Release stage must stay inside the requested output directory")
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    total = copy_tree(paths.MODULES_ROOT, stage / "backend" / "modules",
                      skip_names={"tests"})
    backend_init = paths.BACKEND_ROOT / "__init__.py"
    if backend_init.is_file():
        shutil.copy2(backend_init, stage / "backend" / "__init__.py")

    # 5) ppt-master（按档位）
    if profile in ("standard", "full"):
        skill_src = ROOT / "ppt-master" / "skills" / "ppt-master"
        skill_dst = stage / "ppt-master" / "skills" / "ppt-master"
        skill_dst.mkdir(parents=True, exist_ok=True)
        for f in ("SKILL.md", "requirements.txt", "LICENSE"):
            s = skill_src / f
            if s.is_file():
                shutil.copy2(s, skill_dst / f)
                total += 1
        for d in ("scripts", "workflows", "references", "templates"):
            if (skill_src / d).is_dir():
                total += copy_tree(skill_src / d, skill_dst / d,
                                   skip_names=_skill_skip(profile, d))

    # 6) 说明与依赖
    (stage / "requirements.txt").write_text(REQUIREMENTS, encoding="utf-8")
    (stage / "backend" / ".env.example").write_text(
        "DEEPSEEK_API_KEY=\nDEEPSEEK_BASE_URL=https://api.deepseek.com\n"
        "DEEPSEEK_MODEL=deepseek-chat\nPIXABAY_API_KEY=\nPEXELS_API_KEY=\n",
        encoding="utf-8")
    (stage / "docs").mkdir(parents=True, exist_ok=True)
    (stage / "docs" / "打包说明.md").write_text(
        README.replace("{ts}", datetime.now().strftime("%Y-%m-%d %H:%M"))
              .replace("{profile}", profile), encoding="utf-8")
    (stage / "README.md").write_text(
        chr(10).join([
            "# TeachingFlow 教学流水线",
            "",
            f"- 打包/安装/运行说明：**[docs/打包说明.md](docs/打包说明.md)**（档位：{profile}）",
            "- 引擎源码：backend/modules/teaching_flow",
            "- 所有本地配置：backend/.env",
            "",
        ]),
        encoding="utf-8")
    total += 4

    zip_path = out_dir / f"{name}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(stage.rglob("*")):
            if p.is_file():
                # 带一层顶层目录，解压后就是 TeachingFlow-<profile>-<date>/
                z.write(p, (name + "/" + p.relative_to(stage).as_posix()))

    size = zip_path.stat().st_size / 1048576
    shutil.rmtree(stage, ignore_errors=True)     # 只留 zip，不留中间目录
    print(f"✓ {zip_path}  （{size:.1f} MB，{total} 个文件）")
    return zip_path


def _skill_skip(profile: str, subdir: str) -> set[str]:
    """skill 里的大素材按档位裁剪。"""
    skip: set[str] = set()
    if subdir == "references":
        skip.add("ai-image-comparison")            # 44M 的对比图，只有生图对比要用
    if subdir == "templates":
        if profile != "full":
            skip |= {"icons", "sounds"}            # 34M + 13M，standard 档不带
    return skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="打包 TeachingFlow")
    ap.add_argument("--profile", choices=["lite", "standard", "full"], default="standard")
    ap.add_argument("--out", default=str(paths.storage_root() / "releases"), help="输出目录（默认 backend/storage/releases）")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    build(a.profile, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
