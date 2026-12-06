"""Build bounded, source-located retrieval text from actual classroom facts.

No model inference or SQL is performed here. Source summaries and full archived
events complement one another; a stored short QA tail is never treated as the
entire conversation. Ambiguous queued questions are not paired speculatively.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any
import unicodedata


def normalize_subject(value: str | None) -> str:
    text = unicodedata.normalize('NFKC', str(value or '')).strip()
    for subject in ('语文', '数学', '英语', '物理', '化学', '生物', '政治', '历史', '地理'):
        if subject in text:
            return subject
    return re.sub(r'\s+', '', text).lower()


def _json(value: Any, default: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return default
    return value if value is not None else default


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ''


def _events(source: dict) -> list[dict]:
    result = []
    for ordinal, entry in enumerate(source.get('events') or []):
        if not isinstance(entry, dict):
            continue
        frame = _json(entry.get('payload_json'), None) or entry.get('payload') or entry
        if not isinstance(frame, dict):
            continue
        if frame.get('kind') not in {'transcript', 'segment_start', 'student_input', 'qa_completed'}:
            continue
        # event_seq refers to durable classroom_events.seq, not speech seq.
        seq = entry.get('event_seq', entry.get('seq', ordinal))
        result.append({
            'kind': frame.get('kind'), 'text': _text(frame.get('text')),
            'speaker': frame.get('speaker'), 'seg_kind': frame.get('seg_kind'),
            'seq': seq, 'q': _text(frame.get('q')), 'a': _text(frame.get('a')),
        })
    return result


def source_hash(source: dict) -> str:
    """Only facts affecting indexed text invalidate an existing index job."""
    value = {
        'id': source.get('id'), 'owner_user_id': source.get('owner_user_id'),
        'title': source.get('title'), 'subject': normalize_subject(source.get('subject')),
        'knowledge': _json(source.get('knowledge_json'), []),
        'details': _json(source.get('details_json'), {}),
        'report': _json(source.get('report_json'), {}), 'events': _events(source),
    }
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def _pieces(text: str, header: str, tokenizer: Any, limit: int):
    """Split original text, not decoded IDs, preserving the entire source tail."""
    position = 0
    while position < len(text):
        remaining = len(text) - position
        low, high = 1, remaining
        accepted = 0
        while low <= high:
            middle = (low + high) // 2
            count = len(tokenizer.encode(header + text[position:position + middle], add_special_tokens=False))
            if count <= limit:
                accepted = middle
                low = middle + 1
            else:
                high = middle - 1
        if accepted == 0:
            raise ValueError('Chunk header leaves no room for source text')
        if accepted < remaining:
            candidate = text[position:position + accepted]
            breaks = [match.end() for match in re.finditer(r'[。！？\n]', candidate)]
            if breaks and breaks[-1] >= accepted * .6:
                accepted = breaks[-1]
        value = text[position:position + accepted]
        position += accepted
        if value.strip():
            yield header + value


def build_chunks(source: dict, tokenizer: Any, max_tokens: int = 320) -> list[dict]:
    if max_tokens < 32:
        raise ValueError('max_tokens must be at least 32')
    details = _json(source.get('details_json'), {})
    report = _json(source.get('report_json'), {})
    knowledge = _json(source.get('knowledge_json'), [])
    title = _text(source.get('title'))
    subject = normalize_subject(source.get('subject'))
    # Context may be abbreviated; the source bodies themselves are never cut.
    title_context = title
    header = f'学科：{subject}\n课程：{title_context}\n'
    while len(tokenizer.encode(header, add_special_tokens=False)) > max_tokens // 3:
        if title_context:
            title_context = title_context[:-1]
        elif subject:
            subject = subject[:-1]
        else:
            raise ValueError('max_tokens cannot fit the chunk context')
        header = f'学科：{subject}\n课程：{title_context}\n'

    items: list[tuple[str, str, dict]] = []
    overview = []
    if knowledge:
        overview.append('记录知识点：' + '；'.join(str(point) for point in knowledge))
    topics = details.get('topics') or report.get('topics') or []
    if topics:
        overview.append('实际涉及主题：' + '；'.join(str(topic) for topic in topics))
    summary = _text(details.get('summary') or report.get('summary'))
    if summary:
        overview.append('课堂摘要：' + summary)
    if overview:
        items.append(('overview', '\n'.join(overview), {'field': 'learning_record/overview'}))

    known_qa: list[tuple[str, str]] = []
    for container, field in ((report, 'report.qa_pairs'), (details, 'details.qa_pairs')):
        for number, pair in enumerate(container.get('qa_pairs') or []):
            if not isinstance(pair, dict):
                continue
            q, a = _text(pair.get('q')), _text(pair.get('a'))
            if q and a and (q, a) not in known_qa:
                known_qa.append((q, a))
                items.append(('qa', f'学生问题：{q}\n老师回答：{a}', {'field': field, 'index': number}))

    events = _events(source)
    narration: list[tuple[str, Any, str]] = []
    for frame in events:
        text = frame['text']
        if frame['kind'] == 'segment_start' and frame.get('seg_kind') in {'unit', 'answer', 'rephrase', 'reexplain'} and text:
            narration.append((text, frame['seq'], frame.get('seg_kind') or 'unit'))
        elif frame['kind'] == 'transcript' and frame.get('speaker') in {'teacher', '老师'} and text:
            narration.append((text, frame['seq'], 'unit'))
        elif frame['kind'] == 'qa_completed' and frame['q'] and frame['a']:
            pair = (frame['q'], frame['a'])
            if pair not in known_qa:
                known_qa.append(pair)
                items.append(('qa', f'学生问题：{pair[0]}\n老师回答：{pair[1]}', {'field': 'classroom_events', 'seq_start': frame['seq'], 'seq_end': frame['seq']}))

    # Older records may only have a report transcript, not full event frames.
    if not narration:
        for number, frame in enumerate(report.get('transcript') or []):
            if isinstance(frame, dict) and frame.get('speaker') in {'teacher', '老师'}:
                text = _text(frame.get('text'))
                if text:
                    narration.append((text, number, 'unit'))

    group: list[str] = []
    seqs: list[Any] = []
    group_kind = 'narration'
    previous = ''
    def flush():
        if group:
            items.append((group_kind, '\n'.join(group), {'field': 'classroom_events' if events else 'report.transcript', 'seq_start': seqs[0], 'seq_end': seqs[-1]}))
            group.clear()
            seqs.clear()
    for text, seq, seg_kind in narration:
        if text == previous:
            continue  # repeated transcript + segment_start for the same speech
        previous = text
        kind = 'reexplain' if seg_kind in {'rephrase', 'reexplain'} else 'narration'
        if group and (kind != group_kind or len(tokenizer.encode('\n'.join(group), add_special_tokens=False)) > max_tokens):
            flush()
        group_kind = kind
        group.append(text)
        seqs.append(seq)
    flush()

    # Full history fallback: associate answer/rephrase segments only when one
    # unambiguous student input is pending. Multiple queued inputs remain unpaired.
    pending: list[dict] = []
    answer: list[str] = []
    answer_seqs: list[Any] = []
    controls = {'暂停', '继续', '上一页', '下一页', '结束', '保存并离开', 'pause', 'resume', 'next', 'prev', 'finish'}
    def flush_answer():
        if len(pending) == 1 and answer:
            q = pending[0]['text']
            a = '\n'.join(answer)
            if not any(q == known_q and (a in known_a or known_a in a) for known_q, known_a in known_qa):
                known_qa.append((q, a))
                items.append(('qa', f'学生输入：{q}\n对应回答／重讲：{a}', {
                    'field': 'classroom_events', 'seq_start': pending[0]['seq'],
                    'seq_end': answer_seqs[-1], 'reconstructed': True,
                }))
        if answer:
            pending.clear()
        answer.clear()
        answer_seqs.clear()
    for frame in events:
        if frame['kind'] == 'student_input' and frame['text'] and frame['text'].lower() not in controls:
            if answer:
                flush_answer()
            if not pending or pending[-1]['text'] != frame['text']:
                pending.append(frame)
            if not any(q == frame['text'] for q, _ in known_qa):
                items.append(('question', '学生实际输入：' + frame['text'], {'field': 'classroom_events', 'seq_start': frame['seq'], 'seq_end': frame['seq']}))
        elif frame['kind'] == 'segment_start':
            if frame.get('seg_kind') in {'answer', 'rephrase', 'reexplain'} and frame['text']:
                if not answer or answer[-1] != frame['text']:
                    answer.append(frame['text'])
                    answer_seqs.append(frame['seq'])
            elif answer:
                flush_answer()
    flush_answer()

    result = []
    seen = set()
    for kind, body, locator in items:
        key = (kind, body)
        if key in seen:
            continue
        seen.add(key)
        for part, text in enumerate(_pieces(body, header, tokenizer, max_tokens)):
            result.append({'kind': kind, 'text': text, 'source_locator': dict(locator, part=part), 'ordinal': len(result)})
    return result
