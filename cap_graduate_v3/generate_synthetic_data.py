"""기존 평가 입력과 겹치지 않는 추가 가상 오타를 생성한다. 모델 학습은 별도다."""
import json
import random
from pathlib import Path
from collections import Counter
from dataset import corrupt, build_cases
from vocabulary import all_names, normalize

ROOT = Path(__file__).resolve().parent


def main():
    # 고정 난수로 재현 가능하게 생성한다. 실제 사용자 수정 기록과 구분한다.
    rng = random.Random(20261203)
    known = all_names()
    extra_file = ROOT/'data/rendered_ocr_pairs.json'
    extras = json.loads(extra_file.read_text()) if extra_file.exists() else []
    base = build_cases(extra_pairs=extras, synthetic_path=ROOT/'data/_no_extra_pairs_')
    occupied = {normalize(r['text']) for rows in base.values() for r in rows}
    occupied.update(normalize(r['text']) for r in extras)
    occupied.update(normalize(a) for a in known)
    aliases = {}
    for alias, target in known.items():
        aliases.setdefault(target, []).append(alias)
    candidates = {}
    for target, options in sorted(aliases.items()):
        for _ in range(6000):
            text = corrupt(rng.choice(options), rng)
            token = normalize(text)
            if not token or token in occupied:
                continue
            candidates.setdefault(token, {})[target] = text
    buckets = {target: [] for target in aliases}
    for token, targets in sorted(candidates.items()):
        # 여러 과목에서 같은 오타가 만들어졌다면 정답이 모호하므로 제외한다.
        if len(targets) == 1:
            target, text = next(iter(targets.items()))
            buckets[target].append(text)
    records = []
    for target, texts in sorted(buckets.items()):
        rng.shuffle(texts)
        records.extend(dict(text=t, target=target, source='synthetic_extra') for t in texts[:50])
    output = ROOT/'data/synthetic_training_pairs.jsonl'
    output.write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in records), encoding='utf-8')
    print('가상 데이터:', len(records), '과목:', len(Counter(r['target'] for r in records)))
    print(output)


if __name__ == '__main__':
    main()
