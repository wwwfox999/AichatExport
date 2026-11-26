# AIchatExport

把**本人账号**的 AI 对话（豆包 / 腾讯元宝 / ima / 千问）导出成标准数据，并生成**知识汇总**与脑图。采集与导出全在本地；只有你自行配置大模型后，汇总与脑图才会把对话正文发给你指定的模型服务。

- 项目名称：**AIchatExport**
- Python 包：`aichatexport`
- 命令入口：`python -m aichatexport`（或安装后的 `aichatexport`）

> 仅用于导出自己的账号数据。自动化访问可能违反产品条款，存在风控风险，请自行评估。

## 支持的智能体

当前明确支持以下 4 个智能体：

| 智能体 | 客户端 / 入口 | 采集方式 |
|---|---|---|
| **豆包**（Doubao） | 桌面客户端（Chromium） | 本地缓存只含会话列表；正文走 CDP / 凭证重放 |
| **腾讯元宝**（Yuanbao） | 桌面客户端（WebView2） | 本地缓存可直接还原；也支持 CDP / 重放 |
| **ima**（ima.copilot） | 桌面客户端 + 网页版 | 桌面端禁用 CDP；在线走网页会话（Playwright + Edge） |
| **千问**（Qwen） | 桌面客户端（Qianwen）+ 网页版 | 消息接口带动态签名；在线走网页会话，逐个打开会话捕获响应 |

项目方案书（v3.3，与代码实现对齐）：[docs/AichatExport-plan.md](docs/AichatExport-plan.md)
使用者操作说明：[docs/AichatExport使用说明.md](docs/AichatExport使用说明.md)

## 功能

- **四级采集降级**：CDP 请求模板复用 → 凭证重放 → 本地缓存 → 网页 UI 兜底（`auto` 只自动跑前三级可用的链路，UI 需显式 `--mode ui`）
- **本地缓存解析**：纯标准库实现 LevelDB（WAL + SSTable + Snappy）与 V8 反序列化，无需 plyvel / v8serialize
- **标准对话库**：统一 JSONL（conversations / messages / attachments），幂等、可断点续采
- **知识汇总**：以助手回答为知识主体，逐会话生成结构化要点（摘要 / 要点 / 步骤 / 注意事项），再跨会话按主题合并去重，每条要点可回溯到 `conv_id`
- **脑图**：主题视图，LLM 把要点归类合并成有层次的大纲（失败回退规则大纲），导出 `html / md / mm / xmind / json`
- **Markdown 导出**：每个会话一份 `.md`，附 `index.md` 清单；知识汇总另出主题与会话摘要 Markdown
- **本地 Web 控制台**：浏览器里点按钮完成侦测、采集并归一化、汇总、脑图、导出、验收
- **免安装便携版**：内置 Python 运行时，双击 `start.bat` 即用，不需要装 Python

```
采集并归一化(选中客户端) → 知识汇总(会话摘要+主题合并) → LLM 脑图 / Markdown
```

## 一键启动（Windows，免安装 Python）

先构建便携包（仓库不包含二进制，`dist/` 已忽略）：

```powershell
powershell -ExecutionPolicy Bypass -File tools\build_portable.ps1
```

产物：`dist\AIchatExport-portable\`（约 46 MB）与 `dist\AIchatExport-portable.zip`（约 20 MB）。

使用：

1. 解压到任意可写目录（不要放 `Program Files`）
2. 双击 `start.bat`
3. 浏览器会自动打开控制台；关闭黑色窗口即退出

可选：双击 `创建桌面快捷方式.bat`，桌面生成图标，之后点图标即可启动。
包内附带 `使用说明.txt`（由 `docs/AichatExport使用说明.md` 生成），面向不熟悉命令行的使用者。

## 环境要求

- Windows 10/11（本地缓存解析依赖 Chromium 目录结构与 DPAPI）
- Python 3.10+
- 必需依赖：`pydantic`、`PyYAML`、`requests`
- 可选依赖：
  - `playwright`：L0 CDP、L3 网页兜底、ima / 千问 网页会话采集
  - `cryptography`：L1 解密 Chromium cookie（v10/v11）

```powershell
git clone https://cnb.cool/wltz001/AIchatExport.git
cd AIchatExport
python -m pip install -e .
# 可选
python -m pip install playwright
```

## 从源码启动（Web 控制台）

```powershell
python -m aichatexport serve
```

浏览器打开 `http://127.0.0.1:8765/`，然后：

1. 点 **侦测客户端**，确认安装路径、调试端口、进程状态
2. **完全退出**元宝、豆包、ima、千问（含托盘）
3. 采集区选择客户端与方式 `cache`，点 **开始采集并归一化**（采集后自动归一化当前客户端，
   日志列出可汇总话题序号）；千问要正文时改选 `cdp`，先点 **启动客户端（调试端口）**
4. 依次执行 **知识汇总 → 生成脑图 → 验收自检**（「汇总与脑图」区按 1→2 编号）；
   想用大模型，先在「汇总与脑图」顶部的**大模型配置**里填 Key（不填则走规则抽取）；
   知识汇总可填「会话范围」（`1` / `1,3` / `1-5`，留空全部），脑图会再调一次 LLM 归纳层次
5. 右侧「产物」里打开 `out/knowledge/index.md`，或点日志里的 `/files/out/mindmap/topic.html`
   直接打开脑图；点 **导出对话 (md)** 生成 Markdown

> 命令行等价：`python -m aichatexport normalize --product qwen` 可只重建一个客户端。
> 控制台不再提供「一键全流程」，命令行的 `pipeline` 仍可用：
> `python -m aichatexport pipeline --product yuanbao`。

### 清理数据

右侧「产物」上方可以按客户端或按范围删除，删除即刻生效（**直接删除，不进回收站**）：

| 操作 | 删除内容 | 之后要做什么 |
|---|---|---|
| 某个客户端 → 删除 | 该客户端的 `staging`、`state`、`raw`、缓存快照，以及 `out` 中它的会话/消息 | 知识汇总与脑图已被清空，重新「知识汇总」 |
| 知识汇总与脑图 → 清空汇总 | `out/knowledge` 与 `out/mindmap` | 对话保留，重新「知识汇总」 |
| 全部重置 | `raw`、`staging`、`state`、`out`、旧版 `graph`、`cache`（保留登录态 `pw-*` 与 `llm.local.json`） | 从采集开始重跑 |
| 产物行末尾「删」 | 单个文件（仅限 `out/` 内） | 无 |

删除接口只接受 `data/` 下白名单目录，路径会先规范化再校验，挡掉 `..` 与越界路径；
任务运行中拒绝删除，避免与采集/汇总并发写同一批文件。

> 点击操作后，日志区会立即显示 `[请求] 正在执行 <操作>…`，日志标题行的状态徽章显示 `运行中 · 操作名`。
> 任务运行中按钮会变灰，再次点击会提示“已有任务在运行”；显示“连接中断”说明启动窗口已关闭，重新执行 `start.bat` 即可。

## 命令行

```powershell
python -m aichatexport --help
```

| 命令 | 作用 |
|---|---|
| `detect` | 侦测客户端、profile、调试端口 |
| `launch --product yuanbao` | 带 `--remote-debugging-port=9222` 启动客户端（已运行时会提示先退出） |
| `sniff --product doubao` | 现场捕获接口，用于补全配置 |
| `harvest --product yuanbao --mode cache` | 采集（`auto/cdp/replay/cache/ui`；`auto` 不含 `ui`） |
| `normalize` | staging → 标准 JSONL（默认合并全部客户端，`--product` 只处理一个） |
| `knowledge` | 知识汇总：逐会话摘要 + 跨会话主题合并 → `data/out/knowledge` |
| `mindmap --formats html,md,mm,xmind` | 基于知识汇总生成脑图（LLM 归纳层次，失败回退规则大纲） |
| `export` | 导出 Markdown 到 `data/out/markdown` |
| `verify` | 按验收清单自检 |
| `pipeline --product yuanbao` | 采集 → 归一化 → 知识汇总 → 脑图 → 验收 |
| `serve` | 启动本地 Web 控制台 |

典型流程：

```powershell
python -m aichatexport detect
python -m aichatexport harvest --product yuanbao --mode cache
python -m aichatexport pipeline
python -m aichatexport verify
```

## 知识汇总

```powershell
python -m aichatexport knowledge
```

输出：

```
data/out/knowledge/
├── knowledge.json          # 完整结构化数据（会话摘要 + 主题 + 来源）
├── index.md                # 主题与会话清单
├── <主题>.md               # 每个主题的要点，标注来源会话
└── conversations/          # 每个会话的摘要 / 步骤 / 注意事项
```

汇总分两级：先按会话提炼（以助手回答为主体，用户提问只作背景），再按主题跨会话合并去重。
每条要点保留 `conv_ids`，可回溯到具体会话。

## Markdown 导出

```powershell
python -m aichatexport export
# 或指定目录
python -m aichatexport export --out D:\somewhere\md
```

输出：

```
data/out/markdown/
├── index.md
└── <标题>-<conv_id>.md
```

单个文件包含会话元信息、按角色（用户/助手/系统/工具）分段的消息正文、附件链接与参考引用。

## 数据目录

```
data/
├── raw/          # 原始响应，便于离线重放
├── staging/      # 采集层产出的中间 JSONL
├── state/        # 断点（列表游标、已完成会话）
├── out/          # 标准对话库 + 知识汇总 + Markdown + 脑图
└── cache/        # 客户端缓存快照、sniff 结果、LLM 缓存
```

`data/` 已在 `.gitignore` 中排除，不会进入版本库。

便携版默认把数据放在程序目录的 `data\`；该目录不可写时自动改用
`%LOCALAPPDATA%\AIchatExport\data`，启动窗口会打印实际路径。

## 配置

- `config/yuanbao.yaml` / `config/doubao.yaml` / `config/ima.yaml` / `config/qwen.yaml`：接口路径、分页方式、字段映射、角色枚举、缓存与 UI 选择器

豆包的接口路径未内置，需要先抓取再回填：

```powershell
python -m aichatexport launch --product doubao
python -m aichatexport sniff --product doubao --seconds 60
```

把打印出的 `path / method` 填进 `config/doubao.yaml` 的 `api.list` / `api.detail`。

### LLM 汇总（需自行配置）

知识汇总与脑图要用大模型，必须自己填一个 API Key。**程序不自带任何密钥**；
未配置也能用，此时两者直接走规则抽取（要点较简略），流程不中断。

最省事的方式是在控制台「3 · 汇总与脑图」顶部的**大模型配置**卡片里填接口地址、模型与 API Key，
点「保存」（可再点「测试连接」验证）。配置只写入本机 `data/llm.local.json`，不会上传。

命令行或不便操作界面时，也可以用环境变量：

```powershell
$env:AI_MEMORY_LLM_BASE_URL="https://api.deepseek.com/v1"
$env:AI_MEMORY_LLM_API_KEY="sk-..."
$env:AI_MEMORY_LLM_MODEL="deepseek-chat"
python -m aichatexport knowledge
```

或直接编辑 `data/llm.local.json`（便携版推荐，该目录已被 `.gitignore` 排除）：

```json
{
  "base_url": "https://api.deepseek.com/v1",
  "api_key": "sk-...",
  "model": "deepseek-chat",
  "timeout": 120
}
```

优先级：环境变量 > `data/llm.local.json`（没有内置配置）。
设 `AI_MEMORY_LLM_DISABLE=1` 可强制离线。
LLM 请求按 `模型 + prompt 版本 + 文本` 哈希缓存（`cache/llm-summary` 与 `cache/llm-mindmap`），
重复运行不重复计费；单次请求超时默认 **120 秒**。

## 测试

```powershell
python -m unittest discover -s tests -v
```

覆盖（85 项）：分页终止/断点续跑、时间戳归一、跨来源去重、V8 解码、LevelDB WAL、
知识汇总（结构约束、主题合并、来源映射、降级）、脑图层级约束与 LLM 大纲解析、Markdown 导出、
Web 控制台接口与路径穿越拦截、数据清理（按客户端/单文件/清空汇总/全部重置）、便携启动器、
千问 CDP 分派与豆包跳过 CDP 的降级路径、LLM 配置装载/保存/清除/校验与 `/api/llm` 接口。

## 边界与已知限制

- **只处理本人账号**；凭证不落库，导出物不含 cookie/token
- 本地缓存只包含客户端实际拉取过的内容，未打开的会话不在其中
- 豆包只有 `cache` 可用：本地缓存里有什么就还原什么（实测曾提取 30 会话 / 166 条消息；客户端重写缓存后可能只剩最近几个会话且无正文，需要先在客户端打开会话再采集）；在线采集不可用——其 HTTP 由 Electron 主进程代发（`agw-js-conv: str`、`encoding=utf-8`），CDP 能抓到响应但重放一律返回 `712010202 参数错误`
- ima 的本地缓存不含会话正文；桌面端**主动屏蔽**了远程调试（实测传 `--remote-debugging-port=9222/9333` 端口都不监听，`--remote-debugging-port=0` 也不生成 `DevToolsActivePort`），CDP 不可用，在线采集改走**网页版会话**（Playwright + 系统 Edge，首次运行会打开浏览器等待登录）
- 千问桌面端 `cache` 只能还原首页会话列表（无正文）；正文有两条路——`cdp`（点「启动客户端（调试端口）」后用 9225 端口直连桌面端，复用登录态，实测可拿全部正文）或 `replay`（网页版会话，首次需登录）
- 网页版没有本地缓存，只能走 L3 UI 自动化；`auto` 不会自动进入 L3，需显式 `--mode ui`
- 客户端已运行时 `launch` 会直接提示先退出（单实例会忽略调试参数），不再空等端口
- Chrome 127+ 的 app_bound cookie 无法离线解密；L1 会自动回退到调试端口取 cookie（需 Playwright）
- 便携版未做代码签名，部分机器可能触发 SmartScreen / 杀软提示
- Playwright 未打进便携包；需要 L0/L3 或 ima / 千问 在线采集时按 `AichatExport使用说明.md` 单独安装
- 不修改客户端二进制、不 hook 进程、不绕过付费与权限
- 汇总质量取决于模型：长会话按 16000 字分段（最多 5 段）后合并，极端长文可能丢失细节
- 主题合并由 LLM 按语义归并（失败时退回按标题归并），命名差异很大的主题可能仍分成多个条目
