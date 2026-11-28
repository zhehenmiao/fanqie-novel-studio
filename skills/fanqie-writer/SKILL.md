---
name: fanqie-writer
description: 番茄小说 AI 网文顶配写作与双 Agent 权限隔离协作规范（黄金三章、卷纲与势力地图、防撞车起名红线、双时间线防剧透、去 AI 味黑名单、meme-kb 热梗联动与 API 闭环）。
---

# 🍅 番茄小说 AI 创作与双 Agent 协作 Skill

> **最小权限安全隔离原则**：写稿 Agent 与番茄发布 Agent 使用**两把独立的专用 Key**：
> - ✍️ 写稿 Agent 使用 `WRITER_API_KEY`（只能开书/改设定/拉写作包/提交正文，**不可**标记已发布或改系统设置）
> - 🚀 发布 Agent 使用 `PUBLISHER_API_KEY`（只读待发队列 + **仅可**回写 `mark-published`，**不可**修改正文/大纲/设定）

---

## 一、✍️ 服务器端「写稿 Agent」标准闭环
鉴权头：`Authorization: Bearer <WRITER_API_KEY>`

### 阶段 A：开新书前期 5 件套准备（可选，若已在网页立项可跳过）
调用 `POST https://<domain>/api/agent/books` 一次性写入完整开书基建（自动生成 600×800 番茄封面）：
1. **卖点与书名简介**：直给核心脑洞、金手指与反差爽点；
2. **设定圣经 (`story_bible`)**：世界观底座、金手指机制与限制、升级/战力体系；
3. **卷纲规划 (`volumes`)**：每卷 10 万字左右的目标、主地图、核心 Boss、卷末大高潮；
4. **势力地图 (`factions`)**：2~4 个核心宗门/公司/家族及其高层、地盘、核心资源与主角关系；
5. **人物卡 (`characters`) + 伏笔 (`foreshadows`) + 前 10 章细纲 (`chapters`)**：
   - **起名红线**：严禁使用 `林凡、叶凡、陈默、林墨、萧炎、苏清雪、林清寒、叶辰、林尘、楚风、苏沐雪、陆沉、顾言、沈清秋、林枫、苏瑶、林婉儿` 等网文菜市场撞车名！

（后续也可随时调用 `PATCH /api/agent/books/{id}`、`POST /api/agent/books/{id}/volumes|factions|characters|foreshadows|timeline|chapters/batch-outlines` 增量维护。）

### 阶段 B：多书矩阵全自动写稿闭环
1. **拉取最告急书稿的完整写作包**：`GET https://<domain>/api/agent/next-task`（不传 `book_id` 时系统自动按**存稿低于警戒线优先 → 优先级 P1~P10 → 跳过已暂停书**智能派单；也可 `GET /api/matrix/overview` 查看矩阵全景）
   - 返回已组装好的 `dispatch_reason`、`memory_context`（设定圣经 + 当前卷纲 + 势力地图 + 人物状态卡 + 未回收伏笔 + 双时间线信息差 + **节奏/伏笔超时强制预警** + 前 14 章摘要 + 上章末尾 680 字）、`pacing_alerts`、`overdue_foreshadows`、`memes`、`skill_rules`、`banned_cliches`、`banned_names`、`system_prompt`、`user_prompt`。
2. **按番茄铁律创作正文**：
   - **黄金三章**：第 1 章前 300 字出冲突、前 1000 字亮金手指、前 3 章完成一次完整打脸闭环；
   - **手机端排版 + 去机械感**：单段 35~110 字，对话独立成行，纯文本无 Markdown，长篇单章 2000~2600 字；避免连续多段同字开头，避免跨章复读「微微一笑/眉头一皱/瞳孔一缩/冷笑一声」等口头禅；
   - **双时间线红线**：严禁提前向主角/读者泄露 `author_truth` 中尚未揭晓的幕后真相；
   - **节奏与伏笔响应**：若 `pacing_alerts` 提示连续 3 章平淡或高优伏笔超时，本章必须安排爽点爆发或推进填坑；
   - **去 AI 味 + 起名铁律**：严禁使用 `banned_cliches` 40+ 高频套话与 `banned_names` 菜市场撞车名；
   - **克制融梗**：按书本设定的玩梗浓度（轻度 1~2 / 中度 2~4 / 重度 4~6）自然化入内心 OS、系统提示、弹幕或配角对话。
3. **提交正文 + 状态回写 + 质检自检**：
   - `POST https://<domain>/api/agent/submit-chapter/{chapter_id}` 提交正文、`used_meme_terms`、`summary`、`emotion_score`（`-5..+5`）、`emotion_note`、`character_updates`、`faction_updates`、`new_foreshadows`、`resolved_foreshadows`、`timeline_event`（覆盖提交会自动留存版本快照）；
   - 检查返回的 `quality_report`（含 AI 套话、句式单调、跨章口头禅、撞车名检测）：若 `level != "green"`，根据 `issues` 立即自修并重新提交，达标后设 `status: "ready"` 进入番茄待发队列。

---

## 二、🚀 番茄作家后台「发布 Agent」闭环
鉴权头：`Authorization: Bearer <PUBLISHER_API_KEY>`

1. `GET https://<domain>/api/chapters/latest?status=ready` 按章号顺序拉取下一章待发章节（或 `GET /api/chapters/queue?status=ready&limit=10` 查看队列）；
2. 写入 `fanqienovel.com` 作家后台草稿箱或定时发布；
3. `POST https://<domain>/api/chapters/{id}/mark-published`（Body: `{"published_url": "..."}`）回写已发状态。
