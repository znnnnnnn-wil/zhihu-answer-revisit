# 勘误查询后端

在项目根目录运行以下命令。需要 Python、FastAPI、Pydantic v2 和 Uvicorn，SQLite 使用 Python 标准库。

```powershell
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

启动会在 `backend/corrections.sqlite3` 初始化数据库并幂等写入一条预置勘误。可用环境变量 `ZHIHU_CORRECTIONS_DB` 指定数据库文件。

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/corrections?url=https%3A%2F%2Fwww.zhihu.com%2Fen%2Farticle%2F3307371035'
```

`GET /api/corrections?url=...` 返回 `corrections` 数组。中英文知乎专栏链接按同一个文章 ID 查询，具体回答按回答 ID 查询。URL 的查询参数和锚点不影响匹配。未录入或无法识别的网址返回空数组。OCR 勘误由人工录入。

读者核验建议后可主动调用 `POST /api/corrections`，传入 `sourceUrl`、`quote`、`summary`、`affectedVersions`、`suggestion`、`evidenceUrl` 和可选的 `verifiedEnvironment`。接口返回 `{ "correction": ... }`，相同内容重复提交会返回同一条记录。共享记录标记为 `reader-confirmed`，表示读者确认。

插件为每个服务派生浏览器私有的 `X-Revisit-Owner` 凭据。查询和分享响应中的 `canWithdraw` 表示当前浏览器能否撤回该记录；`DELETE /api/corrections/{id}` 核对该凭据后撤回本人的读者分享，重复撤回返回成功。旧版无凭据记录需由维护者核对处理。侧栏按文章、原句、具体原因、适用范围、改法和依据区分共享记录；同一句里的其他问题仍独立展示，相同内容优先显示已复现记录，同时保留本人的撤回入口。

`POST /api/analyze` 接收 `sourceUrl`、`segments: [{ id, text }]` 或单条 `quote`，以及可选的 `errorReport`、`targetEnvironment` 和 `evidence: [{ url, excerpt }]`。响应包含 `findings: [{ segmentId, quote, summary, affectedVersions, suggestion, evidenceUrl }]`。服务端会核对每条引用在输入片段中存在，并且依据链接属于已提供的来源。已内置 `collections.Iterable` 的 Python 官方迁移依据，其他案例可附上查到的来源。

分析需要 `ZHIHU_LLM_BASE_URL`（兼容 OpenAI 的 API 根地址，通常以 `/v1` 结尾）、`ZHIHU_LLM_API_KEY` 和 `ZHIHU_LLM_MODEL`。配置后，分析会将请求内的公开内容片段、错误报告和依据提交给模型服务。未配置时接口返回 503，勘误查询与分享可独立运行。

设置 `ZHIHU_ACCESS_SECRET` 后，同步片段接口先生成最多两个检索词，通过知乎官方全网搜索接口查找对应官方站点的版本变更，再核对片段。整篇检查采用下述有界查证流程。此密钥来自知乎数据开放平台，和模型密钥各自配置。

未配置搜索密钥时，整篇检查从已整理的 Python `collections.Iterable`、Pydantic `BaseSettings` / `dict()`、pandas `append()` 说明及用户补充材料开始，仍可读取其中受信站点的正文。缺少更多来源时按现有材料核对并说明覆盖范围。模型生成的原文引用必须出现在输入片段中，来源链接必须来自已取得的依据。

插件通过 `POST /api/checks` 发起整篇检查，随后查询任务状态；服务端按每批最多 24 段、16000 字符调用分析业务，单段最多 6000 字符。每次最多提取 100000 字符，超出时显示尚未检查的字符数。可停止检查并保留已完成的结果。


## 模块与验证

- `main.py`：组装应用，在 lifespan 中初始化数据库、创建并关闭任务管理器。
- `api.py` / `analysis.py`：同步接口与独立的片段分析、选区诊断业务。整篇任务和接口复用同一分析函数。
- `checks.py`：`CheckManager` 管理单个应用实例的任务、容量、缓存、停止和线程池，路由通过依赖取得当前实例。
- `corrections.py`：共享勘误的模型、SQLite 初始化/迁移、查询、分享和撤回。
- `llm.py` / `source.py`：统一模型配置、调用与错误信息，以及知乎内容 URL 规则。
- `evidence.py`：内置迁移依据与官方站点搜索。

任务仍保存在单个进程的内存中，部署请保持一个 Uvicorn worker；服务重启会清空检查任务，SQLite 中的共享勘误保留。关闭应用会停止任务、取消排队任务，并等待已发出的请求按其超时结束后释放线程。

在项目根目录执行 `python -m unittest discover -s backend -p "test_*.py"` 运行后端回归测试。测试需要额外安装 `httpx`（FastAPI TestClient 的依赖）；模型和搜索均使用替身，无需密钥或外部联网。

## 整篇检查的 Agent 协作

`POST /api/checks` 由程序调度三个角色，标题与适用范围会传给下游：

1. `research.py` 查证 Agent 根据正文和已有依据决定检索、读取或结束，跨批次共享来源缓存。
2. `analysis.py` 分析 Agent 根据取得的材料提出提醒，每条保留服务器身份、原文位置和局部改法。
3. `review.py` 复核 Agent 在所有批次结束后核对依据与具体变化，可提出一次定向补查并再次复核。

`workflow.py` 控制交接和取消。每篇最多4个搜索查询、6个正文地址、6次查证规划；查证的90秒为软预算，不包含分类、分批分析与最终复核。系统 DNS 和已发出的请求仍可能等到其超时。复核最多两次，失败、输入超限或缺少正文时保留原始提醒，并通过 `reviewMessage` 说明未完成的归并。

`reference_fetch.py` 仅访问明确受信的 HTTPS 域名。可用 `ZHIHU_REFERENCE_HOSTS` 追加其他领域官方域名，以空格或逗号分隔，例如 `official.example.com`；不接受 URL 或通配符。这是来源配置，无需预登记每条版本变化。正文读取上限1MB，给模型的相关内容最多3000字符。

依据区分内置概述、读者材料、搜索摘要和实际抓取正文。只有实际正文及能匹配的原句可用于归并。语义是否支持结论仍由复核模型判断，程序检查不能证明语义正确。

返回的 `findings` 始终保留逐处结果，`groups` 仅引用可确认属于同一变化的多个 finding ID。相同链接、版本或引文都不足以归并；不同问题可位于同一段原文。问题组只在当前检查中生成，不维护易过时的领域规则库。同步 `/api/analyze` 与选区诊断保留原有调用方式。
## 内容事实核查

整篇检查请求可传入 `checkFacts: true`。扩展的「核查内容」和自动检查会启用该选项，
按标题及正文里的公开事实查找原始来源，跳过个人经历和主观评价。

返回的 `factChecks` 保留原文位置，并区分 `supported`、`contradicted` 和 `unverified`。
只有取得来源正文、核对发布者关系并通过原句与语义复核的冲突说法才会标记原文。
同一问题归并后保留全部位置。旧版请求可继续使用原有的版本核查。

事实核查每次最多保留 8 条说法、读取前 8 个批次，并使用 90 秒查证预算。
达到上限或核查失败会返回 `factCoverageLimited: true`，侧栏会说明覆盖不完整。
可通过 `ZHIHU_FACT_REFERENCE_HOSTS` 补充优先使用的原始发布方域名。
模型也可提出其他领域的候选站点，仍需通过公开地址与来源关系复核。
