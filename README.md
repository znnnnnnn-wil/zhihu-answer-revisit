# 知乎旧答案回访

Chrome / Edge 扩展。打开知乎技术教程时自动检查版本变化，侧栏列出需更新的原文、受影响版本和改法，也可手动重查或选段求助。

## 产品文档

[产品设计文档](docs/product-design.md)记录了用户流程、AI 查证和早期共享设计。当前侧栏聚焦教程版本提醒，不再展示旧共享或读者确认。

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

插件默认连接 `http://127.0.0.1:8000`。后端部署到云端后，在侧栏点击「服务设置」，填写 HTTPS 服务根地址（例如 `https://api.example.com`）并保存；也支持反向代理路径前缀（例如 `https://example.com/revisit`，后端路由应位于 `/revisit/api/...`）。允许访问该站点后，检查会将教程正文发送到选定服务；选段求助只发送选中原文和表单内容。切换地址后可重新检查。「填入本机地址」可恢复默认值，点击保存后生效。

AI 检查需要配置模型，设置 `ZHIHU_ACCESS_SECRET` 后可通过知乎全网搜索查找版本依据，详见[后端说明](backend/README.md)。资料不足或检查只覆盖部分正文时，侧栏会明确提示。

已有服务器但没有域名时，可按[服务器测试部署说明](deploy/README.md)通过 SSH 转发连接云端后端。实际验收范围见[服务器测试记录](docs/server-test-2026-11-13.md)。
