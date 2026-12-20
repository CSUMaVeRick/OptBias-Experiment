# 诈骗风险认知研究 · Fraud Risk Perception Study

[中文说明](#中文说明) · [English guide](#english-guide)

本项目用 Gradio 实施五组随机实验，比较独立构思与不同形式的 AI 引导如何影响诈骗风险乐观偏差。

This Gradio application runs a five-arm randomized study of how independent scenario generation and four forms of AI guidance affect fraud risk optimism bias.

## 实验流程 · Study flow

```mermaid
flowchart TD
    A["首次打开 · First visit<br/>五组等概率分配 · Equal allocation to five arms"] --> B{"知情同意<br/>Informed consent"}
    B -->|拒绝 / Decline| X["退出 · Exit"]
    B -->|同意 / Agree| C["前测与基本信息<br/>Baseline measures and demographics"]
    C --> D["独立构思 · Independent<br/>自行写出三个情境<br/>Write three scenarios"]
    C --> E["AI 引导 · AI guidance<br/>通用 / 人口统计 / 反诈自我效能感 / 两者结合<br/>Generic / Demographics / Anti-fraud self-efficacy / Both"]
    E --> F["三个情境，每段回答三次，阅读小结后继续<br/>Three scenarios, three replies each<br/>Read the summary and continue"]
    D --> G["风险判断 · Risk ratings<br/>自己与他人，随机题序 · Self and other in random order"]
    F --> G
    G --> H["情境构思难度 · Generation difficulty"]
    H -->|独立组 / Independent| K["完成码 · Completion code"]
    H -->|引导组 / Guided| I["感知个性化与用户体验<br/>Perceived personalization and user experience"]
    I --> K
    classDef task fill:#eaf2fc,stroke:#4276a9,color:#18334c
    classDef endNode fill:#def2ef,stroke:#288275,color:#174f4a
    class D,E,F task
    class K endNode
```

## 中文说明

### 启动与迁移

在项目根目录运行以下命令。uv 会根据 `.python-version` 和 `uv.lock` 创建 Python 3.10 环境并安装 Gradio 5.50 等依赖。

```powershell
uv sync --locked
uv run --locked python app.py
```

正式入口为 [127.0.0.1:7860](http://127.0.0.1:7860)，默认监听本机。通过环境变量或根目录的 `.env` 提供 `DEEPSEEK_API_KEY`。可用 `DEEPSEEK_BASE_URL` 与 `DEEPSEEK_MODEL_ID` 覆盖默认值 `https://api.deepseek.com` 和 `deepseek-flash`，环境变量优先。

迁移时复制源码、`ui/`、`resource/`、`tools/` 和 uv 配置及锁文件，在新机器上配置密钥并运行上述命令。如需接续数据，先停止原服务，再复制整个 `data/`。正式入口按匿名会话分组，刷新同一标签页会恢复最后一次已保存的进度。

### 单端口演示 · Single-port demo

服务器上解压项目后，设置环境变量 `DEEPSEEK_API_KEY`。在项目根目录启动一个进程即可。以下示例在所有网卡的 7860 端口监听，使用服务器上的可写持久目录 `/data/optbias`。请按托管平台实际分配的端口和持久卷路径替换。若反向代理与应用在同一台机器上且只需本机监听，可省略 `--host 0.0.0.0`。

Set `DEEPSEEK_API_KEY` on the server. Run one process in the project root. Replace the port and writable persistent directory with the values assigned by your host. Omit `--host 0.0.0.0` for a loopback-only listener.

```sh
uv sync --locked
uv run --locked python app.py --demo --host 0.0.0.0 --port 7860 --data-dir /data/optbias
```

| 实验条件 / Condition | 在演示网址后添加 / URL suffix |
| --- | --- |
| 随机分组 / Random | 直接访问 / No parameter |
| 独立构思 / Independent | `?condition=independent` |
| 通用引导 / Generic | `?condition=generic` |
| 人口统计个性化 / Demographics | `?condition=personalized_demo` |
| 反诈自我效能感个性化 / Anti-fraud self-efficacy | `?condition=personalized` |
| 联合个性化 / Combined | `?condition=personalized_combined` |

演示模式下，所有链接都写入同一个 `test.sqlite3`。同一标签页按组别分别恢复进度。正式招募时去掉 `--demo` 并重启，统一发放不带参数的网址。正式模式忽略组别参数，随机分组后写入 `study.sqlite3`。省略 `--data-dir` 时，两种模式都使用项目根目录下的 `data/`。启动日志显示实际数据库路径。使用自定义目录时，导出命令的 `--db` 参数应传入完整数据库路径。

All demo links write to `test.sqlite3`. Each condition resumes separately in the same tab. For recruitment, restart without `--demo` and share the base URL. Study mode ignores condition parameters, randomizes new sessions and writes to `study.sqlite3`. The default directory is `data/` under the project root. The server prints the database path at startup. Pass the full path to `--db` when exporting from a custom directory.

```sh
uv run --locked python tools/view_data.py --db /data/optbias/test.sqlite3 --complete-only --csv /data/optbias/demo.csv
```

### 本机固定组验收（可选） · Optional fixed-condition launchers

| 条件 / Condition | 输入给模型的个性化信息 / Personalization inputs | 入口 / Port |
| --- | --- | --- |
| 独立构思 / Independent | 只核对作答，无对话 / Validation only, no interview | 7863 |
| 通用引导 / Generic | 仅对话内容 / Conversation only | 7862 |
| 人口统计 / Demographics | 年龄、性别、学历、地区、月可支配收入 / Age, gender, education, residence, monthly disposable income | 7864 |
| 反诈自我效能感 / Anti-fraud self-efficacy | 高或低 / High or low | 7861 |
| 联合个性化 / Combined | 人口统计与反诈自我效能感等级 / Demographics and anti-fraud self-efficacy level | 7865 |

以下命令保留给本机单独调试。使用上面的单端口演示模式时无需运行这些命令。

These separate local launchers are optional. The single-port demo already serves all conditions.

```powershell
uv run --locked python test_condition.py independent --port 7863
uv run --locked python test_condition.py generic --port 7862
uv run --locked python test_condition.py personalized_demo --port 7864
uv run --locked python test_condition.py personalized --port 7861
uv run --locked python test_condition.py personalized_combined --port 7865
```

使用已安装的 Chrome 运行自动验收。脚本使用临时数据库。五组正常完成需要 48 次生成和 39 次作答核对。每次求助另需一次核对和一次回复，退回修改也可能产生核对请求。仅测试校验规则和流式拦截可运行 `uv run --locked python tools/test_dialogue.py`，无需联网。

The browser check uses local Chrome and a temporary database. The five standard paths require 48 generations and 39 validity checks. Help requests and validation tests add API calls. Run `uv run --locked python tools/test_dialogue.py` for local tests without API calls.

```powershell
uv run --locked --group browser-test python tools/check_flow.py --entries-only
uv run --locked --group browser-test python tools/check_flow.py
```

### 研究设计与计分

依据 [变量表](resource/Variable%20list.md)、[量表](resource/Scales.xlsx) 和 [个性化模板](resource/Personalization_info.xlsx)。问卷版本为 `likert7-v3`，对话版本为 `model-first-three-rounds-v6`。

- 初次进入时等概率分至五组之一。参与者同意后完成威胁意识、反诈自我效能感、启发式加工、社会影响易感性、AI 使用和 AI 知识量表，依次为 6、8、6、4、6、6 题，均为 1–7 分。启发式加工每题用 8 减原分后取均值。设备类别由浏览器推断。
- 威胁意识和反诈自我效能感各自取题项均值，均值大于 4 为高，其余为低。从问卷 v3 起，反诈自我效能感组和联合组的提示词使用反诈自我效能感等级。四个引导组读取工作簿中文模板并追加共同任务指令。
- 每人构思三个不同的受骗情境，引导组每条正式回答至少 10 字，独立组每个情境至少 20 字，均不计空白字符。各组先在本地检查明显重复，再单独调用 DeepSeek 核对题意。核对请求不带组别、个人资料或量表分数。独立组一次写出接触过程、判断依据和可能行动，只收到固定的填写提示。引导组允许有理由的怀疑、拒绝或不行动。
- 引导组的对话进度分为描述情境、判断依据、可能行动。只有符合字数要求且通过核对（`accept`）的回答才推进。需要修改（`revise`）、情境重复（`duplicate`）或接口失败时保留输入，刷新会丢失未提交的草稿。已保存回答的 `validation` 记录判定、耗时、模型和 token 用量。
- 询问题意（`clarify`）和请求构思提示（`assist`）可少于 10 字。助手围绕当前步骤提供思考线索，不提供诈骗案例。求助与回复按时间存入对应正式问句的 `support` 数组，刷新可恢复。求助不计入三次作答，不参与小结或宽表正式回答列。独立组无对话辅助。
- 每段引导以后台请求“请你帮助我构思我可能受骗的情境”开始。模型选择中性开场，随后选择关于判断依据和行动的问句，可引用上一条回答中 2 至 24 字的连续原文。每段流式文本在显示前校验，越界时使用本轮预设问句并记录 `question_fallback`。第三次回答通过后，模型按本段内容自由概括，参与者阅读后手动继续。
- 风险判断比较未来 12 个月本人和同性别 Credamo 用户的财物损失风险。两个 0–100 整数滑块随机排序，均须主动选择。**诈骗风险乐观偏差 = 他人评分 − 本人评分**。正值表示本人感知风险更低。
- 所有人报告情境构思难度。四个引导组再回答感知个性化 2 题和用户体验 7 题。前者取均值，后者逐题保存。体验题中前 5 题来自工作簿，推荐意愿和总体评价为按变量表补入的项目。学历低、中、高三级编码暂定为初中及以下、高中或中职、大专及以上。

### 数据查看与导出 · Inspect and export

正式库为 `data/study.sqlite3`，测试库为 `data/test.sqlite3`。每个库的 `sessions` 表每个匿名会话一行，`condition` 标识组别。以下命令分别查看测试记录、按完成码核对正式记录、导出已完成的正式作答。

Production and fixed-condition sessions use separate SQLite files. The commands below inspect the latest test record, verify a study completion code and export completed study sessions.

```powershell
uv run --locked python tools/view_data.py --db test
uv run --locked python tools/view_data.py --db study --code "YOUR_CODE"
uv run --locked python tools/view_data.py --db study --complete-only --csv data/study_wide.csv
```

`--db` 也接受 SQLite 路径，`--id` 可查指定会话。省略 `--complete-only` 可包含中断和拒绝参加的记录。宽表每个会话一行，逐题保留原始答案。未作答和未呈现的项目留空，零值保留。

Use `--db` with a SQLite path or `--id` for a specific session. Omit `--complete-only` to include partial and declined sessions. The UTF-8 BOM CSV has one row per session. Blank fields indicate missing or inapplicable items. Zero is retained as a valid response.

| 字段 / Field | 含义 / Meaning |
| --- | --- |
| `completion_code`, `stage` | 完成码与进度，完成时为 `complete` / Code and session status |
| `answers`, `scores` | 原始答案与派生指标，宽表分数前缀为 `score_` / Raw items and derived scores |
| `page_visits` | 页面可见时间，宽表按页累计为 `seconds_*` / Visible time summed by page in seconds |
| `scenarios`, `current_dialogue` | 已提交情境、当前对话，含 UTC 时间和模型返回的用量 / Saved scenarios and current dialogue with UTC timestamps and provider-reported usage |
| `scenario_2_user_1`, `scenario_2_summary` | 第二段首次回答与小结 / First participant reply and summary for scenario two |

页面隐藏时暂停计时，切换页面、隐藏或关闭时及每 10 秒上报。异常退出以最后送达的记录为准。只记录已保存消息关联的调用用量，不能用于核对全部计费请求。

Timing pauses when the page is hidden. The browser reports on navigation, hide, close and every ten seconds. Abrupt exits can lose time since the last report. Usage covers requests associated with saved messages only.

[模拟记录 / Sample JSON](tools/examples/simulated_session.json) · [分析宽表 / Sample CSV](tools/examples/simulated_wide.csv)

## English guide

### Setup and migration

Install uv and set `DEEPSEEK_API_KEY` in the environment or a local `.env`. Optional settings are `DEEPSEEK_BASE_URL` (default `https://api.deepseek.com`) and `DEEPSEEK_MODEL_ID` (default `deepseek-flash`). Environment variables take precedence.

Run `uv sync --locked` followed by `uv run --locked python app.py` at the project root. The randomized entry point listens on [localhost:7860](http://127.0.0.1:7860). Reloading the same tab resumes the last saved step. For migration, copy the source, UI, tools, resources, Python pin and uv project files. Configure credentials on the destination and repeat setup. Stop the original service before transferring the data directory.

### Protocol and scoring

The [variable list](resource/Variable%20list.md), [item workbook](resource/Scales.xlsx) and [prompt templates](resource/Personalization_info.xlsx) define the measures and conditions. Versions are `likert7-v3` and `model-first-three-rounds-v6`.

- Each new study session has an equal chance of assignment to each of the five arms. After consent, participants complete seven-point items on threat awareness (6), anti-fraud self-efficacy (8), heuristic processing (6), susceptibility to social influence (4), AI usage (6) and AI knowledge (6), followed by demographics. Device type is inferred from the browser.
- Heuristic processing is the mean of six reverse-scored items (8 minus the raw response). Threat awareness and anti-fraud self-efficacy each use the mean of their respective items. From instrument v3, the self-efficacy and combined arms pass the anti-fraud self-efficacy level to the model, coded high for means above 4 and low otherwise.
- Guided replies require at least 10 non-whitespace characters. Independent scenarios require at least 20. All arms use local repetition checks and a separate DeepSeek relevance check without arm labels, demographics or scores. The independent arm submits each complete scenario under fixed instructions. Guided replies are assessed one at a time. Reasoned doubt, refusal and intentional inaction are valid.
- Guided participants see progress through scenario description, reasoning and likely action. They may request clarification (`clarify`) or a thinking cue (`assist`) in fewer than 10 characters. The exchange is stored under the question’s `support` array and restored on reload. It does not count toward progress, enter the summary or replace any formal answer in wide exports.
- Only `accept` advances the task. A `revise` or `duplicate` result or API failure leaves the draft editable until reload. Accepted replies include a `validation` record with model, timing and token usage. Rejected drafts are excluded. Previous scenarios are used only for duplicate detection.
- Guided arms use the original Chinese templates. The model selects neutral questions and may quote 2–24 consecutive characters from the most recent reply. Each streamed question prefix is checked before display. Deviations trigger a permitted question and a `question_fallback` flag. After the third accepted reply, the model summarizes the current scenario in its own words. Participants advance manually.
- Two integer sliders from 0 to 100 measure perceived 12-month risk for oneself and a same-gender Credamo user in randomized order. **Fraud risk optimism bias equals the other rating minus the self-rating.** Positive values indicate lower perceived personal risk.
- Every arm rates generation difficulty. Guided arms also complete two perceived-personalization items (averaged) and seven experience items (retained separately). The five workbook items are supplemented by recommendation intention and overall evaluation. The three-level education mapping is provisional.

See the shared [demo instructions](#单端口演示--single-port-demo) and [export examples](#数据查看与导出--inspect-and-export) above.

## 项目结构 · Repository layout

| 路径 / Path | 职责 / Responsibility |
| --- | --- |
| `app.py`, `test_condition.py` | 正式与验收入口、页面路由 / Launchers and routing |
| `ui/components.py`, `ui/task.py` | 问卷与情境任务组件 / Survey and scenario components |
| `ui/study.css`, `ui/chat.css`, `ui/study.js` | 视觉样式、交互与计时 / Styles, interaction and timing |
| `measures.py`, `decision.py`, `dialogue.py`, `storage.py` | 题项计分、回答核对、对话生成、会话存储 / Measures, validation, generation and persistence |
| `resource/`, `tools/` | 研究材料、验收和导出工具 / Study materials, checks and export utilities |
