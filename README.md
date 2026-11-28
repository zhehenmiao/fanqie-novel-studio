# 🍅 番茄 AI 网文创作工作台 (`fanqie-novel-studio`)

独立部署的番茄小说 AI 写作 IDE，专为**长篇连载**与**番茄短故事**打造，原生联动你现有的 `meme-kb` 热梗中台，并支持**内置 DeepSeek/OpenAI 双模型**与**服务器双 Agent（写稿 Agent + 番茄发布 Agent）最小权限隔离协作**。

## 核心亮点
- **双站解耦，热梗联动**：独立跑在 `8081` 端口（建议 Cloudflare Tunnel 绑定 `novel.cgzhm.top`），写每章前按**书本题材 + 章节冲突场景**实时调用 `meme-kb`（`8080`）捞梗，支持 **轻度 / 中度沙雕 / 重度抽象 / 关闭** 四档浓度与全书近 N 章梗冷却。
- **全维度防吃书长程记忆**：`Story Bible（设定圣经） + 卷纲规划 + 势力地图 + 人物状态卡 + 伏笔账本 + 双时间线（作者真相 vs 读者已知） + 近期剧情摘要 + 上章末尾 680 字` 精准组装，每写完一章自动提取状态变更回写数据库。
- **番茄专属 Skill 规范 + 爆款拆书 + 三守卫审稿**：内置 4 套番茄 Skill 模板、支持粘贴爆款样章自动拆书提炼新 Skill、内置 40+ AI 味黑名单与防撞车起名红线（禁用林凡/叶凡/陈默/苏清雪等菜市场名），以及「防吃书 + 番茄留存 + 去 AI 味」三守卫深度审稿。
- **番茄里程碑存稿进度 + 600×800 标准封面**：左侧边栏实时追踪 **2 万字申签线** 与 **10 万字首秀线** 存稿进度；内置 Pillow 0 成本生成 **600×800（3:4）番茄标准书封**，支持 TXT / 分章 ZIP 导出。
- **双 Agent 最小权限隔离**：
  - `WRITER_API_KEY`（写稿 Agent）：开书、维护设定/卷纲/势力/人物/伏笔/时间线/大纲、拉取完整写作包、提交正文与状态回写，**禁止**调用 `mark-published` 或修改系统设置。
  - `PUBLISHER_API_KEY`（番茄发布 Agent）：只读待发队列（`GET /api/chapters/latest?status=ready`）并回写 `POST /api/chapters/{id}/mark-published`，**禁止**修改正文、大纲或设定。

## Linux 服务器部署（与 `meme-kb` 同机运行）

```bash
git clone <你的仓库地址> fanqie-novel-studio
cd fanqie-novel-studio
cp .env.example .env
# 编辑 .env 设置强密码 ADMIN_PASSWORD、WRITER_API_KEY、PUBLISHER_API_KEY、LLM_API_KEY、MEME_KB_URL
nano .env

docker compose up -d --build
```

然后在 Cloudflare Tunnel 中新增一条映射：`novel.cgzhm.top -> http://127.0.0.1:8081` 即可公网安全访问！
