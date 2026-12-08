"""사용자가 확정한 데이터를 포함해 CNN을 재학습하고 결과를 안전하게 적용한다."""
from datetime import datetime
from contextlib import contextmanager, ExitStack
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parent
_TRAINING_LOCK = threading.Lock()
# 모델은 마지막에 교체한다. 학습 도중에는 기존 모델 파일을 사용한다.
ARTIFACTS = ('data/cnn_cases.json', 'docs/training_report.json', 'models/course_cnn.pt')


@contextmanager
def process_lock(path):
    """다른 앱 프로세스와도 학습 실행을 직렬화한다. 프로세스 종료 시 OS가 잠금을 해제한다."""
    with Path(path).open('a+b') as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('다른 앱에서 CNN 학습이 진행 중입니다.') from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def validate_artifacts(stage):
    """임시 폴더의 데이터·보고서·모델을 실제로 읽어 일관성을 확인한다."""
    import torch
    from model import CourseCNN

    stage = Path(stage)
    report = json.loads((stage / 'docs/training_report.json').read_text(encoding='utf-8'))
    cases = json.loads((stage / 'data/cnn_cases.json').read_text(encoding='utf-8'))
    checkpoint = torch.load(stage / 'models/course_cnn.pt', map_location='cpu', weights_only=True)
    if any(report['cases'][split] != len(cases[split]) for split in ('train', 'validation', 'test')):
        raise ValueError('학습 데이터 수와 보고서가 일치하지 않습니다.')
    if not cases['train'] or report['courses'] != checkpoint['courses']:
        raise ValueError('학습 데이터 또는 과목 목록이 올바르지 않습니다.')
    for field in ('threshold', 'margin'):
        value = checkpoint[field]
        if not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError('모델의 자동 보정 기준이 올바르지 않습니다.')
        if report[field] != value:
            raise ValueError('모델과 보고서의 보정 기준이 일치하지 않습니다.')
    if checkpoint['max_length'] < 1:
        raise ValueError('모델 입력 길이가 올바르지 않습니다.')
    model = CourseCNN(len(checkpoint['char_to_id']) + 2, len(checkpoint['courses']))
    model.load_state_dict(checkpoint['state_dict'])
    if any(not torch.isfinite(parameter).all() for parameter in model.parameters()):
        raise ValueError('학습된 가중치에 유효하지 않은 값이 있습니다.')
    return report


def install_artifacts(stage, root, backup):
    """이전 파일을 백업하고 파일별 원자 교체를 수행한다. 오류 시 교체분을 복원한다."""
    stage, root, backup = Path(stage), Path(root), Path(backup)
    existing = set()
    for relative in ARTIFACTS:
        target = root / relative
        if target.exists():
            destination = backup / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, destination)
            existing.add(relative)
    installed = []
    try:
        for relative in ARTIFACTS:
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            (stage / relative).replace(target)
            installed.append(relative)
    except Exception:
        for relative in reversed(installed):
            target = root / relative
            if relative in existing:
                # 백업을 남겨 두고 임시 복사본을 원자적으로 복원한다.
                restore = stage / relative
                shutil.copy2(backup / relative, restore)
                restore.replace(target)
            else:
                target.unlink(missing_ok=True)
        raise


def run_training(on_progress=None, *, root=None):
    """백그라운드 스레드에서 호출한다. 성공 시 보고서, 로그·백업 경로를 반환한다.

    on_progress는 진행 문구(str)를 받는다. Tk 위젯 대신 작업 큐에 전달해야 한다.
    학습 실패 시 예외를 발생시키며 기존 모델·데이터·보고서는 유지한다.
    """
    if not _TRAINING_LOCK.acquire(blocking=False):
        raise RuntimeError('이미 CNN 학습이 진행 중입니다.')
    root = Path(root) if root is not None else ROOT
    notify = on_progress or (lambda message: None)
    locks = ExitStack()
    try:
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        work = root / 'data'
        work.mkdir(parents=True, exist_ok=True)
        locks.enter_context(process_lock(work / '.training.lock'))
        logs = work / 'training_logs'
        logs.mkdir(exist_ok=True)
        log_path = logs / f'{stamp}.txt'
        backup = work / 'training_backups' / stamp
        with tempfile.TemporaryDirectory(prefix='.training-', dir=work) as temporary:
            stage = Path(temporary)
            command = [sys.executable, '-u', str(root / 'train_model.py'), '--output-dir', str(stage)]
            notify('CNN 재학습 중… 수정 데이터와 기존 데이터를 함께 학습합니다.')
            with log_path.open('w', encoding='utf-8') as log:
                # 학습 프로세스의 출력은 로그 파일에 남기고 주요 진행 상황만 화면에 전달한다.
                with subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                      errors='replace',
                                      env=dict(os.environ, PYTHONIOENCODING='utf-8')) as process:
                    for line in process.stdout:
                        log.write(line)
                        log.flush()
                        if line.startswith(('cases ', 'epoch ')):
                            notify(line.strip())
                    code = process.wait()
            if code != 0:
                raise RuntimeError(f'CNN 학습에 실패했습니다. 기존 모델은 유지됩니다.\n로그: {log_path}')
            notify('학습 결과를 검증하는 중…')
            report = validate_artifacts(stage)
            install_artifacts(stage, root, backup)
            return dict(report, log_path=str(log_path), backup_path=str(backup))
    finally:
        try:
            locks.close()
        finally:
            _TRAINING_LOCK.release()
