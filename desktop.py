"""原生 Qt Widgets 工作台。后台运行引擎，主线程只更新界面。"""
import json,sys
from pathlib import Path
from PySide6.QtCore import Qt,QThread,Signal,QTimer,QUrl
from PySide6.QtGui import QDesktopServices,QColor
from PySide6.QtWidgets import (QApplication,QWidget,QLabel,QPushButton,QHBoxLayout,
 QVBoxLayout,QPlainTextEdit,QComboBox,QLineEdit,QCheckBox,QMessageBox,QFileDialog,
 QProgressBar,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QSplitter,
 QTabWidget,QScrollArea)
import batch,chain,jobs,rubric
from PySide6.QtWidgets import QTextBrowser
from settings import OUTPUT_DIR,MODEL
from output_manager import read_meta

STYLE="""
QWidget{font:14px "Microsoft YaHei UI","Noto Sans CJK SC";color:#213a50}
QWidget#root,QScrollArea{background:#e9eff6;border:0}
QWidget#panel{background:white;border-radius:12px}
QWidget#head{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #10233f,stop:1 #10585f);border-radius:12px}
#brand{color:white;font-size:21px;font-weight:bold}
#badge{color:#7ae6cc;font-weight:bold}
#heading{font-size:17px;font-weight:bold;color:#122e49}
#muted{font-size:13px;color:#566e85}
QPushButton,QComboBox,QLineEdit{border:1px solid #cfdde8;background:white;border-radius:6px;padding:7px 10px}
QPushButton:hover{background:#e0f5f2;border-color:#05988b}
QPushButton:disabled{background:#eef2f5;color:#8191a0}
QPushButton#primary{background:#087f77;color:white;font-weight:bold;border:0;padding:11px}
QPushButton#primary:hover{background:#05675f}
QPlainTextEdit,QTableWidget{border:1px solid #d8e3ec;border-radius:6px;background:white;selection-background-color:#d5f2ed;selection-color:#0f4a48;padding:4px}
QHeaderView::section{background:#f0f5fa;color:#577188;padding:7px;border:none}
QProgressBar{background:#dce7ef;border:none;border-radius:4px;max-height:8px}
QProgressBar::chunk{background:#0caa93;border-radius:4px}
QLabel#kpi{background:#edf4fb;color:#1a4668;font-size:14px;font-weight:bold;border-radius:8px;padding:10px 4px}
QTextBrowser{border:none;background:#ffffff;padding:3px}
QTableWidget{alternate-background-color:#f5f8fc;selection-background-color:#ccefe8}
QTabWidget::pane{border:0} QTabBar::tab{padding:9px 15px;color:#61758a}
QTabBar::tab:selected{color:#007b72;border-bottom:2px solid #007b72}
"""
def label(text,name='muted'):
    w=QLabel(text)
    w.setObjectName(name)
    w.setTextFormat(Qt.TextFormat.PlainText)
    return w

def btn(text,fn,primary=False):
    w=QPushButton(text)
    if primary:w.setObjectName('primary')
    w.clicked.connect(fn)
    return w

def row(layout,*widgets):
    line=QHBoxLayout()
    layout.addLayout(line)
    for w in widgets:
        if w is None:line.addStretch()
        else:line.addWidget(w)

def panel(layout,name='panel',horizontal=False):
    w=QWidget()
    w.setObjectName(name)
    layout.addWidget(w)
    box=(QHBoxLayout if horizontal else QVBoxLayout)(w)
    box.setContentsMargins(18,15,18,15)
    box.setSpacing(10)
    return box

class Worker(QThread):
    created=Signal(object)
    def __init__(self,args):
        super().__init__()
        self.args=args
        self.error=''
        self.result=None
    def run(self):
        try:
            self.result=jobs.probe() if self.args is None else jobs.run(*self.args,self.created.emit)
        except Exception as exc:
            if type(exc).__module__.startswith('openai'):
                self.error=chain.api_detail(exc)
            else:
                self.error=str(exc).replace(chain.API_KEY or '***','***')

class Desk(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName('root')
        self.setWindowTitle('Financial Agent  ·  金融计量工作台')
        self.resize(1260,864)
        self.setMinimumSize(940,620)
        self.files=[]
        self.folder=None
        self.worker=None
        outer=QVBoxLayout(self)
        outer.setContentsMargins(16,16,16,15)
        outer.setSpacing(14)
        header=panel(outer,'head',True)
        header.addWidget(label('Financial Agent    /    金融计量工作台','brand'))
        header.addStretch()
        header.addWidget(label('V12    /    逐点评分     /     '+MODEL.upper(),'badge'))
        body=QHBoxLayout()
        body.setSpacing(14)
        outer.addLayout(body,1)
        self.scroll=QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFixedWidth(350)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sidebar=QVBoxLayout()
        body.addLayout(sidebar)
        sidebar.addWidget(self.scroll)
        left=QWidget()
        left.setObjectName('panel')
        self.scroll.setWidget(left)
        form=QVBoxLayout(left)
        form.setContentsMargins(16,15,16,15)
        form.setSpacing(10)
        self.key=QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText('已读取环境变量' if chain.API_KEY else '输入智谱 API Key（仅本次）')
        self.key.setToolTip(chain.BASE_URL)
        row(form,label('模型连接','heading'),None,btn('测试连接',lambda:self.start(True)))
        form.addWidget(self.key)
        self.history=QComboBox()
        self.history.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.history.setMinimumContentsLength(10)
        row(form,label('任务来源','heading'),None,btn('刷新历史',self.refresh))
        form.addWidget(self.history)
        self.redo=QCheckBox('重做未满分及未评分题')
        form.addWidget(self.redo)
        self.importq=btn('导入题库',self.pick_question)
        row(form,label('01   题目','heading'),None,self.importq)
        self.question=QPlainTextEdit()
        self.question.setPlaceholderText('输入单题，或导入 MD / TXT 题库。\n批量题目用 ### Q01 等标题分隔。')
        self.question.setMinimumHeight(96)
        form.addWidget(self.question,1)
        self.pickfiles=btn('添加文件',lambda:self.add(False))
        self.pickdir=btn('添加目录',lambda:self.add(True))
        self.clear=btn('清空',self.reset_files)
        form.addWidget(label('02   数据','heading'))
        row(form,self.pickfiles,self.pickdir,self.clear)
        self.fileinfo=label('未选择数据')
        self.fileinfo.setWordWrap(True)
        form.addWidget(self.fileinfo)
        self.ref=QLineEdit()
        self.ref.setReadOnly(True)
        self.ref.setPlaceholderText('留空时只解题')
        self.ref.setClearButtonEnabled(False)
        form.addWidget(label('03   参考答案','heading'))
        row(form,self.ref,btn('选择',self.pick_ref),btn('移除',self.ref.clear))
        note=label('仅运行可信材料。程序会在本机执行生成的 Python 脚本。')
        note.setWordWrap(True)
        form.addWidget(note)
        self.go=btn('开始解题',lambda:self.start(False),True)
        sidebar.addWidget(self.go)
        right=panel(body)
        self.state=label('等待任务','heading')
        self.openbtn=btn('打开结果目录',self.open_dir)
        row(right,self.state,None,self.openbtn)
        self.progress=QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        right.addWidget(self.progress)
        self.kpis=[label('','kpi') for _ in range(4)]
        for w in self.kpis:w.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row(right,*self.kpis)
        self.search=QLineEdit()
        self.search.setPlaceholderText('搜索题号或关键词')
        self.search.setClearButtonEnabled(True)
        self.filter=QComboBox()
        self.filter.addItems(['全部题目','未满分','满分','执行失败','未评分'])
        row(right,self.search,self.filter)
        self.filter.currentIndexChanged.connect(self.apply_filter)
        self.search.textChanged.connect(self.apply_filter)
        splitter=QSplitter(Qt.Orientation.Vertical)
        right.addWidget(splitter,1)
        self.table=QTableWidget(0,4)
        self.table.setHorizontalHeaderLabels(['题号','题目','状态','得分'])
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        for i,width in [(0,70),(2,92),(3,74)]:self.table.setColumnWidth(i,width)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setToolTip('双击题目打开评分理由与逐点依据')
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.itemSelectionChanged.connect(self.detail)
        splitter.addWidget(self.table)
        tabs=self.tabs=QTabWidget()
        self.table.cellDoubleClicked.connect(lambda *_:tabs.setCurrentIndex(1))
        splitter.addWidget(tabs)
        self.views=[]
        for title in ['作答','评分理由','指标','脚本','运行日志']:
            view=QTextBrowser() if title=='评分理由' else QPlainTextEdit()
            view.setReadOnly(True)
            tabs.addTab(view,title)
            self.views.append(view)
        splitter.setSizes([245,345])
        self.path=label(str(OUTPUT_DIR))
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.path.setMinimumWidth(0)
        from PySide6.QtWidgets import QSizePolicy
        self.path.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        self.path.setMaximumHeight(25)
        right.addWidget(self.path)
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.history.currentIndexChanged.connect(self.source)
        self.refresh()

    def refresh(self,selected=None):
        h=self.history
        h.blockSignals(True)
        h.clear()
        h.addItem('新建任务')
        try:
            for d in sorted(OUTPUT_DIR.glob('*'),reverse=True):
                if (d/'batch_meta.json').is_file() and (d/'meta.json').exists():
                    h.addItem(d.name,d)
            h.setCurrentIndex(next((i for i in range(h.count()) if h.itemData(i)==selected),0))
        finally:
            h.blockSignals(False)
        self.source()

    def source(self):
        old=self.history.currentData()
        self.history.setToolTip(str(old or ''))
        for widget in [self.question,self.importq,self.pickfiles,self.pickdir,self.clear]:
            widget.setEnabled(not old)
        self.redo.setVisible(bool(old))
        self.redo.setToolTip('旧版成绩会按新规则重新评分。勾选此项还将重新解答未满分和未评分题。')
        self.redo.setChecked(False)
        if not getattr(self,"keep_ref",False):self.ref.clear()
        if not hasattr(self,'draft'):self.draft=''
        if not getattr(self,'previous',None):self.draft=self.question.toPlainText()
        self.previous=old
        try:
            self.question.setPlainText(read_meta(old)['question'] if old else self.draft)
        except Exception:
            self.question.setPlainText('无法读取历史题目')
        self.go.setText('续跑到新目录' if old else '开始解题')
        self.showfiles()
        self.choose(old)

    def choose(self,path):
        self.folder=path
        self.items=[]
        self.table.setRowCount(0)
        self.path.setText(str(path or OUTPUT_DIR))
        self.path.setToolTip(self.path.text())
        self.state.setText('读取任务' if path else '等待任务')
        self.progress.setValue(0)
        self.search.clear()
        self.filter.setCurrentIndex(0)
        self.bodies={}
        if path:
            try:self.bodies={q['qid']:q['body'] for q in batch.parse_questions(read_meta(path)['question'])[1]}
            except (OSError,ValueError,KeyError):pass
        for w,title in zip(self.kpis,['已评','满分','失败','整卷得分率']):w.setText(title+'  —')
        for v in self.views:v.clear()
        self.views[0].setPlainText('从左侧导入题目、数据和参考答案。\n\n选择历史批次，可在此查看逐题作答与评分依据。')
        self.stamp=None
        self.poll()

    def pick_question(self):
        file=QFileDialog.getOpenFileName(self,'导入题目','','题目 (*.md *.txt *.markdown)')[0]
        if file:
            try:self.question.setPlainText(jobs.load(file))
            except Exception as exc:QMessageBox.warning(self,'读取失败',str(exc))
    def pick_ref(self):
        file=QFileDialog.getOpenFileName(self,'导入参考答案','','参考答案 (*.md *.txt *.markdown)')[0]
        if file:
            self.ref.setText(file)
            self.ref.setCursorPosition(len(file))
    def reset_files(self):
        self.files=[]
        self.showfiles()
    def showfiles(self):
        names=[str(f) for f in self.files]
        self.fileinfo.setText('沿用历史数据' if self.history.currentData() else
                              (f'已选 {len(names)} 项 · '+self.files[0].name[:20] if names else '未选择数据'))
        self.fileinfo.setToolTip('\n'.join(names))
    def add(self,folder):
        paths=[QFileDialog.getExistingDirectory(self,'选择数据目录')] if folder else QFileDialog.getOpenFileNames(self,'选择数据文件')[0]
        self.files=list(dict.fromkeys(self.files+[Path(p) for p in paths if p]))
        self.showfiles()

    def start(self,probe):
        if self.worker:return
        if self.key.text().strip():
            chain.API_KEY=self.key.text().strip()
            self.key.clear()
            self.key.setPlaceholderText('已设置本次密钥')
        if not chain.API_KEY:
            QMessageBox.warning(self,'缺少密钥','请填写智谱 API Key 或设置 ZHIPU_API_KEY')
            return
        old=self.history.currentData()
        args=None if probe else (self.question.toPlainText().strip(),self.files.copy(),
                                 Path(self.ref.text()) if self.ref.text() else None,old,self.redo.isChecked())
        self.scroll.setEnabled(False)
        self.go.setEnabled(False)
        self.state.setText('正在测试连接…' if probe else '准备任务…')
        self.worker=Worker(args)
        self.worker.created.connect(self.choose)
        self.worker.finished.connect(self.finish)
        if not probe:self.timer.start(600)
        self.worker.start()

    def finish(self):
        w=self.worker
        self.worker=None
        self.scroll.setEnabled(True)
        self.go.setEnabled(True)
        self.timer.stop()
        w.deleteLater()
        if w.error:
            self.state.setText('操作失败')
            QMessageBox.warning(self,'请检查任务',w.error[:1100])
        elif w.args is None:
            self.state.setText('连接成功 · '+str(w.result)[:36])
        else:
            self.keep_ref=True
            self.refresh(w.result)
            self.keep_ref=False

    def poll(self):
        if not self.folder:return
        try:
            stamp=(self.folder/'batch_meta.json').stat().st_mtime_ns
            if stamp==self.stamp:return
            d=batch.read_batch_meta(self.folder)
        except (OSError,ValueError):return
        self.stamp=stamp
        self.items=d['items']
        n=len(self.items)
        scores=[i['score'] for i in self.items if i.get('score') is not None]
        self.progress.setValue(int(100*d.get('done',0)/max(1,n)))
        status=('已暂停' if d.get('paused') else '运行完成') if d.get('finished') else '处理中 · '+d.get('current','')
        self.state.setText(status+'    '+str(d.get('done',0))+' / '+str(n))
        self.state.setToolTip(d.get('paused') or '')
        kpis=[f'已评   {len(scores)}/{n}',f'满分   {scores.count(10)}',f'失败   {sum(x["status"]=="error" for x in self.items)}',
              f'{sum(scores)}/{10*n}   {sum(scores)*10/n:.1f}%' if scores else '得分率  —']
        for w,t in zip(self.kpis,kpis):w.setText(t)
        self.kpis[3].setStyleSheet("background:#d7f3eb;color:#00675d")
        self.kpis[2].setStyleSheet("background:#fff1e3;color:#985318" if any(x['status']=='error' for x in self.items) else "")
        self.table.setRowCount(n)
        for r,it in enumerate(self.items):
            score=it.get('score')
            status={'done':'已作答','error':'失败','pending':'待运行','running':'运行中'}.get(it['status'],it['status'])
            for c,s in enumerate([it['qid'],it['title'],'已评分' if score!=None else status,str(score) if score!=None else '—']):
                cell=QTableWidgetItem(s)
                cell.setToolTip(s)
                if c==3 and score!=None:cell.setForeground(QColor('#087f77' if score>=7 else '#bd552f'))
                self.table.setItem(r,c,cell)
        self.apply_filter()
        self.detail()
        if d.get('paused'):self.views[0].setPlainText('暂停原因　'+d['paused']+'\n\n'+self.views[0].toPlainText())

    def apply_filter(self,*_):
        mode=self.filter.currentIndex()
        term=self.search.text().strip().lower()
        visible=[]
        for i,it in enumerate(self.items):
            v=it.get('score')
            show=(term in (it['qid']+' '+it['title']).lower() and
                  [True,v is not None and v<10,v==10,it['status']=='error',v is None][mode])
            self.table.setRowHidden(i,not show)
            if show:visible.append(i)
        if not visible:
            self.table.setCurrentCell(-1,-1)
            for w in self.views:w.clear()
        elif self.table.currentRow() not in visible:self.table.selectRow(visible[0])

    def detail(self):
        i=self.table.currentRow()
        if i<0 or i>=len(self.items):return
        it=self.items[i]
        folder=self.folder/it['folder']
        if folder.resolve().parent!=self.folder.resolve():return
        def text(file):
            try:return (folder/file).read_text(encoding='utf8',errors='replace')
            except OSError:return ''
        try:ans=json.loads(text('answer.json'))
        except ValueError:ans={}
        for v,value in zip(self.views,[ans.get('answer') or it.get('summary'),it.get('rationale'),
                json.dumps(ans.get('metrics',it.get('metrics',{})),ensure_ascii=False,indent=2),
                text('analysis.py'),text('run_log.txt')[-40000:]]):
            if v is self.views[1]:
                content=rubric.panel(it,self.bodies.get(it['qid'],it['title']))
                if v.property("last")!=content or not v.toPlainText():
                    v.setHtml(content)
                    v.setProperty("last",content)
            elif v.toPlainText()!=(value or '暂无内容'):v.setPlainText(value or '暂无内容')

    def open_dir(self):
        path=self.folder or OUTPUT_DIR
        try:path.mkdir(parents=True,exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self,'目录不可用',str(e))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    def closeEvent(self,e):
        if self.worker:
            e.ignore()
            QMessageBox.information(self,'任务执行中','请等待当前任务结束或暂停后关闭窗口。')
        else:e.accept()

def main():
    app=QApplication(sys.argv)
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    desk=Desk()
    desk.show()
    sys.exit(app.exec())

if __name__=='__main__':
    main()
