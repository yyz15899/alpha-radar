# Alpha-Radar 浏览器插件（Chrome / Edge · Manifest V3）

逛网页时一键：

1. **收录到素材库** → 追加仓库 `data/bookmarks.csv`
2. **加入网页监控** → 追加 `config/monitors.yaml` 一条监控

设置（owner/repo、分支、Fine-grained PAT）只存在本机 `chrome.storage.local`，**不会**发往任何第三方。

## 加载步骤

1. 打开 Chrome / Edge → 扩展程序 → 开启「开发者模式」
2. 「加载已解压的扩展程序」→ 选择本仓库的 `extension/` 目录
3. 点击扩展图标 → 「打开设置」→ 填写：
   - GitHub `owner/repo`（例如 `yyz15899/alpha-radar`）
   - 分支（默认 `main`）
   - Fine-grained Personal Access Token

## Token 最小权限

创建 Fine-grained token，仅勾选**目标仓库**：

- **Contents: Read and write**（读写 `data/bookmarks.csv` 与 `config/monitors.yaml`）
- 不要勾选其他仓库、Administration、Actions 等多余权限
- 过期时间按需设置

创建：https://github.com/settings/tokens?type=beta

## 行为说明

- 收录：若 `data/bookmarks.csv` 不存在则自动创建并写表头
- 监控：先 GET 最新文件与 `sha`，UTF-8 安全 Base64 编解码后 PUT；在文件**末尾追加**，尽量不破坏原有注释
- 同 `id` 已存在时拒绝重复追加
- 权限：`storage` + `activeTab` + `scripting` + `https://api.github.com/*`

## 安全提醒

- 不要把 Token 提交进 Git
- 本插件不会调用 DeepSeek 或其他第三方 API
