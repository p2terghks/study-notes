"""사용자가 확인한 OCR 원문·정답을 저장하고 다음 인식과 CNN 학습에서 재사용한다."""
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone
from vocabulary import all_names, names, normalize
from rules import key

ROOT = Path(__file__).resolve().parent
LOG = ROOT / 'data/reviewed_pairs.jsonl'


def course_id(name):
    # 학교 공식 과목번호가 아닌 프로그램 내부 식별자.
    return 'course_' + hashlib.sha256(name.encode()).hexdigest()[:16]


def save_review(raw, predicted, confirmed, track=None):
    """OCR 원문과 사람이 선택한 등록 과목을 저장한다. CNN 예측은 정답으로 간주하지 않는다."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('비어 있는 OCR 원문은 학습할 수 없습니다.')
    known = names(track) if track is not None else all_names()
    canonical = known.get(key(confirmed))
    if canonical is None:
        raise ValueError('선택한 전공의 교육과정에 등록된 과목명으로 확인해 주세요.')
    # 이미 유효한 공식명·별칭을 다른 과목의 오타로 학습시키면 정상 입력까지 손상된다.
    original = all_names().get(key(raw))
    if original is not None and original != canonical:
        raise ValueError('이미 등록된 과목명을 다른 과목의 오타로 저장할 수 없습니다.')
    record = dict(text=raw, predicted=predicted, target=canonical,
                  course_id=course_id(canonical), track=track, source='user_confirmed',
                  timestamp=datetime.now(timezone.utc).isoformat())
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + '\n')
    return record


def reviewed_pairs():
    """동일 입력을 다시 수정했다면 가장 최근에 확정한 정답만 학습에 사용한다."""
    if not LOG.exists():
        return []
    grouped = {}
    known = all_names()
    targets = set(known.values())
    for line in LOG.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        raw = record.get('text')
        if not isinstance(raw, str) or not raw.strip() or record.get('target') not in targets:
            raise ValueError('수정 기록의 원문 또는 정답 과목을 확인하세요.')
        original = known.get(key(raw))
        if original is not None and original != record['target']:
            raise ValueError('등록 과목명과 충돌하는 수정 기록이 있습니다.')
        grouped[normalize(raw)] = record
    return list(grouped.values())


def confirmed_name(raw, track):
    """가중치 예측이 아닌 사용자 확정 기록 조회. 공백·대소문자·자모 정규화 후 비교한다."""
    token = normalize(raw)
    allowed = set(names(track).values())
    for record in reviewed_pairs():
        if normalize(record['text']) == token and record['target'] in allowed:
            return record['target']
    return None
