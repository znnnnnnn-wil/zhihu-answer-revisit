# 知乎旧答案回访

> 旧教程不一定写错了，可能只是软件版本变了。

**知乎旧答案回访**是一款面向知乎技术教程读者的 Chrome / Edge 扩展。它帮你在原帖里看清：**哪一步在新版本里会失效、从哪个版本开始、该怎么改，以及依据在哪里。**

## 解决什么问题

当你跟着几年前的教程安装依赖、写配置或复制示例代码，跑不通时很难第一时间分清：是自己操作错了，还是教程用的接口已经被移除？往往得离开原帖，在报错、搜索结果和新旧文档之间来回对照。

扩展把**原文、受影响版本、改法和参考来源**放在同一张卡片里。点击卡片可回到对应代码，不用把整篇文章复制给 AI，也不用仅凭发布时间判断教程是否过时。

## 两种用法

| 场景 | 怎么用 | 会得到什么 |
| --- | --- | --- |
| **开始跟做前：这篇教程还能照着写吗？** | 打开知乎专栏文章或具体回答，点「检查教程版本」。也可开启自动检查。 | 经查证需要更新的步骤会出现在「版本提醒」里，包括原文、受影响版本、修改建议和参考来源。 |
| **卡在某一步：这段写法真的有问题吗？** | 选中原文，展开「我遇到了问题」，点「读取选中原文」，写下疑问或粘贴报错，再点「判断问题」。 | 直接判断选中内容；有问题时给改法，缺少关键信息时说明需要补什么。运行环境和参考资料可选。 |

### 真实案例：Pandas 教程里的 `append()`

[《Pandas loc[] 查询数据行和列》](https://zhuanlan.zhihu.com/p/408572173)演示了如何用 `DataFrame.append()` 拼接选中的行。这不是 `.loc` 失效：**Pandas 2.0 移除的是 `DataFrame.append()`，应改用 `pd.concat()`**。[Pandas 2.0 官方变更记录](https://pandas.pydata.org/docs/whatsnew/v2.0.0.html#removal-of-prior-version-deprecations-changes)

```python
pd.concat([df.loc[:5], df.loc[[10]], df.loc[15:30:2]])
```

这里用 `df.loc[[10]]` 让单行选择仍返回 `DataFrame`，按行拼接并保留索引。

## 怎么判断，哪些不判断

整篇检查先从正文找出可能受版本影响的步骤，再围绕这些疑点收集参考资料并复核。后端校验原文引用和来源链接，只展示复核明确判定需要更新的条目。资料不足或只检查了部分正文时，侧栏会提示，不会把「暂没发现」说成「整篇都没问题」。

产品聚焦软件、依赖和工具升级带来的兼容变化，**不做整篇事实核查，也不会实际运行示例或修改知乎原帖**。如果只是想问某段描述是否准确，可用选段求助；没有版本变化，不应被算作版本提醒。

## 本地试用

需要 Python 3.10+、Node.js 22+，以及一个兼容 OpenAI API 的模型服务。以下命令以 Windows PowerShell 为例。

### 1. 启动后端

在仓库根目录执行。将示例值替换成自己的配置，密钥只设在终端环境中，不要提交到仓库。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r backend\requirements.txt
$env:ZHIHU_LLM_BASE_URL = 'https://your-model-provider.example/v1'
$env:ZHIHU_LLM_API_KEY = '你的 API 密钥'
$env:ZHIHU_LLM_MODEL = '你的模型名称'
.\.venv\Scripts\python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

如需通过知乎全网搜索补充版本依据，可在启动前设置 `ZHIHU_ACCESS_SECRET`。更多配置见[后端说明](backend/README.md)。

### 2. 构建并加载扩展

在仓库根目录另开一个终端：

```powershell
cd extension
npm.cmd ci
npm.cmd run build
```

在 Chrome 或 Edge 的扩展管理页面开启开发者模式，选择「加载已解压的扩展程序」，选中 `extension/.output/chrome-mv3`。打开上面的 Pandas 教程，点扩展图标打开侧栏，再点「检查教程版本」。

### 3. 连接服务

扩展默认连接 `http://127.0.0.1:8000`。使用云端后端时，在「服务设置」填写 HTTPS 服务根地址（支持反向代理路径前缀），保存并授权访问。开发测试也可按[服务器测试部署说明](deploy/README.md)通过 SSH 转发接入。

整篇检查会将读取到的教程正文发送给所选服务；选段求助会发送选中原文和填写的内容。服务根据配置调用模型处理，请勿在问题或报错中粘贴密钥等敏感信息。

## 项目结构

- [`extension/`](extension/)：基于 WXT 和 Vue 的浏览器扩展，读取正文、显示侧栏和定位原文。
- [`backend/`](backend/)：基于 FastAPI 的服务，负责教程检查、资料收集、复核和选段判断。
- [`docs/`](docs/)：设计与测试记录。[产品设计文档](docs/product-design.md)包含早期共享方案；当前侧栏不展示旧共享或读者确认入口。
