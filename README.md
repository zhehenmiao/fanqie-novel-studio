# 🍅 Fanqie Novel Studio — 番茄 AI 网文创作工作台

一套面向 **长篇连载** 与 **番茄短故事** 的独立部署 AI 网文创作 IDE 与多书矩阵中台（FastAPI + SQLite + 单页三栏 Web IDE）。

原生联动 [meme-kb](https://github.com/zhehenmiao/meme-kb) 热梗中台，既支持**网页内置 DeepSeek / OpenAI 兼容双模型一键创作与精修**，也提供完整的**双 Agent 最小权限隔离协议**（写稿 Agent + 番茄发布 Agent 分权协作）。

```mermaid
flowchart LR
    U["作者 Web 三栏 IDE<br/>创作 / 矩阵看板 / Skill库 / 审稿"] --> S["Fanqie Novel Studio<br/>FastAPI + SQLite"]
    W["写稿 Agent<br/>(WRITER_API_KEY)"] <-->|"精简写作包 / 同步lint / 状态回写"| S
    P["发布 Agent<br/>(PUBLISHER_API_KEY)"] <-->|"只读待发队列 / 批量回写published"| S
    S <-->|"置顶热梗 + study_note 回写"| M["meme-kb 热梗中台"]
    S <-->|"大纲/正文双模型 + 记忆守护"| L["DeepSeek / OpenAI API"]
```

---

## 🖥️ 网站界面与核心工作区介绍

登录 Web 工作台后，主界面采用**三栏式网文创作 IDE** 搭配顶部五大核心管理弹窗：

### 1. 左侧栏：多书切换与章节进度导航
- **全书目标字数进度条**：实时统计累计字数与审签/完本达成率（默认 15 万字，支持 `2万 / 15万 / 30万 / 50万 / 100万` 及 `10,000 ~ 5,000,000` 任意自定义）。
- **章节状态一览**：直观展示每章所属卷次、字数、质检等级（🟢 通过 / 🟡 待修 / 🔴 敏感词）、情绪分值（`-5 ~ +5`）及流转状态（`outline` → `draft` → `ready` → `published`）。

### 2. 中间区：正文编辑、一键精修与双层质检
- **AI 创作与精修工具**：支持基于长程记忆一键生成章节、**去 AI 味精修 / 细节扩写 / 强化断章钩子**，以及「防吃书 + 番茄留存 + 去 AI 味」三守卫深度审稿与历史快照一键回滚。
- **确定性硬门禁（拦截低质量入队）**：自动校验自定义单章字数区间（支持 `500 ~ 10,000` 字自由设定）、40+ 中文网文 AI 套话黑名单、20 个菜市场撞车名、18 个跨章高频微动作口头禅、单段超 170 字黑块、连续 4 段同字开头、漫画式拟声词/拖长破折号与残留 Markdown 符号。
- **6 通道零扣分「活人感软雷达」**：不阻塞入队、零扣分提示，帮作者与写稿 Agent 精调文风：
  1. 宏观夸张词偏密（如万丈/千里/毁天灭地）
  2. 多人群体打包描写（如齐齐/异口同声）
  3. **精确黑名单**生造网络标签词（如发疯文学/神经毒舌，绝不误伤 `汉语言文学`、`文学社` 等真实词汇）
  4. 大厂黑话/论文腔（底层逻辑/闭环/赋能/抓手等，保留专业答辩例外）
  5. 中文翻译腔与仪式化假对比（高频「不是……而是…… / 不仅仅……更是……」与悬浮拔高）
  6. 段落长度偏均匀「AI 节拍器」（突发度检测，提示穿插极短断句拉出呼吸起伏）

### 3. 右侧栏：6 宫格防吃书记忆与热梗中枢
- **`📚 AI 梗库`**：联动 `meme-kb` 展示作者置顶精选热梗与写稿 Agent 沉淀的 `study_note` 吃透笔记，支持单章软浓度控制（`none / light / medium / heavy`）。
- **`🗺️ 卷纲`**：管理分卷起止章号（`start_chapter ~ end_chapter`）、主地图、核心反派与势力关系图。
- **`👤 人物`**：支持核心 / 配角 / 归档三层分档、硬数值账本 `stats_json`、已死/退场角色防诈尸锁，以及**男女频通用的精确主角锁定 + 恋爱对象（💘）/ 盟友（🤝）/ 宿敌（⚔️）三色亲密度进度条**（女频书的男主与亲友正常记录亲密度，绝不误锁）。
- **`🧵 伏笔`**：精准 ID 伏笔账本，自动触发 5 章回收预热与 15 章沉睡唤醒提醒。
- **`⏳ 真相`**：双时间线防剧透（严格区分 `reader_known` 读者已知与 `author_truth` 幕后真相）。
- **`🧠 记忆`**：四层漏斗长程记忆（支持百章不吃书）+ 每 10 章 Arc / 切卷 Volume 金字塔压缩摘要，以及可一键撤销的 DeepSeek 记忆变更日志。

### 4. 顶部核心弹窗
- **`✨ AI 一键开新书` & `📖 书稿设定 / 封面`**：
  - 一句话脑洞生成书名、简介、设定圣经、人物卡、卷纲与前 10 章细纲；
  - 支持内置 0 成本 **600×800（3:4）番茄标准书封**、自定义图片上传自动裁切、以及可选 AI 文生图封面；
  - 支持单章目标/上下限与全书目标总字数自由自定义、L0 原生文风锚点（`style_anchor`）、双轨战斗模式（`combat` 有打斗 / `non_combat` 无打斗，校园甜宠不强行拉入商战）及情绪深谷底线配置；
  - 支持纯净整本 TXT 与按卷拆分 ZIP 导出（自动剥离内部元数据）。
- **`🎨 Skill 规则库 & 爆款拆书工厂`**：
  - 顶部内置可编辑、可「🔄 一键恢复最新官方底规」的精简全站通用底规；
  - 内置 **13 套官方番茄 2.0 Skill**，清晰拆分为 **🌐 2 套通用 Skill**（`番茄男频通用` / `番茄女频通用`）+ **✨ 11 套附加 Skill**（抽象无厘头呆笨捧哏、多女主极限拉扯、短剧化高反转 + 8 套细分流派），支持多选无覆盖叠加与老书随时换绑；
  - 内置 **爆款拆书工厂**：粘贴 1~3 章参考样章自动提炼可复用的自定义 Skill。
- **`🏭 矩阵看板`**：统筹多本书的连载 / 停更 / 完结 / 弃坑状态、日更存稿告急预警与单书爽点心电图（ECG）波动可视化。
- **`⚙️ 系统配置`**：在线配置大纲/正文双模型、记忆预算、`meme-kb` 联动地址与 Key，以及双 Agent 隔离 Key 和细粒度权限开关。

---

## 🤖 双 Agent 最小权限隔离协议

| 角色 | 凭证 | 权限边界与核心接口 |
| :--- | :--- | :--- |
| **写稿 Agent** | `WRITER_API_KEY` | 开书建卷、维护人物/伏笔/时间线、`GET /api/agent/next-task?include_prompts=false`（精简去重写作包）、`GET /api/agent/lint-rules`（双端同步自检词库与软雷达）、`POST /api/agent/submit-chapter/{id}`（含已发布 409 防覆盖锁）、`PATCH /api/agent/chapters/{id}/polish`（零状态回写纯修稿）；**严禁**调用 `mark-published` 或改系统设置。 |
| **番茄发布 Agent** | `PUBLISHER_API_KEY` | `GET /api/publisher/overview`（全矩阵待发总览）、`GET /api/chapters/latest?status=ready` & `GET /api/chapters?status=ready`（校准待发队列）、`POST /api/chapters/{id}/mark-published`（幂等回写）与 `POST /api/publisher/batch-mark-published`（批量标记已发布）；**严禁**修改正文、大纲或设定。 |

---

## 🚀 快速部署

### 方式一：Docker Compose（推荐，可与 `meme-kb` 同机运行）

```bash
git clone https://github.com/zhehenmiao/fanqie-novel-studio.git
cd fanqie-novel-studio
cp .env.example .env
# 编辑 .env 设置 ADMIN_PASSWORD、WRITER_API_KEY、PUBLISHER_API_KEY、LLM_API_KEY、MEME_KB_URL
nano .env

docker compose up -d --build
```

默认绑定 `127.0.0.1:8081`（与 `8080` 的 `meme-kb` 互不冲突），推荐通过 Cloudflare Tunnel 或 Nginx 反向代理至你的域名（如 `https://novel.example.com`）。

### 方式二：本地开发与测试

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8081 --reload

# 运行全套回归测试（25 项核心集成测试）
pytest -q
```

### 平滑升级

```bash
git pull && docker compose up -d --build
```

服务重启时自动完成 SQLite 幂等字段迁移（含 Skill 分类、主角标记与自定义字数），原有书稿、章节与配置全部无损保留。

---

## 🔗 配套生态

- **[meme-kb](https://github.com/zhehenmiao/meme-kb)**：每日热梗 & 新闻中台，为本工作台提供实时置顶热梗与 `study_note` 研习回写支持。
