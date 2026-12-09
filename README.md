# 网络情境研究

本机 Gradio 实验平台。正式入口在参与者第一次打开页面时，等概率分配独立构思、通用引导、人口统计个性化、威胁意识个性化或人口统计＋威胁意识个性化。刷新同一标签页可恢复最后一次已提交的进度。

## 启动

项目使用 uv、Python 3.10 和 Gradio 5.50。迁移时将项目文件（含 `uv.lock`、`.python-version` 和 `resource/`）复制到新机器，在项目根目录配置 DeepSeek 环境变量或 `.env`。安装 uv 后执行以下命令，uv 会按锁文件创建本机的 `.venv`。需要接续已有实验进度时，先停止原服务，再复制 `data/`。

```powershell
uv sync --locked
uv run --locked python app.py
```

打开 [随机分组入口](http://127.0.0.1:7860)。服务默认只监听本机。

## 指定条件验收

在项目目录中选择一行运行，即可单独启动相应的验收入口。

同一入口已运行时，命令会显示访问地址。

```powershell
uv run --locked python test_condition.py independent --port 7863
uv run --locked python test_condition.py generic --port 7862
uv run --locked python test_condition.py personalized --port 7861
uv run --locked python test_condition.py personalized_demo --port 7864
uv run --locked python test_condition.py personalized_combined --port 7865
```

验收地址依次为 [独立构思](http://127.0.0.1:7863)、[通用引导](http://127.0.0.1:7862) 、[威胁意识个性化](http://127.0.0.1:7861)、[人口统计个性化](http://127.0.0.1:7864) 和 [人口统计＋威胁意识个性化](http://127.0.0.1:7865)。四个引导组在实验和验收时均调用 DeepSeek，完整走查五组会产生 36 次模型请求。要重新走查同一组，关闭验收标签页，再新开标签页输入地址。

对话服务从项目根目录的 `.env` 读取 `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL_ID`。同名环境变量优先。默认地址为 `https://api.deepseek.com`，模型为 `deepseek-flash`。

## 实验与数据

顶部百分比按本条件已提交的页面数计算，每个已提交情境计为一页。全部 Likert 题均使用 1–7 分。多道题共用评分刻度时，桌面以矩阵呈现，手机使用逐题下拉选择。情境任务的五组使用同一份定义、公安部公布的高发类型和写作提示。每次输入情境或回答追问至少 20 个非空白字符，页面显示实时字数。

| 阶段 | 内容 |
| --- | --- |
| 知情同意 | 同意后进入前测，选择不参加后结束 |
| 前测 | 威胁意识、启发式加工、社会影响易感性、AI 使用、AI 知识和基本信息 |
| 情境任务 | 独立组自行构思三个情境。四个对话组每段由模型先提供参考情境，每段恰好三个回合，共三段。第三次回答后进入下一段 |
| 风险判断 | 自己和同性别 Credamo 用户未来 12 个月遭遇诈骗财物损失的可能性，分别用 0–100 整数滑动条评分。两题随机排序 |
| 后测 | 全部参与者评价情境生成难度。四组引导条件另评感知个性化和用户体验 |

新版作答标记为 `instrument_version = likert7-v2`。首次刷新旧版标签页会从知情同意重新开始。基本信息保留年龄、性别、学历、居住地区和月可支配收入。`device_type` 由浏览器在会话开始时推断，取值为 phone、tablet、computer 或 unknown。

正式入口的五组数据统一写入 `data/study.sqlite3`，指定条件验收时五组统一写入 `data/test.sqlite3`。每个文件的 `sessions` 表每行对应一个匿名会话，`condition` 列记录实验组。每次提交更新同一行的作答和进度。表中还保留题序和 UTC 时间戳，`stage = 'complete'` 表示已完成。自动浏览器验收在临时目录使用同名测试库，结束后自动清理。

`data` 列保存 JSON，其中 `answers` 是原始作答，`scores` 是派生指标，`scenarios` 按情境保存参与者文字及模型追问。诈骗风险乐观偏差等于他人风险评分减本人风险评分。启发式加工六题各按 `8 − 原分` 反向后取均值。

安装 Chrome 后可运行 `uv run --locked --group browser-test python tools/check_flow.py` 验收五组。脚本检查页面上的流式输出、刷新恢复和最终落库结果。

## 查看作答与导出宽表

完成页提供可复制的会话完成码。收到外部平台提交的完成码后，可用 `uv run --locked python tools/view_data.py --db study --code "完成码"` 查找对应的已完成会话，也可以直接匹配宽表中的 `completion_code`。

`data.page_visits` 按访问记录页面标识和可见毫秒数。标签页隐藏时暂停，刷新或再次显示后继续累计。页面切换、隐藏、关闭和每 10 秒上报一次；浏览器异常终止时以最后送达的上报为准。宽表按页面合计秒数，例如 `seconds_risk`。

`scenarios` 和 `current_dialogue` 保留结构化 JSON。每条发言含角色、文字及 UTC 时间，AI 发言的 `metadata` 另外保留模型、响应 ID、请求与完成时间、耗时、结束原因以及接口返回的整份 `usage`。其中 token 用量按单次模型请求统计，提示词 token 包含该轮发送的上下文。接口缺失的用量留空。宽表逐轮展开时间、耗时以及输入、输出、总 token 数。

在项目根目录运行以下命令，可依次查看测试库最近更新的一条记录、按会话 ID 查看正式记录、导出正式库中已完成的会话。

```powershell
uv run --locked python tools/view_data.py --db test
uv run --locked python tools/view_data.py --db study --id "替换为会话UUID"
uv run --locked python tools/view_data.py --db study --complete-only --csv data/study_wide.csv
```

`--db` 也接受 SQLite 文件路径。去掉 `--complete-only` 可保留所有会话，通过 `stage` 区分完成、中断和拒绝参加。CSV 使用 UTF-8 BOM，每个匿名会话一行，空库也导出完整表头。

逐题原始作答沿用题项键名，例如 `threat_awareness_1`。已保存的分析分数统一加 `score_` 前缀，例如 `score_threat_awareness` 和 `score_fraud_risk_optimism_bias`。未作答或该组未呈现的题项留空，数值 0 原样保留。`consent_agreed` 以 1、0 和空白区分同意、拒绝和未选择。

每段情境按角色和轮次展开，例如 `scenario_2_user_1` 为第二段中被试的第一次发言，`scenario_2_assistant_1` 为该段模型的第一次发言。进行中的情境也保留已提交的发言，`scenarios_completed` 只统计已完成段数。

同一条独立组模拟作答的两种格式可直接对照。示例由临时数据库中的一次完整浏览器作答生成。[原始记录 JSON](tools/examples/simulated_session.json) · [分析宽表 CSV](tools/examples/simulated_wide.csv)

## 题项口径

题目与计分集中在 `measures.py`，依据 `resource/Variable list.md` 和 `resource/Scales.xlsx`。按变量表列出的体验维度，在工作簿的五道体验题后补入推荐意愿和系统总体评价各一题，体验题逐项保留。教育程度暂按初中及以下、高中或中职、大专及以上编码为 1、2、3，原始学历选项同时保存。知情同意书为本版验收文案。

## 对话提示词

平台直接读取 resource/Personalization_info.xlsx 中的中文定稿。generic 对应 General，personalized_demo 对应 Demo only，personalized 对应 Threat awareness，personalized_combined 对应 Demo + TW。模板原文替换占位符后追加共同的三回合任务说明。

六题等权均值严格大于 4 时，AVG_TW_level 为“高”；小于或等于 4 时为“低”。均值和等级保存到 scores。模型系统提示词仅使用等级，不接收六题原始分或均值。

人口统计占位符使用年龄、性别、已完成学历、居住地区和每月可支配收入。居住地区本版暂设为城市、城镇、农村三类。四个引导组采用相同轮次安排和模型参数。

每段在后台先发送固定 user 请求“请你帮助我构思我可能受骗的情境”。模型生成第一回合开场，参与者回复后生成第二回合追问，第二次回复后生成第三回合追问，第三次回复直接保存本段。模型每段发言三次，参与者每段回答三次。第二、三段向模型提供已完成情境的参与者描述，供避免重复。

数据中 dialogue_version 标记为 model-first-three-rounds-v1。新协议使用新的浏览器会话键，刷新旧页面后从知情同意开始。API 失败时保留输入，只有完整生成的问答才提交，可点击重试。
