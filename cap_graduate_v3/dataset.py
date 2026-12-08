"""과목 단위 분할 후 일반적인 문자·자모 오류를 생성한다."""
import random
import unicodedata
import json
from pathlib import Path
from vocabulary import all_names, normalize
from rules import key

# 특정 과목명 예외가 아닌, 모든 문자열에 적용하는 일반 문자 혼동 예시.
CONFUSIONS = {'0':'o', 'o':'0', '1':'l', 'l':'1', '5':'s', 's':'5', '8':'b', 'b':'8'}

# 한 이름에서 누락·반복·인접교환·자모대체·문자혼동을 무작위로 만든다.
def corrupt(text, rng):
    chars = list(text)
    for _ in range(rng.choice([1, 1, 1, 2])):
        if not chars:
            break
        i = rng.randrange(len(chars))
        op = rng.choice(['delete', 'repeat', 'swap', 'jamo', 'confuse'])
        char = chars[i]
        if op == 'delete':
            del chars[i]
        elif op == 'repeat':
            chars.insert(i, char)
        elif op == 'swap' and i + 1 < len(chars):
            chars[i], chars[i+1] = chars[i+1], chars[i]
        elif op == 'confuse' and char in CONFUSIONS:
            chars[i] = CONFUSIONS[char]
        elif op == 'jamo' and '\uac00' <= char <= '\ud7a3':
            parts = list(unicodedata.normalize('NFD', char))
            j = rng.randrange(len(parts))
            # 초성·중성·종성의 종류를 유지하면서 다른 자모를 선택한다.
            lo, hi = [(0x1100, 0x1112), (0x1161, 0x1175), (0x11A8, 0x11C2)][j]
            choices = [chr(c) for c in range(lo, hi + 1) if chr(c) != parts[j]]
            parts[j] = rng.choice(choices)
            chars[i] = unicodedata.normalize('NFC', ''.join(parts))
    return ''.join(chars)


# 모든 과목을 학습에 포함하고, 과목별로 서로 다른 오타 문자열을 분리한다.
def build_cases(seed=2022, per_alias=100, extra_pairs=(), synthetic_path=None):
    known = all_names()
    rng = random.Random(seed)
    records = {}
    normalized_known = {normalize(a) for a in known}
    for alias,target in sorted(known.items()):
        variants = set()
        for _ in range(per_alias*40):
            noisy = key(corrupt(alias,rng))
            if noisy and normalize(noisy) not in normalized_known:
                variants.add(noisy)
            if len(variants)>=per_alias:
                break
        for text in sorted(variants):
            records.setdefault(normalize(text),set()).add(target)
    # 렌더링 원본에서 파생된 이미지들은 모두 평가용으로 유지한다.
    rendered_keys = {normalize(r['text']) for r in extra_pairs}
    by_target = {n:[] for n in sorted(set(known.values()))}
    for text,targets in sorted(records.items()):
        if len(targets)==1 and text not in rendered_keys:
            by_target[next(iter(targets))].append(text)
    cases = {s:[] for s in ('train','validation','test')}
    for target,texts in by_target.items():
        rng.shuffle(texts)
        a,b = int(len(texts)*.7),int(len(texts)*.85)
        for split,part in [('train',texts[:a]),('validation',texts[a:b]),('test',texts[b:])]:
            cases[split].extend({'text':t,'target':target,'source':'synthetic'} for t in part)
    # 정상 과목명·별칭도 학습한다. 모든 출력 클래스가 반드시 학습 데이터에 있다.
    cases['train'].extend({'text':a,'target':n,'source':'clean'} for a,n in sorted(known.items()))
    seen = set()
    for row in extra_pairs:
        text,target = row['text'],row['target']
        if target not in by_target:
            raise ValueError(f'미등록 정답: {target}')
        token = normalize(text)
        if not token or token in normalized_known or token in seen:
            continue
        same = {r['target'] for r in extra_pairs if normalize(r['text'])==token}
        if len(same)!=1:
            continue
        seen.add(token)
        cases['test'].append({'text':text,'target':target,'source':'rendered_ocr'})
    from feedback import reviewed_pairs
    confirmed = reviewed_pairs()
    confirmed_keys = {normalize(r['text']) for r in confirmed}
    for split in cases:
        cases[split] = [r for r in cases[split] if normalize(r['text']) not in confirmed_keys]
    cases['train'].extend(confirmed)
    # 추가 가상 데이터는 학습에만 사용한다. 기존 분할과 사용자 정답을 우선한다.
    path = Path(synthetic_path) if synthetic_path is not None else Path(__file__).resolve().parent/'data/synthetic_training_pairs.jsonl'
    if path.exists():
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        grouped = {}
        for row in rows:
            if not isinstance(row.get('text'), str) or not row['text'].strip() or row.get('target') not in by_target:
                raise ValueError('가상 데이터의 입력 또는 정답 과목명을 확인하세요.')
            token = normalize(row['text'])
            if token in grouped and grouped[token]['target'] != row['target']:
                raise ValueError('동일한 가상 입력에 서로 다른 정답이 있습니다.')
            grouped[token] = row
        occupied = {normalize(r['text']) for rows in cases.values() for r in rows}
        for token, row in sorted(grouped.items()):
            if token not in occupied and token not in normalized_known and token not in rendered_keys:
                cases['train'].append(dict(text=row['text'], target=row['target'], source='synthetic_extra'))
    return cases
