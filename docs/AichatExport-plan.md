# AIchatExport 项目方案（v3.3 · 移除内置 LLM 密钥，改为用户自行配置）

> 更新时间：2026-11-26
> 对应代码：`d:\AIchatExport`（仓库 `https://cnb.cool/wltz001/AIchatExport`，main 分支）
> 状态标记：✅ 已实现　⚠️ 部分实现　❌ 未实现
>
> v3.3：**移除内置 LLM 密钥**，改为用户自行配置（单套配置，不做多模型切换）：
> 1. `llm.py` 删除 `DEFAULT_LLM_CONFIG`，优先级简化为 `AI_MEMORY_LLM_*` 环境变量 > `data/llm.local.json` > 无；
>    未配置时知识汇总与脑图**直接走规则抽取**，不阻塞、不弹窗。
> 2. 新增配置接口：`GET/PUT/DELETE /api/llm` 与 `POST /api/llm/test`（保存校验、密钥掩码回显、
>    连接测试）；密钥只落本机 `data/llm.local.json`，不经 `/api/run` 传递，也不写任务日志。
> 3. 控制台「3 · 汇总与脑图」顶部新增**大模型配置**面板：未配置时橙色高亮并自动展开，
>    带操作提示与「保存 / 测试连接 / 清除配置」按钮。
>
> v3.2：四个客户端的在线采集能力逐个实测后定型（详见 3.9 / 3.10 / 3.11）：
> 1. 千问桌面端**接受调试端口**（9225）：新增 `launch` 动作与控制台「启动客户端（调试端口）」，
>    `cdp` 对千问特殊分派到 `qwenweb.harvest(cdp_url=...)`，复用桌面端登录态直采正文，
>    实测 4 会话 / 30 消息；`cache` 另可还原首页会话列表（`qw_cache_sidebar`）。
> 2. ima **主动屏蔽远程调试**（传参也不监听、不生成 `DevToolsActivePort`），
>    豆包请求由 **Electron 主进程代发**（重放返回 `712010202`），两者配置 `api.cdp_supported: false`，
>    `auto` 自动跳过 L0，显式选 `cdp` 时给出改用 `cache` / `replay` 的指引。
> 3. 豆包本地缓存内容随客户端行为变化（曾 30 会话 / 166 消息，重写缓存后只剩 4 会话 / 0 消息），
>    文档改为如实描述，并提示「先在客户端打开会话再退出采集」。
>
> v3.1：控制台与加工层按实际使用反馈调整：
> 1. 「开始采集」与「归一化」合并为**开始采集并归一化**，只处理下拉框选中的那一个客户端；
>    任务日志跨任务累积，归一化后列出可汇总话题序号，脑图产物以 `/files/...` 链接写入日志、可点击打开。
> 2. 控制台**移除「一键全流程」**（CLI `pipeline` 保留）；「全部重置」移到顶栏；
>    状态徽章移到任务日志标题行，按状态配色。
> 3. LLM **默认内置混元**（`hy4-flash`），开箱即用（该内置密钥已在 v3.3 移除，改为用户自行配置）；`AI_MEMORY_LLM_DISABLE=1` 可强制关闭；
>    请求超时默认 **120 秒**；调用失败才降级为抽取式摘要。
> 4. 脑图**只保留主题视图**，由 LLM 把主题要点归类、合并成有层次的大纲（失败回退规则大纲），
>    缓存独立为 `data/cache/llm-mindmap`。
> 5. 知识汇总与脑图的信息量上限整体放宽（见 6.2 / 7.2）。
> 6. 知识汇总支持**会话范围序号**（`1` / `1,3` / `1-5`），自动跳过无正文、无实质回答的会话。
> 7. 千问桌面端（目录名 `Qianwen`）可侦测；安装路径在候选目录落空时回退**卸载注册表**。
>
> v3.0：**移除知识图谱**（实体/关系/社区发现/ontology/trace），改为两级**知识汇总**：
> 逐会话摘要（以助手回答为主体）→ 跨会话主题合并 → 主题脑图。
> 处理区为 ① 知识汇总 → ② 生成脑图（归一化已并入采集步骤）。
>
> v2.5：控制台新增数据清理（按客户端删除 / 单文件删除 / 清空汇总 / 全部重置），
> 删除为直接删除，路径白名单校验，任务运行中拒绝删除。
>
> v2.4：归一化支持限定范围（`normalize --product` / 控制台勾选项），默认仍合并全部客户端。
>
> v2.3：L1 在 app_bound 加密时自动回退 CDP 取 cookie；`launch` 前置检查已运行进程；
> `auto` 降级链不再包含 L3，UI 兜底仅在显式 `--mode ui` 时执行；新增 ima 与千问客户端配置。
> v2.2：项目名称统一为 **AIchatExport**，Python 包名与命令入口统一为 `aichatexport`。
> v2.1：增补 Windows 便携版（内置 Python 运行时）与一键启动器。
>
> 本版在 v1 方案书基础上，按真实代码与实测结果做了修正。v1 中若干"看起来可行"的假设
> 在落地时不成立（尤其是 L0 签名与 L2 读取方式），这里如实改写。

---

## 0. v1 → v2 主要修正

| 主题 | v1 方案 | v2 实际实现 | 原因 |
|---|---|---|---|
| L0 签名 | 页面内 `fetch` 自动带签名 | **先监听真实 XHR，克隆请求头模板，再用模板分页** | 浏览器的 fetch 只自动带 cookie/UA，业务签名头由应用拦截器生成 |
| L2 读取 | `plyvel` + `v8serialize` | **纯标准库** LevelDB（WAL + SSTable + Snappy）与 V8 反序列化 | 两个包在 Windows / Python 3.13 上装不上；值为 V8 二进制而非 UTF-16 明文 |
| 降级链顺序 | 固定 L0→L1→L2→L3 | 按"调试端口开/关"分支，**L2 与 L0 互斥** | L2 要求客户端退出，L0 要求运行 |
| 元宝字段 | `data.messages`、`role` | `data.convs`、`speaker`、`speech`、`speechesV2`、`hasMore`、`maxIndex` | 实测（Chromium 157 / 2026-11） |
| 豆包缓存 | Local Storage 存正文 | **只有会话列表，消息体为空** | 实测（Chromium 147 / 2026-11），正文需 L0/L1 在线拉 |
| 图存储 | kuzu + sqlite-vec | **SQLite**（默认）+ Cypher 导出；向量库未接入 | kuzu 安装成本高；个人规模 SQLite 足够 |
| 幂等 | 累加频次、不删旧边 | **每次全量重写汇总与脑图** | 避免重复运行导致计数膨胀 |
| 脑图渲染 | markmap-cli / XMind 库 | 自包含 HTML + 直接构造 XMind zip + FreeMind XML | 不引入 Node / CDN |
| 命令入口 | `python -m harvest`、`python -m graph.extract` | `python -m aichatexport <subcommand>`（v3.0 移除 graph 子命令） | 统一包入口 |
| 界面 | 未提及 | 新增本地 Web 控制台 `serve` 与 Markdown 导出 `export` | 日常使用与交付需要 |
| 交付形态 | 仅源码 | 新增 Windows 便携版：`start.bat` + `launcher.py` + 内置 Python 运行时 | 让不装 Python 的人双击即用 |
| 项目命名 | 未统一（`ai-memory` / `ai_memory`） | **AIchatExport** / 包名与命令 `aichatexport` | 品牌、包名、命令入口统一 |

---

## 1. 总体判断

"导出全部历史"仍然拆成三件事，但第三件的落地方式有调整：

| 子问题 | 本质 | 难度 | v2 状态 |
|---|---|---|---|
| 拿到全量数据 | 复现客户端完整分页序列 | 中高 | ✅ 四级采集 + 断点 + 列表变体 |
| 解析成结构 | 统一 schema，还原角色/顺序/时间 | 低中 | ✅ JSONL + 时间归一 + 去重 |
| 生成知识汇总与脑图 | 逐会话摘要 + 主题合并 + 渲染 | 中 | ✅ LLM/降级摘要 + LLM 主题脑图 |

**关键认知（修正）**：想要全量，必须让客户端（或它的身份）把每一页都请求一遍；但"以客户端身份"不等于"在页面里裸 fetch"——必须复用客户端真实请求的头（含签名）。所以 L0 的核心是**请求模板复用**。

实测基线（本机，2026-11）：

```
元宝（WebView2 157.0.4341.60）：本地缓存可还原 30 会话 / 166 消息（2026-11 复测）
豆包（Chromium 147.0.7727.149）：本地缓存内容随客户端行为变化（曾提取 30 会话 / 166 消息，
重写缓存后只剩 4 会话 / 0 消息）；在线不可用（见 3.11）
ima（Chromium 150.0.7871.5553）：本地缓存无对话正文，改走网页会话（3 会话 / 8 消息）
千问（桌面端 Qianwen 5.3.0.311，自定义安装路径）：桌面端 CDP 实测 4 会话 / 30 消息
```

### 1.1 支持的智能体（明确范围）

本版明确支持以下 4 个智能体，名称与 `config/<product>.yaml`、CLI `--product`、
控制台下拉框保持一致：

| 智能体 | product | 客户端 / 入口 | 接入方式 | 状态 |
|---|---|---|---|---|
| **豆包**（Doubao） | `doubao` | 桌面客户端（Chromium） | 本地缓存 + CDP / 凭证重放 | ✅ 缓存实测；正文需在线 |
| **腾讯元宝**（Yuanbao） | `yuanbao` | 桌面客户端（WebView2） | 本地缓存 + CDP / 凭证重放 | ✅ 实测 40 会话 / 142 消息 |
| **ima**（ima.copilot） | `ima` | 桌面客户端 + 网页版 | 网页会话（Playwright + Edge） | ✅ 实测 3 会话 / 8 消息 |
| **千问**（Qwen） | `qwen` | 桌面客户端（Qianwen）+ 网页版 | 网页会话 + 逐会话捕获消息响应；桌面端可侦测 | ✅ 实测 4 会话 / 8 消息 |

不在上述名单内的产品，需要先补 `config/<product>.yaml` 并完成接口/字段确认，
当前版本不承诺可直接采集。

---

## 2. 总体架构

```
┌──────────────────────────────────────────────────────────────┐
│ 采集层（按端口状态选择，可独立运行）                            │
│  L0 CDP 请求模板 → L1 凭证重放 → L2 本地缓存 → L3 网页兜底      │
└───────────────────────────┬──────────────────────────────────┘
                            ↓
┌──────────────────────────────────────────────────────────────┐
│ staging/<product>/*.jsonl（采集层产物，带 collect_method）      │
└───────────────────────────┬──────────────────────────────────┘
                            ↓
┌──────────────────────────────────────────────────────────────┐
│ 归一化层：out/conversations|messages|attachments.jsonl         │
└───────────────────────────┬──────────────────────────────────┘
                            ↓
┌──────────────────────────────────────────────────────────────┐
│ 加工层：逐会话摘要 → 主题合并                                │
└───────────────┬───────────────────────────────┬──────────────┘
                ↓                               ↓
┌──────────────────────────┐      ┌──────────────────────────────┐
│ 存储层：knowledge.json    │      │ 渲染层：脑图 HTML/MD/MM/XMind │
│ + 主题/会话 Markdown      │      │ + Markdown 导出               │
└──────────────────────────┘      └──────────────────────────────┘
```

设计原则（保持）：

1. 采集与加工解耦：采集只产出 JSONL，加工不关心来源。
2. 每一级可独立运行，不依赖全链路成功。
3. 幂等：任何一级重复跑不产生重复数据。
4. 证据可回溯：每条要点都能指回 `conv_id`（必要时到 `msg_id`）。

新增原则：

5. 配置驱动：接口路径、字段映射、分页方式、角色枚举都在 `config/*.yaml`，代码不硬编码。
6. 失败可见：任务日志、`gaps`、`verify` 报告都要能说明"为什么少"。

---

## 3. 采集层

### 3.1 决策树与实际调度 ✅

v1 的树没有表达"L2 与 L0 互斥"。实际调度（`harvest/orchestrator.py`）：

```
端口已开放（cdp_open=True）
  → L0 cdp → 失败或覆盖不足 → L1 replay → L2 cache（auto 下客户端运行中会跳过）

端口未开放（cdp_open=False）
  → L2 cache（要求客户端未运行）
  → L1 replay（读 Cookies 库；解不开且端口未开 → 报错并提示带端口启动）
  → L0 cdp（会明确提示端口未开）
```

- `auto` 模式：客户端运行中时**跳过 L2**，避免 LevelDB 撕裂。
- `auto` 链**不包含 L3**：L3 会打开浏览器并等待人工登录，只在显式 `--mode ui` 时执行；
  自动链全部无数据时输出提示，由用户决定是否改用 UI。
- 每一级产出都落 staging，后续降级不会回滚已采数据。
- 覆盖率达标（应有消息的会话 ≥99%）后停止降级。

### 3.2 环境侦测 ✅

实现：`harvest/detect.py`，只读探测。

较 v1 增强：

- **多候选路径**：`config/*.yaml` 的 `profiles` 列表逐个尝试，不再写死单一目录。
- **IndexedDB / Local Storage 用 glob**：不假设库名（实测豆包有 5 个库、元宝 2 个）。
- **进程检测**：Windows `tasklist` 判断客户端是否运行，供 L2 前置检查。
- **端口检测**：socket 连接 `127.0.0.1:<cdp_port>`；`api.cdp_supported: false` 的客户端
  （ima 屏蔽远程调试、豆包主进程代发）在 `auto` 里跳过 L0。
- **加密信号**：读取 `Local State` 的 `os_crypt.app_bound_encrypted_key`。
- **版本与安装路径**：`Last Version`、`launch.install_candidates`；
  候选目录全部落空时回退**卸载注册表**（HKCU/HKLM 的 `Uninstall`），
  用 `DisplayIcon` 的 exe 名匹配 `process_names`，或以 `DisplayName == display_name` 完整匹配；
  没有 `InstallLocation` 时用图标所在目录兜底（豆包的 `DisplayIcon` 是 `.ico`），自定义安装路径也能识别。

实测输出示例：

```
元宝  profile=C:\Users\...\com.tencent.yuanbao\EBWebView\Default
      IndexedDB 2 个库，LocalStorage 有，Cookies 有，157.0.4341.60
豆包  profile=C:\Users\...\Doubao\User Data\Default
      IndexedDB 5 个库，147.0.7727.149
ima   profile=C:\Users\...\ima.copilot\User Data\Default
      IndexedDB 6 个库，150.0.7871.5553
千问  profile=C:\Users\...\Qianwen\User Data\Default
      IndexedDB 4 个库（含 https_www.qianwen.com），5.3.0.311
      安装目录为自定义路径，由注册表回退识别为 D:\qianwen\QianwenApp\qianwen.exe
```

### 3.3 L0：CDP 请求模板复用 ✅

#### 3.3.1 原理修正

v1 写"页面内 fetch 自动带签名"——**不成立**。浏览器只自动附加 cookie、UA、Referer；
`a_bogus`、`msToken`、`X-Bogus`、`x-request-id` 等由应用 JS 拦截器生成。

实际做法：

1. 连接 CDP 后监听真实 XHR/fetch；
2. 过滤 `/api/` 且含 `conversation|session|message|chat` 的请求；
3. 克隆完整请求头（去掉 `host`、`content-length`、`cookie` 等浏览器禁改项）；
4. 用该模板在页面上下文里发后续分页请求。

对应代码：`harvest/cdp.py` 的 `capture_templates()` / `CDPTransport`。

#### 3.3.2 开调试端口 / 启动

| 客户端 | 方式 | 实现状态 |
|---|---|---|
| 元宝 WebView2 | `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9222` | ✅ `aichatexport launch --product yuanbao` |
| 豆包 Chromium | 启动参数 `--remote-debugging-port=9222` | ✅ `aichatexport launch --product doubao` |
| 兜底 | 访问 `http://127.0.0.1:9222/json/version` | ✅ |

> 删除 v1 的 `--inspect=9222` 建议：那是 Node inspector，不是 Chromium CDP，端口协议不同。

启动前会做进程前置检查（`cli.py` 的 `cmd_launch`）：若客户端已在运行而端口未开放，
直接返回码 2 并提示"客户端是单实例，参数会被忽略，请先完全退出"，不再空等端口。

若端口被禁：直接跳过 L0，不注入 DLL、不改主程序。

#### 3.3.3 分页采集器（结束条件补全）

v1 只判 `has_more/cursor`，实际会死循环或漏页。`harvest/runner.py` 的终止条件：

- `items` 为空 → 停
- `has_more == False` → 停
- 游标为空且非 offset 分页 → 停
- 游标未前进（与上一页相同）→ 停并记录 note
- offset 分页：`offset += len(items)`
- 详情：`offset >= total` 或 `len(batch) < limit` 或 `has_more == False`
- 最大页数保护（列表 500，详情 400）
- 每页原始响应落 `data/raw/`

限速与退避：列表 1 req/s、详情 1.2 req/s，30% 抖动；403/429/5xx 按 30s→120s→600s 退避，三次失败停机并保存断点。

#### 3.3.4 接口发现 ✅

已实现 `python -m aichatexport sniff --product <p>`：

- 监听 60–90 秒，期间人工滚动列表、打开会话、搜索；
- 打印 method/path/status/content-type/响应开头；
- 结果保存为 `data/cache/<product>-sniff.json`；
- 同时输出可直接粘贴的 yaml 片段（`path` / `method`）。

#### 3.3.5 元宝适配器（实测字段，已更新）

接口（路径以配置为准，未在线复验的会在 yaml 注释中标注）：

```
GET /api/user/agent/conversation/v3/list       会话列表（cursor 分页）
GET /api/user/agent/conversation/list_im       列表变体
GET /api/user/agent/conversation/listq         列表变体
GET /api/user/agent/conversation/v1/detail     会话详情（conv_id + offset/limit=30）
GET /api/user/agent/conversation/promptSug     推荐问题（忽略）
GET /api/v5/accountLogic/token/refresh         登录态续期
```

详情响应实际结构（`data.convs`，不是 `data.messages`）：

```json
{
  "data": {
    "id": "0O7w1itaYgy",
    "title": "SMB连通性排查方法",
    "hasMore": false,
    "maxIndex": 12,
    "firstRepliedAt": 1781940167.0,
    "lastRepliedAt": 1781940971.0,
    "convs": [
      {"id": "0O7w1itaYgy_1", "speaker": "human", "speech": "……", "createTime": 1781940167.0},
      {"id": "0O7w1itaYgy_2", "speaker": "ai", "speech": null,
       "speechesV2": [{"content": [{"type": "text", "msg": "……"}]}]}
    ]
  }
}
```

字段映射（`config/yuanbao.yaml`）：

| 目标字段 | 来源 |
|---|---|
| `conv_id` | `data.id` |
| `title` | `data.title` / `data.sessionTitle` |
| `message_count` | `data.maxIndex` |
| `created_at` / `updated_at` | `data.firstRepliedAt` / `lastRepliedAt` |
| `msg_id` | `data.convs[].id` |
| `role` | `speaker`（`human` / `ai`） |
| `content` | `speech`，为空时取 `speechesV2[].content[].msg` |
| `ts` | `createTime` |
| `refs` | `speechesV2[].content[].docs`（搜索引用） |

`speaker=ai` 的消息正文**通常不在 `speech`**，而在 `speechesV2` 里，这是 v1 没覆盖的。

#### 3.3.6 完整性要点（保持 + 补充）

- 以 detail 接口为准，不用 SSE 拼接。
- 保留 `msg_id`，跨页去重与增量同步的唯一键。
- `maxIndex` 可作为消息总数预期值。
- 缺失 `msg_id` 时用 `sha1(conv_id+role+ts+content)[:16]` 生成稳定 ID（`msg_id_synthetic=true`）。
- 缺失 `ts` 的消息按相邻消息线性插值，标 `ts_estimated=true`。

### 3.4 L1：凭证重放 ⚠️（代码完成，未在线复验）

#### 3.4.1 凭证来源（修正实现）

| 顺序 | 来源 | 状态 |
|---|---|---|
| 1 | `Network/Cookies` + DPAPI + AES-GCM（首选） | ✅（需 `cryptography`） |
| 2 | Playwright `context.cookies()`（含 httpOnly） | ✅ 作为回退：Cookies 库解不开时经 CDP 读取（`cookies_from_running_client`） |
| 3 | Local Storage / IndexedDB token | ❌ 未实现自动注入 |
| 4 | 刷新接口续期 | ❌ 未自动调用 |

#### 3.4.2 Cookie 解密（修正细节）

v1 用 `pycryptodome`，实际改用 `cryptography`（可选依赖）。新增处理：

- `v20` 前缀 = 应用绑定加密 → 抛 `AppBoundCookieError`，L1 自动改用调试端口里的 CDP cookie；
  端口未开时才向上抛错，并提示用 `launch` 带端口启动客户端（不做 DBSC 逆向）。
- Chrome 130+ 明文前有 32 字节 `SHA256(host_key)` → 先尝试剥离再 UTF-8 解码。
- DPAPI 的 `CryptUnprotectData` 显式设置 `argtypes/restype`，否则 64 位下指针会被截断。
- 读取前复制 `Cookies`（含 `-wal/-shm`）到临时目录，避免文件锁。

#### 3.4.3 签名探测（修正假阴性）

v1 只看状态码；200 但空 body 也会被判"L1 可用"。实际实现（`harvest/replay.py`）：

- 基线请求必须 200；
- 逐个摘除配置里的签名头（`auth.signature_headers`）；
- 判定条件：状态码变化 **或** 响应体长度 < 20；
- 输出 `签名必需: xxx` 或 `L1 可用`，不可用则建议 L0。

#### 3.4.4 重放采集

复用同一个 `HarvestRunner`，只是传输层换成 `requests.Session`：

- 断点、去重、排序、限速全部与 L0 一致；
- 请求头优先取 sniff 捕获结果（保证 UA / Referer / sec-ch-ua 一致）；
- 401 → `AuthExpired` 停机；403 风控 → 退避；404 → 提示配置失效。

### 3.5 L2：本地缓存 ✅（v1 方案不可行，已重写）

#### 3.5.1 前提

必须先完全退出客户端，再复制快照解析。实现只复制必要目录：

`Local Storage`、`IndexedDB`、`Network`、`Cookies`、`Local State`、`Last Version`。

#### 3.5.2 实测差异（修正 v1 表格）

| | 豆包 | 元宝 |
|---|---|---|
| 引擎 | Chromium 套壳 | WebView2 |
| 聊天主库 | `chrome_doubao-chat_0.indexeddb.leveldb`（约 2.7 MB） | `https_tencent.yuanbao_0.indexeddb.leveldb`（约 7.1 MB） |
| 实际内容 | **只有会话列表元数据**，`messages` 为空数组 | 按接口缓存的响应（`cacheKey = 接口路径\|参数`） |
| 消息正文 | 不在本地缓存 | `data.convs` 内，V8 序列化 |
| Local Storage | 配置/埋点/多语言，**不是聊天正文** | 配置与少量状态 |
| `.indexeddb.blob` | 0 字节 | 0 字节 |

结论：v1 说"豆包正文在 Local Storage（UTF-16 明文）"不成立。

#### 3.5.3 LevelDB 读取（不再依赖 plyvel）

自实现 `harvest/leveldb_read.py`：

- WAL（`.log`）记录解析：32KB block、7 字节头、FULL/FIRST/MIDDLE/LAST 分片；
- SSTable（`.ldb`）解析：footer → index block → data block；
- Snappy 解压（LevelDB block compression=1）；
- 前缀压缩 key 还原、sequence/type 取最新值；
- 合并 `.ldb` 与 `.log`，按 sequence 取每个 key 的最新值。

兼容 `plyvel` 存在时优先用它（可选项），不存在则走上述实现。

#### 3.5.4 V8 反序列化（新增）

`harvest/v8decode.py` 实现 V8 ValueSerializer 的最小解码器，覆盖：

- object / dense array / sparse array / map / set；
- one-byte / two-byte / utf8 字符串；
- int32（zigzag）/ uint32 / double / bool / null / undefined / date / regexp / arraybuffer / 反向引用。

关键实测细节：

- 版本 16（Chromium 147/157）的 two-byte string **长度按字节数写**，不是字符数；
- `kPadding = 0x00`，会出现在任意位置做对齐，必须跳过；
- 对象结束 `{` 后跟 `numProperties`，数组结束 `$` 后跟 `numProperties + length`；
- 反序列化可能产生**循环引用**，写 JSONL 前必须裁剪（`safe_raw`）。

#### 3.5.5 缓存还原流程

1. 遍历 IndexedDB 所有 value，优先 `v8decode.loads`；
2. 若对象含 `cacheKey`，解析出接口类型、`conv_id`、`offset`、`limit`；
3. `cacheKey` 含 `detail` → 按详情响应解析；含 `list` → 按列表响应解析；
4. 详情里的 `data` 同时生成会话元数据（标题/时间/消息数）；
5. 无 `cacheKey` 时退回启发式：含 `conversations` / `convs` 字段即识别。

实测结果：

```
元宝：40 会话 / 142 消息（AI 正文与搜索引用均还原）
豆包：6 会话 / 0 消息
```

未覆盖：约 26/71 个元宝缓存值因不支持的标签（类型化数组视图等）跳过；豆包 283 条短二进制记录不是会话数据。

#### 3.5.6 L2 的定位（保持）

- 只能拿到客户端拉取过的内容；
- 可捞到 compaction 前的历史残留（未做专门的"已删除消息"挖掘）；
- 零网络、零风控，适合作为第一优先级的离线入口；
- 豆包只适合补会话元数据，正文需 L0/L1。

### 3.6 L3：UI 自动化 ⚠️

实现：`harvest/ui_auto.py`，**仅网页版**（Playwright 持久化 profile）。

- 只在显式 `--mode ui`（或控制台手动选择 `ui`）时执行，`auto` 链不进入 L3；
- 滚动会话列表直到连续 3 次无新增；
- 逐条打开，等待消息快照连续两次一致；
- 点击"展开"、等待 loading 消失；
- 选择器来自 `config/*.yaml` 的 `ui` 段，可覆盖。

v1 的 Windows 原生 UIA（`uiautomation` / `pywinauto`）**未实现**，理由：易碎、依赖分辨率与主题，
且网页版已可用。

### 3.7 突破翻页上限的手段（实现状态）

| 手段 | 状态 | 说明 |
|---|---|---|
| 时间分片 | ❌ | 配置未提供 start/end 参数，未实现 |
| 搜索枚举 | ❌ | 未实现 |
| 列表变体交替 | ✅ | `api.list_variants` → `HarvestRunner.run(variants=...)`，分页池合并去重 |
| 分享/导出接口 | ❌ | 未实现 |
| ID 段扫描 | ❌ | 未实现 |
| 多 profile 合并 | ❌ | 侦测支持多候选，但未做跨 profile 合并 |

### 3.8 稳定性与反风控 ✅

| 措施 | 实现 |
|---|---|
| 限速 | `RateLimiter`：列表 1 req/s、详情 1.2 req/s，30% 抖动 |
| 退避 | 30s → 120s → 600s，超过即 `StopHarvest` 并保存断点 |
| 会话保持 | 复用同一 cookie / 请求模板 |
| 指纹一致 | UA/Referer/sec-ch-ua 来自真实请求模板，不随机 |
| 网络一致 | 不做 IP 轮换 |
| 可观测 | 每页原始响应落盘、`gaps` 记录、状态文件、`last-report.json` |

### 3.9 ima（新增，网页会话接入）

本机实测：Chromium 150.0.7871.5553，profile
`%LOCALAPPDATA%\ima.copilot\User Data\Default`，cookie 域 `ima.qq.com`。

- 桌面端**不接受** `--remote-debugging-port`：实测 9222/9333 端口均不监听，
  进程命令行里能看到该参数（主进程与 renderer 都有），显式补 `--user-data-dir` 也无效，
  传 `--remote-debugging-port=0` 同样不生成 `DevToolsActivePort`，且无企业策略拦截
  → 属于客户端主动屏蔽，CDP 不可用；配置里记了 `api.cdp_supported: false`，`auto` 会跳过 L0；
- 本地缓存与 Local Storage 只有扩展/登录态，**不含对话正文**；
- 改为网页会话：Playwright 持久化 profile 打开 `https://ima.qq.com/`，
  监听页面自身的 `/cgi-bin/` 请求，克隆 `x-ima-cookie`（含 `IMA-TOKEN`）与
  `x-ima-bkn`，再在页面上下文用 `fetch` 调接口（无逐请求签名）。

实测接口：

| 用途 | 接口 | 请求要点 |
|---|---|---|
| 会话列表 | `/cgi-bin/history/get_history_list` | `{limit, filter:3, cursor, conditions}`，返回 `histories/is_end/next_cursor/total_size` |
| 会话详情 | `/cgi-bin/session_logic/get_session` | `{session_id, msgs_limit}`，`msgs_limit` 上限 **20** |
| 更早消息 | `/cgi-bin/session_logic/get_message` | `{session_id, limit, last_ts}`，返回 `msgs/last_ts/is_end` |

字段：会话取 `ai_session.{id,title,update_ts}`；消息取
`qa_msg.question.text`（用户）与 `qa_msg.format_answer.answer`（助手，
值是 JSON 字符串，需要再取一层 `Text`），`qa_msg.create_ts` 为毫秒时间戳。

本机实测结果：3 个会话 / 8 条消息，`normalize`/`export` 正常。
`filter:3` 的 `total_size` 会包含非会话记录，实际只返回 AI 会话，属正常现象。

### 3.10 千问（桌面端 CDP + 网页会话）

桌面端（夸克内核 Chromium）目录名为 `Qianwen`：profile 固定在
`%LOCALAPPDATA%\Qianwen\User Data\Default`，与安装路径无关；进程名 `qianwen.exe`。
桌面端缓存可侦测到 IndexedDB / Local Storage / Cookies；
`cache` 能还原**首页会话列表**（Local Storage 键 `qw_cache_sidebar:<uid>:first-page-sessions`，
字段 `sessionId/summary/createTime/updatedTime`），不含消息正文，记录标 `partial=True`。

桌面端**接受 `--remote-debugging-port`**（实测 Chrome/144 内核，端口 9225），
因此 `cdp` 通道对千问做特殊分派：连上 `http://127.0.0.1:9225` 后复用网页会话的解析逻辑
（`qwenweb.harvest(cdp_url=...)`），直接采集桌面端登录态下的全部会话与正文，
不另开浏览器、不需要二次登录；只断开 CDP 连接，不关闭用户客户端。
控制台的「启动客户端（调试端口）」= `launch` 动作，负责带参启动并轮询端口。

实测：4 会话 / 30 消息，归一化与话题列表正常，全程约 66 秒。

网页版 `https://www.qianwen.com/qianwen/`，接口在 `chat2-api.qianwen.com`：

| 用途 | 接口 | 要点 |
|---|---|---|
| 会话列表 | `POST /api/v2/session/page/list` | `{limit, next_token, sort_field}`，返回 `data.list/data.next_token` |
| 会话详情 | `POST /api/v1/session/get` | `{session_id}` |
| 消息列表 | `GET /api/v1/session/msg/list` | **带动态签名**（nonce/timestamp/sign） |

- 会话列表请求必须带完整 query（`biz_id=ai_qwen&chat_client=h5&device=pc&...&ut=<deviceid>`），
  否则返回 `code=10001`；
- 消息列表签名不硬算：采集时逐个打开 `/chat/<session_id>`，监听页面自身的
  `msg/list` 响应并向上滚动加载更早消息；
- 归一化：用户文本取 `request_messages[]` 中 `mime_type=text/plain` 的 `content`；
  助手正文优先 `text/markdown` / `text/plain`，否则取 `multi_load/iframe` 的 `content`；
  `req_id` + `pos` 作为去重键，`created_at` 为毫秒时间戳。

本机实测：4 个会话 / 8 条消息，`normalize`/`export` 正常。

### 3.11 豆包（本地缓存可用，在线采集不可用）

实测结论（2026-11，Chromium 147.0.7727.149）：

- **本地缓存可用但不稳定**：实测曾还原 30 会话 / 166 条消息（正文完整）；
  客户端重写缓存后只剩最近 4 个会话、且不含正文。缓存里有什么就还原什么。
- **CDP 能连通**：`--remote-debugging-port=9222` 有效，可见
  `chrome://doubao-launcher`、`chrome://doubao-chat`、`chrome://doubao-background` 三个页面。
- **业务接口为 `/im/` 前缀**（不是 `/api/`）：`/im/chain/recent_conv`（列表）、
  `/im/chain/single`（消息）、`/im/conversation/info`（标题）。
- **但请求无法重放**：豆包的 HTTP 由 Electron 主进程代发，请求头带
  `content-type: application/json; encoding=utf-8`、`agw-js-conv: str`、
  `referer: https://www.doubao.com/`。用页面 `fetch`、`context.request`、Python `requests`
  重放同一请求体，均返回 `status_code=712010202 参数错误`。
- **捕获也不稳定**：接口只在冷启动或数据未缓存时触发，刷新页面常常捕获不到。

结论：豆包不提供 `cdp`/`replay` 在线通道，`auto` 实际只会落到 `cache`；
缓存里没有的会话，需先在客户端里打开一次再退出，然后重新 `cache` 采集。
`sniff --product doubao` 仍可用来观察接口变化，但产物不能直接用于重放。

---

## 4. 统一数据模型

### 4.1 实际目录布局

```
data/
├── raw/<product>/list|detail/*.json     # 原始响应（含 url/status/cursor 元信息）
├── staging/<product>/
│   ├── conversations.jsonl
│   ├── messages.jsonl
│   └── attachments.jsonl
├── state/
│   ├── yuanbao.json                     # 列表游标、已完成会话、部分进度
│   └── yuanbao-last-report.json
├── out/
│   ├── conversations.jsonl
│   ├── messages.jsonl
│   ├── attachments.jsonl
│   ├── manifest.json                    # 计数、来源统计、覆盖率
│   ├── markdown/                        # Markdown 导出
│   ├── knowledge/                       # knowledge.json / index.md / 主题与会话 .md
│   └── mindmap/                         # 脑图渲染
└── cache/                               # 快照、sniff 结果、LLM 缓存
```

### 4.2 conversations.jsonl（实际字段）

```json
{
  "schema_version": "1.0",
  "source": "yuanbao_pc",
  "conv_id": "0O7w1itaYgy",
  "title": "SMB连通性排查方法",
  "created_at": 1781940167,
  "updated_at": 1781940971,
  "message_count": 12,
  "model": "hunyuan_gpt_175B_0404",
  "is_deleted": false,
  "collect_method": "cache",
  "collect_at": 1795480000,
  "partial": true,
  "sources": ["cache", "cdp"]
}
```

说明：

- `message_count` = `max(服务端声明, 实际条数)`，便于发现缺失；
- `partial=true` 表示该会话只拿到部分数据（缓存页、列表元数据）；
- `sources` 记录合并过的采集方式。

### 4.3 messages.jsonl（实际字段）

```json
{
  "schema_version": "1.0",
  "source": "yuanbao_pc",
  "conv_id": "0O7w1itaYgy",
  "msg_id": "0O7w1itaYgy_1",
  "parent_id": null,
  "role": "user",
  "content_type": "text",
  "content": "帮我看看，能联通 smb 192.168.31.204 吗",
  "content_md": "",
  "ts": 1781940167,
  "seq": 0,
  "refs": [{"type": "citation", "url": "https://...", "title": "..."}],
  "attachments": [],
  "edited": false,
  "collect_method": "cache",
  "msg_id_synthetic": false,
  "ts_estimated": false,
  "raw": {"裁剪后的原始字段": "..."}
}
```

| 字段 | 说明 |
|---|---|
| `role` | `user` / `assistant` / `system` / `tool` |
| `content_type` | `text` / `markdown` / `code` / `image` / `file` / `card` / `mixed` |
| `seq` | 会话内序号，排序后重排为 0..n-1 |
| `refs` | `url` 或 `citation`（元宝搜索引用带 title） |
| `msg_id_synthetic` | id 是否由内容哈希生成 |
| `ts_estimated` | ts 是否插值而来 |
| `raw` | 原始字段，限深 3 层、打断循环引用 |

### 4.4 缺失字段与排序（实现）

- 无 `msg_id` → 稳定哈希 ID；
- 无 `ts` → 按 seq 顺序继承前一条时间作为排序键，再做线性插值；
- 时间戳单位自动归一：秒 / 毫秒 / 微秒 / 纳秒 / ISO 字符串；
- 详情返回 `desc` 时先整体反转，再按 `ts + seq` 稳定排序；
- 同秒消息用 `seq` 保序。

### 4.5 幂等与重建

- staging 按主键去重追加，`compact()` 重写；
- `out/*.jsonl` 每次从 staging 全量重建，排序确定，字节级可复现；
- CLI `normalize` 默认合并 `data/staging/` 下**全部已采集客户端**，`--product <p>` 只重建一个；
  控制台没有独立归一化按钮：**「开始采集并归一化」采集完后只归一化下拉框选中的那个客户端**，
  已在总库里的其他客户端数据保持不变，不会被重复合并；
- 归一化结束会在任务日志列出可汇总话题（按更新时间倒序，1=最新），序号可直接填进
  「知识汇总」的会话范围；
- 汇总与脑图每次全量重写，主题改名不会残留孤儿文件；
- `verify` 会重跑一次 normalize 并比较哈希验证幂等。

---

## 5. 清洗与规范化

| 项 | v1 | 实际 |
|---|---|---|
| 富文本 | 卡片/引用/表格/代码转 MD | ✅ HTML→MD（lxml，缺失时正则兜底），代码块保留语言 |
| 内部标记 | 删 `[[...]]`、`<search>` | ✅ 另加 `<thinking>`、`<\|...\|>`、`{{...}}`、`[](@mark_underline=1)` |
| 多模态 | 存 URL + 本地路径 + 哈希 | ⚠️ 只存 URL/名称/att_id，未下载、未算 sha256 |
| 去重 | `conv_id+msg_id`，优先级 cdp>replay>cache>ui | ✅ 同优先级取正文更完整者，附件取并集 |
| 统计 | `meta` 中写语言/长度 | ⚠️ 只写 manifest 计数与覆盖率 |
| 脱敏 | 手机号/身份证等可配置替换 | ❌ 未实现 |
| 导出加密 | 可选 AES | ❌ 未实现（靠 `data/` 不入库 + 本地控制） |

---

## 6. 知识汇总（v3.0，取代知识图谱）

> v3.0 起移除知识图谱（实体/关系/社区发现），改为**两级知识汇总**：
> 先逐会话提炼要点，再跨会话按主题合并。理由：个人对话的价值是“问题 → 方案”的完整结论，
> 切成三元组后语义碎片化，复习时无法直接阅读。

### 6.1 两级汇总

```
out/conversations|messages.jsonl
        │  ① 会话摘要：以助手回答为主体
        ▼
knowledge.conversations[]  (summary / points / steps / pitfalls / topics)
        │  ② 概念归并：近义主题名合并
        ▼
knowledge.topics[]         (summary / points[] + conv_ids)
        │  ③ 渲染
        ▼
out/knowledge/*.md  +  out/mindmap/topic.*
```

汇总范围与过滤（v3.1）：

- 只汇总**有助手的实质回答**的会话：无正文、或助手净回答低于阈值且结构不明的会话直接跳过，
  日志会写明跳过数量；
- 「会话范围」支持 `1` / `1,3` / `1-5`，序号与归一化后日志列出的话题一致
  （按更新时间倒序，1=最新）；留空表示全部；超出范围的序号会被丢弃并提示；
- 改完范围可反复汇总，不需要重新采集。

### 6.2 会话摘要（LLM）

- Prompt 约束：只从助手回答提炼；points 8~14 条、每条 ≤70 字；steps ≤10 步、
  pitfalls ≤6 条；topics 2~5 个、每个 ≤16 字；summary ≤200 字；
- 用户消息只作上下文（用于理解提问意图），不当作知识点；
- 单会话正文 ≤16000 字直接一次调用；超长按消息边界切成 ≤5 段，分段摘要后再合并一次；
- 校验：字符串裁剪、去重、条数上限，非法结构直接回退规则摘要。

### 6.3 主题合并

- 先做一次**主题名归并**：主题名超过 1 个即交给 LLM，把近义名映射到 ≤16 个标准主题
  （要求“不强行归并无关主题”，并保证每个原名都有映射；同一业务对象、同一会话的不同侧面必须合并）；
- 同一主题跨会话合并：把各会话要点编号后（最多 120 条）交给 LLM 合并去重，返回
  `{text, sources[]}`；`sources` 是编号，本地映射回 `conv_id`，越界编号丢弃；
  合并后每条 ≤70 字、最多 12 条，主题综述 ≤160 字；
- 跨主题要点再做一次去重，没有独有要点的主题被丢弃，避免同一批要点挂在多个主题下；
- 合并失败或未配置 LLM 时按文本去重拼接，保证流程不中断。

### 6.4 降级与缓存

- 未配置 LLM：`summary` 取首条助手回答的首句，`points` 取各助手回答的首句，
  `topics` 用会话标题；结果标 `degraded=true`，验收时提示建议配置模型；
- 缓存键：`sha1(model + prompt 版本 + system + user)`，落在 `data/cache/llm-summary/`；
- 配置优先级：`AI_MEMORY_LLM_*` 环境变量 > `data/llm.local.json` > 无（**不再内置任何密钥**，
  未配置即走规则抽取）；控制台「3 · 汇总与脑图」顶部「大模型配置」面板维护这套单例配置，
  对应 `GET/PUT/DELETE /api/llm` 与 `POST /api/llm/test`，密钥仅落本机、只掩码回显；
- `AI_MEMORY_LLM_DISABLE=1` 可强制离线；单次请求超时默认 **120 秒**（`AI_MEMORY_LLM_TIMEOUT`
  或 `llm.local.json` 的 `timeout` 可改），调用失败只降级当前会话/主题，其余照常。

### 6.5 产物

```
data/out/knowledge/
├── knowledge.json          # version / generated_at / model / degraded / counts
│                           # conversations[] / topics[] / warnings[]
├── index.md                # 主题清单 + 会话摘要表
├── <主题>.md               # 主题综述 + 要点（标注来源会话）
└── conversations/<标题>-<conv_id>.md   # 摘要 / 要点 / 步骤 / 注意事项
```

每条要点都带 `conv_ids`，可回溯到 `out/conversations.jsonl` 中的会话。

---

## 7. 脑图与导出

### 7.1 只保留主题视图 ✅

| 视图 | 数据来源 | 实际产物 |
|---|---|---|
| 主题脑图 | 知识汇总 `topics[]` → LLM 归类合并后的大纲 | `topic.html/md/mm/xmind` |

会话脑图与概念/图谱视图已移除（会话细节看 `out/knowledge/conversations/*.md`），
每次生成会清掉未选视图的旧文件，产物面板不再出现 `conversation.*`。

**LLM 汇总（v3.1）**：`mindmap/summarize.py` 把主题与要点带编号发给模型，要求
按业务对象归类、合并近义项、按「是什么 → 怎么做 → 注意什么」分层，节点用 `points:[编号]`
回填来源，本地再映射回 `conv_id`。模型不可用或返回结构非法时回退到规则大纲，
产物 `index.json` 记录 `llm.model / calls / cache_hits / degraded`，任务日志同步打印。

### 7.2 大纲 JSON（实际约束）

- `{title, summary, refs, children}`；
- 规则大纲：层级 ≤ 4，每层 ≤ 10 个节点，标题 ≤ 24 字（超出写 `full_title`）；
- LLM 大纲：层级 ≤ 4，每层 ≤ 10 个节点，标题 ≤ 24 字，节点摘要 ≤ 90 字；
  输入最多 10 个主题 × 12 条要点；
- 超限部分被裁剪，规则大纲记录 `hidden_children` / `truncated`。

### 7.3 渲染（实际方案）

| 格式 | 实现 |
|---|---|
| 交互脑图 | 自包含 HTML（原生 `<details>` 折叠 + 搜索 + 右侧详情），无 CDN/Node |
| `.xmind` | 直接构造 zip：`content.json` + `metadata.json` + `manifest.json` |
| `.mm` | FreeMind XML |
| `.md` / `.json` | Markdown（主题分节 + 要点层级 + 来源汇总）/ 层级 JSON |

未实现：markmap-cli、Obsidian Canvas、ECharts/G6 看板。

### 7.4 知识汇总 Markdown ✅

```
data/out/knowledge/
├── index.md          # 主题清单 + 会话摘要表
├── <主题>.md         # 主题综述 + 要点（标注来源）
└── conversations/    # 会话摘要 / 步骤 / 注意事项
```

每次全量重写，先清理上一轮 `*.md`，避免主题改名后留下孤儿文件。

### 7.5 Markdown 导出（v2 新增）✅

```
data/out/markdown/
├── index.md                 # 标题/消息数/更新时间/跳转
└── <标题>-<conv_id>.md      # 会话元信息 + 按角色分段 + 附件 + 引用
```

- 文件名过滤 Windows 非法字符、合并连续下划线；
- 每次导出先清空旧 `.md`，避免孤儿文件；
- 命令：`aichatexport export [--out DIR]`，或控制台「导出对话 (md)」。

### 7.6 本地 Web 控制台（v2 新增）✅

`python -m aichatexport serve` → `http://127.0.0.1:8765/`

- 环境侦测、采集并归一化、知识汇总、脑图、导出、验收；
- 采集区只有一个主动作：**开始采集并归一化**（只处理当前选中的客户端），可随时「停止采集」，
  已落盘数据保留、再次采集可断点续跑；另有「启动客户端（调试端口）」按钮（= `launch` 动作，
  目前只有千问支持）与「导出对话 (md)」；
- 处理区按 1→2 编号：① 知识汇总 → ② 生成脑图；控制台不再提供「一键全流程」；
- 知识汇总支持按客户端勾选 + 会话范围序号（`1` / `1,3` / `1-5`）；
- 后台单任务 + 跨任务累积日志：知识汇总不会冲掉归一化列出的话题列表；
  日志里的 `/files/...` 渲染成可点击链接，脑图产物可直接点开；
- 状态徽章在**任务日志标题行**（不再是右上角），按 运行中/完成/已停止/失败 配色；
  「全部重置」在顶栏；
- 点击反馈：任务运行中按钮变灰但保持可点击，再次点击提示“已有任务在运行”；
  点击后日志区立即写入 `[请求] 正在执行…`；
  服务断开时提示“连接中断”，避免按钮静默无响应；
- 产物列表可直接打开；
- 仅监听 127.0.0.1，POST 校验 Origin，防跨站触发；
- 便携版：`start.bat` → `launcher.py`，行为如下：
  - 优先 8765，被占用则自动分配空闲端口；
  - 已有实例时只打开浏览器，不重复启动；
  - 程序目录不可写时数据落到 `%LOCALAPPDATA%\AIchatExport\data`；
  - 关闭控制台窗口即退出；
- 构建：`tools/build_portable.ps1` 下载 Python embeddable、安装依赖、复制程序并打 zip
  （成品目录约 46 MB，zip 约 20 MB）；
- 使用说明单一来源：`docs/AichatExport使用说明.md`，构建时复制为便携包内的 `使用说明.txt`。

### 7.7 数据清理（v2.5 新增）✅

实现：`aichatexport/maintenance.py` + `POST /api/delete` + 产物页清理区。

| 范围 | 删除内容 | 级联处理 |
|---|---|---|
| `product` | `staging/<p>/`、`raw/<p>`、`state/<p>-*`、`cache/<p>-*` | 从 `out/*.jsonl` 移除该来源的行，清空 `out/knowledge`、`out/mindmap` 与 `out/markdown` |
| `knowledge` | `out/knowledge` 与 `out/mindmap` | 对话与导出的 Markdown 保留，需重新「知识汇总」 |
| `all` | `raw`、`staging`、`state`、`out`、旧版 `graph`、`cache` | 保留 `cache/pw-*`（登录态）与 `data/llm.local.json`（模型配置） |
| `file` | 单个文件 | 仅允许 `out/` 内，禁止整个目录与 `..` |

安全与一致性：

- 路径先 `replace("\\", "/")` 再 `resolve()`，校验必须位于 `out/` 之下；
- 拒绝在任务运行中删除（409），避免与采集/汇总并发写同一批文件；
- 删除直接生效，不进回收站，由界面 `confirm` 二次确认；
- 删除客户端后汇总产物被移除，必须重新「知识汇总」，避免展示过期数据；
- LLM 响应缓存（`cache/llm-summary`、`cache/llm-mindmap`）属于成本资产，仅在「全部重置」时清除。

---


## 8. 代码结构（实际）

```
d:\AIchatExport\
├── aichatexport/
│   ├── cli.py               # 子命令入口
│   ├── config.py            # 配置/路径
│   ├── server.py            # 本地 Web 控制台（stdlib）
│   ├── maintenance.py       # 数据清理（按客户端/单文件/清空汇总/全部重置）
│   ├── export.py            # Markdown 导出
│   ├── llm.py               # LLM 客户端 + 缓存
│   ├── verify.py            # 验收自检
│   ├── harvest/
│   │   ├── detect.py        # 环境侦测
│   │   ├── cdp.py           # L0：请求模板 + 分页
│   │   ├── replay.py        # L1：cookie 解密 / 签名探测 / 重放
│   │   ├── localcache.py    # L2：快照 + 缓存还原
│   │   ├── leveldb_read.py  # 纯标准库 LevelDB
│   │   ├── v8decode.py      # V8 反序列化
│   │   ├── ui_auto.py       # L3：网页版
│   │   ├── imaim.py         # ima：网页会话 + 接口分页
│   │   ├── qwenweb.py       # 千问：网页会话 + 消息响应捕获
│   │   ├── runner.py        # 分页/断点/去重
│   │   ├── orchestrator.py  # 降级调度
│   │   ├── ratelimit.py     # 限速/退避
│   │   ├── sink.py          # raw/staging 落盘
│   │   ├── state.py         # 断点
│   │   └── adapters/        # base/generic/doubao/yuanbao
│   ├── normalize/           # schema / rich_text / dedup
│   ├── knowledge/           # 会话摘要 / 主题合并 / 大纲（__init__.py + outline.py）
│   ├── mindmap/             # 读取 knowledge → LLM 汇总大纲（summarize.py）→ 渲染 HTML/MD/MM/XMind
│   └── ui/                  # console
├── launcher.py              # 便携版启动器（选端口/单实例/开浏览器）
├── start.bat                # 双击入口（保留控制台窗口，关闭即退出）
├── config/                  # doubao.yaml / yuanbao.yaml / ima.yaml / qwen.yaml
├── tools/
│   └── build_portable.ps1   # 构建内置 Python 的免安装包
├── tests/                   # 79 个单元测试
├── docs/
│   ├── AichatExport-plan.md        # 本文件
│   └── AichatExport使用说明.md      # 面向使用者的操作说明
├── dist/                    # 便携版产物（.gitignore）
├── pyproject.toml
└── README.md
```

适配器实际协议（`harvest/adapters/base.py`）：

```python
class Adapter(Protocol):
    def list_url(self, cursor, limit, path=None) -> str: ...
    def parse_list(self, payload, limit) -> PageResult: ...
    def detail_url(self, conv_id, offset, limit) -> str: ...
    def parse_detail(self, payload, limit) -> DetailPage: ...
    def conversation_record(self, item) -> dict: ...
    def message_record(self, item, conv_id, seq) -> dict: ...
```

产品差异通过 yaml + 少量钩子（`content_hook` / `refs_from` / `attachments_from`）表达。

---

## 9. 实施状态（对照 v1 阶段）

| 阶段 | v1 内容 | 状态 |
|---|---|---|
| P0 | detect + yuanbao + cdp 跑通 | ✅ 代码完成；CDP 需本机开端口复验 |
| P1 | 断点、去重、限速、豆包配置 | ⚠️ 采集框架完成；豆包接口路径仍需 sniff 回填 |
| P2 | L2 离线补全、L3 兜底、降级闭环 | ✅ L2 实测跑通；L3 代码完成未实测 |
| P3 | 图谱、脑图、增量 | ⚠️ v3.0 移除图谱；v3.1 改为知识汇总 + LLM 主题脑图（全量重写，幂等） |
| P4 | 未提及 | ✅ 新增：Web 控制台、Markdown 导出、verify、便携版一键启动、项目命名统一（AIchatExport / aichatexport）、数据清理、79 个测试 |

---

## 10. 失败模式与降级矩阵（实际处置）

| 编号 | 现象 | 根因 | 实际处置 |
|---|---|---|---|
| F1 | 9222 连不上 | 端口未开 | 跳过 L0，按端口状态继续后续阶段（auto 不进入 L3） |
| F2 | cookie 解密失败 | app_bound / v20 | 自动回退 CDP cookie；端口未开则抛错并提示 `launch` 带端口启动 |
| F3 | 401 | 登录态失效 | `AuthExpired` 停机，保存断点 |
| F4 | 403 风控文案 | 频率/指纹 | 退避 3 次后停机，保留断点 |
| F5 | 404 | 接口路径变更 | 提示重新 sniff |
| F6 | 200 空数组 | 游标/参数名错 | 停止分页并记录，不空转 |
| F7 | 列表封顶 | 服务端限制 | 可启用列表变体；时间分片/搜索未实现 |
| F8 | 详情不齐 | offset 上限 | 按 `has_more`/`total` 停止，标 `partial` |
| F9 | 正文为空 | AI 正文不在 `speech` | 从 `speechesV2` 提取 |
| F10 | LevelDB 打不开 | 客户端运行中 | 前置检查直接拒绝 |
| F11 | V8 值解析失败 | 不支持的标签 | 跳过该值，记录到 notes |
| F12 | JSON 循环引用 | V8 对象自引用 | `safe_raw` 限深并打断 |
| F13 | LLM 输出不可用 | 格式/校验失败 | 丢弃该片段，规则层兜底 |
| F14 | 主题碎片化 | 每个会话产出 2~5 个主题名，近义不合并 | 先做一次主题名归并（≤16 个标准主题），再跨主题去重要点，失败保留原名 |
| F15 | auto 全链无数据 | 端口未开 + 缓存为空等 | 输出提示，建议显式 `--mode ui`；不自动弹浏览器 |
| F16 | ima 桌面端 CDP 被禁用 | 启动参数被忽略，不写 DevToolsActivePort | 改走网页会话（Playwright + Edge），克隆 `x-ima-cookie` 后调接口 |
| F17 | 千问 msg/list 带动态签名 | 裸请求签名不稳定 | 逐个打开 `/chat/<id>`，捕获页面自身的 msg/list 响应 |
| F18 | 只改归一化范围无法让多客户端数据分开 | staging 累积，旧数据始终存在 | 控制台增加按客户端直接删除，并级联清空知识汇总与脑图 |
| F19 | 千问侦测不到 profile / 安装路径 | 桌面端目录名是 `Qianwen`，且常装自定义路径 | `profiles` 补 `Qianwen` 候选；安装路径回退卸载注册表 |

---

## 11. 安全与合规（实际）

| 项 | 状态 |
|---|---|
| 只处理本人账号 | ✅ |
| 凭证不落库 | ✅ 不写 JSONL；本次推送也未写入 git 配置 |
| 导出物加密 | ❌ 未实现；依靠本地目录与 `.gitignore` |
| 不上传第三方 | ✅ 采集与导出全离线；LLM 需用户自行配置（密钥只存本机 `data/llm.local.json`），未配置或设 `AI_MEMORY_LLM_DISABLE=1` 时完全离线 |
| ToS 风险提示 | ✅ README 与本文件均有说明 |
| 不修改客户端 / 不 hook | ✅ 只读文件、只连调试端口 |
| 个人数据不入库 | ✅ `data/` 已加入 `.gitignore` |

---

## 12. 验收清单（对应 `aichatexport verify`）

| v1 条目 | 实际检查 | 命令 |
|---|---|---|
| 采集覆盖率 | 有消息会话 / 应有消息会话 ≥ 99%；仅元数据会话单独 INFO | `verify` |
| 消息完整性 | 实收条数 vs `message_count` | `verify` |
| 幂等性 | 重跑 normalize，比较三个 JSONL 哈希 | `verify` |
| 可恢复性 | 检查 `state/*.json` 的游标与部分进度 | `verify`（INFO） |
| 可回溯性 | 每条汇总要点必须带有效 `conv_ids` | `verify` |
| 性能 | 未自动测；LLM 有缓存，重复运行不重复计费 | — |
| 可读性 | 层级 ≤4、每层 ≤10、标题 ≤24 字 | `verify` |

实测（demo 数据）：全部 PASS；真实元宝数据试跑 3 会话：12 个原始主题归并为 3 个，24 条要点全部可回溯。

---

## 13. 命令（实际）

```powershell
python -m aichatexport detect
python -m aichatexport launch --product yuanbao
python -m aichatexport sniff --product doubao
python -m aichatexport harvest --product yuanbao --mode cache
python -m aichatexport normalize
python -m aichatexport knowledge
python -m aichatexport mindmap --formats html,md,mm,xmind
python -m aichatexport export
python -m aichatexport verify
python -m aichatexport pipeline --product yuanbao
python -m aichatexport serve
```

v1 的 `python -m harvest`、`python -m graph.extract`、`python -m mindmap.render` 已废弃；
v2 的 `graph` / `trace` / `neighbors` 在 v3.0 移除。

### 13.1 便携版（Windows，免安装）

```
解压 AIchatExport-portable.zip
→ 双击 start.bat（可选：先双击 创建桌面快捷方式.bat 生成桌面图标）
→ 浏览器自动打开控制台
→ 关闭控制台窗口即退出
```

- 内置 Python 运行时，目标机器无需安装 Python；
- 自动选端口、单实例、数据目录回退；
- 重新构建：`powershell -ExecutionPolicy Bypass -File tools\build_portable.ps1`；
- 面向使用者的完整步骤见 `docs/AichatExport使用说明.md`。

---

## 14. 仍待完成（明确列出）

1. 时间分片、搜索枚举、分享接口、ID 段扫描（翻页上限手段）。
2. L0/L1/L3 的在线实测报告（当前仅验证了降级与错误处理；ima 3 会话 / 8 消息、千问 4 会话 / 8 消息已跑通）。
3. 豆包接口路径回填 + 消息在线采集验证。
4. 附件下载与 sha256、敏感信息脱敏、导出物 AES 加密。
5. 向量检索（sqlite-vec）与语义"找相似观点"。
6. 主题级自动命名之外的知识卡片增强（问答对、决策记录）。
7. Windows 原生 UIA 兜底（`pywinauto`）。
8. 大规模汇总的分批并发（当前串行，40 会话约 20~40 分钟）。
9. 便携包的代码签名与自动更新（当前未签名，可能触发 SmartScreen）。
