# 设计笔记：政策文件数据图谱（非结构化政策文本抽取与知识图谱构建）

v1 是"档案室"主题的报告式页面（卷宗、查档登记单、出处笺、浅蓝配色）。v2 改成一个按 Material Design 3（M3）做的工具：
用户来这里办事，不是来读报告。下面写清楚用户要做的事、页面怎么组织、用了哪些 M3 规则（附令牌数值）、颜色怎么来的、文案怎么写。

## 1. 三个核心任务

1. **问一个关于国务院文件的问题，拿到有出处、能核对的答案。** 例：网约车平台要承担哪些责任？国发〔2015〕71号讲的是什么？
2. **找到一份文件并看懂它。** 按年份、发文机关、主题筛；打开后先看大白话摘要，再看它和哪些文件有关系、现在还有没有效。
3. **看文件之间的关系。** 谁引用谁、谁废止谁、哪些部委一起牵头；在整张关系网里定位一份文件，或只看它和邻居。

## 2. 信息架构

```
登录（未登录时任何页面和 /api 都进不来）
└─ 左侧导航栏（navigation rail）
   ├─ 问答（首页）      输入框 + 5 个示例 + 最近问过 → 答案页（流式答案 | 右侧六步流水线 | 依据原文 | 可展开的检索过程）
   ├─ 文件库            搜索 + 四个筛选 → 文件页（失效提示、大白话摘要、正文、关系小图 + 关系列表）
   ├─ 知识图谱          整张关系网（2,208 点）/ 单份文件的一跳关系；点节点开侧边面板
   ├─ 效果评测          测法 → 检索命中 → 图谱在哪类题上有用 → 失效文件识别 → 回答质量 → 耗时 → 局限
   ├─ 运行监控          离线命中率、最近请求各步耗时、今日模型用量、进程资源、HNSW 召回与索引大小
   └─ 设置              大模型 / 重排 / 向量三节、全库向量索引、今日用量
```

顶栏左侧是产品短名"政策文件数据图谱"，然后是当前页标题和一句说明；右侧是大模型状态（可用 / 未配置密钥，点进设置）。

## 3. 用到的 M3 规则

令牌数值取自 material-web 生成的官方令牌（`tokens/versions/v0_192/_md-sys-*.scss`），写在 `web/css/base.css`。

- **颜色**：只用颜色角色（primary、secondary、tertiary、error、surface 及 5 级 surface-container、outline、outline-variant、inverse-*）。组件里没有写死的十六进制色；
  画布（sigma）和 ECharts 也是运行时从 CSS 变量读角色色。图上的社区色是从同一种子生成的 14 个"数据色"。
- **字体与字号（type scale）**：display-small 36/44、headline-small 24/32、title-large 22/28、title-medium 16/24 字重 500、body-large 16/24、body-medium 14/20、label-large 14/20 字重 500、label-small 11/16。
  中文正文在 M3 行高上放宽到 1.75（汉字比拉丁字母密）。中文用 Noto Sans SC（fontsource 的 unicode-range 切片，浏览器只下载用到的字），数字和拉丁字母用 Roboto Flex 可变字体，表格数字用 tabular-nums。不再用宋体。
- **形状**：extra-small 4（输入框）、small 8（chip、横幅）、medium 12（卡片）、large 16（侧边面板、图谱面板）、extra-large 28（对话框、登录卡）、full（按钮、搜索栏、导航指示器）。
- **高度（elevation）**：level1 = 0 1px 2px + 0 1px 3px 1px（卡片悬停、侧边面板）、level2（搜索栏聚焦）、level3（对话框、提示条）。高度靠阴影和 surface-container 色阶一起表达。
- **状态层**：悬停 8%、聚焦 12%、按下 12% 的 currentColor 覆盖层（`.sl`），所有可点的东西都有。
- **动效**：
  - 缓动：emphasized `cubic-bezier(0.2, 0, 0, 1)`；emphasized-decelerate `(0.05, 0.7, 0.1, 1)`；emphasized-accelerate `(0.3, 0, 0.8, 0.15)`；standard `(0.2, 0, 0, 1)`。
  - 时长：short2 100ms、short3 150ms、short4 200ms、medium1 250ms、medium2 300ms、medium4 400ms、long2 500ms。
  - 页面切换用 fade through：旧页 100ms 淡出（emphasized-accelerate），新页 250ms 淡入并从 98% 放大（emphasized-decelerate）。
  - 文件卡片 → 文件页用 container transform：卡片外框 400ms（emphasized）放大到内容区再切页。
  - 侧边面板滑入 500ms（emphasized-decelerate），滑出 400ms（emphasized-accelerate）。
  - 列表、示例卡、流水线步骤错开 30ms 依次出现（medium2 300ms）；每一步的输出区展开 500ms。
  - 图表切换指标时 400ms 过渡；图谱悬停高亮 150ms、筛选渐隐 300ms、相机飞到节点 700ms，都用 emphasized 的数值解。
  - `prefers-reduced-motion: reduce` 时所有动画缩到 1ms，相机不飞。
- **组件**：navigation rail（活动项 secondary-container 胶囊指示器）、搜索栏（surface-container-high，56/64 高）、outlined text field、filter chip（选中带对勾）、
  filled / tonal / outlined / text 按钮、segmented button（整张关系网 / 单份文件；HNSW / 精确检索）、card（filled / outlined / elevated）、side sheet、dialog（重建索引确认）、snackbar、linear / circular progress、skeleton。
- **空 / 加载 / 出错状态**：骨架屏或线性进度条；空状态写清楚原因和下一步（"换个说法，或者去掉一两个筛选条件"）；出错写人话并给按钮（"重新加载""去设置"）。

## 4. 种子色和生成的角色

种子 **#A8432E**（印泥 / 公文红头的赭红色）。选它的理由：国务院文件的红头和公章是普通人对"正式公文"最直接的视觉记忆；
赭红比正红温和，长时间阅读不刺眼；另一个演示用青绿，两者一暖一冷不会混。

用 `@material/material-color-utilities` 0.4.0（锁定版本）的 SchemeTonalSpot（浅色、对比度 0）生成，脚本 `tools/frontend/theme.mjs`，输出 `web/css/tokens.css`：

| 角色 | 值 | 角色 | 值 |
|---|---|---|---|
| primary | #904b3c | on-primary | #ffffff |
| primary-container | #ffdad3 | on-primary-container | #733427 |
| secondary | #775750 | secondary-container | #ffdad3 |
| tertiary | #6e5d2e | tertiary-container | #f9e0a6 |
| error | #ba1a1a | error-container | #ffdad6 |
| surface | #fff8f6 | on-surface | #231917 |
| surface-container-low / - / high / highest | #fff0ee / #fceae6 / #f7e4e0 / #f1dfdb | outline / outline-variant | #85736f / #d8c2bd |

数据色：14 个等距色相（HCT 色度 46、色调 46/58 交替），每个都向种子色做 harmonize，用于图谱社区和图表系列。

## 5. 文案规范

- 标题写"发生了什么"，读出来要通顺；数字放进句子里，不用"标题（数字）"的写法。
- 每个术语第一次出现时顺手解释：向量 → "把一段话变成一串数字，意思越近数字越近"；HNSW → "先把段落连成一张近邻图，顺着图找"；重排 → "专门判断相关程度的模型重新排序"。
- 说清背景和因果，也说清局限："关系题的正确答案本身来自图谱抽取，对图谱有利"。
- 不用 智能、赋能、一站式、全方位；不用 emoji；不用档案馆主题的说法。
- 状态提示写下一步："还没有配置模型密钥，现在只能给出直接从原文摘出的句子。去设置"。

v1 界面里的 5 处改写：

| v1 原文 | v2 改成 | 为什么 |
|---|---|---|
| 查档问答 · 查档登记单 | 问答 · "想查国务院的哪份文件？用平常说话的方式问就行" | 去掉档案馆主题，直接说这里能干什么 |
| 融合+图谱（门控，现版）Hit@1 80.7% | "在 44 道测试题上，只用关键词时第一条就找对文件的有 61%，加上重排后是 82%" | 指标名换成大白话，并说明是没参与调参的测试题 |
| 出处笺 [1] | 答案依据的原文："编号和答案里的 [1][2] 对应，点开可以看到这段话在原文件里的位置" | 读者不知道"出处笺"是什么 |
| 本架暂无卷宗 | 没有找到符合条件的文件。换个说法，或者去掉一两个筛选条件试试；部委自己发的规章不在库里 | 空状态要说原因和下一步 |
| 正在开卷… | 正在载入关系网… | 说清楚在等什么 |

## 6. 不做什么

- 不做一排四个一样的 KPI 卡 + 圆形图标的"AI 仪表盘"；运行监控页的四张卡每张都带一句解释和口径。
- 不用 ECharts 默认配色、默认图例和深网格线；柱子直接标数值，只高亮最好的一行。
- 图谱不做发光、渐变背景；标签只显示重要的，带底色描边，社区名互相重叠时只留大的。
