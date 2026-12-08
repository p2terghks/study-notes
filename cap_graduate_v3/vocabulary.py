"""등록 과목 사전과 문자열 인코딩. 유사도 특징은 계산하지 않는다."""
import unicodedata
from functools import lru_cache
from rules import catalog, key

@lru_cache(maxsize=3)
def names(track):
    """전공별 {정규화 별칭: 표준 과목명}을 반환한다."""
    known = {a:p[0] for a,p in catalog(track).items()}
    known.update({key(n):n for n in ('TLC5','채플5')})
    return known

def all_names():
    return {a:n for track in ('정보','인공','멀콘') for a,n in names(track).items()}

def normalize(text):
    """공백·대소문자를 정리하고 자모로 분해한다. 입력 토큰화일 뿐 유사도 계산이 아니다."""
    return unicodedata.normalize('NFKD',key(text))

def make_vocabulary(texts):
    """학습 문자열에 등장한 문자에 번호를 부여한다. 0=PAD, 1=UNK."""
    return {char:i+2 for i,char in enumerate(sorted(set(''.join(normalize(t) for t in texts))))}

def encode(text, char_to_id, max_length):
    """문자열 → 고정 길이 문자 번호 목록. 처음 보는 글자는 1로 처리한다."""
    ids = [char_to_id.get(c,1) for c in normalize(text)[:max_length]]
    return ids + [0]*(max_length-len(ids))
