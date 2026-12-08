"""문자 번호 시퀀스를 입력받아 표준 과목을 분류하는 CNN."""
import torch
from torch import nn

class CourseCNN(nn.Module):
    def __init__(self, vocabulary_size, course_count):
        super().__init__()
        # 문자 표현과 문자 주변 패턴을 모두 데이터에서 학습한다.
        self.embedding = nn.Embedding(vocabulary_size,32,padding_idx=0)
        self.conv1 = nn.Conv1d(32,64,3,padding=1)
        self.conv2 = nn.Conv1d(64,64,5,padding=2)
        self.dropout = nn.Dropout(0.15)
        self.classifier = nn.Linear(64,course_count)

    def forward(self,x):
        """x: [배치, 문자 길이] 정수 텐서 → [배치, 과목 수] 로짓."""
        valid = x.ne(0).unsqueeze(1)
        vectors = self.embedding(x).transpose(1,2)
        patterns = torch.relu(self.conv1(vectors))*valid
        patterns = torch.relu(self.conv2(patterns))
        patterns = patterns.masked_fill(~valid,float('-inf'))
        pooled = patterns.amax(dim=2)
        pooled = torch.where(valid.any(dim=2),pooled,torch.zeros_like(pooled))
        return self.classifier(self.dropout(pooled))
