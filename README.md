# whoDeletMe — macOS 微信「谁删了我」自动核查工具

通过微信自带的「发起群聊」机制，批量核查哪些好友已经把你删除，并把结果标记、导出。

> **风险与合规声明**
> - 本工具只复现手动点击操作：调用 macOS CoreGraphics 发送鼠标/键盘事件、截屏并用系统 Vision 做 OCR；**不 Hook 微信、不破解协议、不读写微信数据库、不向任何会话发送消息**。
> - 客户端自动化违反《微信个人账号使用规范》，存在**限制登录或封号**风险，请自行评估后再使用，脚本执行需显式加 `--confirm`。
> - 对方若设置了「加群需验证」，也可能提示无法邀请，结果建议用一对一转账法复核（不点确认付款即可）。

## 工作原理

1. 点击微信「+」→「发起群聊」，拉起选人弹窗；
2. **默认按通讯录列表（A→Z 拼音序）直接勾选左侧圆圈**（每批默认 20 人，上限 30 人），滚动列表继续；已勾选过的人写入 `wechat_checked_names.json`，后续批次自动跳过，避免重复拉人浪费时间。需要按指定名单核查时可用 `--mode search --names names.txt` 逐个搜索；
3. 点击「完成」建群，微信会提示无法邀请的好友（即已删除你的人）；
4. 通过截图 + Vision OCR 读取提示文本，写入 `wechat_prompts.log`；
5. `wechat_deleted_tracker.py` 解析提示文本中的昵称，记录状态并导出 CSV / Markdown；
6. 每批结束后**自动退出并删除刚建的群聊**：右上角「…」→ 详情底部「退出群聊」→ 勾选「清空聊天记录」并确认 → 删除本地会话，全程不发消息、无需人工干预。若自动退群失败，脚本会暂停并提示手动处理。

## 环境要求

- macOS（已在 MacWechat 4.1.5 实测，3.8.7 的坐标可通过 `point` 重新标定）
- Python 3.8+（仅标准库）
- Xcode Command Line Tools（提供 `swiftc`、`Vision` 框架）
- 系统设置 → 隐私与安全性 → **屏幕录制**：给运行脚本的终端授权（截屏 + OCR 必需）
- 无需授予辅助功能权限（不依赖 System Events）

## 快速开始

```bash
git clone https://github.com/DamonBBQ/whoDeletMe.git
cd whoDeletMe

# 1. 检查截屏 / OCR / 鼠标事件能力
python3 wechat_group_check_mac.py check

# 2. 截图识别当前界面，核对坐标（微信窗口移动后重跑即可自动同步）
python3 wechat_group_check_mac.py probe

# 3. 先空跑一遍确认流程
python3 wechat_group_check_mac.py dry-run

# 4. 正式执行（默认列表模式，按通讯录顺序自动勾选、自动退群、自动解析本批结果）
python3 wechat_group_check_mac.py run --confirm --auto-mark

# 5. 查看已核查名单、标记并导出结果
python3 wechat_group_check_mac.py history
python3 wechat_deleted_tracker.py list
python3 wechat_deleted_tracker.py export
```

只核查指定好友时，准备名单（每行一个昵称，可参考 `names.txt.example`），加 `--names names.txt`；想恢复旧的逐个搜索模式再加 `--mode search`：
```bash
python3 wechat_group_check_mac.py run --names names.txt --confirm --auto-mark
python3 wechat_group_check_mac.py run --mode search --names names.txt --confirm --auto-mark
```

导出文件：
- `wechat_deleted_result.csv` — 含「好友昵称 / 核查结果 / 建议备注 / 更新时间 / 备注」，`建议备注` 为 `【已删我】+ 昵称`，便于照着修改微信备注
- `wechat_deleted_result.md` — 已删除名单 + 全部记录表格

## 坐标标定

脚本采用**双锚点 + OCR 动态定位**：主界面按钮相对微信主窗口左上角，选人弹窗是独立窗口、其控件相对弹窗左上角；「完成 / 取消 / 确定」按钮优先在微信窗口内用 OCR 精确识别，识别不到才回退到坐标。窗口移动或缩放后运行 `probe` 或 `run` 会自动同步。

默认偏移在 MacWechat 4.1.5 上实测通过：

| 控件 | 锚点 | 相对偏移 | 说明 |
| --- | --- | --- | --- |
| `plus` | 主窗口左上角 | (244, 33) | 搜索框右侧「+」 |
| `new_group` | 主窗口左上角 | (247, 82) | 菜单「发起群聊」（OCR 判断是否已展开） |
| `search` | 弹窗左上角 | (165, 35) | 选人弹窗搜索框 |
| `done` | 弹窗左上角 | (605, 494) | 右下角绿色「完成」（OCR 优先） |
| `dialog_ok` / `cancel` | 弹窗左上角 | (425, 494) | 提示「确定」/ 选人「取消」（OCR 优先） |
| `group_more` | 主窗口左上角 | (1063, 32) | 群聊右上角「…」，用于自动退群 |

昵称通过剪贴板粘贴输入（支持中文与特殊字符）；搜索结果第一个单选圆圈相对搜索框中心偏移 `(-133, +85)`，点击前会用 OCR 校验结果是否包含目标昵称，避免误勾。

若你的微信版本界面不同，可重新标定：

```bash
python3 wechat_group_check_mac.py probe          # 输出 OCR 识别到的控件文字与坐标
python3 wechat_group_check_mac.py point plus 1507 486
python3 wechat_group_check_mac.py config --batch-size 15 --ui-delay 0.6
```

`wechat_check_config.json` 会在首次运行时自动生成；想恢复默认直接删除该文件即可。

## GitHub 代理配置（如访问受限）

国内网络直连 GitHub 容易超时，可按自己本机的代理端口配置（下面以 Clash Verge 混合端口 `7897` 为例，替换成你的实际端口即可）。

**方式一：只给 GitHub 配 HTTPS 代理（推荐，不影响其他仓库）**

```bash
git config --global http.https://github.com/.proxy http://127.0.0.1:7897
git config --global http.version HTTP/1.1   # 若报 "Error in the HTTP2 framing layer" 时加上
git ls-remote https://github.com/DamonBBQ/whoDeletMe.git
```

**方式二：全局 HTTPS 代理**

```bash
git config --global http.proxy http://127.0.0.1:7897
git config --global https.proxy http://127.0.0.1:7897
# 取消：git config --global --unset http.proxy && git config --global --unset https.proxy
```

**方式三：SSH 走 443 + 代理（22 端口被封时）**

在 `~/.ssh/config` 添加：

```
Host github.com
  HostName ssh.github.com
  Port 443
  User git
  IdentityFile ~/.ssh/id_rsa
  ProxyCommand nc -X connect -x 127.0.0.1:7897 %h %p
```

然后 `ssh -T git@github.com` 应显示 `Hi <用户名>!`。HTTPS 凭据建议用 `git config --global credential.helper osxkeychain` 交给 macOS 钥匙串管理，不要把 token 明文写进 URL。

## 命令速查

**wechat_group_check_mac.py**

| 命令 | 说明 |
| --- | --- |
| `check` | 检查截屏、OCR、鼠标事件能力 |
| `probe` | 截图识别当前界面并同步坐标 |
| `point NAME X Y` | 标定控件坐标（NAME 见上表） |
| `config [--batch-size N] [--select-mode radio\|return] [--ui-delay S] [--search-delay S] [--batch-pause S] [--max-per-run N]` | 调整批次、延迟与单次上限 |
| `dry-run [--mode list\|search] [--names FILE]` | 空跑预览，不操作微信 |
| `run --confirm [--mode list\|search] [--names FILE] [--auto-mark] [--no-leave] [--no-pause]` | 执行核查；默认 `list` 模式按通讯录顺序勾选并跳过已核查，`search` 模式按名单逐个搜索；`--auto-mark` 自动解析本批提示，`--no-leave` 改为手动退群；批次间随机等待 5～7 秒，检测到风控提示立即中止 |
| `history [--reset]` | 查看已核查名单（防重复拉人），`--reset` 清空记录后重新全量核查 |

**wechat_deleted_tracker.py**（纯本地记录，不接触微信）

| 命令 | 说明 |
| --- | --- |
| `parse [--file F] [--text T] [--literal]` | 从剪贴板（macOS `pbpaste`）/ 文件 / 参数解析微信提示文本并标记 |
| `add 张三 李四` | 手动标记已删除 |
| `mark 张三 friend` | 修改状态：`deleted` / `friend` / `unknown` |
| `remove 张三` | 删除记录 |
| `list` | 按状态分组查看 |
| `export [--out DIR]` | 导出 CSV 和 Markdown |

## 文件说明

- `wechat_group_check_mac.py` — 主流程：窗口定位、坐标同步、批量勾选、OCR 读取提示
- `mac_ui.swift` — CoreGraphics 鼠标/键盘/滚动事件、窗口列表、Vision OCR 辅助工具（首次运行自动编译为 `.mac_ui_bin`）
- `wechat_deleted_tracker.py` — 提示文本解析、状态记录、CSV / Markdown 导出
- `names.txt.example` — 待查昵称文件示例
- 运行期生成的文件（均已 gitignore）：`wechat_check_config.json`、`wechat_checked_names.json`（已拉过的人，用于防重复）、`wechat_prompts.log`、`wechat_group_check.log`、`wechat_check_records.json`、`wechat_deleted_result.csv/.md`、`wechat_screen.png`、`wechat_ax_probe.txt`

## 常见问题

- **`check` 报「截屏失败」**：到「系统设置 → 隐私与安全性 → 屏幕录制」给终端授权，必要时重启终端。
- **搜到昵称但没勾上**：检查 `select_offset_y`；若回车可选中，可用 `config --select-mode return`。
- **「完成 / 取消」点不准**：运行 `probe` 看 OCR 是否识别到按钮文字，必要时用 `point done X Y` 重新标定。
- **OCR 识别有错别字**：Vision 对昵称可能识别不准，导出前请人工核对名单；`parse --literal` 可直接把纯名单当输入。
- **没找到微信窗口**：先把微信窗口从最小化恢复，确保窗口完整在屏幕内，再运行 `probe`。
- **提示「操作频繁」**：脚本会立即中止，请隔一段时间再跑，并适当调大 `batch_pause`、调小 `batch_size`。
- **自动退群失败**：脚本会暂停并提示手动「退出群聊」（切勿发消息）；可运行 `probe` 后用 `point group_more X Y` 重新标定右上角「…」，或临时加 `--no-leave` 关闭自动退群。
