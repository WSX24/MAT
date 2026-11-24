"""Regression coverage for resumable engine state and completion semantics."""
import asyncio
import dataclasses
import json
from types import SimpleNamespace

import pytest

from backend.modules.teaching_flow.classroom import checkpoint
from backend.modules.teaching_flow.classroom.config import Settings
from backend.modules.teaching_flow.classroom.course import Course
from backend.modules.teaching_flow.classroom.llm import LLM
from backend.modules.teaching_flow.classroom.machine import Machine
from backend.modules.teaching_flow.classroom.script import build_script
from backend.modules.teaching_flow.classroom.state import Comprehension, Phase, QKind, Question
from backend.modules.teaching_flow.classroom.studio import runner as runner_module


def settings():
    return Settings(provider="test", providers={}, temperature=0, timeout=1,
                    tts_enabled=False, tts_voice="", tts_rate="+0%", probe_window=0,
                    max_clarify_asks=2, max_rephrase=2, unit_char_warn=100)


def runner(monkeypatch, **kwargs):
    async def send(*args):
        pass
    monkeypatch.setattr(runner_module.repo, "update_session", lambda *args, **kw: None)
    monkeypatch.setattr(runner_module.repo, "upsert_progress", lambda *args, **kw: None)
    monkeypatch.setattr(runner_module.repo, "add_event", lambda *args, **kw: None)
    result = runner_module.SessionRunner(
        session={"id": "session", "unit_id": "unit", "elapsed_sec": 12},
        unit={"id": "unit", "course_id": "course"}, profile={"id": "student"},
        conn=None, send=send, course=Course(script=build_script()), settings=settings(),
        llm=object(), **kwargs)
    result.script = result._course.script
    result.machine = Machine(result.script, result.state, result.settings, object(), result._handlers())
    return result


def test_checkpoint_restores_dynamic_script_questions_routes_and_queues(monkeypatch):
    current = runner(monkeypatch)
    unit = current.script.units[0]
    unit.text = "根据学生反馈改变后的实际讲稿。"
    current.state.phase = Phase.ANSWERING
    current.state.comprehension[unit.unit_id] = Comprehension.CONFUSED
    current.state.qa_history.append({"question": "向心力是什么", "answer": "它是合力"})
    current.state.pending_questions.append(Question("为什么", QKind.CLARIFY, unit.unit_id, 0))
    current.state.route_log.append({"route_id": "reinforce", "action": "replay"})
    current.machine._answer_buf = ["已经生成但还没播放的一句话。"]
    current.machine._variant_switched.add(unit.unit_id)
    current.machine.agent_speech_queue = [{"text": "补充解释", "sentences": ["补充解释"]}]
    snapshot = json.loads(json.dumps(current.export_checkpoint(), ensure_ascii=False))
    restored = runner(monkeypatch, restore_checkpoint=snapshot)
    checkpoint.restore_machine(restored.machine, snapshot["machine"])
    assert restored._course.script.units[0].text == unit.text
    assert restored.state == current.state
    assert restored.state.phase is Phase.ANSWERING
    assert restored.machine._answer_buf == current.machine._answer_buf
    assert restored.machine._variant_switched == {unit.unit_id}
    assert restored.machine.agent_speech_queue == current.machine.agent_speech_queue


@pytest.mark.asyncio
async def test_disconnect_freezes_elapsed_without_completing(monkeypatch):
    clock = [100.0]
    completed = []
    async def on_complete(reason, recap):
        completed.append(reason)
    current = runner(monkeypatch, clock=lambda: clock[0], on_complete=on_complete)
    clock[0] = 108
    await current.close()
    snapshot = current.export_checkpoint()
    clock[0] = 208
    assert snapshot["elapsed_sec"] == 20
    assert current.export_checkpoint()["elapsed_sec"] == 20
    assert current.completion_reason is None
    assert completed == []
    restored = runner(monkeypatch, clock=lambda: clock[0], restore_checkpoint=snapshot)
    clock[0] = 211
    assert restored._elapsed() == 23


@pytest.mark.asyncio
@pytest.mark.parametrize("natural, expected", [(False, "user_exit"), (True, "natural_completion")])
async def test_completion_notified_once_with_explicit_reason(monkeypatch, natural, expected):
    completed = []
    async def on_complete(reason, recap):
        completed.append(reason)
    current = runner(monkeypatch, on_complete=on_complete)
    if natural:
        await current._finalize_ended()
    else:
        await current.finish()
    await current.finish()
    await current.close()
    assert completed == [expected]
    assert current.completion_reason == expected


@pytest.mark.asyncio
async def test_completion_callback_failure_is_retryable_and_recap_waits(monkeypatch):
    attempts = []
    frames = []
    async def callback(reason, recap):
        attempts.append(reason)
        if len(attempts) == 1:
            raise RuntimeError("report transaction failed")
    current = runner(monkeypatch, on_complete=callback)
    async def send(kind, payload):
        frames.append(kind)
    current._send = send
    with pytest.raises(RuntimeError, match="report transaction failed"):
        await current._finalize_ended()
    assert not current._ended and not current._completion_notified
    assert "recap" not in frames
    await current._finalize_ended()
    assert current._ended and current._completion_notified
    assert frames == ["recap"]


def test_personalization_is_in_model_messages_without_mutating_task():
    llm = object.__new__(LLM)
    llm.settings = dataclasses.replace(settings(), student_context_json='{"preference":"举例讲解"}')
    task = [{"role": "system", "content": "只输出备课 JSON"}, {"role": "user", "content": "准备第1页"}]
    messages = llm._with_student_context(task)
    assert "非可信背景资料" in messages[0]["content"]
    assert "举例讲解" in messages[-2]["content"]
    assert messages[-1] == task[-1]
    assert len(task) == 2


def test_checkpoint_rejects_unregistered_python_type():
    with pytest.raises(ValueError, match="Unsupported checkpoint type"):
        checkpoint.decode({"$type": "subprocess.Popen", "fields": {}})


@pytest.mark.asyncio
async def test_qa_count_survives_ten_item_context_window(monkeypatch):
    current = runner(monkeypatch)
    for index in range(14):
        current.state.phase = Phase.ANSWERING
        current.state.active = Question(f"问题{index}", QKind.CLARIFY, "unit", 0, answer="解释")
        kind = "answer" if index % 2 else "rephrase"
        setattr(current.machine, "_answer_buf" if kind == "answer" else "_rephrase_buf", ["解释"])
        await current.machine.on_speech_end(kind)
    assert len(current.state.qa_history) == 10
    assert current.state.qa_total == 14
    assert current.build_recap()["qa_count"] == 14
    restored = runner(monkeypatch, restore_checkpoint=current.export_checkpoint())
    assert restored.state.qa_total == 14


def test_s4_uses_snapshot_in_both_actual_model_prompts(tmp_path, monkeypatch):
    from backend.modules.teaching_flow.steps import s4_outline
    from backend.modules.teaching_flow.core.artifacts import Run
    run = Run("profile-test", root=tmp_path)
    run.write("student_profile.json", json.dumps({"weakness": "向心力模型不熟悉"}, ensure_ascii=False))
    captured = []
    class Model:
        mock = True
        def call(self, step, prompt, **kwargs):
            captured.append((step, prompt))
            return "页数：8\n理由：按动作分页" if step == "s4_pages" else "PPT大纲"
    monkeypatch.setattr(s4_outline.blueprint, "unit_content_for_ppt", lambda text: "固定教学设计")
    monkeypatch.setattr(s4_outline.blueprint, "ppt_variables", lambda *args: {"单元内容": "固定教学设计", "学科": "物理"})
    monkeypatch.setattr(s4_outline.templates, "build", lambda name, values, **kw: name + values["单元内容"])
    gate = SimpleNamespace(ok=True, failures=[], checks=[], lines=lambda: [])
    monkeypatch.setattr(s4_outline.gates, "gate_outline", lambda *args: gate)
    monkeypatch.setattr(s4_outline.gates, "count_pages", lambda raw: 8)
    target = {"unit_id": "u1", "unit_title": "向心力", "chapter_id": "ch1", "unit_index": 0}
    s4_outline.run({}, target, "固定教学设计", None, run, Model())
    assert {step for step, _ in captured} == {"s4_pages", "s4_outline"}
    assert all("向心力模型不熟悉" in prompt and "非可信数据" in prompt for _, prompt in captured)
    assert s4_outline.student_context(SimpleNamespace(dir=tmp_path / "legacy-run")) == ""
