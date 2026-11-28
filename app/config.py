"""Configuration, Fanqie Novel genre/skill presets, anti-AI-flavor rules, and compliance guardrails."""

import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def shanghai_now() -> datetime:
    return datetime.now(SHANGHAI_TZ)


def shanghai_today() -> str:
    return shanghai_now().strftime("%Y-%m-%d")


def now_iso() -> str:
    return shanghai_now().strftime("%Y-%m-%d %H:%M:%S")


class Settings:
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8080"))
    DB_PATH: str = os.getenv("DB_PATH", str(DATA_DIR / "novel_studio.db"))

    DISABLE_AUTH: bool = os.getenv("DISABLE_AUTH", "false").lower() == "true"
    ADMIN_PASSWORD: str = "" if DISABLE_AUTH else os.getenv("ADMIN_PASSWORD", "novel2026")
    # Separate least-privilege keys for Writing Agent vs Fanqie Publishing Agent
    WRITER_API_KEY: str = os.getenv("WRITER_API_KEY", "")
    PUBLISHER_API_KEY: str = os.getenv("PUBLISHER_API_KEY", "")
    # Legacy single key fallback (used only when specific role key is unset)
    API_KEY: str = os.getenv("API_KEY", "")

    LLM_API_KEY: str = os.getenv("LLM_API_KEY", "")
    LLM_BASE_URL: str = os.getenv("LLM_BASE_URL", "https://api.deepseek.com")
    LLM_OUTLINE_MODEL: str = os.getenv("LLM_OUTLINE_MODEL", "deepseek-chat")
    LLM_WRITE_MODEL: str = os.getenv("LLM_WRITE_MODEL", "deepseek-chat")

    MEME_KB_URL: str = os.getenv("MEME_KB_URL", "https://meme.cgzhm.top").rstrip("/")
    MEME_KB_API_KEY: str = os.getenv("MEME_KB_API_KEY", "")


settings = Settings()

# Book modes tailored for Fanqie Novel (番茄小说)
BOOK_MODES: List[Dict[str, object]] = [
    {
        "id": "serial",
        "name": "长篇连载（番茄主力）",
        "target_words": 2300,
        "min_words": 1950,
        "max_words": 2900,
        "desc": "单章 2000~2600 字，符合番茄日更 4000 字（2 章）签约与推流标准，带防吃书长程记忆。",
    },
    {
        "id": "short_story",
        "name": "番茄短故事（1万字爆款）",
        "target_words": 2800,
        "min_words": 2200,
        "max_words": 3800,
        "desc": "3~5 幕组成 1~1.5 万字完整短篇，强开篇钩子 + 连续反转 + 爽点总爆发。",
    },
]

# Genres mapped 1-to-1 to meme-kb genre_tags so meme bridge pulls matching memes seamlessly
NOVEL_GENRES: List[Dict[str, str]] = [
    {"id": "都市脑洞", "name": "都市脑洞 / 系统", "meme_genre": "都市职场", "desc": "系统、神豪、职业反转、反内卷爽文"},
    {"id": "玄幻修仙", "name": "玄幻修仙 / 迪化", "meme_genre": "修仙玄幻", "desc": "升级打脸、宗门反套路、苟道/迪化轻喜剧"},
    {"id": "末世爽剧", "name": "末世求生 / 囤货", "meme_genre": "末世爽剧", "desc": "重生囤物资、安全屋、打脸极品、规则求生"},
    {"id": "规则怪谈", "name": "规则怪谈 / 悬疑", "meme_genre": "全题材通用", "desc": "国运怪谈、诡异副本、智斗破局、细思极恐"},
    {"id": "现言甜宠", "name": "女频现言 / 娱乐圈", "meme_genre": "都市职场", "desc": "先婚后爱、恋综吃瓜、发疯文学、打脸渣男"},
    {"id": "校园二次元", "name": "轻小说 / 校园日常", "meme_genre": "校园二次元", "desc": "青春恋爱、二次元玩梗、吐槽役主角"},
    {"id": "古风宫斗", "name": "古言权谋 / 穿书", "meme_genre": "古风宫斗", "desc": "穿书反派、读心术、宅斗逆袭、吃瓜朝堂"},
]

GENRE_TO_MEME_GENRE = {g["id"]: g["meme_genre"] for g in NOVEL_GENRES}

# Conflict / emotion scenes aligned with meme-kb SCENE_TAGS
CHAPTER_SCENES: List[str] = [
    "装逼打脸",
    "吐槽无语",
    "社畜发疯",
    "阴阳怪气",
    "震惊反转",
    "恋爱吃瓜",
    "大厂黑话",
    "中二热血",
    "摆烂自嘲",
    "谐音玩梗",
]

# Controllable meme intensity levels (prevents breaking immersion in serious scenes!)
MEME_INTENSITY_LEVELS: List[Dict[str, str]] = [
    {
        "id": "light",
        "name": "🟢 轻度点缀",
        "guide": "每章仅在主角内心吐槽或轻松互动处自然融入 1~2 个热梗，绝对不破坏故事沉浸感，古风/正剧不生硬出戏。",
    },
    {
        "id": "medium",
        "name": "🟡 中度沙雕（推荐）",
        "guide": "每章自然融入 2~4 个最契合场景的热梗，可通过主角内心 OS、系统提示、直播弹幕或沙雕配角对话自然抖包袱。",
    },
    {
        "id": "heavy",
        "name": "🔥 重度抽象玩梗",
        "guide": "沙雕玩梗流风格！每章巧妙融入 4~6 个热梗与神反转吐槽，用反差感和发疯文学拉满喜剧爽感，但仍保持剧情推进流畅。",
    },
    {
        "id": "off",
        "name": "⚪ 关闭融梗",
        "guide": "本章不引入网络热梗，纯粹走正剧/悬疑沉浸式网文笔法。",
    },
]

MEME_INTENSITY_MAP = {x["id"]: x for x in MEME_INTENSITY_LEVELS}

# Built-in Fanqie Novel Writing Skill Presets (distilled from fanqie-xiaoshuo-skill & oh-story)
DEFAULT_SKILL_PRESETS: List[Dict[str, str]] = [
    {
        "id": "fanqie_brainhole",
        "name": "🍅 番茄男频脑洞爽文",
        "desc": "黄金三章 + 300字出冲突 + 1000字亮金手指 + 每章强钩子 + 手机端短段快节奏",
        "rules_markdown": """【番茄男频脑洞爽文铁律】
1. 黄金三章节奏：第1章前300字必须抛出主角困境或离谱开局；前1000字必须亮出核心金手指/反常能力；第1~3章内必须完成一次完整的小打脸爽点闭环。
2. 手机端阅读排版：每段严格控制在 35~110 字（2~4 句即分段），人物对话必须独立成行，严禁出现超过 180 字的大段密麻描写或设定说明书！
3. 信息差与情绪曲线：先抑后扬，用具体动作、微表情、旁观者震惊反应来烘托爽感（Show, don't tell），绝不直接干瘪说“众人震惊极了”。
4. 单章四段式结构：承接上章钩子（15%）→ 新冲突/任务展开（30%）→ 反转/打脸/能力展示（40%）→ 章尾强悬念钩子（15%，必须在高潮或突发异变瞬间断章！）。
5. 拒绝拖沓水字数：禁止反复回忆上一章内容，每场戏必须推进剧情、关系或战力至少一项。""",
    },
    {
        "id": "fanqie_female_gossip",
        "name": "🌸 番茄女频吃瓜/发疯爽文",
        "desc": "心声流/恋综吃瓜/穿书逆袭，强情绪拉扯 + 高密度反转金句",
        "rules_markdown": """【番茄女频吃瓜/发疯爽文铁律】
1. 人设反差拉满：女主内核清醒、嘴毒心明、绝不内耗受委屈，面对茶言茶语/极品亲戚/渣男当场发疯或精准拆台，爽感立竿见影。
2. 吃瓜现场感：善用「表面风平浪静 + 内心疯狂刷弹幕吐槽」的反差喜剧，若带读心术/直播弹幕，要写出围观群众从吃惊到狂笑的层次感。
3. 手机端高读感：短句为主，对话交锋紧凑带火药味或拉扯感，一段不超过 100 字。
4. 感情与爽点并进：既有打脸解气，也有男主/盟友偏爱护短的苏感细节（具体动作胜过空洞夸奖）。
5. 章尾必留钩子：停在秘密即将曝光、下一波大瓜刚冒头或关系突变的那一秒。""",
    },
    {
        "id": "fanqie_rules_horror",
        "name": "🕯️ 番茄规则怪谈/悬疑智斗",
        "desc": "诡异规则纸条 + 逻辑破局 + 细思极恐反转 + 适度弹幕减压",
        "rules_markdown": """【番茄规则怪谈/悬疑智斗铁律】
1. 规则具象化：规则条款必须清晰、带矛盾点或文字陷阱，让读者能跟着主角一起推理，而不是靠主角凭空开挂猜答案。
2. 感官压迫感：多用声音、温度、气味、视线死角等微观细节营造紧张感，短段快切加速心跳。
3. 智斗爽点：主角利用规则漏洞反杀诡异或反向拿捏副本 BOSS，带来高智商爽感。
4. 节奏张弛：紧张推理后穿插 1~2 句外界直播间弹幕或主角冷静毒舌，制造反差记忆点。
5. 章尾强悬念：停在违反某条规则的倒计时、新纸条出现或队友露出非人破绽的瞬间。""",
    },
    {
        "id": "fanqie_short_hit",
        "name": "⚡ 番茄爆款短故事（1万字）",
        "desc": "开篇即高潮，100字抓眼球，三幕连续反转，适合番茄短故事频道",
        "rules_markdown": """【番茄短故事爆款铁律】
1. 黄金第一屏：前 100 字必须抛出最炸裂的冲突现场或反常识第一人称自白，绝不做冗长背景铺垫！
2. 节奏极致压缩：不要多余路人甲，全篇围绕核心恩怨/秘密层层剥洋葱，每 1500 字必须有一次明确反转。
3. 强共情与代入：第一人称视角优先，情绪痛点直击人心，反击过程干脆利落不圣母。
4. 结尾回味无穷：最终反转既在意料之外又在情理之中，收尾干脆有力。""",
    },
]

# 40+ High-frequency Chinese AI webnovel clichés (strictly flagged by quality gate & banned in prompts)
AI_WEBNOVEL_CLICHES: List[str] = [
    "命运的齿轮开始转动",
    "深邃的眼眸",
    "眼中闪过一丝",
    "嘴角勾起一抹",
    "不易察觉的弧度",
    "空气仿佛凝固",
    "空气中弥漫着",
    "一股莫名的",
    "宛如实质",
    "宛如利剑",
    "缓缓开口",
    "缓缓说道",
    "淡淡地说道",
    "冰冷的目光",
    "无形的压迫感",
    "心中涌起一股",
    "不禁倒吸一口凉气",
    "倒吸一口冷气",
    "总而言之",
    "综上所述",
    "值得注意的是",
    "不可否认",
    "让我们拭目以待",
    "双刃剑",
    "一场视觉盛宴",
    "不仅如此",
    "更令人震惊的是",
    "就在这一刻",
    "时间仿佛静止",
    "仿佛置身于",
    "内心掀起了惊涛骇浪",
    "久久不能平静",
    "意味深长地",
    "带着几分玩味",
    "三分薄凉",
    "七分漫不经心",
    "眼神复杂",
    "微微颔首",
    "沉声道",
    "淡淡一笑",
    "如同一颗重磅炸弹",
]

# Overused AI webnovel character names ("菜市场撞车名") forbidden during character naming
BANNED_OVERUSED_NAMES: List[str] = [
    "林凡", "叶凡", "陈默", "林墨", "萧炎", "苏清雪", "林清寒", "叶辰",
    "林尘", "楚风", "苏沐雪", "陆沉", "顾言", "沈清秋", "叶尘", "林枫",
    "苏瑶", "林婉儿", "楚天", "萧尘",
]

# High-frequency AI micro-action tics checked for within-chapter & cross-chapter repetition
CROSS_CHAPTER_TICS: List[str] = [
    "微微一笑", "眉头一皱", "瞳孔一缩", "冷笑一声", "深吸一口气", "脸色一变",
    "微微一愣", "嘴角一抽", "目光如炬", "摇了摇头", "点了点头", "沉思片刻",
    "心中暗道", "心中一惊", "不由得", "只见", "与此同时", "下一刻",
]

# Basic Fanqie review sensitivity guardrails (warns author before uploading)
FANQIE_SENSITIVE_PATTERNS: List[str] = [
    "习近平", "毛泽东", "共产党", "中南海", "法轮功", "天安门", "台独", "港独", "藏独",
    "强奸", "轮奸", "迷奸", "乱伦", "嫖娼", "吸毒", "冰毒", "海洛因", "自杀教程", "制毒",
]

# Fanqie standard 3:4 cover styles (600x800)
COVER_STYLES: List[Dict[str, str]] = [
    {"id": "xuanhuan_gold", "name": "玄幻黑金（霸气爽文）", "desc": "深玄黑底 + 鎏金书法感大字 + 朱砂印章"},
    {"id": "urban_neon", "name": "都市蓝银（脑洞系统）", "desc": "科技深蓝 + 赛博电光青 + 醒目黄标签"},
    {"id": "crimson_suspense", "name": "暗红悬疑（规则怪谈）", "desc": "深酒红暗影 + 警示黄条 + 高对比白字"},
    {"id": "pastel_sweet", "name": "清甜桃粉（女频吃瓜）", "desc": "暖白粉渐变 + 樱桃红标题 + 轻杂志边框"},
]

# Fine-grained toggleable permission catalog for Writing Agent & Publishing Agent (configured in Settings UI)
AGENT_PERMISSION_CATALOG: List[Dict[str, object]] = [
    {
        "id": "writer.books_write",
        "role": "writer",
        "default": True,
        "label": "开新书 / 修改设定圣经与矩阵调度",
        "endpoints": "POST /api/agent/books · PATCH /api/agent/books/{id}",
    },
    {
        "id": "writer.memory_write",
        "role": "writer",
        "default": True,
        "label": "维护卷纲 / 势力 / 人物 / 伏笔 / 双时间线（含标记已揭晓/已回收）",
        "endpoints": "POST /api/agent/books/{id}/* · PATCH /api/characters|factions|volumes|foreshadows|timeline/{id}",
    },
    {
        "id": "writer.chapters_write",
        "role": "writer",
        "default": True,
        "label": "批量写细纲 / 拉取写作包 / 提交正文与质检入队",
        "endpoints": "GET /api/agent/next-task · POST /api/agent/submit-chapter/{id} · batch-outlines",
    },
    {
        "id": "writer.cover_render",
        "role": "writer",
        "default": True,
        "label": "重绘 / 更换 600×800 番茄封面",
        "endpoints": "POST /api/books/{id}/cover",
    },
    {
        "id": "writer.revisions_rollback",
        "role": "writer",
        "default": True,
        "label": "章节历史版本快照一键回滚",
        "endpoints": "POST /api/chapters/{id}/revisions/{rev_id}/rollback",
    },
    {
        "id": "writer.skills_write",
        "role": "writer",
        "default": True,
        "label": "新建 / 更新自定义写作 Skill 规则模板",
        "endpoints": "PUT /api/skills",
    },
    {
        "id": "writer.ai_tools",
        "role": "writer",
        "default": False,
        "label": "调用网页内置 DeepSeek 辅助（三守卫审稿 / 爆款拆书）",
        "endpoints": "POST /api/chapters/{id}/deep-review · POST /api/skills/deconstruct",
    },
    {
        "id": "writer.delete_items",
        "role": "writer",
        "default": False,
        "label": "删除操作（删章节 / 删人物 / 删伏笔，慎开）",
        "endpoints": "DELETE /api/chapters|characters|factions|volumes|foreshadows|timeline/{id}",
    },
    {
        "id": "publisher.queue_read",
        "role": "publisher",
        "default": True,
        "label": "只读拉取待发番茄章节队列",
        "endpoints": "GET /api/chapters/latest · GET /api/chapters/queue",
    },
    {
        "id": "publisher.mark_published",
        "role": "publisher",
        "default": True,
        "label": "回写章节已上传番茄状态",
        "endpoints": "POST /api/chapters/{id}/mark-published",
    },
]
