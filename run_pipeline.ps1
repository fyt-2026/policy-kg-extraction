# 全流程：抓取 -> 清洗分块 -> 抽取 -> 准确率汇总 -> 建图 -> 索引 -> 评测集 -> 评测 -> FACTS.json
# 抓取可断点续跑（已下载的网页不会重下）；向量已存在且块数一致时复用（设 REBUILD_EMB=1 强制重算）
$ErrorActionPreference = "Stop"
$steps = @("s01_crawl.py", "s02_parse_clean.py", "s03_extract.py", "s03b_precision.py", "s04_graph.py",
           "s05_index.py", "s06_evalset.py", "s07_evaluate.py", "s08_facts.py")
foreach ($s in $steps) {
    Write-Host "==== $s ===="
    & (Join-Path $PSScriptRoot "run.ps1") $s
    if ($LASTEXITCODE -ne 0) { Write-Host "步骤 $s 失败"; exit 1 }
}
