"""사진 → 목록 확인 → 사용자 수정 → CNN 재학습 → 졸업요건 점검 화면."""
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

from matcher import load_model
from review import inspect_line, graduation_rows
from rules import report, key, TARGET
from vocabulary import names


# 기존 호출 코드에서도 목록에 없는 이름을 임의로 자동 보정하지 않는다.
def review_row(line, track):
    item = inspect_line(line, track)
    if item is None:
        return None
    if not item.name:
        return f'{item.raw} |  | 목록에 없음'
    return ' | '.join(item.course_row())


class GraduateApp:
    # OCR 원문과 확정 과목명을 다른 열에 보관하여 수정 전후를 함께 보여준다.
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.items = {}
        self.serial = 0
        self.busy = False
        root.title('cap_graduate v3 · 과목명 확인 및 CNN 학습')
        root.geometry('1120x780')
        root.protocol('WM_DELETE_WINDOW', self.close)

        bar = ttk.Frame(root, padding=10)
        bar.pack(fill='x')
        ttk.Label(bar, text='입학년도 2022   전공').pack(side='left')
        self.track = ttk.Combobox(bar, values=['정보', '멀콘', '인공'], state='readonly', width=7)
        self.track.current(0)
        self.track.pack(side='left', padx=8)
        self.track.bind('<<ComboboxSelected>>', self.change_track)
        self.controls = []
        for label, callback in [
            ('사진 선택', self.load),
            ('선택 과목 수정·학습', self.correct_selected),
            ('미등록 과목 수정·학습', self.correct_missing),
            ('목록 외 학점 입력', self.manual_entry),
            ('제외', self.remove_selected),
            ('저장된 수정 재학습', self.start_training),
        ]:
            button = ttk.Button(bar, text=label, command=callback)
            button.pack(side='left', padx=3)
            self.controls.append(button)
        ttk.Label(root, text='목록에 없는 원문은 자동 확정하지 않습니다. CNN 후보를 참고해 정답을 선택하세요. '
                  'F·수강 중 과목과 불필요한 행은 제외하세요.').pack(anchor='w', padx=10)
        frame = ttk.Frame(root)
        frame.pack(fill='both', expand=True, padx=10, pady=5)
        columns = ('raw', 'name', 'credit', 'category', 'status', 'suggestion')
        self.table = ttk.Treeview(frame, columns=columns, show='headings', height=10)
        for column, title, width in zip(columns,
                ('OCR 원문', '확정 과목명', '학점', '영역', '확인 상태', 'CNN 후보 (미확정)'),
                (220, 220, 45, 100, 180, 200)):
            self.table.heading(column, text=title)
            self.table.column(column, width=width, minwidth=40)
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.table.yview)
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=self.table.xview)
        self.table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        self.table.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.table.tag_configure('missing', foreground='#d97706')
        self.table.bind('<Double-1>', lambda event: self.correct_selected())
        self.status = tk.StringVar(value='사진을 선택하세요.')
        ttk.Label(root, textvariable=self.status, wraplength=1080).pack(anchor='w', padx=10)
        compare = ttk.Button(root, text='확정한 과목으로 졸업요건 비교', command=self.calculate)
        compare.pack(pady=6)
        self.controls.append(compare)
        self.output = ScrolledText(root, height=11, wrap='word', state='disabled')
        self.output.pack(fill='both', expand=True, padx=10)
        ttk.Label(root, text='실제 CNN 학습 진행 · 사용자 확정 기록 조회와 가중치 학습은 별도입니다.').pack(anchor='w', padx=10)
        self.log = ScrolledText(root, height=5, state='disabled', wrap='word')
        self.log.pack(fill='x', padx=10, pady=6)
        root.after(150, self.poll)

    # GUI를 만지는 작업은 주 스레드에서만 수행한다.
    def set_busy(self, busy):
        self.busy = busy
        for button in self.controls:
            button.configure(state='disabled' if busy else 'normal')
        self.track.configure(state='disabled' if busy else 'readonly')

    def append_log(self, text):
        self.log.configure(state='normal')
        self.log.insert('end', text + '\n')
        self.log.see('end')
        self.log.configure(state='disabled')

    def invalidate_report(self):
        self.output.configure(state='normal')
        self.output.delete('1.0', 'end')
        self.output.configure(state='disabled')

    # 과목명이 확정됐을 때만 학점과 영역을 표시한다.
    def show_item(self, iid, item):
        row = item.course_row() if item.name else ['', '', '']
        values = (item.raw, item.name, row[1], row[2], item.status, item.suggestion)
        options = dict(values=values, tags=() if item.name else ('missing',))
        if self.table.exists(iid):
            self.table.item(iid, **options)
        else:
            self.table.insert('', 'end', iid=iid, **options)

    def add_items(self, items):
        for item in items:
            self.serial += 1
            iid = str(self.serial)
            self.items[iid] = item
            self.show_item(iid, item)
        self.invalidate_report()

    # 전공 변경 시 원문을 새 전공의 목록과 다시 대조한다.
    def change_track(self, event=None):
        for iid, old in list(self.items.items()):
            if old.manual_category:
                old.track = self.track.get()
                continue
            item = inspect_line({'과목명': old.raw}, self.track.get())
            if item.track == old.track and not item.name:
                item.suggestion = old.suggestion
            self.items[iid] = item
            self.show_item(iid, item)
        self.invalidate_report()
        self.status.set('선택한 전공의 목록으로 다시 확인했습니다.')

    # 목록에 없는 핵심교양 등도 학점을 직접 확인해 계산할 수 있다. 과목명 모델에는 넣지 않는다.
    def manual_entry(self):
        if self.busy:
            return
        selected = self.table.selection()
        if len(selected) != 1:
            messagebox.showinfo('과목 선택', '직접 확인할 OCR 행 하나를 선택하세요.', parent=self.root)
            return
        iid = selected[0]
        item = self.items[iid]
        dialog = tk.Toplevel(self.root)
        dialog.title('목록 외 과목 직접 확인 — CNN 학습 제외')
        dialog.transient(self.root)
        fields = []
        for label, initial in [('과목명', item.name or item.raw), ('학점', item.manual_credit)]:
            ttk.Label(dialog, text=label).pack(anchor='w', padx=12)
            entry = ttk.Entry(dialog, width=45)
            entry.insert(0, initial)
            entry.pack(padx=12, pady=6)
            fields.append(entry)
        ttk.Label(dialog, text='이수 영역').pack(anchor='w', padx=12)
        category = ttk.Combobox(dialog, values=list(TARGET), state='readonly', width=42)
        category.set(item.manual_category or '핵심교양')
        category.pack(padx=12, pady=6)
        ttk.Label(dialog, text='이 값은 이번 졸업요건 계산에만 사용합니다.\n새 과목을 CNN에 학습하려면 교육과정 목록에 먼저 등록해야 합니다.').pack(padx=12, pady=6)

        def accept():
            try:
                item.set_manual(fields[0].get(), fields[1].get().strip(), category.get())
            except ValueError as exc:
                messagebox.showerror('입력 확인', str(exc), parent=dialog)
                return
            self.show_item(iid, item)
            self.invalidate_report()
            dialog.destroy()

        ttk.Button(dialog, text='직접 확인한 학점 적용', command=accept).pack(pady=10)
        dialog.grab_set()
        self.root.wait_window(dialog)

    # 사진 인식과 CNN 후보 계산은 작업 스레드에서 실행해 창이 멈추지 않게 한다.
    def load(self):
        if self.busy:
            return
        files = filedialog.askopenfilenames(parent=self.root,
            filetypes=[('성적표 사진', '*.png *.jpg *.jpeg *.webp'), ('모든 파일', '*')])
        if not files:
            return
        track = self.track.get()
        self.set_busy(True)
        self.status.set('사진을 읽고 과목 목록과 비교하는 중…')

        def worker():
            try:
                from ocr import recognize
                for path in files:
                    lines, _ = recognize(Path(path).read_bytes())
                    items = [item for line in lines if (item := inspect_line(line, track, suggest=True))]
                    if not items:
                        raise ValueError('과목명을 찾지 못했습니다: ' + Path(path).name)
                    self.events.put(('rows', items))
                self.events.put(('ocr_done', None))
            except Exception as exc:
                self.events.put(('error', ('사진 읽기', str(exc))))
        threading.Thread(target=worker, daemon=True).start()

    # 공식 과목 목록을 검색하고 선택한다. 후보가 보여도 저장 버튼을 눌러야 확정된다.
    def ask_correction(self, item):
        dialog = tk.Toplevel(self.root)
        dialog.title('목록에 없는 과목명 수정' if not item.name else '사용자 정답 확인')
        dialog.geometry('640x390')
        dialog.transient(self.root)
        result = []
        ttk.Label(dialog, text=f'OCR 원문: {item.raw}\n상태: {item.status}\nCNN 후보: {item.suggestion or "없음"}',
                  wraplength=600).pack(anchor='w', padx=14, pady=12)
        ttk.Label(dialog, text='정확한 과목명을 검색한 뒤 목록에서 선택하세요.').pack(anchor='w', padx=14)
        query = tk.StringVar()
        entry = ttk.Entry(dialog, textvariable=query)
        entry.pack(fill='x', padx=14, pady=5)
        listing = tk.Listbox(dialog, height=7, exportselection=False)
        listing.pack(fill='both', expand=True, padx=14)
        available = sorted(set(names(item.track).values()))
        shown = []

        def search(*unused):
            shown[:] = [name for name in available if key(query.get()) in key(name)]
            listing.delete(0, 'end')
            for name in shown:
                listing.insert('end', name)
            candidate = item.name or item.suggestion
            if candidate in shown:
                idx = shown.index(candidate)
                listing.selection_set(idx)
                listing.see(idx)

        def accept():
            selected = listing.curselection()
            if not selected:
                messagebox.showinfo('과목 선택', '공식 과목을 목록에서 선택하세요.', parent=dialog)
                return
            result.append(shown[selected[0]])
            dialog.destroy()

        query.trace_add('write', search)
        search()
        actions = ttk.Frame(dialog, padding=10)
        actions.pack(fill='x')
        ttk.Button(actions, text='이 정답으로 확정', command=accept).pack(side='right')
        ttk.Button(actions, text='건너뛰기', command=dialog.destroy).pack(side='right', padx=8)
        dialog.grab_set()
        entry.focus_set()
        self.root.wait_window(dialog)
        return result[0] if result else None

    def correct_selected(self):
        self.correct(list(self.table.selection()))

    def correct_missing(self):
        self.correct([iid for iid, item in self.items.items() if not item.name])

    # 수정 기록과 화면을 함께 바꾸고, 이번에 확정한 데이터가 있으면 실제 재학습을 시작한다.
    def correct(self, ids):
        if self.busy:
            return
        if not ids:
            messagebox.showinfo('과목 선택', '수정할 행을 선택하세요.', parent=self.root)
            return
        saved = 0
        for iid in ids:
            item = self.items[iid]
            target = self.ask_correction(item)
            if target is None:
                continue
            try:
                item.confirm(target)
            except (ValueError, OSError) as exc:
                messagebox.showerror('수정 확인', str(exc), parent=self.root)
                continue
            saved += 1
            self.show_item(iid, item)
        if saved:
            # 같은 오타가 여러 장에서 나왔어도 마지막 확정값을 모든 해당 행에 반영한다.
            self.change_track()
            self.append_log(f'사용자 확정 {saved}건 저장. 동일 입력은 확정 기록으로 처리하고 CNN도 재학습합니다.')
            self.start_training()

    # 학습은 별도 프로세스를 작업 스레드가 관리한다. 실패해도 수정 기록과 기존 모델을 보존한다.
    def start_training(self):
        if self.busy:
            return
        from feedback import reviewed_pairs
        try:
            records = reviewed_pairs()
        except (ValueError, OSError) as exc:
            messagebox.showerror('수정 기록', str(exc), parent=self.root)
            return
        if not records:
            messagebox.showinfo('학습 데이터', '먼저 목록에 없는 과목명을 수정해 정답을 확정하세요.', parent=self.root)
            return
        self.set_busy(True)
        self.status.set(f'사용자 정답 {len(records)}건을 포함해 CNN 재학습 중…')

        def worker():
            try:
                from training import run_training
                result = run_training(lambda text: self.events.put(('progress', text)))
                self.events.put(('trained', result))
            except Exception as exc:
                self.events.put(('error', ('CNN 학습', str(exc))))
        threading.Thread(target=worker, daemon=True).start()

    # 큐의 사건 종류별로 화면을 갱신한다. 모델은 성공했을 때만 새로 불러온다.
    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'rows':
                    self.add_items(value)
                elif kind == 'progress':
                    self.append_log(value)
                    self.status.set('CNN 학습 중: ' + value[:180])
                elif kind == 'ocr_done':
                    self.set_busy(False)
                    missing = sum(not item.name for item in self.items.values())
                    self.status.set(f'목록에 없는 과목 {missing}건. 수정하거나 제외한 뒤 졸업요건을 확인하세요.')
                elif kind == 'trained':
                    load_model.cache_clear()
                    self.set_busy(False)
                    self.status.set(f'CNN 학습 완료 · 최적 {value["best_epoch"]}회차 · 새 모델이 적용됩니다.')
                    self.append_log('학습 완료. 다음 CNN 후보 계산부터 새 가중치를 사용합니다.')
                elif kind == 'error':
                    self.set_busy(False)
                    self.status.set(value[0] + ' 실패. 저장된 수정 기록은 유지됩니다.')
                    self.append_log(value[0] + ': ' + value[1])
                    messagebox.showerror(value[0], value[1], parent=self.root)
        except queue.Empty:
            pass
        self.root.after(150, self.poll)

    def remove_selected(self):
        if self.busy:
            return
        for iid in self.table.selection():
            self.table.delete(iid)
            del self.items[iid]
        self.invalidate_report()

    def calculate(self):
        if self.busy:
            return
        try:
            result = report(graduation_rows(list(self.items.values())), self.track.get())
        except ValueError as exc:
            messagebox.showinfo('과목 확인', str(exc), parent=self.root)
            return
        self.output.configure(state='normal')
        self.output.delete('1.0', 'end')
        self.output.insert('1.0', result)
        self.output.configure(state='disabled')

    def close(self):
        if self.busy:
            messagebox.showinfo('작업 중', '사진 인식 또는 학습이 끝난 뒤 창을 닫아주세요.', parent=self.root)
            return
        self.root.destroy()


# 직접 실행할 때만 창을 생성한다.
def main():
    root = tk.Tk()
    GraduateApp(root)
    root.mainloop()


if __name__ == '__main__':
    main()
