# AI 开源生态长期跟踪图谱（2026 参考）

> 用途：个人雷达「盯什么」的常青清单，配合本仓库 `config/sources.yaml` / `config/monitors.yaml` 使用。  
> 写法约定：**不编造星标、下载量或价格**；条目以「官方站 / GitHub / 稳定 RSS」可核验为准。数据来自本项目 Phase 0 实测（见 `SOURCE_RESEARCH.md`）与公开主页，随时间会变，请以链接现场为准。

---

## 1. 怎么用这份图谱

| 层级 | 建议动作 | 本仓库落点 |
|---|---|---|
| 每日 | 看高增速仓库、HF 趋势、HN、精选 RSS | `--mode radar` |
| 每数小时 | 盯定价页 / Changelog / SDK Release | `--mode monitor` |
| 每周 | Top5 开源 + 变更汇总 | `--mode weekly` |
| 长期 | 维护「必跟名单」，少而稳 | 本文 + `sources.yaml` |

原则：

1. **官方源优先于个人社媒**（本项目明确不自动追踪个人 X 账号）。
2. **RSS / Release Atom / 公开 API** 优于需登录的页面。
3. 源连续失败 3 次应记录原因并换备用（见采集器失败策略）。

---

## 2. AI Agent / 编排框架（值得长期跟）

下列名称均为公开生态中常见的 Agent / 多 Agent 编排方向；收录前请在 GitHub 核对 README 与许可证。

| 方向 | 代表项目（名称级） | 建议跟踪方式 |
|---|---|---|
| 通用 Agent 运行时 | OpenHands、Swe-agent 类软件工程 Agent | GitHub Releases + 论文/博客 |
| 多 Agent 编排 | AutoGen、CrewAI、LangGraph 生态 | GitHub `releases.atom`、官方文档 Changelog |
| 工具调用 / MCP | 各模型厂商 MCP / tool-calling 示例仓库 | 官方 docs + GitHub |
| 浏览器 / 电脑控 | 开源 computer-use / browser agent | Release + 安全通告（权限风险高） |

雷达配置提示：

- `github_search` / trending 查询保持 **不过度 URL 编码**（本项目已避免 `%3E` 双重编码问题）。
- Release 采集跳过 alpha/beta/rc，每仓最多保留最新 2 条（Phase 1 约定）。

---

## 3. 本地大模型与推理运行时

| 类别 | 代表 | 稳定信息入口（Phase 0 曾测或官方） |
|---|---|---|
| 桌面/本地一键运行 | [Ollama](https://ollama.com/) | 官网；博客 RSS `https://ollama.com/blog/rss.xml`（Phase 0 实测 200） |
| 高性能本地推理 | llama.cpp、vLLM | 各自 GitHub Releases |
| 模型宿主与空间 | Hugging Face Models / Spaces / Papers | HF API / 日更 papers；Spaces URL 形如 `https://huggingface.co/spaces/{id}` |
| 开源权重家族 | Llama / Qwen / Mistral / DeepSeek 等 | 官方博客或 HF；注意部分博客更新停滞（如 Qwen 博客曾长期未更新，见调研文档） |

本地部署自检：

- 许可证是否允许你的商用/内网场景。
- 量化与显存需求以模型卡为准，勿轻信二手「最低显存」截图。
- 把「新模型发布」交给 Release/RSS，而不是论坛转发。

---

## 4. 效率工具与工程向资讯源（已接入或可接入）

Phase 0 实测可用的部分源（详见 `SOURCE_RESEARCH.md`）：

| 源 | URL / 形式 | 备注 |
|---|---|---|
| Simon Willison | Atom | 工程实践密度高 |
| Latent Space | RSS | AI 工程 newsletter；体积偏大 |
| DeepMind Blog | RSS | 官方研究/产品 |
| GitHub Blog AI | RSS | 平台官方 AI 动态 |
| Ahead of AI / Interconnects | RSS | 研究解读 / 开源模型评论 |
| Claude Changelog RSS | `claude.com/changelog/rss.xml` | Anthropic 区域限制时的替代 |
| OpenAI News RSS | `openai.com/news/rss.xml` | 文档站可能被 Cloudflare 拦，新闻 RSS 更稳 |
| DeepSeek API Updates | `api-docs.deepseek.com/updates` | 官方更新页 |
| xAI Release Notes | `docs.x.ai/docs/release-notes` | 监控项可用 `markdown_url` |

默认关闭或慎用：

- arXiv cs.AI RSS：量大噪音高。
- Product Hunt：不全是 AI。
- 猜测的 Anthropic/Mistral `/news/rss.xml`：曾 404。

---

## 5. 网页监控「必盯」清单（与 monitors 对齐）

建议至少覆盖：

1. 你主力模型的 **定价页** 与 **Changelog**
2. 主力 SDK 的 **GitHub Releases**
3. 本地运行时（如 Ollama）的 **博客/Release**

本项目监控实现要点：

- 优先 `markdown_url` / 静态可抓内容，减少 JS 重度页。
- 忽略噪音选择器与关键词门闩在 `monitors.yaml`。
- 变更写入 `data/monitor_changes/`，看板「变更墙」只读展示。

---

## 6. 季度复盘问题（贴在周报旁）

1. 本季新出现、且许可证清晰的 Agent 运行时有哪些？
2. 本地推理默认栈是否仍是「Ollama 尝鲜 + vLLM/llama.cpp 生产」？
3. 哪些 RSS 已 90 天无更新，应从 `sources.yaml` 降级？
4. 定价页变更是否曾漏报（选择器过宽/过窄）？

---

## 7. 参考与边界

- 项目内调研：`docs/SOURCE_RESEARCH.md`、`docs/KNOWN_ISSUES.md`
- 官方 API 文档：DeepSeek、FRED、各模型厂商 docs（以现场为准）
- 本文不提供投资建议，也不对第三方项目可用性担保。
