"""Local maintenance: python -m backend.tools.learning_index --help."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace
import json

from backend.app.config import Settings
from backend.app.database import Database
from backend.app.retrieval.service import LearningRetrieval


def download(settings):
    from huggingface_hub import snapshot_download
    path = settings.retrieval_model_path or settings.storage_root / "models" / "bge-small-zh-v1.5"
    # The application never downloads implicitly; this explicit command is the
    # only networked bootstrap step. Keep one pinned safetensors checkpoint.
    snapshot_download(repo_id=settings.retrieval_model, revision=settings.retrieval_revision,
        local_dir=str(path), allow_patterns=["*.json","*.txt","*.safetensors","1_Pooling/*"],
        ignore_patterns=["onnx/*","openvino/*"], max_workers=3)
    (path / "mat-model.json").write_text(json.dumps({"model":settings.retrieval_model,
        "revision":settings.retrieval_revision}),encoding="utf-8")
    print(json.dumps({"model":settings.retrieval_model,"revision":settings.retrieval_revision,"path":str(path)},ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="MAT 本地学习索引维护；backfill/query 前请停止后端，避免同目录多进程访问。")
    commands = parser.add_subparsers(dest="command",required=True)
    commands.add_parser("download",help="显式下载固定版本的中文 embedding 模型")
    commands.add_parser("backfill",help="幂等补录或恢复已完成课堂，不调用教学/PPT API")
    query = commands.add_parser("query",help="按小节固定设计诊断学习历史检索，不生成 PPT 或修改旧快照")
    query.add_argument("--unit-id",required=True)
    args = parser.parse_args()
    settings = replace(Settings.from_environment(),retrieval_enabled=True)
    if args.command == "download":
        download(settings)
        return
    database = Database(settings.database_path)
    database.initialize()
    service = LearningRetrieval(database,settings)
    try:
        if args.command == "backfill":
            result = service.backfill_sync(retry_failed=True)
            if result["failed"]:
                raise RuntimeError("存在索引失败记录，请检查 learning_index_jobs.last_error 后重试")
        else:
            with database.connect() as connection:
                connection.execute("BEGIN")
                unit = connection.execute("SELECT u.*,c.owner_user_id,c.subject FROM units u JOIN courses c ON c.id=u.course_id WHERE u.id=?",(args.unit_id,)).fetchone()
                if unit is None:
                    parser.error("找不到指定小节")
                row = connection.execute("SELECT design_json FROM unit_designs WHERE unit_id=?",(args.unit_id,)).fetchone()
                design = json.loads(row[0]) if row else {}
                sources = service.capture(connection,unit["owner_user_id"],unit["subject"])
                text = unit["title"]+"\n"+"；".join(json.loads(unit["knowledge_json"])+list(design.get("prerequisites") or []))
            selection = service.select_sync(sources,[text])
            result = {"unit_id":args.unit_id,"title":unit["title"],"selected_record_ids":[row["id"] for row in selection.records],"trace":selection.trace}
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:
        asyncio.run(service.shutdown())


if __name__ == "__main__":
    main()
