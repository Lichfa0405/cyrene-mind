# Matrix 03A 独立聊天

从侧栏进入「独立聊天」或打开 `/#chat`。默认只展示未启用提示。记忆中心正文开关与聊天开关相互独立。开启聊天会给当前所有已授权的 Matrix 用户提供同一位所有者的宿主对话能力，仅适用于单人专用实例。

## 本机演示

使用 Linux、Python 3.11+、Node 22，在独立虚拟环境安装 Mind 和 Memory 的测试依赖（含 pytest）。以下命令从 Mind 仓库根执行，假设旁边有可信的 cyrene-memory 检出版本。联调基线为 Memory 183e52b，演示依赖该版 HTTP 测试夹具。

```sh
export PYTHONPATH="$PWD/src"
python -B -m unittest discover -s apps/matrix/tests
node apps/matrix/tests/smoke.cjs
node apps/matrix/tests/chat_smoke.cjs
python -B apps/matrix/docs/demo_chat.py ../cyrene-memory --check
python -B apps/matrix/docs/demo_chat.py ../cyrene-memory
```

最后一条启动临时 Matrix、真实 Memory standalone 进程和本机模型替身。用同机浏览器打开终端显示的回环地址，使用临时 Matrix 口令登录。不要截图或转发口令。仅输入合成消息。模型返回固定回复，其他面板可能缺数据。回车退出并清理临时目录。若浏览器拒绝在回环 HTTP 上保存 Secure Cookie，请使用受信的本机 HTTPS 环境，保留 Cookie 限制。

手工验收时检查桌面与窄屏下的中文输入法、换行、发送、刷新、新会话和切回原会话。检查撤权后再次请求被拒绝，切页后聊天内容清空。自动化 DOM 测试未覆盖浏览器布局和真实 Cookie 行为。

## 连接边界

- 保持默认关闭时不设置 `MATRIX_CHAT_CONFIG`。启用要求后端绑定 IPv4 回环、`MATRIX_COOKIE_SECURE=1`、有效的 Matrix owner 配置和可信 HTTPS 入口。服务无法自行验证反代证书。
- `MATRIX_CHAT_CONFIG` 指向 Matrix 进程用户所有、权限 0600 的本机 JSON 文件。仅包含 `owner_user_id`（与配置精确一致）、`port`（整数）和 `token`（该次 Memory standalone 启动生成的 43 字符页面令牌）。不使用 Matrix 登录令牌或 bridge token。管理员须独立核实端口对应的宿主与主体，配置声明不能证明远端身份。请勿提交文件、将其置于静态目录或记录请求正文。
- 只向本机固定端口转发普通消息和历史请求。拒绝斜杠命令，但自然语言仍可能调用工具、写入记忆。没有提供生产接线或自动轮换。宿主重启需重新核实并更新绑定，重启 Matrix。停用时移除环境变量并重启 Matrix。撤权不能撤回已交给宿主的操作。
- 浏览器调用同源 `/matrix/api/chat/` 下的 GET status 和 POST rooms、new、history、send。会话由服务端分配，按登录凭据隔离。单个登录最多 24 个会话，映射自首次创建起保留 24 小时，进程重启丢失。切换会话共享长期记忆，显示最近 32 条消息。退出登录不删除宿主历史。
- 消息上限 8192 个字符。同一会话发送期间禁止再次发送。同一授权下相同请求编号在进程内去重 15 分钟。超时或断线请先刷新记录核实，手动重发会创建新编号。
