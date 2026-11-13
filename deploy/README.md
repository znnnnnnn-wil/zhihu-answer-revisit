# 无域名服务器测试

适用于 Ubuntu 24.04 和 systemd。服务使用专用用户，只监听服务器的 `127.0.0.1:18080`。插件通过 SSH 转发连接服务器，沿用现有本机地址权限。

## 部署

将仓库中的 `backend/` 和 `deploy/` 上传到服务器的同一目录，执行：

```sh
sudo apt-get update
sudo apt-get install -y python3-venv
sudo sh deploy/install.sh
sudoedit /etc/zhihu-revisit/server.env
sudo systemctl restart zhihu-revisit
```

PyPI 连接较慢时，可将安装命令替换为 `sudo env PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple sh deploy/install.sh`。本次服务器测试使用该镜像完成依赖安装。

在环境文件中填写模型密钥和可选的知乎 Access Secret。密钥保留在服务器的权限为 `0600` 的文件中。服务不会自动读取项目根目录的 `.env`。

代码位于 `/opt/zhihu-answer-revisit`，SQLite 位于 `/var/lib/zhihu-revisit/corrections.sqlite3`。重新运行安装脚本会保留现有环境文件和数据库。启动状态用 `systemctl status zhihu-revisit` 查看，日志用 `journalctl -u zhihu-revisit -n 50` 查看。

## 连接插件

在自己电脑的终端运行，替换账号和服务器 IP，登录后保持终端打开：

```powershell
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:28080:127.0.0.1:18080 账号@服务器IP
```

将插件「服务设置」改为 `http://127.0.0.1:28080`。这里的本机端口通过 SSH 通向服务器，实际分析和数据库都在云端。每台测试电脑需要建立自己的连接。本机 28080 被占用时，可换一个空闲端口，并同步修改插件地址；右侧的服务器端口仍用 18080。此方式用于开发测试，面向评委的直接安装体验仍需提供可访问的服务地址。

## 验收

```powershell
Invoke-RestMethod 'http://127.0.0.1:28080/api/corrections?url=https%3A%2F%2Fwww.zhihu.com%2Fen%2Farticle%2F3307371035'
```

查询预置勘误可验证连接。另需实际调用分析接口，并分享一条新记录，重启服务后从独立连接查询，才能分别验证模型和数据库持久化。根路径 `/` 返回 404 属正常情况。
