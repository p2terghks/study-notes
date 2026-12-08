"""OCR 원문을 보존하며 목록 일치·사용자 확정·미등록 상태를 구분한다."""
from dataclasses import dataclass
import re
from feedback import confirmed_name, save_review
from rules import CREDITS, TARGET, catalog, key
from vocabulary import names


# 표의 과목명 셀 또는 전체 행에서 검토할 이름을 가져온다.
def extract_name(line):
    if line.get('과목명') is not None:
        return line['과목명'].strip()
    text = line.get('text', '').strip()
    if '과목명' in text and '학점' in text:
        return None
    text = re.sub(r'\s+\d+\s+(?:[A-DF][0+-]?|P(?:ASS)?)(?:\s.*)?$', '', text, flags=re.I)
    return re.sub(r'^.*?\b(?:[A-Z]+\d+|\d{5,})\s+', '', text)


@dataclass
class ReviewItem:
    raw: str
    track: str
    name: str = ''
    status: str = '목록에 없음 · 수정 필요'
    suggestion: str = ''
    manual_credit: str = ''
    manual_category: str = ''

    # 확정된 표준 과목명으로만 학점과 영역을 조회한다.
    def course_row(self):
        if not self.name:
            raise ValueError(f'목록에 없는 과목을 수정하거나 제외하세요: {self.raw}')
        if self.manual_category:
            return [self.name, self.manual_credit, self.manual_category]
        credit = CREDITS.get(key(self.name))
        category = catalog(self.track).get(key(self.name), (self.name, '0학점'))[1]
        if credit is None:
            raise ValueError(f'학점을 확인할 수 없습니다: {self.name}')
        return [self.name, str(credit), category]

    # 교육과정 목록에 없는 교양 등은 사람이 학점·영역을 직접 확인한다. CNN 학습과 구분한다.
    def set_manual(self, name, credit, category):
        if not name.strip() or not credit.isdecimal() or category not in TARGET:
            raise ValueError('과목명, 0 이상의 정수 학점, 이수 영역을 입력하세요.')
        if key(name) in names(self.track):
            raise ValueError('등록된 과목은 수정·학습 버튼에서 선택하세요.')
        self.name = name.strip()
        self.manual_credit, self.manual_category = credit, category
        self.status = '목록 외 직접 확인 · 학습 제외'

    # 사용자 선택을 검증·저장한 뒤 현재 행의 이름·학점·상태에도 즉시 반영한다.
    def confirm(self, target):
        record = save_review(self.raw, self.suggestion, target, self.track)
        self.name = record['target']
        self.manual_credit = self.manual_category = ''
        self.status = '사용자 확정 · 학습 대기'
        return record


# 정확히 일치하거나 이전에 사람이 확인한 입력만 채운다. CNN 후보는 자동 확정하지 않는다.
def inspect_line(line, track, suggest=False):
    raw = extract_name(line)
    if raw is None or not raw:
        return None
    item = ReviewItem(raw=raw, track=track)
    direct = names(track).get(key(raw))
    if direct:
        item.name, item.status = direct, '목록 일치'
        return item
    confirmed = confirmed_name(raw, track)
    if confirmed:
        item.name, item.status = confirmed, '이전 사용자 확정'
        return item
    if suggest:
        from matcher import explain
        try:
            detail = explain(raw, track)
            # 신뢰 기준을 통과한 후보도 사용자의 확정을 기다린다.
            if detail['name'] != raw:
                item.suggestion = detail['name']
        except (ValueError, OSError, RuntimeError):
            # 모델이 없어도 목록 확인·수동 수정은 가능하다.
            pass
    return item


# 미확정 행이 있으면 계산을 중단하여 잘못된 학점이 합산되는 것을 막는다.
def graduation_rows(items):
    if not items:
        raise ValueError('사진을 넣거나 과목을 추가하세요.')
    return [item.course_row() for item in items]
