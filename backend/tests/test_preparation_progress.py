import json
import asyncio
from dataclasses import replace
from pathlib import Path

from backend.app.preparation_progress import PipelineProgress, append_update, read_updates
from backend.tests.test_teaching_integration import client, teaching_settings, register, build_course, prepare, BASE


def test_pipeline_progress_is_allowlisted_incremental_and_never_claims_completion():
    parser = PipelineProgress()
    raw = ("【S4】正在组织大纲\n▌ P3 EXECUTE\n🤖 模型调用：第 1/13 页 01_private.svg...\n"
           "✅ 第 13/13 页 private-path.svg 完成（12 字符）\n"
           "DEEPSEEK_API_KEY=secret-must-not-leak\n内部推理不能公开\n"
           "✅ 第 2/13 页 private-path.svg 完成\n✅ 第 2/13 页 private-path.svg 完成\n"
           "▌ P4 VERIFY\n▌ P2 FREEZE\n▌ P5 EXPORT\n").encode()
    events = []
    for offset in range(0,len(raw),5):
        events.extend(parser.feed(raw[offset:offset+5]))
    events.extend(parser.feed(b"",final=True))
    text = json.dumps(events,ensure_ascii=False)
    assert "secret-must-not-leak" not in text and "内部推理" not in text and "private-path" not in text
    assert "已完成 1/13 页" in text and "已完成 2/13 页" in text
    assert "正在制作第 1/13 页的文字与图示" in text
    values = [event["percent"] for event in events]
    assert values == sorted(values)
    assert max(values) == 67  # Export is not yet classroom readiness.
    assert all("已完成 13/13" not in event["progress_message"] for event in events)


def test_progress_history_is_bounded_deduplicated_and_recovers_from_missing_file(tmp_path):
    assert read_updates(tmp_path) == []
    for i in range(80):
        append_update(tmp_path,"制作课件页面",i,f"已确认的工作说明 {i}")
    append_update(tmp_path,"制作课件页面",79,"已确认的工作说明 79")
    updates = read_updates(tmp_path)
    assert len(updates) == 60
    assert updates[0]["seq"] == 21 and updates[-1]["seq"] == 80
    (tmp_path/"progress_updates.json").write_text("broken",encoding="utf-8")
    assert read_updates(tmp_path) == []


def test_authenticated_preparation_response_includes_persisted_work_updates(client, teaching_settings):
    register(client)
    _, _, units = build_course(client)
    result = prepare(client,units[0]["id"])
    updates = result["job"]["updates"]
    assert updates and updates[-1]["percent"] == 100
    assert updates[-1]["message"] == "课件与讲解脚本已准备好，可以开始上课。"
    assert [entry["seq"] for entry in updates] == sorted({entry["seq"] for entry in updates})
    again = client.get(BASE+f"/units/{units[0]['id']}/ppt").json()
    assert again["job"]["updates"] == updates
    assert str(teaching_settings.storage_root) not in json.dumps(again)


def test_running_pipeline_updates_database_and_public_history_before_process_finishes(client,monkeypatch):
    from backend.modules.teaching_flow.classroom import course_builder
    from pptx import Presentation
    from backend.app import teaching as module

    register(client)
    # Keep the isolated export path below Windows MAX_PATH; this test checks
    # live milestones, not filename/path-length handling.
    _, _, units = build_course(client,message="高中化学氯气")
    service = client.app.state.teaching
    original = service._generate_ppt
    observed = []

    async def wait_percent(minimum):
        for _ in range(80):
            with service.database.connect() as connection:
                row = dict(connection.execute("SELECT * FROM preparation_jobs ORDER BY rowid DESC LIMIT 1").fetchone())
            if row["percent"] >= minimum:
                return row
            await asyncio.sleep(.05)
        raise AssertionError("Pipeline milestone was not published while render was active")

    async def generate(*args):
        previous = service.settings
        service.settings = replace(previous,teaching_offline=False)
        try:
            return await original(*args)
        finally:
            service.settings = previous

    async def process(command,**options):
        path = Path(options["stdout_path"])
        path.write_text("▌ P1 PLAN\n",encoding="utf-8")
        row = await wait_percent(21)
        with service.database.connect() as connection:
            unit_record = dict(connection.execute("SELECT * FROM units WHERE id=?",(units[0]['id'],)).fetchone())
        assert row["percent"] == 21 and row["status"] == "running"
        observed.append(service.job_view(row)["updates"][-1]["message"])
        with path.open("a",encoding="utf-8") as stream:
            stream.write("▌ P3 EXECUTE\n🤖 模型调用：第 2/4 页 private.svg...\n")
        row = await wait_percent(40)
        assert row["percent"] > 35 and row["status"] == "running"
        observed.append(service.job_view(row)["updates"][-1]["message"])
        run = Path(command[command.index("--resume")+1])
        unit_id = command[command.index("--unit")+1]
        planned = course_builder._plan_unit(run,unit_record)
        output = course_builder._unit_deliverable(run,planned)
        output.parent.mkdir(parents=True,exist_ok=True)
        ppt = Presentation();ppt.slides.add_slide(ppt.slide_layouts[1]).shapes.title.text='隔离进度验证'
        ppt.save(output)
        manifest_path = run/'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['steps']['s5_render:'+unit_id]={'ok':True,'artifacts':[str(output)]}
        manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
        return 0

    monkeypatch.setattr(service,'_generate_ppt',generate)
    monkeypatch.setattr(module,'run_logged_process',process)
    result = prepare(client,units[0]['id'])
    assert result['job']['status']=='succeeded'
    assert observed == ['正在规划课件的页面结构和呈现方式。','正在制作第 2/4 页的文字与图示。']
