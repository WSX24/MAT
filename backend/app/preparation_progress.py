"""Public work updates from allowlisted engine milestones, never raw model text."""
import codecs
import json
from pathlib import Path
import re
import threading

from .security import utc_now

_LOCK = threading.RLock()
MESSAGES = {
    "等待生成": "准备任务已保存，等待开始制作。",
    "生成 PPT": "正在读取本节教学设计与本次学习资料。",
    "重试授课脚本": "保留已生成的课件，重新准备逐页讲解脚本。",
    "解析课件并生成脚本": "课件已生成，正在解析页面并编写逐页讲解与互动脚本。",
    "保存课件与脚本": "正在保存课件、讲解脚本和课堂所需的配套资料。",
    "课件和脚本已就绪": "课件与讲解脚本已准备好，可以开始上课。",
    "脚本生成失败": "课件已保留，讲解脚本暂未完成，可以单独重试。",
}


def read_updates(directory):
    if not directory:
        return []
    try:
        path = Path(directory)/"progress_updates.json"
        if path.stat().st_size > 128_000:
            return []
        items = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(items,list):
            return []
        return [{key:item[key] for key in ("seq","at","stage","percent","message")} for item in items[-60:]
            if isinstance(item,dict) and all(key in item for key in ("seq","at","stage","percent","message"))]
    except (OSError,ValueError,TypeError):
        return []


def append_update(directory, stage, percent, message=None):
    with _LOCK:
        path = Path(directory)/"progress_updates.json"
        items = read_updates(directory)
        message = message or MESSAGES.get(stage,stage+"。")
        percent = max(0,min(100,float(percent or 0)))
        if items and (items[-1]["stage"],items[-1]["percent"],items[-1]["message"]) == (stage,percent,message):
            return
        items.append({"seq":items[-1]["seq"]+1 if items else 1,"at":utc_now(),
            "stage":stage,"percent":percent,"message":message})
        path.parent.mkdir(parents=True,exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(items[-60:],ensure_ascii=False),encoding="utf-8")
        temporary.replace(path)


class PipelineProgress:
    """Incremental UTF-8 decoding handles partial writes and parallel pages."""
    def __init__(self):
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.pending = ""
        self.percent = 5
        self.completed = set()

    def feed(self, data, final=False):
        self.pending += self.decoder.decode(data,final=final)
        lines = self.pending.split("\n")
        self.pending = "" if final else lines.pop()
        for line in lines:
            event = self._line(line.strip())
            if event and event[1] >= self.percent:
                self.percent = event[1]
                yield {"stage":event[0],"percent":event[1],"progress_message":event[2]}

    def _line(self,line):
        if line.startswith("【S4a】"):
            return "安排课件页数",9,"已读取本节内容，正在确定合适的课件页数。"
        if line.startswith("【S4】"):
            return "组织逐页内容",13,"正在把教学内容组织成逐页讲解安排。"
        if line.startswith("【S5】"):
            return "准备页面制作",18,"逐页安排已进入课件制作流程。"
        phase = re.match(r"▌\s*P(\d+(?:\.\d+)?)\b",line)
        stages = {
            "1":("规划页面",21,"正在规划课件的页面结构和呈现方式。"),
            "2":("统一课件风格",25,"正在统一课件的版式、字体和视觉风格。"),
            "2.5":("调整内容排布",28,"正在检查页面内容的容量与排布。"),
            "2.6":("准备配图",32,"正在准备页面所需的图示与配图。"),
            "3":("制作课件页面",35,"正在制作各页的文字、图示和讲解布局。"),
            "4":("检查文字与版式",63,"正在检查文字边界、版式与课件页面。"),
            "5":("导出课件",67,"正在导出可供课堂使用的 PPT 文件。"),
        }
        if phase:
            return stages.get(phase[1])
        page = re.match(r"✅\s*第\s*(\d+)\s*/\s*(\d+)\s*页\s+.*完成",line)
        if page:
            index,total = map(int,page.groups())
            if 1 <= index <= total <= 200:
                self.completed.add(index)
                return "制作课件页面",35+25*len(self.completed)/total,f"已完成 {len(self.completed)}/{total} 页，正在继续制作课件。"
        page = re.match(r"🤖\s*模型调用：(?:写\s*)?第\s*(\d+)\s*/\s*(\d+)\s*页",line)
        if page:
            index,total = map(int,page.groups())
            if 1 <= index <= total <= 200:
                return "制作课件页面",35+25*(index-1)/total,f"正在制作第 {index}/{total} 页的文字与图示。"
        return None
