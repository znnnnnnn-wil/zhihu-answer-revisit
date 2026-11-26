# 知乎旧答案回访

在知乎跟着技术教程做练习时，这款 Chrome / Edge 扩展可以帮你判断卡在哪一步。打开专栏文章或具体回答，扩展会自动检查教程，在受版本变化影响的代码或步骤旁标出提醒。已经遇到报错时，也可以选中原文，结合自己的环境和报错判断原因。

**[下载桌面浏览器扩展 v0.1.0（ZIP）][download]** · [打开示例教程][tutorial] · [从源码运行](#从源码运行)

## 安装与试用

1. 下载并解压[扩展安装包][download]。在 Chrome 打开 `chrome://extensions/`，或在 Edge 打开 `edge://extensions/`。启用「开发者模式」，选择「加载已解压的扩展程序」，选中直接包含 `manifest.json` 的目录。
2. 打开[示例教程][tutorial]，点击工具栏中的「知乎旧答案回访」，进入侧栏的「服务设置」。填入演示服务地址 `https://59.110.105.35`，点击「保存地址」并允许访问。
3. 刷新教程页，等待自动检查完成，或在侧栏点击「检查教程版本」。在「错误提醒」中查看受影响版本、改法和参考来源。点击提醒标题，可跳到对应代码。

如果 Pandas 示例打不开，可以打开[浅拷贝教程][demo-clock]或[键盘输入教程][demo-input]，再点击侧栏的「检查教程版本」。两篇的演示结果已提前核对，浅拷贝教程有 1 张提醒卡、4 处定位，键盘输入教程有 2 张提醒卡、3 处定位。

自动检查默认开启，可在「服务设置」中关闭。整篇检查会将读取到的教程正文发送给所选后端，选段求助会发送选中的文字和你填写的信息。服务会调用模型处理，请先移除报错中的密钥等敏感信息。

## 跟做前看提醒，卡住时问原文

**例一 · 跟做 pandas 教程。** [《Pandas loc[] 查询数据行和列》][tutorial]先用 `.loc` 选行，再用 `DataFrame.append()` 拼接。pandas 2.0 移除了这个拼接接口。使用该版本的读者可以保留选行步骤，只把拼接改成下面这一行。这里的 `df.loc[[10]]` 保留了单行的 `DataFrame` 结构。[pandas 2.0 官方变更记录][pandas]

```python
pd.concat([df.loc[:5], df.loc[[10]], df.loc[15:30:2]])
```

同一写法在多个代码块出现时，侧栏把提醒合在一起，每个位置都可以单独查看。你也可以在支持确认的提醒上点「我也遇到了」，记录后续检查值得复核的问题。

**例二 · 已经遇到报错。** 如果你复制教程里的一段代码后得到 `AttributeError`，选中那段代码，在侧栏展开「我遇到了问题」，点击「读取选中原文」，粘贴完整报错。可以再补上库的版本，然后点击「判断问题」。选段求助也能处理用法或环境问题。信息不足时，侧栏会告诉你还需要核对什么。

## 提醒是怎样产生的

```mermaid
flowchart TD
    A["知乎文章或回答 · 浏览器扩展"] -->|教程正文| B["FastAPI 整篇检查"]
    B --> C["模型找出疑点并保留上下文"]
    C --> D["查阅迁移资料和公开文档"]
    D --> E["模型复核版本条件和改法"]
    E --> F["程序核对引文位置和引用来源"]
    F --> G["原文标记与侧栏提醒"]
    A -->|选段、疑问或报错| H["FastAPI 选段诊断"]
    H --> I["侧栏显示判断、改法或待补信息"]
```

整篇检查聚焦版本兼容性。模型结合作者指定的版本和示例上下文作判断，程序只接受能匹配本次来源和原文的提醒。证据不足或只检查了部分正文时，侧栏会显示相应状态。代码示例的执行结果仍需在读者自己的环境中验证。

开发中，我们用 Python、FastAPI、React 和 PyTorch 教程各一篇，让 DeepSeek、Qwen 和 GLM 分别检查两轮，共 24 次整篇检查。人工逐条核对位置、版本和改法时，发现模型会建议升级一段在教程指定的 React 17 环境里仍然有效的代码。这个案例说明了复核为什么需要保留上下文。

## 在知乎的使用场景与后续计划

项目源于开发者学习习惯问卷。受访者喜欢跟着完整教程学习，遇到报错却往往要离开原帖，反复查找是环境、用法还是版本出了问题。把证据放回具体段落，让从搜索或收藏回到老帖的读者能继续使用作者的讲解，也能自行判断哪些步骤需要调整。

如果获得知乎认可，我们希望在技术内容中试点站内提醒，把重复反馈整理成带有原文位置和出处的修改建议，推送给作者，由作者决定如何修订。后续再扩展到其他题材，从日期、数字、引文等可以追溯原始来源的陈述做起。

## 从源码运行

下面以 Windows PowerShell 为例。建议使用 Python 3.11 和 Node.js 22.12 或更高版本，并准备兼容 OpenAI API 的模型服务。

在仓库根目录启动后端。将以下三个示例值替换为自己的模型服务配置。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r backend\requirements.txt
$env:ZHIHU_LLM_BASE_URL = 'https://your-model-provider.example/v1'
$env:ZHIHU_LLM_API_KEY = '你的 API 密钥'
$env:ZHIHU_LLM_MODEL = '你的模型名称'
.\.venv\Scripts\python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

另开一个终端，从仓库根目录构建扩展。

```powershell
cd extension
npm.cmd ci
npm.cmd run build
```

在浏览器扩展管理页加载 `extension/.output/chrome-mv3`。扩展的默认服务地址是 `http://127.0.0.1:8000`。如果此前切换到了演示服务，在「服务设置」中改回本地地址即可。配置 `ZHIHU_ACCESS_SECRET` 后，后端还可通过知乎全网搜索补充版本依据。

浏览器端使用 WXT、Vue 和 TypeScript，后端使用 FastAPI。[扩展源码](extension/) · [后端与模型配置](backend/README.md) · [服务器测试部署](deploy/README.md)

[download]: https://59.110.105.35/downloads/zhihu-answer-revisit-0.1.0-e2dea71.zip
[tutorial]: https://zhuanlan.zhihu.com/p/408572173
[demo-clock]: https://www.zhihu.com/en/article/581277955
[demo-input]: https://www.zhihu.com/en/article/602235183
[pandas]: https://pandas.pydata.org/docs/whatsnew/v2.0.0.html#removal-of-prior-version-deprecations-changes
