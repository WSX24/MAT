"""Opt-in real BGE + persistent Chroma evaluation; no paid or network calls.

Set MAT_EVAL_EMBEDDING_PATH to a downloaded model directory to run this test.
The ordinary suite remains independent of model files and hardware speed.
"""
import asyncio
import json
import os
from pathlib import Path

import pytest

from backend.app.config import Settings
from backend.app.database import Database
from backend.app.retrieval.service import LearningRetrieval
from backend.tests.test_retrieval import seed


@pytest.mark.skipif(not os.getenv("MAT_EVAL_EMBEDDING_PATH"),reason="opt-in local Chinese embedding evaluation")
def test_real_chinese_semantic_recall_with_irrelevant_and_foreign_controls(tmp_path):
    settings = Settings(tmp_path/"evaluation.sqlite","real-embedding-evaluation-secret-at-least-32-characters",
        storage_path=tmp_path/"storage",retrieval_enabled=True,
        retrieval_model_path=Path(os.environ["MAT_EVAL_EMBEDDING_PATH"]))
    database = Database(settings.database_path)
    database.initialize()
    seed(database,"chlorine-water",knowledge="次氯酸的性质",
        text="氯气溶于水生成盐酸和次氯酸。次氯酸具有强氧化性和漂白性，光照时不稳定。反应中氯元素化合价由零价变为负一价和正一价。")
    seed(database,"halogens",knowledge="卤族元素及其性质",
        text="卤族元素包括氟、氯、溴、碘。氯气具有氧化性，氧化还原反应可以从电子得失和化合价变化分析；氯元素在反应中可能形成不同价态。")
    seed(database,"unrelated-organic",knowledge="乙酸与乙醇的酯化反应",
        text="乙酸和乙醇在浓硫酸催化和加热下生成乙酸乙酯和水。实验采用饱和碳酸钠溶液收集产物，分析酯化反应的条件和装置。")
    seed(database,"foreign-exact",owner="another-student",knowledge="氯气与碱的反应",
        text="氯气与氢氧化钠反应生成氯化钠和次氯酸钠。这个学生的课堂不能被另一个用户读取。")
    service = LearningRetrieval(database,settings)
    try:
        with database.connect() as connection:
            sources = service.capture(connection,"owner","化学")
        selection = service.select_sync(sources,["氯气与碱的反应：氯气和氢氧化钠反应生成氯化钠与次氯酸钠，解释氯的氧化性、化合价变化和歧化反应。"])
        selected = {record["id"] for record in selection.records}
        report = {"model":settings.retrieval_model,"revision":settings.retrieval_revision,
            "selected_record_ids":sorted(selected),"trace":selection.trace}
        destination = os.getenv("MAT_RETRIEVAL_EVAL_REPORT")
        if destination:
            path = Path(destination);path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        assert {"chlorine-water","halogens"} <= selected, report
        assert "unrelated-organic" not in selected, report
        assert "foreign-exact" not in selected, report
        assert selection.trace["method"] == "chroma_semantic"
        assert not selection.trace.get("fallback")
    finally:
        asyncio.run(service.shutdown())
