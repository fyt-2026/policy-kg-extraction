"""把人工核对结论写回抽样文件。

用法：python tools/label_sample.py <sample.jsonl> <wrong_ids.json>
wrong_ids.json: {"<序号>": "错误原因", ...}；不在表里的样本记为正确(label=1)。
核对方式：逐条阅读 evidence 原句与本文件标题，判断"关系类型 + 头尾实体"是否都对；类型对但实体名残缺也算错。
"""
import json
import sys
from pathlib import Path

sample, wrong = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
rows = [json.loads(l) for l in sample.open(encoding="utf-8")]
for i, r in enumerate(rows):
    if str(i) in wrong:
        r["label"], r["note"] = 0, wrong[str(i)]
    else:
        r["label"], r["note"] = 1, ""
sample.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
print(f"labelled {len(rows)}, wrong {len(wrong)}, precision {1 - len(wrong) / len(rows):.3f}")
