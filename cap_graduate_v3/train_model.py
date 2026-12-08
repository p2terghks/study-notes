"""정상·오타 문자열을 입력받는 문자 CNN을 학습하고 검증·평가한다."""
import argparse
import json
from pathlib import Path
import torch
from torch import nn
from dataset import build_cases
from vocabulary import all_names, make_vocabulary, encode, normalize
from model import CourseCNN
from matcher import select_candidate
ROOT=Path(__file__).resolve().parent

# 이름을 문자 번호 텐서, 정답을 과목 번호 텐서로 바꾼다.
def tensors(rows,vocab,length,courses):
    ids={n:i for i,n in enumerate(courses)}
    return (torch.tensor([encode(r['text'],vocab,length) for r in rows],dtype=torch.long),
            torch.tensor([ids[r['target']] for r in rows],dtype=torch.long))

# 후보 문자열과 비교하지 않는다. 한 번의 순전파로 전체 과목 점수를 출력한다.
def rankings(model,x,courses):
    result=[]
    with torch.inference_mode():
        for batch in x.split(256):
            for scores in torch.softmax(model(batch),dim=1).tolist():
                result.append(sorted(zip(courses,scores),key=lambda item:(-item[1],item[0])))
    return result

def evaluate(cases, rankings, threshold, margin):
    result = dict(total=len(cases), correct=0, wrong=0, review=0)
    for row, ranked in zip(cases, rankings):
        name = select_candidate(ranked, row['text'], threshold, margin)
        status = 'correct' if name == row['target'] else 'review' if name == row['text'] else 'wrong'
        result[status] += 1
    return result

# 검증 결과만으로 오보정 비용을 반영한 기준을 선택한다. 평가 세트는 관여하지 않는다.
def calibrate(cases, rankings):
    candidates = []
    for threshold in (0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 0.98):
        for margin in (0.02, 0.04, 0.08, 0.12, 0.2, 0.3):
            metrics = evaluate(cases, rankings, threshold, margin)
            utility = metrics['correct'] - 5 * metrics['wrong']
            candidates.append((utility, -metrics['wrong'], threshold, margin, metrics))
    return max(candidates, key=lambda item:item[:4])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--seed',type=int,default=2022)
    parser.add_argument('--variants',type=int,default=100)
    parser.add_argument('--epochs',type=int,default=70)
    parser.add_argument('--ocr-pairs',type=Path,default=ROOT/'data/rendered_ocr_pairs.json')
    parser.add_argument('--output-dir',type=Path,default=ROOT,
                        help='모델·학습 데이터·보고서를 저장할 폴더 (기본: 프로젝트 폴더)')
    args=parser.parse_args()
    if args.variants<10 or args.epochs<1:
        parser.error('variants는 10 이상, epochs는 1 이상이어야 합니다.')
    torch.manual_seed(args.seed)
    torch.set_num_threads(2)
    extras=json.loads(args.ocr_pairs.read_text(encoding='utf-8')) if args.ocr_pairs.exists() else []
    cases=build_cases(args.seed,args.variants,extras)
    courses=sorted(set(all_names().values()))
    vocab=make_vocabulary([r['text'] for r in cases['train']])
    length=max(len(normalize(r['text'])) for r in cases['train'])+8
    data={split:tensors(rows,vocab,length,courses) for split,rows in cases.items()}
    model=CourseCNN(len(vocab)+2,len(courses))
    optimizer=torch.optim.Adam(model.parameters(),lr=.002,weight_decay=.0001)
    x,y=data['train']
    counts=torch.bincount(y,minlength=len(courses)).float()
    criterion=nn.CrossEntropyLoss(weight=counts.sum()/(len(courses)*counts))
    best_loss=float('inf'); best_state=None; best_epoch=0
    print('cases', {s:len(v) for s,v in cases.items()},'classes',len(courses),'characters',len(vocab),flush=True)
    for epoch in range(args.epochs):
        model.train()
        for batch in torch.randperm(len(y)).split(128):
            optimizer.zero_grad()
            loss=criterion(model(x[batch]),y[batch])
            loss.backward()
            optimizer.step()
        model.eval()
        vx,vy=data['validation']
        with torch.inference_mode():
            val_loss=sum(nn.functional.cross_entropy(model(bx),by,reduction='sum').item()
                         for bx,by in zip(vx.split(256),vy.split(256)))/len(vy)
        if val_loss<best_loss:
            best_loss=val_loss;best_epoch=epoch+1
            best_state={k:v.detach().clone() for k,v in model.state_dict().items()}
        if (epoch+1)%10==0:
            print('epoch',epoch+1,'validation loss',round(val_loss,4),flush=True)
    model.load_state_dict(best_state);model.eval()
    vranks=rankings(model,data['validation'][0],courses)
    _,_,threshold,margin,val_metrics=calibrate(cases['validation'],vranks)
    tranks=rankings(model,data['test'][0],courses)
    test_metrics=evaluate(cases['test'],tranks,threshold,margin)
    source_metrics={}
    for source in ('synthetic','rendered_ocr'):
        subset=[(r,k) for r,k in zip(cases['test'],tranks) if r['source']==source]
        source_metrics[source]=evaluate([r for r,k in subset],[k for r,k in subset],threshold,margin)
    from feedback import course_id
    metadata={'course_ids':[course_id(n) for n in courses], 'char_to_id':vocab,'courses':courses,'max_length':length,
              'threshold':threshold,'margin':margin,'seed':args.seed,'best_epoch':best_epoch,
              'architecture':'CharacterCNN: Embedding32-Conv64(k3)-Conv64(k5)-MaxPool-Linear',
              'normalization':'NFKD after whitespace removal and casefold'}
    # 앱 재학습에서는 임시 폴더에 먼저 저장하고 검증한 뒤 기존 모델과 교체한다.
    output_dir=args.output_dir.resolve()
    for folder in ('models','data','docs'):
        (output_dir/folder).mkdir(parents=True,exist_ok=True)
    torch.save(dict(metadata,state_dict=best_state),output_dir/'models/course_cnn.pt')
    report={k:v for k,v in metadata.items() if k!='char_to_id'}
    report.update(validation_loss=best_loss,epochs=args.epochs,variants_per_alias=args.variants,
                  vocabulary_size=len(vocab)+2,parameter_count=sum(p.numel() for p in model.parameters()),
                  cases={s:len(v) for s,v in cases.items()},validation=val_metrics,test=test_metrics,
                  test_by_source=source_metrics,
                  source_counts={s:{kind:sum(r['source']==kind for r in rows) for kind in ('clean','synthetic','synthetic_extra','rendered_ocr','user_confirmed')}
                                 for s,rows in cases.items()},
                  note='모든 과목을 학습에 포함. 정규화 후 동일 입력은 split 간 분리. 렌더링 OCR 오류는 평가 전용. 실제 사진 정확도가 아님.')
    (output_dir/'data/cnn_cases.json').write_text(json.dumps(cases,ensure_ascii=False,indent=2),encoding='utf-8')
    (output_dir/'docs/training_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='courses'},ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()
