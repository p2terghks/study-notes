"""문자 CNN 예측으로 과목명을 보정한다. 6개 특징·유사도 매칭을 사용하지 않는다."""
from functools import lru_cache
from pathlib import Path
import torch
from vocabulary import names, encode, normalize
from model import CourseCNN
from rules import key

MODEL_PATH = Path(__file__).resolve().parent/'models/course_cnn.pt'

@lru_cache(maxsize=1)
def load_model():
    """문자 사전·과목 목록·가중치·검증 기준을 함께 복원한다."""
    if not MODEL_PATH.exists():
        raise ValueError('CNN 모델이 없습니다. python train_model.py를 실행하세요.')
    checkpoint = torch.load(MODEL_PATH,map_location='cpu',weights_only=True)
    model = CourseCNN(len(checkpoint['char_to_id'])+2,len(checkpoint['courses']))
    model.load_state_dict(checkpoint['state_dict'])
    model.eval()
    return model,checkpoint

def select_candidate(ranked,original,threshold,margin):
    if not ranked:
        return original
    name,score = ranked[0]
    second = ranked[1][1] if len(ranked)>1 else 0.0
    return name if score>=threshold and score-second>=margin else original

def explain(name,track):
    """입력 문자열 하나를 CNN에 넣고 과목별 점수를 얻는다."""
    known = names(track)
    typed = key(name)
    if not typed:
        return {'name':name,'reason':'빈 입력','candidates':[]}
    if typed in known:
        return {'name':known[typed],'reason':'등록명·별칭 일치','candidates':[]}
    model,checkpoint = load_model()
    tokens = normalize(name)
    if len(tokens)>checkpoint['max_length'] or all(c not in checkpoint['char_to_id'] for c in tokens):
        return {'name':name,'reason':'입력 길이 또는 미등록 문자 확인 필요','candidates':[]}
    x = torch.tensor([encode(name,checkpoint['char_to_id'],checkpoint['max_length'])],dtype=torch.long)
    with torch.inference_mode():
        scores = torch.softmax(model(x),dim=1)[0].tolist()
    # 전체 클래스의 원래 점수를 유지한다. 전공 필터로 점수를 재정규화하지 않는다.
    ranked = sorted(zip(checkpoint['courses'],scores),key=lambda item:(-item[1],item[0]))
    chosen = select_candidate(ranked,name,checkpoint['threshold'],checkpoint['margin'])
    if chosen not in set(known.values()):
        chosen = name
    return {'name':chosen,'reason':'확인 필요' if chosen==name else '문자 CNN 보정',
            'candidates':ranked[:3],'threshold':checkpoint['threshold'],'margin':checkpoint['margin']}

def match(name,track):
    return explain(name,track)['name']
