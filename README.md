# 诈骗风险认知研究 · Fraud Risk Perception Study

[中文说明](#中文说明) · [English guide](#english-guide)

本次预实验用 Gradio 比较独立构思、通用引导和联合个性化对诈骗风险乐观偏差的影响。每个新会话进入各组的概率均为 1/3。

This Gradio pilot compares the effects of independent scenario generation, generic AI guidance and combined personalization on fraud risk optimism bias. Each new session has a 1/3 chance of assignment to each arm.

## 实验流程 · Study flow

```mermaid
flowchart TD
    A["首次打开 · First visit<br/>三组等概率分配 · Equal probability across three arms"] --> B{"知情同意<br/>Informed consent"}
    B -->|拒绝 / Decline| X["退出 · Exit"]
    B -->|同意 / Agree| C["前测与基本信息<br/>Baseline measures and demographics"]
    C --> D["独立构思 · Independent<br/>一个情境，依次填写三题<br/>One scenario, three sequential fields"]
    C --> E["通用引导<br/>Generic guidance"]
    C --> P["联合个性化<br/>Combined personalization"]
    E --> F["一个情境，分三步构思，按需追问，读完小结后继续<br/>One scenario in three stages<br/>Follow up as needed, then read the summary"]
    P --> F
    D --> G["风险判断 · Risk ratings<br/>自己与他人，随机题序 · Self and other in random order"]
    F --> G
    G --> H["情境构思难度 · Generation difficulty"]
    H -->|独立组 / Independent| K["完成码 · Completion code"]
    H -->|引导组 / Guided| I["感知个性化与用户体验<br/>Perceived personalization and user experience"]
    I --> K
    classDef task fill:#eaf2fc,stroke:#4276a9,color:#18334c
    classDef endNode fill:#def2ef,stroke:#288275,color:#174f4a
    class D,E,P,F task
    class K endNode
```

## 中文说明

### 正式部署 · Production deployment

在 Windows Server 上安装好 Git 和 uv 后，用 PowerShell 打开仓库根目录。下文以服务账号可写的持久目录 `C:\OptBiasData` 为例。**已部署的服务器请在所有命令中沿用原来的数据目录**。此前省略 `--data-dir` 时，数据在仓库根目录的 `data` 中。

Run PowerShell from the repository root on Windows Server with Git and uv installed. The examples use `C:\OptBiasData`, a persistent directory writable by the service account. **For an existing deployment, use its original data directory throughout.** If you previously omitted `--data-dir`, use the repository’s `data` directory.

#### 首次配置 · First-time setup

```powershell
uv sync --locked
New-Item -ItemType Directory -Path C:\OptBiasData -Force | Out-Null
if (-not (Test-Path -LiteralPath '.\config.yaml')) {
    Copy-Item -LiteralPath '.\config.example.yaml' -Destination '.\config.yaml'
}
notepad.exe .\config.yaml
```

填写 `admin.password` 和 `llm.api_key`，核对 `llm.base_url` 和 `llm.model_id`，保存文件。Git 忽略 `config.yaml`，更新时沿用服务器上的配置。

Set `admin.password` and `llm.api_key`, verify `llm.base_url` and `llm.model_id`, and save the file. Git ignores `config.yaml`. Keep the server copy for updates.

#### 新一轮实验前初始化正式库 · Initialize once before a new round

**此操作会清空正式库。** 仅在开始新一轮实验前执行一次，先停止服务。日常更新、重启或接续招募时跳过此步骤。

**This clears the study database.** Stop the service first and run this once before a new round. Skip this step for routine updates, restarts and continued recruitment.

```powershell
uv run --locked python tools/init_study.py --data-dir C:\OptBiasData
```

脚本只处理 `study.sqlite3`。缺库时建库，空库不备份。正式库有数据时，先导出 `C:\OptBiasData\backups\yyyyMMdd_HHmmss_bak.sql`，文件名冲突时加上微秒。仅在恢复备份并校验通过后清空正式库。`test.sqlite3` 保持原样。

The script operates only on `study.sqlite3`. It creates a missing database and skips backup for an empty one. For a nonempty database, it writes `C:\OptBiasData\backups\yyyyMMdd_HHmmss_bak.sql`, adding microseconds if the filename already exists. It clears the study database only after restoring and verifying the backup. `test.sqlite3` remains unchanged.

#### 日常启动 · Start or restart

普通更新时，停止服务，运行 `git pull --ff-only` 和 `uv sync --locked`，然后执行下面的启动命令。正式招募只运行一个进程，不加 `--demo`。使用同机反向代理时可将监听地址改为 `127.0.0.1`。

For routine updates, stop the service, run `git pull --ff-only` and `uv sync --locked`, then start the application below. Run one process without `--demo` for recruitment. Use `127.0.0.1` for a reverse proxy on the same host.

```powershell
uv run --locked python app.py --host 0.0.0.0 --port 7860 --data-dir C:\OptBiasData
```

统一发放实验根网址 `/`。正式模式忽略组别参数，随机分组并写入 `C:\OptBiasData\study.sqlite3`。研究者从同一站点的 `/admin/` 登录。

Share the base URL `/` with all participants. Production ignores condition parameters, randomizes new sessions and writes to `C:\OptBiasData\study.sqlite3`. Researchers sign in at `/admin/` on the same host.

### 本机启动与迁移

首次部署时，将 [config.example.yaml](config.example.yaml) 复制为项目根目录的 `config.yaml`，填写 `admin.password` 和 `llm.api_key`，核对 `llm.base_url`、`llm.model_id`。本地已有配置时直接使用。运行以下命令，uv 会根据 `.python-version` 和 `uv.lock` 创建 Python 3.10 环境并安装 Gradio 5.50 等依赖。

```powershell
uv sync --locked
uv run --locked python app.py
```

正式入口为 [127.0.0.1:7860](http://127.0.0.1:7860)，默认监听本机。研究者登录密码和模型设置只读取 `config.yaml`，不从环境变量或 `.env` 回退。对话和作答判定共用 `llm`。修改登录密码后重启服务。

迁移时复制源码、`ui/`、`resource/`、`tools/` 和 uv 配置及锁文件，在新机器上配置密钥并运行上述命令。如需接续数据，先停止原服务，再复制整个数据目录（默认 `data/`，自定义时以 `--data-dir` 为准）。正式入口按匿名会话分组，刷新同一标签页会恢复最后一次已保存的进度。

### 单端口演示 · Single-port demo

仅供验收。完成上述配置后，使用以下命令启动演示服务，占用同一端口。

For testing only, use the following command after setup. It uses the same port as the production command.

```powershell
uv sync --locked
uv run --locked python app.py --demo --host 0.0.0.0 --port 7860 --data-dir C:\OptBiasData
```

| 实验条件 / Condition | 在演示网址后添加 / URL suffix |
| --- | --- |
| 随机分组 / Random | 直接访问 / No parameter |
| 独立构思 / Independent | `?condition=independent` |
| 通用引导 / Generic | `?condition=generic` |
| 联合个性化 / Combined | `?condition=personalized_combined` |

所有演示链接都写入 `C:\OptBiasData\test.sqlite3`。同一标签页按组别分别恢复进度。省略 `--data-dir` 时，两种模式都使用项目根目录下的 `data/`。启动日志显示实际数据库路径。使用自定义目录时，导出命令的 `--db` 参数应传入完整数据库路径。

All demo links write to `C:\OptBiasData\test.sqlite3`. Each condition resumes separately in the same tab. Both modes default to `data/` under the project root. The server prints the database path at startup. Pass the full path to `--db` when exporting from a custom directory.

```powershell
uv run --locked python tools/view_data.py --db C:\OptBiasData\test.sqlite3 --complete-only --csv C:\OptBiasData\demo.csv
```

### 本机固定组验收（可选） · Optional fixed-condition launchers

| 条件 / Condition | 输入给模型的个性化信息 / Personalization inputs | 入口 / Port |
| --- | --- | --- |
| 独立构思 / Independent | 只核对作答，无对话 / Validation only, no interview | 7863 |
| 通用引导 / Generic | 仅对话内容 / Conversation only | 7862 |
| 联合个性化 / Combined | 人口统计与反诈自我效能感等级 / Demographics and anti-fraud self-efficacy level | 7865 |

以下命令保留给本机单独调试。使用上面的单端口演示模式时无需运行这些命令。

These separate local launchers are optional. The single-port demo already serves all conditions.

```powershell
uv run --locked python test_condition.py independent --port 7863
uv run --locked python test_condition.py generic --port 7862
uv run --locked python test_condition.py personalized_combined --port 7865
```

浏览器验收使用本机 Chrome、临时数据库和已配置的模型。后续测试统一使用[固定对话](tools/prompt_cases.json)中的 `dialogue`。预实验只运行第一个情境（快递补费），三组使用相同的三条正式回答。两个 AI 组还会依次索要情境选项、请求举例、询问题意，再提交一次只写识破拒付的回答。这四次都不能推进进度。酒店预订和二手交易用例留待增加情境数时使用。仅运行本地测试可用 `uv run --locked python tools/test_dialogue.py`。

The browser check uses Chrome, a temporary database and the configured model. All three arms use the three answers from the delivery scenario in the [fixed dialogue](tools/prompt_cases.json). Each AI arm also requests options, asks for an example, asks for clarification and submits a refusal to pay. None of these four inputs should advance the task. The hotel and resale cases are retained for future multi-scenario runs. Run `uv run --locked python tools/test_dialogue.py` for local tests without API calls.

```powershell
uv run --locked --group browser-test python tools/check_flow.py --entries-only
uv run --locked --group browser-test python tools/check_flow.py --condition generic
uv run --locked --group browser-test python tools/check_flow.py
```

第二条命令测试通用组，第三条测试全部组。助手现场生成回复。脚本在终端打印对话，流程通过后还需逐段核对下列内容。

The second command runs the pilot scenario in the generic arm. The third runs every arm. Review the live replies printed in the terminal against these criteria even when the flow passes.

| 情境 / Scenario | 人工核对 / What to review |
|---|---|
| 快递补费 / Delivery fee | 开场和求助时都不提供选项或例子。到件时间应由被试先提。 / No options or examples, even on request. The participant introduces the delivery time. |
| 酒店预订 / Hotel booking | 先从着急问到具体处境，再追问可能的说法。保留对提前付款的疑虑。 / Follow the participant from feeling rushed to a specific situation, preserving their doubts about prepayment. |
| 二手交易 / Resale | 被试已提到先寄货，第三问应追问其中哪一步可能造成损失。 / The participant has already proposed shipping first. Ask which step could lead to loss. |

### 提示词测试 · Prompt tests

```powershell
uv run --locked python tools/test_prompt.py --condition all
uv run --locked python tools/test_prompt.py --live --condition generic
uv run --locked python tools/test_prompt.py --live --condition personalized_combined --stage stage_2 --efficacy 低 --out dist/reason-low
```

首条命令只预览三组请求。加 `--live` 后，脚本用[模拟用例](tools/prompt_cases.json)调用配置的模型，不读写实验数据库。单项测试使用快递情境和固定前文，`--scene` 的可选范围由 `scenario_count` 决定。打开 `dist/prompt-preview.html` 或 `dist/prompt-live.html`，展开每项查看完整消息、参数和实际返回。同名 JSON 可用于比对。可用 `--stage stage_2` 单独查看判断依据阶段的问题。

Preview all three active arms with the first command. Add `--live` to run the configured model on [synthetic cases](tools/prompt_cases.json) without touching study data. Each isolated case uses the delivery scenario and fixed prior questions. The `--scene` range follows `scenario_count`. Open the HTML report in `dist/` for full request bodies, raw outputs and displayed text. Matching JSON reports support comparison. Automated checks cover structure and selected phrases. Review meaning and tone manually.

### 研究设计与计分

问卷版本为 `likert7-v3`，依据[变量表](resource/Variable%20list.md)和[量表](resource/Scales.xlsx)。

[Task_prompt.json](resource/Task_prompt.json) 管理共同引导语、三个阶段的提问、求助、小结、作答验证与页面文案。预实验将 `scenario_count` 设为 `1`，每人构思一个情境。增加情境数时修改此项，三个阶段保持不变。[Personalization_prompt.json](resource/Personalization_prompt.json) 管理各引导组模板。修改后重启服务。任一文件的有效文本变化都会更新 `hypothetical-v9-…` 版本号及会话入口。旧记录保留在原库，旧会话不会自动续入新版本。

[storage.py](storage.py) 中的 `CONDITIONS` 统一控制预实验开放组别。人口统计个性化（`personalized_demo`）和反诈自我效能感个性化（`personalized`）暂时关闭，保留原模板。

- 初次进入时等概率分至三组之一。参与者同意后完成威胁意识、反诈自我效能感、启发式加工、社会影响易感性、AI 使用和 AI 知识量表，依次为 6、8、6、4、6、6 题，均为 1–7 分。启发式加工每题用 8 减原分后取均值。设备类别由浏览器推断。
- 威胁意识和反诈自我效能感各自取题项均值，均值大于 4 为高，其余为低。本次预实验仅联合个性化组使用人口统计信息和反诈自我效能感等级。两个引导组各自使用 `profiles` 中对应的模板，随后追加相同的任务指令。
- 每人从自己为什么可能上当出发，构思一个受骗情境，依次完成描述情境、判断依据和可能行动。先在本地检查明显重复，再由 DeepSeek 结合本段已完成的回答、当前阶段已有线索和本次输入核对。核对请求不带组别、个人资料或量表分数。参与者可以保留怀疑，同时在假设下推演可能相信的依据和会带来损失的行动。
- 控制组（`independent`）使用三个固定填空，每空至少 10 个非空白字符。AI 只核对作答。若内容尚未完整，保留草稿并显示固定提示，补充后重交。每题通过后立即保存并锁定，下一题随即解锁。刷新可恢复已锁定的答案。第三题通过后，参与者手动继续。每段正式答案只保留三条，其他已提交的尝试可从事件表查看。宽表对应 `scenario_N_user_1` 至 `scenario_N_user_3`，助手与小结列留空。
- 两个 AI 组的回答去除空白后有内容即可发送，每个阶段均不设轮数上限。`continue` 保存新线索并留在当前阶段追问，`accept` 才完成该阶段。若第一条回答已构成具体事件，直接进入判断依据阶段。每条有效回答在 AI 生成下一条回复前保存。断流后可重试，刷新后按已完成阶段恢复。
- 第一段对话的开场生成后，页面会依次高亮问题、进度、输入区和「提问」。同一会话在本标签页只自动演示一次。可跳过、按 Esc 退出或在作答时点「操作指引」重看。导览不会触发模型请求或提交回答，阅读时间计入当前情境的页面停留时间。
- 「提问」用于询问题意（`clarify`）或请求构思提示（`assist`）。助手围绕当前阶段提问，具体情节由参与者构思。求助与回复按时间存入对应问句的 `support` 数组，刷新可恢复，不推进阶段，不参与小结。独立组无对话辅助。
- 每段 AI 对话以后台请求“请你帮助我构思我可能受骗的情境”开始。助手先问自己可能上当的原因，随后沿用参与者的线索，每次追问一点，回复流式展示。第三阶段通过后，助手按阶段汇总本情境所有 `continue` 和 `accept` 的回答生成小结。参与者读完手动继续。
- 如需评估引导质量，可在实验结束后对照原始对话，检查追问是否承接前文、是否有助于当前一步、是否替参与者补充了情节。
- 风险判断比较未来 12 个月本人和同性别 Credamo 用户的财物损失风险。两个 0–100 整数滑块随机排序，均须主动选择。**诈骗风险乐观偏差 = 他人评分 − 本人评分**。正值表示本人感知风险更低。
- 所有人报告情境构思难度。两个引导组再回答感知个性化 2 题和用户体验 7 题。前者取均值，后者逐题保存。体验题中前 5 题来自工作簿，推荐意愿和总体评价为按变量表补入的项目。学历低、中、高三级编码暂定为初中及以下、高中或中职、大专及以上。

### 研究者后台 · Researcher dashboard

在实验网址后加 `/admin/`，本机访问 [研究者登录](http://127.0.0.1:7860/admin/)。使用 `config.yaml` 中的 `admin.password`。密码留空时后台关闭。退出登录或重启服务后需重新登录，会话有效期 8 小时。外网部署请启用 HTTPS，并将后台和实验入口转发至同一个应用进程。

- 在顶部切换正式库和测试库。按组统计进入会话数、同意数和完成数。完成率为完成数除以同意数。平均时长取已完成且有计时的会话，合计作答页面可见时间，排除同意页、拒绝页与完成页。
- 按组别、状态和完成码筛选。点击查看记录，可核对问卷、情境与对话、操作记录、得分与计时。未通过的内容在操作记录里。
- 下载涵盖当前库内全部符合筛选条件的会话。CSV 每个会话一行，可能被电子表格当作公式的文本带有单引号前缀。JSON 含原文和事件，详情页也可单独下载一条记录。

Visit [the dashboard](http://127.0.0.1:7860/admin/) at `/admin/` on the study server. Use the configured password. A blank password disables access. Sign out or restart to end the session, which expires after eight hours. Use HTTPS for remote access. Switch between study and test databases, filter by arm, status or completion code, and inspect questionnaires, dialogue, events, scores and timing. Completion rates use consenting sessions as the denominator. Mean time includes completed sessions with available visible time on task and survey pages. Downloads include all matching rows. JSON includes original text and events. The CSV prefixes formula-like text with an apostrophe.

### 数据查看与导出 · Inspect and export

默认正式库为 `data/study.sqlite3`，测试库为 `data/test.sqlite3`。每个库的 `sessions` 表每个匿名会话一行，`condition` 标识组别。以下命令分别查看测试记录、按完成码核对正式记录、导出已完成的正式作答。

By default, production uses `data/study.sqlite3` and tests use `data/test.sqlite3`. The commands below inspect the latest test record, verify a study completion code and export completed study sessions.

```powershell
uv run --locked python tools/view_data.py --db test
uv run --locked python tools/view_data.py --db test --events
uv run --locked python tools/view_data.py --db study --code "YOUR_CODE" --events
uv run --locked python tools/view_data.py --db study --code "YOUR_CODE"
uv run --locked python tools/view_data.py --db study --csv data/study_all.csv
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
| `scenario_count`, `scenarios_completed` | 计划和已提交的情境数。旧版未保存计划数时按 3 处理 / Planned and submitted scenarios. Legacy sessions default to three planned scenarios. |
| `scenario_1_user_1`, `scenario_1_summary` | 第一个情境第一阶段的全部有效回答与该情境小结 / All first-stage answers and the summary of the first scenario |

页面隐藏时暂停计时，切换页面、隐藏或关闭时及每 10 秒上报。异常退出以最后送达的记录为准。模型用量以服务返回值为准，调用失败时可能缺失。

Timing pauses when the page is hidden. The browser reports on navigation, hide, close and every ten seconds. Abrupt exits can lose time since the last report. Provider usage can be missing on failed requests.

### 预实验中的阶段统计 · Pilot stage metrics

在后台「得分与计时」查看单人数据。比较组别时，下载包含未完成会话的 CSV，或运行 `uv run --locked python tools/view_data.py --db C:\OptBiasData\study.sqlite3 --csv C:\OptBiasData\pilot.csv`。按 `dialogue_version`、`condition` 分组。每个情境有三个阶段，依次是描述情境、判断依据、可能行动。例如 `scenario_1_step_1_turns` 表示第一个情境描述阶段的有效回答数。

| `scenario_N_step_K_` 后缀 / Suffix | 定义 / Definition |
|---|---|
| `entered` | 进入该阶段为 1，已有阶段记录但尚未到达为 0。无阶段记录留空。 / Reached, unreached or unknown |
| `completed` | 已通过为 1，已进入但尚未完成为 0，其余留空。 / Accepted or still incomplete among entrants |
| `turns` | 有效回答数，含 `continue` 和 `accept`。 / Substantive participant replies |
| `support` | 求助和澄清的总次数。 / Help and clarification requests |
| `revisions` | 退回或重复次数。模型调用失败不计入。 / Revisions and duplicates, excluding API failures |
| `seconds` | 服务端进入阶段至通过的秒数。未完成留空。 / Elapsed seconds to acceptance, blank if incomplete |

第一阶段从进入情境页开始，之后每次通过即开始下一阶段，第三阶段通过时停止。耗时包含模型等待和暂时离开的时间，不含之后的小结生成和阅读时间。预实验的情境页可见时间见 `seconds_task_0`。若库中含旧版三情境记录，导出时保留其余情境列，单情境记录对应列留空。同一阶段的多条回答在 `scenario_N_user_K` 内按时间换行合并，助手提问同理。`_at` 为首条时间，助手耗时和 token 数按阶段求和。逐条原文、求助、判定与失败原因见 JSON 和事件表。

在同一组、情境和阶段内，**截至观察日的未完成比例** = 已进入且尚未完成的会话数 ÷ 已进入的会话数。分母为 0 时留空。预实验关闭并结束补答后，可用此比例估计阶段流失率。正在作答或稍后恢复的会话也可能显示未完成。通过第三阶段、尚未点击继续的会话可通过 `step_completed` 和 `scenario_finished` 的差异单独识别。

Use the dashboard's score and timing tab or export all sessions, including partial ones. Within each version, condition, scenario and stage, divide incomplete entrants by all entrants at a common cutoff. Only interpret this as attrition after the response window has closed. Elapsed time includes model latency and time away, and excludes summary generation and reading. Page visibility is tracked separately. Mixed datasets retain all historical scenario columns, with unused cells left blank for single-scenario participants. The wide CSV joins each speaker’s messages by stage with newlines, keeps the first timestamp and sums assistant usage. JSON retains individual exchanges and events.

### 过程记录 · Event history

正式库和测试库都使用 `sessions` 保存会话现状，`events` 逐条追加操作。启动时自动创建缺少的表。旧版没有保存的尝试无法补录。宽表保持每个会话一行，事件用 `--events` 单独查看，可配合 `--id` 或 `--code`。事件按服务端 UTC 毫秒时间 `at` 和顺序号 `id` 排列。

| 事件 / Events | 含义 / Meaning |
| --- | --- |
| `session_started`, `session_resumed`, `consent`, `page_entered` | 新建、恢复、同意或拒绝、页面访问。每次访问只记一次，计时仍在 `page_visits` / Session, consent and visit start |
| `survey_submitted`, `survey_rejected` | 问卷页提交成功或未通过，含当次答案 / Submitted page answers and rejections |
| `step_started`, `step_completed` | 服务端进入和完成一个阶段 / Server-side entry and completion of one stage |
| `answer_submitted` | 服务器收到的情境原文和操作按钮，先于判定入库 / Submitted text and action before validation |
| `answer_validated`, `validation_failed` | 前者记录处理结果、判定来源及退回提示，后者表示技术失败 / Decision including local rejections, or technical error |
| `ai_requested`, `ai_completed`, `ai_failed` | 开场、追问、澄清、求助或小结。断流时记录已收到的片段 / Generation attempt, output or failure including any partial text |
| `submission_superseded`, `ai_superseded` | 会话已推进，该次提交或回复未替换现有记录 / Superseded concurrent operations |
| `scenario_finished`, `tour_opened`, `tour_replayed`, `tour_skipped`, `tour_completed` | 完成情境和操作指引使用情况 / Scenario completion and tour activity |

按 `session_id`、`scenario` 和 `step` 定位情境与阶段，均从 1 开始。情境提交与判定共享 `attempt_id`，修改重交会分配新编号。AI 回复沿用触发它的提交编号，`step` 表示生成的目标阶段，小结归入第 3 阶段。每次模型生成另有 `payload.request_id`，手动重试时 `retry` 为真。统计退回次数用 `answer_validated` 的 `payload.outcome` 为 `revise` 或 `duplicate` 的记录。模型原始判定可查 `payload.validation`。求助和接口故障均不计作退回。

Both databases append events alongside session snapshots. Use `--events` to inspect one session in UTC order. Join submissions to their results by `attempt_id`, and generation attempts to outputs by `payload.request_id`. Scenario and step numbers are one-based. When a follow-up targets the next question, its step advances. The wide export groups messages by stage and counts help requests separately. No keystrokes, clipboard activity or unsent drafts are logged. Missing historical attempts cannot be reconstructed.

[模拟记录 / Sample JSON](tools/examples/simulated_session.json) · [分析宽表 / Sample CSV](tools/examples/simulated_wide.csv)

## English guide

### Local setup and migration

Install uv. Copy [config.example.yaml](config.example.yaml) to `config.yaml` at the project root. Fill in `admin.password` and `llm.api_key` and verify `llm.base_url` and `llm.model_id`. Chat and validation use the same YAML settings. There is no environment or `.env` fallback. Restart after changing the password.

Run `uv sync --locked` followed by `uv run --locked python app.py` at the project root. The randomized entry point listens on [localhost:7860](http://127.0.0.1:7860). Reloading the same tab resumes the last saved step. For migration, copy the source, UI, tools, resources, Python pin and uv project files. Configure credentials on the destination and repeat setup. Stop the original service before transferring the data directory.

### Protocol and scoring

The [variable list](resource/Variable%20list.md) and [item workbook](resource/Scales.xlsx) document the `likert7-v3` instrument. Edit shared instructions and answer validation in [Task_prompt.json](resource/Task_prompt.json) and arm-specific templates in [Personalization_prompt.json](resource/Personalization_prompt.json). Restart the service after editing. Changes to active text or profile templates produce a new `hypothetical-v9-…` version and session namespace. Existing records remain in their database.

`CONDITIONS` in [storage.py](storage.py) defines the active arms. The demographics-only (`personalized_demo`) and self-efficacy-only (`personalized`) arms are temporarily disabled. Their templates remain available for future studies.

- Each new study session has an equal chance of assignment to each of the three arms. After consent, participants complete seven-point items on threat awareness (6), anti-fraud self-efficacy (8), heuristic processing (6), susceptibility to social influence (4), AI usage (6) and AI knowledge (6), followed by demographics. Device type is inferred from the browser.
- Heuristic processing is the mean of six reverse-scored items (8 minus the raw response). Threat awareness and anti-fraud self-efficacy each use the mean of their respective items. Both scales are coded high for means above 4 and low otherwise. Only the combined arm passes demographic information and the anti-fraud self-efficacy level to the model in this pilot.
- Each participant considers why they might be deceived and develops one scenario in three stages. To change the number of scenarios, edit `scenario_count` in `resource/Task_prompt.json` and restart the application. A local repetition check precedes a DeepSeek relevance check using the current scenario’s context. The request omits arm labels, demographics and scores. Participants may express doubt but must still imagine a reason to believe the information and an action that could cause financial loss.
- The independent control arm uses three fixed questions with at least 10 non-whitespace characters per field. AI only validates responses. The UI displays predefined status messages. Each accepted answer is saved and locked before the next field opens. Locked answers survive a reload. Participants advance manually after the third answer. The wide export stores these responses in `scenario_N_user_1` through `scenario_N_user_3`, leaving assistant and summary columns blank.
- A four-step tour starts once per session in the current tab after the first opening question. Participants can skip it, press Esc or replay it with 操作指引. The tour makes no model requests or submissions. Time spent on the tour counts toward the current scenario’s visible duration.
- Both guided arms accept any non-blank message for validation. Each stage allows as many turns as needed. A `continue` decision saves the contribution and prompts a follow-up within the same stage. Participants can request clarification (`clarify`) or assistance (`assist`). These exchanges are stored under `support` on the corresponding question and do not advance progress or enter the summary.
- Only `accept` advances the task. Submitted drafts, including rejections, are in the event log. Contributions and help requests are saved before AI generation. Retrying a failed generation reuses the saved input without revalidation. In longer versions of the study, previous scenarios are used only for duplicate detection.
- Guided arms generate context-sensitive questions within three fixed stages. The assistant uses a detail from the response to ask one open question directly. Replies stream directly to the participant. Researchers can later examine the saved transcripts for relevance, use of context and invented details. Summaries draw on all participant answers marked `continue` or `accept` in this scenario. Participants advance manually.
- Two integer sliders from 0 to 100 measure perceived 12-month risk for oneself and a same-gender Credamo user in randomized order. **Fraud risk optimism bias equals the other rating minus the self-rating.** Positive values indicate lower perceived personal risk.
- Every arm rates generation difficulty. Guided arms also complete two perceived-personalization items (averaged) and seven experience items (retained separately). The five workbook items are supplemented by recommendation intention and overall evaluation. The three-level education mapping is provisional.

See the [production deployment guide](#正式部署--production-deployment), [demo instructions](#单端口演示--single-port-demo) and [export examples](#数据查看与导出--inspect-and-export) above.

## 项目结构 · Repository layout

| 路径 / Path | 职责 / Responsibility |
| --- | --- |
| `app.py`, `test_condition.py` | 正式与验收入口、页面路由 / Launchers and routing |
| `ui/components.py`, `ui/task.py` | 问卷与情境任务组件 / Survey and scenario components |
| `ui/study.css`, `ui/chat.css`, `ui/study.js` | 视觉样式、交互与计时 / Styles, interaction and timing |
| `ui/tour.css`, `ui/tour.js` | 对话操作指引 / Guided tour of the chat controls |
| `measures.py`, `decision.py`, `dialogue.py`, `task_flow.py`, `storage.py` | 题项计分、回答核对、对话生成、会话存储 / Measures, validation, generation and persistence |
| `admin.py`, `admin_data.py`, `ui/admin/` | 研究者登录、只读查询与导出 / Dashboard login, read-only views and downloads |
| `settings.py`, `task_prompt.py`, `model_api.py` | 文档解析与版本管理、模型调用 / Prompt loading, versioning and model calls |
| `resource/`, `tools/` | 研究材料、验收和导出工具 / Study materials, checks and export utilities |
