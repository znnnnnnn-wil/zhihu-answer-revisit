# 知乎教程版本检查后端

在项目根目录运行以下命令。需要 Python、FastAPI、Pydantic v2 和 Uvicorn，SQLite 使用 Python 标准库。

```powershell
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

启动会在 `backend/corrections.sqlite3` 初始化数据库并幂等写入一条预置勘误。可用环境变量 `ZHIHU_CORRECTIONS_DB` 指定数据库文件。

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/corrections?url=https%3A%2F%2Fwww.zhihu.com%2Fen%2Farticle%2F3307371035'
```

以下接口供旧客户端使用。`GET /api/corrections?url=...` 返回 `corrections` 数组。中英文知乎专栏链接按同一个文章 ID 查询，具体回答按回答 ID 查询。URL 的查询参数和锚点不影响匹配。未录入或无法识别的网址返回空数组。OCR 勘误由人工录入。

读者核验建议后可主动调用 `POST /api/corrections`，传入 `sourceUrl`、`quote`、`summary`、`affectedVersions`、`suggestion`、`evidenceUrl` 和可选的 `verifiedEnvironment`。接口返回 `{ "correction": ... }`，相同内容重复提交会返回同一条记录。共享记录标记为 `reader-confirmed`，表示读者确认。

插件为每个服务派生浏览器私有的 `X-Revisit-Owner` 凭据。查询和分享响应中的 `canWithdraw` 表示当前浏览器能否撤回该记录；`DELETE /api/corrections/{id}` 核对该凭据后撤回本人的读者分享，重复撤回返回成功。旧版无凭据记录需由维护者核对处理。

`POST /api/analyze` 接收 `sourceUrl`、`segments: [{ id, text }]` 或单条 `quote`，以及可选的 `errorReport`、`targetEnvironment` 和 `evidence: [{ url, excerpt }]`。响应包含 `findings: [{ segmentId, quote, summary, affectedVersions, suggestion, evidenceUrl }]`。服务端会核对每条引用在输入片段中存在，并且依据链接属于已提供的来源。已内置 `collections.Iterable` 的 Python 官方迁移依据，其他案例可附上查到的来源。

分析需要 `ZHIHU_LLM_BASE_URL`（兼容 OpenAI 的 API 根地址，通常以 `/v1` 结尾）、`ZHIHU_LLM_API_KEY` 和 `ZHIHU_LLM_MODEL`。配置后，分析会将请求内的公开内容片段、错误报告和依据提交给模型服务。未配置时接口返回 503，勘误查询与分享可独立运行。

## 整篇检查

扩展向 `POST /api/checks` 发送 `sourceUrl`、标题和正文 `text`，再轮询任务。后端也接受旧客户端传入的 `segments`。正文最多 100,000 字符，通常一次通读，超过 32,000 字符时优先按段落边界分开。使用正文请求时，正文长度决定分批。旧客户端的片段请求仍沿用原先的分批流程。

1. 首次模型调用通读正文，同时识别软件教程并列出可能受版本变化影响的具体步骤。自动任务会跳过无技术教程的文章。旧客户端仍可传 `checkFacts`，任务只检查教程版本。
2. 只对疑点收集来源。配置 `ZHIHU_ACCESS_SECRET` 后可通过知乎全网搜索检索，无需维护教程来源域名列表。还可读取候选中的参考文档并使用内置迁移资料。抓取使用公开 HTTPS 地址，限制请求时长和响应体，重定向时重新检查目标。
3. 复核模型根据原文上下文和来源内容判断是否发出提醒。程序校验结果格式、引用的来源 ID 和原文定位。通过的提醒直接返回版本范围、改法和来源链接。采用正文请求时，提醒使用 UTF-16 字符偏移定位。资料不足或只完成部分正文时，侧栏显示状态提示。

复核是独立模型调用。设置 `ZHIHU_REVIEW_LLM_MODEL` 可选用不同模型，使用另一服务商时同时设置 `ZHIHU_REVIEW_LLM_BASE_URL` 和 `ZHIHU_REVIEW_LLM_API_KEY`。缺省值继承初筛模型配置。

## 模块与验证

- `main.py`：组装应用，在 lifespan 中初始化数据库、创建并关闭任务管理器。
- `api.py` / `analysis.py`：同步片段分析与选区诊断。
- `checks.py` / `article_check.py`：管理整篇检查任务、正文初筛、疑点取证和独立复核。
- `corrections.py`：共享勘误的模型、SQLite 初始化/迁移、查询、分享和撤回。
- `llm.py` / `source.py`：统一模型配置、调用与错误信息，以及知乎内容 URL 规则。
- `evidence.py`：内置迁移依据与官方站点搜索。

任务仍保存在单个进程的内存中，部署请保持一个 Uvicorn worker；服务重启会清空检查任务，SQLite 中的共享勘误保留。关闭应用会停止任务、取消排队任务，并等待已发出的请求按其超时结束后释放线程。

在项目根目录执行 `python -m unittest discover -s backend -p "test_*.py"` 运行后端回归测试。测试需要额外安装 `httpx`（FastAPI TestClient 的依赖）；模型和搜索均使用替身，无需密钥或外部联网。
