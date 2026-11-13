# 知乎旧答案回访

Chrome / Edge 扩展。在知乎文章或具体回答旁显示已有勘误，也可以主动检查教程或结合报错诊断某一步。

## 产品文档

[产品设计文档](docs/product-design.md)包含已确认的用户流程、页面交互、AI 查证、勘误共享规则、技术方案、验收标准和当前开发进度。

## 本地体验

需要 Python 3.10+ 和 Node.js 22+。在仓库根目录启动后端：

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r backend\requirements.txt
.\.venv\Scripts\python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

另开终端构建插件：

```powershell
cd extension
npm install
npm run build
```

在 Chrome 或 Edge 的扩展管理页面打开开发者模式，选择「加载已解压的扩展程序」，选择 `extension/.output/chrome-mv3`。打开或刷新[知乎 OCR 示例文章](https://www.zhihu.com/en/article/3307371035)，找到 `collections.Iterable` 所在代码块，点击「有更新」查看改法和 Python 官方依据。

插件默认连接 `http://127.0.0.1:8000`。后端部署到云端后，在侧栏点击「服务设置」，填写 HTTPS 服务根地址（例如 `https://api.example.com`）并保存；也支持反向代理路径前缀（例如 `https://example.com/revisit`，后端路由应位于 `/revisit/api/...`）。按浏览器提示允许访问该站点后生效。检查时正文片段和报错会发送到选定服务。切换地址会清除旧结果并重新加载勘误；已有建议需重新检查后分享。「填入本机地址」可恢复默认值，点击保存后生效。

后端启动时载入一条预置勘误。复现记录只覆盖 Python 3.10.11 中的 `Iterable` 判断片段。AI 检查需要配置模型，设置 `ZHIHU_ACCESS_SECRET` 后可通过知乎全网搜索自动查找官方依据，详见 [后端说明](backend/README.md)。缺少搜索配置时，检查范围会限定为已整理的迁移文档和可选补充材料。用户主动点「对我有效，分享给其他读者」后，修订会保存到当前后端的 SQLite，并对连接同一后端的浏览器可见。

已有服务器但没有域名时，可按[服务器测试部署说明](deploy/README.md)通过 SSH 转发连接云端后端。实际验收范围见[服务器测试记录](docs/server-test-2026-11-13.md)。
