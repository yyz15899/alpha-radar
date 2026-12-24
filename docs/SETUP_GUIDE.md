# Alpha-Radar 零坑上线手册（SETUP_GUIDE）

面向第一次部署的用户。按下面 5 步即可在 GitHub Actions 定时跑通，并用手机/电脑打开静态看板。

> 时区约定：调度按 UTC 写在 workflow 里，业务日切按 `Asia/Shanghai`。  
> 验收时请用 `--dry-run`，不要用真实通知轰炸自己。

---

## 第 1 步：在 GitHub 建仓并上传代码

1. 打开 [https://github.com/new](https://github.com/new)，创建一个**空仓库**（可先 Public；Private 免费仓的 GitHub Pages 可能不可用，见第 3 步）。
2. 不要勾选“用 README 初始化”（避免首次推送冲突），或初始化后用 pull --rebase。
3. 在本机（或云端已有目录）进入 `alpha-radar` 根目录：

```bash
git remote add origin https://github.com/<你的用户名>/<仓库名>.git
git branch -M main
git push -u origin main
```

4. 确认 GitHub 上能看到 `src/`、`config/`、`.github/workflows/`、`extension/`。  
   **不要**推送 `.env`、`.venv/`、`data/dry_run/`、`logs/`、`site/`（已在 `.gitignore`）。

---

## 第 2 步：填写 GitHub Secrets（DeepSeek + 5 渠道）

路径：仓库页 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**。

只填你要用的渠道；未配置的渠道运行时会自动跳过，不会报错中断。

### 2.1 DeepSeek（可选，但推荐）

| Secret 名 | 说明 |
|---|---|
| `DEEPSEEK_API_KEY` | 必填才会调用官方 API |
| `DEEPSEEK_BASE_URL` | 可选，默认 `https://api.deepseek.com`（可带或不带尾部 `/v1`） |
| `DEEPSEEK_MODEL` | 可选，默认 `deepseek-chat` |

获取 Key 三步：

1. 打开 DeepSeek 开放平台（官方文档站点 `api-docs.deepseek.com` / 控制台）。
2. 注册/登录后进入 API Key 管理，创建新 Key。
3. 复制 Key，粘贴到 GitHub Secret `DEEPSEEK_API_KEY`（只显示一次时请本地另存到密码管理器，不要提交进仓库）。

无 Key 时日报会标注「降级为规则提取」，流水线仍可跑通。

### 2.2 Email（SMTP）

| Secret 名 | 说明 |
|---|---|
| `SMTP_HOST` | 如 `smtp.qq.com` / `smtp.gmail.com` |
| `SMTP_PORT` | 常见 `465`（SSL）或 `587` |
| `SMTP_USE_SSL` | `true` / `false` |
| `SMTP_USER` | 登录用户名（常为邮箱） |
| `SMTP_PASSWORD` | SMTP 授权码（不是登录密码时居多） |
| `EMAIL_FROM` | 发件人地址 |
| `EMAIL_TO` | 收件人地址 |

获取三步（以常见邮箱为例）：

1. 在邮箱设置中开启 SMTP / IMAP。
2. 生成「应用专用密码」或「授权码」（QQ / 163 / Gmail 应用密码等）。
3. 把主机、端口、用户、授权码、收发件人填入上表同名 Secrets。

### 2.3 飞书群机器人

| Secret 名 | 说明 |
|---|---|
| `FEISHU_WEBHOOK_URL` | 机器人 Webhook 完整 URL |
| `FEISHU_WEBHOOK_SECRET` | 可选；若机器人启用了签名校验再填 |

获取三步：

1. 打开飞书群 → 设置 → 群机器人 → 添加自定义机器人。
2. 复制 Webhook 地址。
3. 若勾选签名校验，把密钥填到 `FEISHU_WEBHOOK_SECRET`。

### 2.4 企业微信群机器人

| Secret 名 | 说明 |
|---|---|
| `WECOM_WEBHOOK_URL` | 企业微信机器人 Webhook |

获取三步：

1. 企业微信 PC 客户端打开群聊 → … → 添加群机器人。
2. 创建后复制 Webhook。
3. 粘贴为 `WECOM_WEBHOOK_URL`。（文本长度有上限，本项目会按 UTF-8 字节安全截断。）

### 2.5 Server酱（方糖）

| Secret 名 | 说明 |
|---|---|
| `SERVERCHAN_SENDKEY` | SendKey |

获取三步：

1. 打开 Server酱官网并登录。
2. 在 SendKey 页面生成/复制 Key。
3. 填入 `SERVERCHAN_SENDKEY`。

### 2.6 Telegram Bot

| Secret 名 | 说明 |
|---|---|
| `TELEGRAM_BOT_TOKEN` | BotFather 发放的 token |
| `TELEGRAM_CHAT_ID` | 目标聊天/频道 ID |

获取三步：

1. 在 Telegram 找到 `@BotFather`，`/newbot` 创建机器人，复制 token。
2. 把机器人拉进目标会话，或先私聊机器人；用 `getUpdates` 或第三方工具查看 `chat.id`。
3. 分别填入 `TELEGRAM_BOT_TOKEN` 与 `TELEGRAM_CHAT_ID`。（本项目使用 HTML `parse_mode`，会对内容转义。）

### 2.7 可选仓库变量（Variables，不是 Secrets）

| 变量名 | 作用 |
|---|---|
| `ALPHA_RADAR_SUMMARIZE_DIFF` | 设为 `1` 时，网页变更摘要才调用 DeepSeek（默认规则摘要） |
| `ENABLE_PAGES_DEPLOY` | 设为 `false` 可跳过 Pages deploy job |

---

## 第 3 步：1 分钟开启 GitHub Pages（Source = GitHub Actions）

1. 仓库 → **Settings** → **Pages**。
2. **Build and deployment** → **Source** 选择 **GitHub Actions**（不要选 “Deploy from a branch”）。
3. 手动跑一次 `daily_radar` 或 `web_monitor`（Actions 页 → 对应 workflow → **Run workflow**）。
4. 成功后，Pages 环境会给出站点 URL；手机与电脑同一地址。

说明：

- `deploy` job 已 `continue-on-error: true`。若尚未开 Pages、或 Private 免费仓无法发布，**数据提交 job 仍可显示成功**，不会被 Pages 失败拖红。
- 需要彻底关掉部署时：Settings → Secrets and variables → **Variables** → 新建 `ENABLE_PAGES_DEPLOY` = `false`。

本地预览：

```bash
python -m src.main --mode build
# 用任意静态服务器打开 site/，例如:
python -m http.server 8080 --directory site
```

---

## 第 4 步：加载 Chrome / Edge 插件 + 最小权限 PAT

### 4.1 加载插件

1. Chrome：地址栏打开 `chrome://extensions`  
   Edge：`edge://extensions`
2. 打开「开发者模式」。
3. 「加载已解压的扩展程序」→ 选择仓库里的 `extension/` 目录。
4. 点击扩展「详细信息 / 选项」，填写：
   - GitHub `owner/repo`（例如 `yyz15899/alpha-radar`）
   - 分支名（默认 `main`）
   - Fine-grained Personal Access Token  
   仅保存在浏览器 `chrome.storage.local`，**不会**上传到第三方。

### 4.2 创建最小权限 Fine-grained PAT

1. GitHub → 右上角头像 → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**。
2. Resource owner 选你的用户；Repository access 选 **Only select repositories** → 只勾选本雷达仓库。
3. Permissions → **Repository permissions** → **Contents**: **Read and write**（用于追加 `data/bookmarks.csv` 与 `config/monitors.yaml`）。其余保持 No access 即可。
4. 生成后复制 token，粘贴到插件设置页。过期前记得轮换。

插件两个动作：

- **一键收录到素材库**：写 `data/bookmarks.csv`
- **一键加入网页监控**：在 `config/monitors.yaml` **文件末尾追加**一条（保留原注释）；监控 `id` 仅含 ASCII `a-z0-9_`

---

## 第 5 步：Windows PowerShell 本地改配置与调试

```powershell
cd C:\Users\<你>\path\to\alpha-radar
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
notepad config\finance.yaml
notepad config\monitors.yaml

# 试跑（只写 data\dry_run\，不推送、不改正式已读库）
python -m src.main --mode radar --dry-run
python -m src.main --mode monitor --dry-run
python -m src.main --mode finance --dry-run
python -m src.main --mode weekly --dry-run
python -m src.main --mode build

# 离线回归
python tests\run_offline_regression.py
```

注意：

- 保留本地 `.env` 与 `.venv`，同步他人打包时不要覆盖它们。
- 正式 `data\` 由 Actions 或你主动非 dry-run 产生；日常调试优先 dry-run。
- 若执行策略禁止脚本：`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`。

---

## 验收清单（建议）

- [ ] Actions 里 `daily_radar` / `web_monitor` / `weekly_digest` 能手动触发
- [ ] Secrets 未配置时渠道显示跳过，流水线仍绿
- [ ] Pages Source = GitHub Actions；或关闭部署后数据提交仍成功
- [ ] 看板四视图：雷达 / 金融 / 变更墙 / 归档（含周报）
- [ ] 插件能加载；`slugId` 不含中文
- [ ] `python tests/run_offline_regression.py` 全绿

---

## 更多

- 信源实测与替代策略：`docs/SOURCE_RESEARCH.md`
- 地区限制与出口 IP：`docs/KNOWN_ISSUES.md`
- 生态与数据参考：`docs/AI_OPENSOURCE_MAP_2026.md`、`docs/PERSONAL_FINANCE_DATA_GUIDE.md`
