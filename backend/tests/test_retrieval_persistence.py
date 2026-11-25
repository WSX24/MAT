"""Retrieval schema and source chunking tests; no models or production data."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3

import pytest

from backend.app.database import Database, SCHEMA
from backend.app.retrieval.chunks import build_chunks, normalize_subject, source_hash
from backend.app.teaching_schema import TEACHING_SCHEMA


class CharacterTokenizer:
    def encode(self, text, add_special_tokens=False):
        return list(text)


def source(**fields):
    value = {
        'id': 'record', 'owner_user_id': 'owner', 'title': '卤族元素',
        'subject': '高中化学', 'knowledge_json': '["氯的氧化性"]',
        'details_json': json.dumps({'summary': '已完成本节课', 'topics': ['氯的性质']}, ensure_ascii=False),
        'report_json': '{}', 'events': [],
    }
    return dict(value, **fields)


def test_schema2_upgrade_preserves_sources_snapshots_and_creates_backup(tmp_path):
    path = tmp_path / 'mat.sqlite'
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(SCHEMA + TEACHING_SCHEMA + "\nUPDATE meta SET value='2'; PRAGMA user_version=2;")
        connection.execute("INSERT INTO users VALUES('owner','kept@example.test','kept@example.test','hash','time','time')")
        connection.execute("INSERT INTO courses(id,owner_user_id,title,outline_json,locked_at,created_at,updated_at) VALUES('course','owner','课程','{}','time','time','time')")
        connection.execute("INSERT INTO units(id,course_id,title,order_index,plan_unit_id) VALUES('unit','course','课',1,'u1')")
        connection.execute("INSERT INTO sessions(id,owner_user_id,unit_id,profile_id,status,started_at,completion_reason) VALUES('session','owner','unit','owner','ended','time','natural_completion')")
        connection.execute("INSERT INTO learning_records VALUES('record','owner','course','unit','session','[]','{}','time')")
        connection.execute("INSERT INTO classroom_reports VALUES('session','owner','unit','{\"completed\":true}','time')")
        connection.execute("INSERT INTO profile_snapshots VALUES('snapshot','owner','unit',1,'{}','{\"marker\":\"keep\"}','[]','{}','time')")
    database = Database(path)
    database.initialize()
    database.initialize()
    with database.connect() as connection:
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 3
        assert connection.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '3'
        assert connection.execute('SELECT COUNT(*) FROM learning_records').fetchone()[0] == 1
        assert connection.execute('SELECT COUNT(*) FROM classroom_reports').fetchone()[0] == 1
        assert connection.execute('SELECT payload_json FROM profile_snapshots').fetchone()[0] == '{"marker":"keep"}'
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []
        assert connection.execute('SELECT COUNT(*) FROM learning_index_jobs').fetchone()[0] == 0
    backups = list((tmp_path / 'backups').glob('before-retrieval-v3-*.sqlite'))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as connection:
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 2
        assert connection.execute('SELECT COUNT(*) FROM learning_records').fetchone()[0] == 1
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='learning_index_jobs'").fetchone() is None


def test_retrieval_constraints_enforce_parent_references_and_idempotency(tmp_path):
    database = Database(tmp_path / 'mat.sqlite')
    database.initialize()
    with database.connect() as connection, connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO learning_index_jobs VALUES('job','missing','record','hash','v1','pending',0,NULL,'time','time')")
        connection.execute("INSERT INTO users VALUES('owner','kept@example.test','kept@example.test','hash','time','time')")
        connection.execute("INSERT INTO courses(id,owner_user_id,title,outline_json,locked_at,created_at,updated_at) VALUES('course','owner','课程','{}','time','time','time')")
        connection.execute("INSERT INTO units(id,course_id,title,order_index,plan_unit_id) VALUES('unit','course','课',1,'u1')")
        connection.execute("INSERT INTO sessions(id,owner_user_id,unit_id,profile_id,status,started_at,completion_reason) VALUES('session','owner','unit','owner','ended','time','natural_completion')")
        connection.execute("INSERT INTO learning_records VALUES('record','owner','course','unit','session','[]','{}','time')")
        connection.execute("INSERT INTO learning_index_jobs VALUES('job','owner','record','hash','v1','pending',0,NULL,'time','time')")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO learning_index_jobs VALUES('other-job','owner','record','hash','v1','pending',0,NULL,'time','time')")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE learning_index_jobs SET status='invented' WHERE id='job'")
        args = ('chunk', 'job', 'owner', 'record', 'session', 'overview', '{}', '内容', 'text-hash', 'v1', 0, 'time')
        connection.execute("INSERT INTO learning_chunks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", args)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO learning_chunks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", ('duplicate-chunk', *args[1:]))


def test_long_source_tail_survives_token_bounded_chunks_without_audio_or_notices():
    lecture = '氯气可以与水发生可逆反应。' * 120 + 'TAIL氯气与碱反应'
    frames = [
        {'seq': 1, 'kind': 'audio', 'b64': 'SECRET_AUDIO_MARKER'},
        {'seq': 2, 'kind': 'notify', 'text': 'SYSTEM_NOTICE_MARKER'},
        {'seq': 3, 'kind': 'transcript', 'speaker': 'teacher', 'text': lecture},
        {'seq': 4, 'kind': 'segment_start', 'seg_kind': 'unit', 'text': lecture},
    ]
    tokenizer = CharacterTokenizer()
    chunks = build_chunks(source(events=frames), tokenizer, max_tokens=80)
    assert all(len(tokenizer.encode(chunk['text'])) <= 80 for chunk in chunks)
    narrations = [chunk for chunk in chunks if chunk['kind'] == 'narration']
    assert len(narrations) > 5
    text = '\n'.join(chunk['text'] for chunk in chunks)
    assert 'TAIL氯气与碱反应' in text
    assert 'SECRET_AUDIO_MARKER' not in text and 'SYSTEM_NOTICE_MARKER' not in text
    assert all(chunk['text'].startswith('学科：化学\n课程：卤族元素\n') for chunk in chunks)
    # The adjacent transcript/segment duplicate is indexed only once.
    bodies = ''.join(chunk['text'].split('\n', 2)[2] for chunk in narrations)
    assert bodies == lecture


def test_qa_uses_full_events_even_when_stored_report_keeps_only_last_ten():
    frames = []
    pairs = []
    for i in range(12):
        q, a = f'问题{i}：氯的氧化性如何判断？', f'回答{i}：比较相关物质的化合价变化。'
        pairs.append({'q': q, 'a': a})
        frames.extend([
            {'seq': i * 4, 'kind': 'student_input', 'text': q},
            {'seq': i * 4 + 1, 'kind': 'segment_start', 'seg_kind': 'answer', 'text': a},
            {'seq': i * 4 + 2, 'kind': 'transcript', 'speaker': 'teacher', 'text': a},
            {'seq': i * 4 + 3, 'kind': 'segment_start', 'seg_kind': 'unit', 'text': '继续本节课的内容'},
        ])
    value = source(events=frames, details_json=json.dumps({'qa_pairs': pairs[-10:]}, ensure_ascii=False))
    chunks = build_chunks(value, CharacterTokenizer(), max_tokens=120)
    qa = [chunk for chunk in chunks if chunk['kind'] == 'qa']
    assert len(qa) == 12
    assert any('问题0：' in chunk['text'] and '回答0：' in chunk['text'] for chunk in qa)
    assert any('问题11：' in chunk['text'] for chunk in qa)
    assert all('field' in chunk['source_locator'] for chunk in chunks)


def test_ambiguous_pending_inputs_do_not_get_arbitrary_teacher_answers():
    frames = [
        {'seq': 1, 'kind': 'student_input', 'text': '暂停'},
        {'seq': 2, 'kind': 'segment_start', 'seg_kind': 'unit', 'text': '普通讲解不等同于答疑'},
        {'seq': 3, 'kind': 'student_input', 'text': '第一个问题'},
        {'seq': 4, 'kind': 'student_input', 'text': '第二个排队问题'},
        {'seq': 5, 'kind': 'segment_start', 'seg_kind': 'answer', 'text': '无法确认回答属于哪个问题'},
        {'seq': 6, 'kind': 'segment_start', 'seg_kind': 'unit', 'text': '回到课程'},
    ]
    chunks = build_chunks(source(events=frames), CharacterTokenizer(), max_tokens=100)
    assert not any(chunk['kind'] == 'qa' for chunk in chunks)
    questions = [chunk['text'] for chunk in chunks if chunk['kind'] == 'question']
    assert len(questions) == 2
    assert all('暂停' not in text for text in questions)
    assert any('普通讲解不等同于答疑' in chunk['text'] for chunk in chunks)


def test_report_only_history_is_supported_without_imagined_narration():
    value = source(report_json=json.dumps({'transcript': [
        {'speaker': 'teacher', 'text': '已经真实讲解的氯的氧化性'},
        {'speaker': 'student', 'text': '学生的话不能伪造成老师讲解'},
    ]}, ensure_ascii=False))
    chunks = build_chunks(value, CharacterTokenizer(), max_tokens=100)
    assert [chunk['source_locator']['field'] for chunk in chunks if chunk['kind'] == 'narration'] == ['report.transcript']
    assert not any('学生的话不能伪造成老师讲解' in chunk['text'] for chunk in chunks)
    minimal = build_chunks(source(report_json='{}', events=[]), CharacterTokenizer(), max_tokens=100)
    assert all(chunk['kind'] == 'overview' for chunk in minimal)


def test_hash_ignores_index_state_and_non_text_frames_but_tracks_actual_source():
    first = source()
    second = deepcopy(first)
    second.update(index_status='ready', attempts=4, updated_at='later')
    second['events'] = [{'kind': 'audio', 'b64': 'not indexed'}]
    assert source_hash(first) == source_hash(second)
    second['details_json'] = '{"summary":"另一份真实摘要"}'
    assert source_hash(first) != source_hash(second)
    assert normalize_subject(' 高中化学 ') == '化学'
    assert normalize_subject(' 高一 物理 ') == '物理'

