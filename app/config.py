"""Configuration, Fanqie Novel genre/skill presets, anti-AI-flavor rules, and compliance guardrails."""

import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional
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

    # DeepSeek-V3 (64K~128K) optimal context defaults (overridable in Settings UI)
    MEMORY_CONTEXT_MAX_CHARS: int = int(os.getenv("MEMORY_CONTEXT_MAX_CHARS", "12000"))
    DEEPSEEK_CHAPTER_READ_CHARS: int = int(os.getenv("DEEPSEEK_CHAPTER_READ_CHARS", "10000"))
    DEEPSEEK_MAX_OUTPUT_TOKENS: int = int(os.getenv("DEEPSEEK_MAX_OUTPUT_TOKENS", "2400"))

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
    {"id": "规则怪谈", "name": "规则怪谈 / 悬疑", "meme_genre": "规则悬疑", "desc": "国运怪谈、诡异副本、智斗破局、细思极恐"},
    {"id": "现言甜宠", "name": "女频现言 / 娱乐圈", "meme_genre": "都市职场", "desc": "先婚后爱、恋综吃瓜、发疯文学、打脸渣男"},
    {"id": "校园二次元", "name": "轻小说 / 校园日常", "meme_genre": "校园二次元", "desc": "青春恋爱、二次元玩梗、吐槽役主角"},
    {"id": "古风宫斗", "name": "古言权谋 / 穿书", "meme_genre": "古风宫斗", "desc": "穿书反派、读心术、宅斗逆袭、吃瓜朝堂"},
    {"id": "历史脑洞", "name": "历史架空 / 天幕直播", "meme_genre": "历史架空", "desc": "天幕剧透、跨时空直播、科技碾压、君臣震惊"},
    {"id": "年代重生", "name": "年代重生 / 空间致富", "meme_genre": "年代市井", "desc": "七八零烟火气、信息差搞钱、极品分家立户"},
]

GENRE_TO_MEME_GENRE = {g["id"]: g["meme_genre"] for g in NOVEL_GENRES}

# Conflict / emotion scenes aligned 1-to-1 with meme-kb SCENE_TAGS (12 canonical tags)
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
    "细思极恐",
    "弹幕刷屏",
]

SCENE_TAG_KEYWORD_MAP: List[tuple] = [
    ("装逼打脸", ("装逼", "打脸", "反杀", "碾压", "虐渣", "霸气", "镇压", "翻盘", "复仇", "迪化", "嘴炮", "炫富", "掉马", "逆袭", "夺权", "算账", "教训", "惩戒", "威压")),
    ("吐槽无语", ("吐槽", "无语", "沙雕", "爆笑", "离谱", "搞笑", "喜剧", "荒诞", "乐子", "尴尬", "社死", "发笑")),
    ("社畜发疯", ("社畜", "发疯", "职场", "加班", "内卷", "老板", "裁员", "辞职", "掀桌", "考勤", "工资", "绩效", "打工", "讨薪", "整顿", "公费")),
    ("阴阳怪气", ("阴阳", "嘲讽", "讽刺", "毒舌", "绿茶", "拱火", "挑衅", "挖苦", "暗讽", "甩锅", "道德绑架", "pua", "反讽", "冷嘲")),
    ("细思极恐", ("细思极恐", "诡异", "怪谈", "恐怖", "惊悚", "民俗", "规则", "灵异", "发凉", "毛骨悚然", "异变", "禁区", "祟", "中式恐怖")),
    ("弹幕刷屏", ("弹幕", "刷屏", "直播", "天幕", "热评", "观众", "水友", "围观", "神评", "公屏", "刷礼物")),
    ("震惊反转", ("震惊", "反转", "揭秘", "真相", "悬疑", "破局", "智斗", "布局", "伏笔", "意外", "突发", "阴谋", "危机", "逃生")),
    ("恋爱吃瓜", ("恋爱", "吃瓜", "甜宠", "恋综", "修罗场", "八卦", "追妻", "虐恋", "暧昧", "感情", "婚礼", "相亲", "绯闻", "娱乐圈", "嗑糖")),
    ("大厂黑话", ("黑话", "赋能", "抓手", "闭环", "汇报", "ppt", "方案", "复盘", "述职", "商战", "资本", "合同", "融资", "股权", "审计", "开会", "官僚", "画饼")),
    ("中二热血", ("热血", "中二", "决战", "突破", "升级", "悟道", "宗门", "大比", "秘境", "副本", "拼命", "死战", "觉醒", "进阶", "渡劫", "团战", "燃")),
    ("摆烂自嘲", ("摆烂", "自嘲", "躺平", "佛系", "咸鱼", "苟道", "老六", "偷懒", "养老", "松弛", "摸鱼", "旅游", "度假", "划水", "带薪")),
    ("谐音玩梗", ("谐音", "玩梗", "热梗", "鬼畜", "抽象", "整活", "梗王", "梗")),
]


def normalize_scene_tags(raw_tags: object, max_tags: int = 3) -> List[str]:
    """Map freeform scene_tags (e.g. '爆笑迪化', '公费旅游', '中式民俗诡异') onto the 12 canonical CHAPTER_SCENES."""
    if not raw_tags:
        return []
    if isinstance(raw_tags, str):
        items = [x.strip() for x in raw_tags.replace("、", ",").replace("/", ",").split(",") if x.strip()]
    elif isinstance(raw_tags, (list, tuple, set)):
        items = [str(x or "").strip() for x in raw_tags if str(x or "").strip()]
    else:
        return []

    valid_set = set(CHAPTER_SCENES)
    out: List[str] = []

    def _add(tag: str) -> None:
        if tag in valid_set and tag not in out:
            out.append(tag)

    for raw in items:
        if raw in valid_set:
            _add(raw)
            continue
        low = raw.lower()
        scored: List[tuple] = []
        for canonical, kws in SCENE_TAG_KEYWORD_MAP:
            hits = sum(1 for kw in kws if kw in low)
            if hits > 0:
                scored.append((hits, canonical))
        scored.sort(key=lambda x: -x[0])
        for _h, canonical in scored[:2]:
            _add(canonical)
            if len(out) >= max_tags:
                break
        if len(out) >= max_tags:
            break

    if not out and items:
        out.append("震惊反转")
    return out[:max_tags]

# Controllable soft meme density levels (book-level baseline & per-chapter tag; zero hard numeric KPI!)
MEME_INTENSITY_LEVELS: List[Dict[str, str]] = [
    {
        "id": "light",
        "name": "🟢 轻度点缀（软浓度）",
        "guide": "整体克制，仅在情绪极度顺口处偶尔自然带出热梗或幽默表达，严禁破坏正剧/紧张氛围，无合适语境直接 0 梗。",
    },
    {
        "id": "medium",
        "name": "🟡 中度自然（软浓度·推荐）",
        "guide": "保持轻快网感基调，允许按单章剧情情绪弹性增减：日常整活章可多抖包袱，大战/走心章自动降频，不设硬性条数 KPI。",
    },
    {
        "id": "heavy",
        "name": "🔥 重度沙雕（软浓度）",
        "guide": "高密度反差喜剧基调，鼓励用一本正经的荒诞逻辑与热梗制造密集笑点，但仍须服务剧情推进，严禁生硬堆砌或破坏大战情绪。",
    },
    {
        "id": "none",
        "name": "⚪ 无梗正剧（关闭融梗）",
        "guide": "完全不引入网络热梗，纯粹走正剧/悬疑/写实沉浸式网文笔法。",
    },
]

MEME_DENSITY_LEVELS = MEME_INTENSITY_LEVELS
VALID_MEME_DENSITIES = {"none", "light", "medium", "heavy"}


def normalize_meme_density(val: Optional[str], default: str = "medium") -> str:
    s = str(val or "").strip().lower()
    if s in ("off", "none", "0", "false"):
        return "none"
    if s in ("light", "medium", "heavy"):
        return s
    return default


def density_to_legacy_intensity(val: Optional[str]) -> str:
    d = normalize_meme_density(val)
    return "off" if d == "none" else d


MEME_INTENSITY_MAP = {x["id"]: x for x in MEME_INTENSITY_LEVELS}
MEME_INTENSITY_MAP["off"] = MEME_INTENSITY_MAP["none"]
PROMPT_MEME_MAX_BY_INTENSITY = {"off": 0, "none": 0, "light": 4, "medium": 5, "heavy": 6}

# Dual-track global rules: combat (with power/fighting system) vs non_combat (real-world/rule/social conflict)
COMBAT_MODES: List[Dict[str, str]] = [
    {"id": "combat", "name": "⚔️ 有打斗战力系统（玄幻/修仙/末世/高武）", "desc": "严守境界与战力逻辑，禁止跨阶零代价秒杀，强拉扯与智斗险胜"},
    {"id": "non_combat", "name": "🧠 无打斗战力系统（职场/校园/怪谈/权谋/日常）", "desc": "强化现实与规则压迫感，靠证据链、规则反制与心理博弈破局"},
]
VALID_COMBAT_MODES = {"combat", "non_combat"}
COMBAT_DEFAULT_GENRES = {"玄幻修仙", "末世爽剧"}
DARK_EMOTION_GENRES = {"规则怪谈", "末世爽剧", "古风宫斗"}


def infer_default_combat_mode(genre: str) -> str:
    return "combat" if str(genre or "").strip() in COMBAT_DEFAULT_GENRES else "non_combat"


def infer_default_min_emotion(genre: str) -> int:
    return -4 if str(genre or "").strip() in DARK_EMOTION_GENRES else -2


# #3 Hard Gate: Comic-style standalone onomatopoeia & elongated dash patterns (single source of truth for backend & CLI lint)
COMIC_ONOMATOPOEIA_LINE_PATTERN = (
    r'^[“"\'「『]?'
    r'(?:轰隆+|轰咔|轰|嗡+|咔嚓|咔嗒|砰+|啪+|哗啦+|嗤啦|咚+|叮铃+|当啷|铛|铮|咻|嗖|呼隆+|呼啦|呜+|噗嗤|吱呀|咣当|唳|吼|嗷呜|嘶嘎)'
    r'(?:[！!。，、—\-\s]|轰隆+|轰咔|轰|嗡+|咔嚓|砰+|啪+|哗啦+|嗤啦|咚+|叮铃+|当啷|铛|铮|咻|嗖|呼隆+|呼啦|呜+|噗嗤|吱呀|咣当|唳|吼|嗷呜|嘶嘎)*'
    r'[”"\'」』]?$'
)
ELONGATED_DASH_PATTERN = r"—{3,}"
ONOMATOPOEIA_DASH_PATTERN = (
    r'(?:轰隆+|轰咔|轰|嗡+|咔嚓|砰+|啪+|哗啦+|嗤啦|咚+|叮铃+|当啷|铛|铮|咻|嗖|呼隆+|呼啦|呜+|噗嗤|吱呀|咣当|唳|吼|嗷呜|嘶嘎)'
    r'—{2,}[！!]*'
)
REPEATED_BANG_SFX_PATTERN = (
    r'(?:(?:轰隆*|轰|嗡|咔嚓|砰|啪|咚|铛|铮|咻|嗖|哗啦|嗤啦)[！!]\s*){2,}'
)

# Global house style rules automatically layered onto EVERY book (editable in UI -> Skill Library)
DEFAULT_GLOBAL_WRITING_RULES: str = """【全站番茄爆款通用底规（对所有书稿即时生效）】
1. 镜头画面感（短剧化叙事）：少用抽象形容词总结，多用可拍成短剧的动作、微表情、道具特写、具体环境物理细节（严禁独立成行象声词）和带火药味的短对话推进。
2. 围观群众层次感：每次打脸或反转，至少写出 2 层旁观者反应（先轻蔑嘲讽 → 再哑口无言/茶杯落地/大佬倒贴），严禁干瘪说“众人震惊极了”。
3. 手机端极致呼吸感：单段严格 35~110 字，对话独立成行，拒绝超过 170 字的大段黑块；段落开头轮换动作/声音/对话/物件/心理，严禁连续 4 段同字开头。
4. 零 AI 机械腔 & 禁漫画拟声词：禁用 AI 套话黑名单与菜市场撞车名，控制微动作不跨章复读；禁止独立成行的漫画式拟声词（如“轰隆————！！”“砰！砰！砰！”）与连续 3 个及以上拉长破折号，改用物理冲击、环境崩塌与旁人反应传达力量感。
5. 智斗克制铁律（通用红线）：
   - 有金手指千万不能自大张扬：主角哪怕手握顶级金手指，也必须克制、不张扬、不自傲、懂藏拙、留后手，严禁无脑装逼摆谱、居高临下戏耍他人；
   - 以智破局，反派智商在线：破局核心必须靠主角的聪明才智、信息差、攻心博弈、规则漏洞与借力打力，绝不靠“金手指一键平推”或强行降智反派；
   - 真实环境紧迫感：始终保留外界的真实压力、倒计时与失败代价，主角内心要有真实权衡与顾虑，杜绝“假危机”。
6. 活人感文风实战铁律 & 重要人物暗线伏笔登场：
   - 道具去复读与按卷换新：招牌道具自然用简称不反复背长定语，每大卷引入新的生活道具与烟火乐子；
   - 拆开配角/女主合体打包句：刻意安排单人独处戏份、个人小缺点与独立高光，杜绝“三人齐齐拔剑/掩唇轻笑”式合体背景板；
   - 微观五感替代宏观大词：严控“万丈/千里/亿万/轰然/骤然/恐怖绝伦”等空泛大词，改用茶面波纹、石阶陷粉、铁锅焦香等具体微观细节传压迫感；
   - 去翻译腔假对比 & 场尾禁喂饭总结：砍掉无信息量的“不是……而是…… / 不仅仅……更是…… / 与其说……不如说……”仪式化假对比及悬浮升华尾句；每场戏落定直接停在动作/台词/物件上，不替读者写“这一刻他彻底明白了”式读后感，打破每小场机械三拍子；
   - 突发度长短句起伏（破“AI 节拍器”）：在 35~110 字常规段间刻意穿插 5~18 字极短断句、半句反应或动作打断长独白，让节奏有真实呼吸顿挫；
   - 反派性格分层：轮换塑造笑面虎老狐狸、死守规矩的硬茬执法者、体面对手等高智商反派，禁止全员暴躁炮灰脸谱化；
   - 适度人情留白 & 关键人物暗线伏笔登场：每 15~20 章（尤其大战落幕后）留 300~500 字走心生活余味；**每大卷仅限 1~2 位真正重量级核心人物**（如幕后大Boss/隐藏核心盟友/关键宿敌）可提前 5~20 章埋神秘暗线（暗中递线索/匿名救场/背后截胡，仅留极小特征并入伏笔账本）后期高能揭晓，其余常规配角与反派必须按剧情自然正面登场，严禁全员“神秘人”套路化。"""

GLOBAL_COMBAT_TRACK_RULES: str = """【轨 A：有打斗战力系统全局铁律（combat_mode=combat）】
1. 严守境界与战力逻辑：严格尊重设定圣经中的境界/等阶差距，禁止跨大境界零代价轻松秒杀多名强敌。
2. 战斗真实拉扯与代价感：交锋必须呈现“压力压顶 → 试探拉扯/算计破绽 → 付出明确消耗/冷却/受伤代价险胜或巧胜”的紧迫感，优先团战配合与智斗反杀，严禁单方面虐菜一秒清屏。"""

GLOBAL_NON_COMBAT_TRACK_RULES: str = """【轨 B：无打斗战力系统全局铁律（combat_mode=non_combat）】
1. 强化现实/规则环境压迫感：不套用战力打斗条文，改为拉满考核倒计时、舆论围剿、职场排挤、规则杀机、人情与利益博弈的真实压迫。
2. 智斗博弈为核心爽点：爽感完全来自证据链固定、规则反制、信息差设局、借势打脸与人际心理博弈；严禁主角靠金手指显摆张扬、一键躺赢或让对手强行降智。"""

# Built-in Fanqie Novel 2.0 Writing Skill Presets (12 full-track 2026 presets — revised per Appendix 2)
DEFAULT_SKILL_PRESETS: List[Dict[str, str]] = [
    {
        "id": "fanqie_brainhole",
        "name": "🍅 番茄男频脑洞/反套路（2.0）",
        "genres": ["都市脑洞", "玄幻修仙", "校园二次元"],
        "tags": ["黄金三章", "系统", "脑洞", "反套路", "克制藏拙", "智斗"],
        "desc": "黄金三章 + 300字出冲突 + 藏拙留后手反套路破局 + 弹性节奏与强断章钩子",
        "rules_markdown": """【🍅 番茄男频脑洞/反套路 2.0 六维铁律】
1. 开篇黄金钩子：第1章前300字直接抛主角离谱困境或反常识开局，严禁写世界观历史说明书；前1000字亮出核心金手指机制与限制条件，第1~3章完成首次借势智斗打脸闭环。
2. 爽点升级循环：新地图/聪明对手施压 → 主角克制藏拙、抓信息差反套路破局 → 围观分层破防震惊 → 系统/能力可视化结算奖励 → 引出更高层博弈舞台。
3. 人设与对话质感：主角拒绝憋屈圣母，也严禁拿到外挂就飘了张扬显摆——保持“嘴毒清醒、懂藏拙、留后手、顺势借力”的活人感，台词短促带刺。
4. 专属雷区：禁止开局水2000字背景设定、禁止反派无脑送人头降智、禁止主角靠外挂无脑平推或居高临下装逼摆谱。
5. 断章刀法：弹性四拍节奏参考（承接→加压试探→设局反转→留钩），绝不机械卡死比例；断章停在异变突发、高智商对手反手出招或底牌刚掀开一半的那一秒。
6. 融梗风格：贴合脑洞反套路语境，具体节奏与密度完全服从本书全局/单章 meme_density，不做硬性条数限制。""",
    },
    {
        "id": "fanqie_absurd_comedy",
        "name": "🤪 抽象无厘头 / 疯癫反套路喜剧（2.0）",
        "genres": ["都市脑洞", "玄幻修仙", "末世爽剧", "规则怪谈", "校园二次元", "历史脑洞", "现言甜宠"],
        "tags": ["抽象无厘头", "疯癫反套路", "一本正经胡说八道", "跨频道对话", "三拍喜剧", "去AI尬笑"],
        "desc": "庄严外壳×离谱内核 + 三拍直角拐弯 + 已读乱回跨频道对话 + 严禁解释笑点 + 大战/留白章主动收敛",
        "rules_markdown": """【🤪 抽象无厘头 / 疯癫反套路喜剧 2.0 八维铁律】
1. 一本正经胡说八道（庄严外壳 × 离谱内核）：世界观、反派和仪式越庄严，主角用最市井、最打工人、最荒诞的底层逻辑硬核解构时反差越炸裂；主角必须全程极度认真、逻辑自洽，绝不自己先笑场。
2. 喜剧三拍刀法（铺预期 → 顺半步 → 直角拐弯）：每个包袱先铺1~2句正经氛围建立读者预期，再突然用离谱细节一刀劈歪，最后用极度冷静的大白话收口；日常整活章可保持较密笑点换挡，但**大战压抑章与人情留白段必须主动收敛搞笑频次，绝不破坏核心情绪**。
3. 跨频道对话（已读乱回 / 鸡同鸭讲推进剧情）：反派按苦大仇深或灭门剧本念狠话，主角在“算成本/干饭/卡漏洞/维权索赔”频道严肃接茬，双方各说各话却严丝合缝推进智斗与主线。
4. 严禁解释笑点 & 严禁 AI 尬笑（死线铁律）：绝对禁止写“场面十分滑稽”“众人忍俊不禁”“令人啼笑皆非”“他觉得很好笑”或括号吐槽注释！好笑只能靠荒诞物理细节与对手石化的生理反应来呈现。
5. 疯癫为表、爽点为骨（防段子散架）：抽象操作必须直接兑现成真实收益（智斗脱险、白嫖线索、收编盟友或推进主线），笑完立刻推进剧情。
6. 融梗风格：贴合抽象无厘头语境，具体节奏与密度完全服从本书全局/单章 meme_density，不做硬性条数限制。
7. 去 AI 味画面动作：禁绝“空气仿佛凝固”“嘴角勾起弧度”等套话；全程短句快切，用具体微观动作代替情绪形容。
8. 抽象断章刀法：章尾停在主角刚掏出更离谱的破局方案、对手被逼到逻辑宕机、或主角一句胡说八道竟然一语成谶引发真实变故的那一秒。""",
    },
    {
        "id": "fanqie_harem_tease",
        "name": "💘 痞帅不正经 / 多女主极限拉扯（2.0）",
        "genres": ["都市脑洞", "玄幻修仙", "末世爽剧", "规则怪谈", "校园二次元", "历史脑洞", "古风宫斗", "年代重生", "现言甜宠"],
        "tags": ["多女主修罗场", "痞帅不正经", "极限推拉", "反差御姐", "反撩坏女人", "亲密度进阶"],
        "desc": "平时嘴贫不正经×大事狠辣护短 + 反差女主互撩不花瓶 + 7:3 事业与拉扯双线 + 满好感防挂件化",
        "rules_markdown": """【💘 痞帅不正经 / 多女主极限拉扯 2.0 八维铁律（可作主/副 Skill 叠加）】
1. 高级“不正经”人设（严禁油腻普信）：男主平时嘴贫松弛、擅长借正经借口（递文件/上药/挡风/系安全带）压近半步说双关浑话，把高冷女角色逗到耳尖发红自己却装无辜；真到护短或翻盘时一秒收起吊儿郎当，冷静兜底。
2. 女主也有“不正经/反撩”灵魂（拒绝花瓶同质化）：多女主必须占据不同情感生态位——高冷嘴硬御姐 × 妖孽反撩坏女人 × 白切黑/黏人护短型，各有独立主线、小缺点与手腕。
3. 彻底消灭“公事公办同事腔”：男女对手戏严禁连续 5 句以上纯汇报工作！每谈几句正事，自然夹带眼神停顿、语气调侃、专属昵称或暗戳戳的偏心试探。
4. 7:3 事业与暧昧双线缠绕：70% 照常推进破局/搞钱/智斗主线，30% 把撩拨与修罗场嵌进办事间隙、独处瞬间或危机刚解除时，绝不干水纯谈恋爱拖节奏。
5. 修罗场撞车张力：多女主同框或消息隔空撞车时，重点写语带双关的软刀子呛声、宣示主权的小动作，以及男主端水翻车或反将一军的喜剧张力。
6. 亲密度阶梯推进（拒绝初见无脑白给）：严格参照人物档案中的「亲密度与情感阶段」（针锋试探 0-20 → 嘴硬破防 21-45 → 暧昧升温 46-65 → 暗中吃醋·修罗场 66-85 → 双向拿捏·死心塌地 86-100），层层推进，绝不失忆退回陌生同事。
7. 番茄合规拉扯红线：严禁低俗露骨与强迫描写；性张力靠呼吸距离、指尖轻触、耳尖发烫、眼神拉丝与口是心非来呈现，融梗节奏完全服从本书全局/单章 meme_density，不做硬性条数限制。
8. 满好感（86–100）防挂件化铁律：关系稳固后仍需刻意安排单人独处戏份、个人私下小脾气与独立危机高光，严禁把多女主打包合体当背景板。""",
    },
    {
        "id": "fanqie_campus_harem",
        "name": "🎓 校园平凡逆袭/低调运营金手指+多女主修罗场（2.0）",
        "genres": ["校园二次元", "都市脑洞"],
        "tags": ["平凡逆袭", "低调运营", "校园恋爱", "多女主修罗场", "宿舍好基友", "校外拓展", "无打斗智斗"],
        "desc": "平凡学生与宿舍好基友真实日常开局 + 突发金手指低调稳健运营走向巅峰 + 校内自然拓展至校外商战人脉 + 多女主差异化修罗场",
        "rules_markdown": """【🎓 校园平凡逆袭/低调运营金手指+多女主修罗场 2.0 八维铁律（开书建议设 combat_mode=non_combat）】
1. 平凡烟火气开局：前期把男主写活成一个普通大学生（宿舍开黑、蹭外卖、算生活费、和死党互损又彼此罩着）；意外获金手指时第一反应是真实警惕、谨慎摸清边界，第一时间定下“绝不暴露、低调运营”的铁律。
2. 核心看点是低调运营滚雪球：金手指带明确规则、冷却或资源代价，重点写男主如何动脑子合规洗白第一桶金、藏拙避嫌、将微弱优势滚成校外资产与人脉；宿舍死党贯穿全书，既是捧哏树洞，也逐步成长为校外合伙人或神助攻，严禁当众甩黑卡装逼。
3. 舞台从校内丝滑破圈至校外：第1卷扎根校园（宿舍、课堂、社团、兼职攒原始资本）→ 第2卷起自然切入校外创业、商业谈判、行业暗流与阶层博弈，中后期成幕后赢家后仍保留与死党路边摊撸串、陪女主散步的松弛烟火感，拒绝全书困在教室水日常。
4. 智商在线的低调破局：无论校内（绩点/奖学金/废社/流言）还是校外（合同暗坑/资本压榨），对手皆有头脑有城府；男主靠金手指信息差+证据链+规则漏洞冷静反制，赢完深藏功与名。
5. 多女主生态位差异+每卷 C 位轮换：女主横跨校内外（高冷守规校花 / 嘴硬心软青梅 / 精明御姐学姐 / 神秘合伙人等），各有独立事业线；每卷主攻 1 位当卷 C 位女主推进核心互动，其余穿插当修罗场催化剂，下一卷再轮换，避免水漫金山。
6. 物理×茶艺双修罗场与波浪推拉：雨天共伞、校外谈事撞见青梅等物理撞车，搭配软刀子茶艺呛声，重点写男主低调圆场的微表情；按“暧昧升温 → 现实危机搅局（-1~-2） → 联手智斗 → 甜爽拉扯（+3~+4）”波浪推进，前期守住“友达以上、恋人未满”的微酸张力。
7. 稳固后防花瓶化+合规线：无论关系进展到哪一阶，均须给足单人独处高光与个人小脾气；严格遵守番茄合规线，性张力靠呼吸距离、指尖轻触与口是心非呈现，严禁油腻中央空调或舔狗人设。
8. 断章刀法与融梗：章尾停在“新项目突遭校外老狐狸截胡”“门外响起另一位女主敲门声”或“死党差点说漏男主幕后身份”那一秒；贴合校园吐槽语境，融梗节奏服从本书 meme_density，不做硬性条数限制。""",
    },
    {
        "id": "fanqie_infinite_folklore",
        "name": "🌀 无限流/生存游戏/中式民俗悬疑（2026王牌）",
        "genres": ["规则怪谈", "末世爽剧", "玄幻修仙"],
        "tags": ["无限流", "中式民俗", "生存游戏", "高智商局中局", "群像", "克苏鲁"],
        "desc": "高智商局中局 + 东方民俗诡异 + 群像生死博弈 + 重要角色提前 5~20 章埋暗线伏笔登场",
        "rules_markdown": """【🌀 无限流/生存游戏/中式民俗悬疑 2.0 六维铁律】
1. 规则闭环开篇：副本开局前500字必须亮出清晰、带致命漏洞的“游戏规则/民俗禁忌”，让读者能同步参与推理博弈。
2. 感官压迫与中式恐怖：善用红灯笼、纸人、戏腔、香灰味、旧钟声、视线死角等东方民俗微观意象营造细思极恐，短句快切拉高心跳。
3. 高智商爽点循环：表面死局压迫 → 队友犯错触发代价（立规则威信）→ 主角抓到文字/人性漏洞反向做局 → 绝地反杀副本BOSS或幕后黑手。
4. 群像刻画与暗线伏笔登场：每个副本至少塑造1~2个有鲜明执念、弱点或反转身份的同行者；仅对每卷 1~2 位重量级幕后强敌或关键盟友提前 5~20 章埋暗线伏笔（匿名提示/暗中截胡/极小信物特征），其余角色按副本逻辑自然正面登场，严禁全员神秘人套路。
5. 专属雷区：严禁主角靠凭空开挂“突然猜中答案”，所有破局线索必须在前文埋过可验证细节；双时间线未揭晓前绝不提前泄底；融梗严格服从全局/单章 meme_density，不做硬性条数限制。
6. 断章刀法：停在倒计时归零前1秒、新一条矛盾规则浮现、或身旁最信任队友露出非人破绽的瞬间。""",
    },
    {
        "id": "fanqie_short_drama_revenge",
        "name": "🎬 短剧化高反转/大女主虐渣马甲（红果高适配）",
        "genres": ["现言甜宠", "古风宫斗", "都市脑洞"],
        "tags": ["红果短剧", "强反转", "大女主", "虐渣", "掉马甲", "智斗设局"],
        "desc": "绑定红果短剧节奏：冲突极速外化、反派智商在线、借势设局掉马打脸",
        "rules_markdown": """【🎬 短剧化高反转/大女主虐渣马甲 2.0 六维铁律】
1. 镜头感黄金开局：第一幕直接切入最具戏剧张力的公开名场面（退婚宴/家宴逼宫/庆功宴抢功/认亲现场），前200字亮明恶人与羞辱动作。
2. 极速情绪对抗：主角内核清醒、绝不内耗忍气吞声，反击干脆利落且讲究实证与手腕，台词金句频出，适合短剧高光切片。
3. 智斗设局掉马爽点：充分利用身份信息差，但**反派必须智商在线、会防备会反咬；掉马必须借势设局、固定证据链一击毙命，而非单纯亮顶级身份压人，严禁全员恶人降智送脸**。
4. 节奏密度：每600~800字安排一次语言交锋或局势小反转，严禁冗长心理独白与无意义日常灌水。
5. 专属雷区：严禁原谅渣男/极品亲戚、严禁靠男主全权代打（主角自己必须是破局核心）、严禁写拖泥带水的误会戏超过2章；融梗服从本书全局/单章 meme_density，不做硬性条数限制。
6. 断章刀法：停在关键证据链当众投屏、老狐狸反派识破第一层试探却撞进第二层死局、或反派刚签完协议脸色骤变的瞬间。""",
    },
    {
        "id": "fanqie_female_gossip",
        "name": "🌸 番茄女频吃瓜/发疯心声流（2.0）",
        "genres": ["现言甜宠", "古风宫斗"],
        "tags": ["偷听心声", "恋综吃瓜", "发疯文学", "穿书", "反差喜剧", "智斗试探"],
        "desc": "全员偷听心声/恋综吃瓜/穿书逆袭 + 聪明对手反向试探心声的智斗拉扯",
        "rules_markdown": """【🌸 番茄女频吃瓜/发疯心声流 2.0 六维铁律】
1. 反差人设开篇：女主表面岁月静好/咸鱼摆烂，内心弹幕疯狂吃瓜吐槽，前500字制造“她以为没人听见 vs 关键人物听得一清二楚”的反差名场面。
2. 吃瓜与智斗双循环：严防中后期无限重复“换极品→爆黑料→喷茶”的流水线！必须**引入聪明对手察觉异常或故意抛假料反向试探心声，制造猜疑、反钓鱼与信息差智斗拉扯**。
3. 对话与苏感细节：交锋台词机灵鲜活；男主/盟友的偏爱用具体护短动作体现（递水、挡刀、暗中补刀），不写空洞甜腻情话。
4. 专属雷区：禁止女主真圣母帮极品洗白、禁止为了搞笑完全丢掉主线成长、禁止心声刷屏却没有旁人听见后的真实博弈反应。
5. 断章刀法：停在女主内心刚摸到更大秘辛、或高智商对手似笑非笑顺着她心声反向试探的那一秒。
6. 融梗风格：心声区贴合吃瓜/发疯语境，具体节奏与密度完全服从本书全局/单章 meme_density，不做硬性条数限制。""",
    },
    {
        "id": "fanqie_rules_horror",
        "name": "🕯️ 番茄规则怪谈/国运智斗（2.0）",
        "genres": ["规则怪谈"],
        "tags": ["规则纸条", "国运直播", "弹幕减压", "逻辑破局", "规则反制"],
        "desc": "诡异规则纸条 + 规则互相制衡与现实逻辑反向锁死诡异 + 直播弹幕反差减压",
        "rules_markdown": """【🕯️ 番茄规则怪谈/国运智斗 2.0 六维铁律】
1. 纸条规则具象化：规则条款必须带明确编号、文字陷阱或相互矛盾的真假条款，让读者跟着主角一起找漏洞。
2. 紧张与反差双线：副本内用声音、温度、倒影等微观细节拉满窒息压迫感；穿插简短外界直播弹幕制造情绪宣泄口，但禁止喧宾夺主。
3. 智斗破局爽点：主角善用**规则互相制衡、权限冲突、契约漏洞或现实底层逻辑反向锁死诡异**（严禁每本都套用同一套固定套路），打出高智商博弈与窒息反杀。
4. 专属雷区：禁止弹幕篇幅超过正文的20%、禁止规则逻辑前后吃书、禁止主角靠金手指硬抗规则无视代价。
5. 断章刀法：停在敲门声响起第3下、灯突然熄灭、或纸条背面浮现红字追加条款的瞬间。
6. 融梗风格：热梗主要放在外界弹幕和主角冷静吐槽里，诡异实体保持诡谲严肃；具体节奏与密度完全服从本书全局/单章 meme_density，不做硬性条数限制。""",
    },
    {
        "id": "fanqie_short_hit",
        "name": "⚡ 番茄爆款短故事（1万字强反转 2.0）",
        "genres": ["现言甜宠", "古风宫斗", "都市脑洞", "规则怪谈"],
        "tags": ["短故事", "1万字", "第一人称", "三幕反转", "伏笔回收"],
        "desc": "前100字抓眼球，第一人称强代入，每1500字反转且前2000字必埋可验证线索",
        "rules_markdown": """【⚡ 番茄 1 万字爆款短故事 2.0 六维铁律】
1. 黄金第一屏：前100字必须抛出炸裂冲突现场或反常识第一人称宣言，瞬间钩住读者。
2. 极致信息密度与伏笔铁律：砍掉一切多余路人甲与过场寒暄，全篇紧咬核心恩怨与秘密剥洋葱，每1500字一次实质反转；**核心大反转的关键线索必须在前面 2000 字内埋有隐蔽可验证伏笔，杜绝凭空硬转**。
3. 强情绪共鸣：优先第一人称，把委屈/背叛/荒诞感写透，再把反击布局写得滴水不漏、大快人心。
4. 专属雷区：禁止慢热铺垫、禁止支线发散、禁止反派降智送人头、禁止结局强行说教或留烂尾。
5. 结构节奏：第1幕抛痛点与埋伏笔（25%）→ 第2幕连环设局诱敌（35%）→ 第3幕公开总爆发与伏笔回收大反转（30%）→ 干脆回味收尾（10%）。
6. 融梗风格：以锐利金句和情绪反差为主，具体节奏与密度完全服从本书全局/单章 meme_density，不做硬性条数限制。""",
    },
    {
        "id": "fanqie_xianxia_dihua",
        "name": "☯️ 玄幻迪化/苟道宗门反套路（2.0）",
        "genres": ["玄幻修仙"],
        "tags": ["迪化流", "苟道", "宗门反差", "智斗借力", "怂萌初心"],
        "desc": "主角真怕死想苟的怂萌初心 + 有代价的保命底牌 + 信息差设局借力与团战险中翻盘",
        "rules_markdown": """【☯️ 玄幻迪化/苟道宗门反套路 2.0 六维铁律】
1. 核心信息差：主角每一步行为都有极度接地气的真实动机（想准点下班/怕死/省灵石），但落在宗门长老、圣女或敌对老祖眼里全被自动脑补成“绝世高人的无上布局”。
2. 双重视角反差：写完主角朴实无华的动作后，紧跟一段旁观大佬的“过度解读心理戏”，反差越大笑点越炸，且不同配角脑补角度要各有性格差异。
3. 怂萌初心与有代价底牌：始终保留主角真怕死想苟的怂萌初心，绝不因战绩变强而飘了自大张扬；保留真实保命底牌但受**明确消耗、冷却或触发条件限制**，关键时刻靠信息差、设局借力、阵法陷阱与徒弟/盟友团战破绽险中翻盘，严禁一秒清屏。
4. 境界与资源清晰：严格遵守设定圣经里的灵气境界、丹药、宗门阶层，严禁跨大境界零代价轻松秒杀多名强敌。
5. 专属雷区：禁止只靠嘴炮脑补毫无危机感、禁止所有配角用同一套台词脑补导致审美疲劳、禁止战斗堆砌空泛宏观大词；融梗服从本书全局/单章 meme_density，不做硬性条数限制。
6. 断章刀法：停在主角本想顺手溜走却意外撞破强敌杀局、保命底牌进入冷却而更难缠的高智商强敌步步逼近、或徒弟一个离谱误解把主角推上绝境风口的那一秒。""",
    },
    {
        "id": "fanqie_urban_tycoon",
        "name": "💰 都市神豪/职场反内卷特殊行业（2.0）",
        "genres": ["都市脑洞"],
        "tags": ["职场反内卷", "劳动法", "合同漏洞", "证据链智斗", "克制藏拙"],
        "desc": "劳动法/合同漏洞/行业证据链智斗破局为主 + 财富仅作兜底暗牌 + 克制藏拙不炫富",
        "rules_markdown": """【💰 都市神豪/职场反内卷 2.0 六维铁律】
1. 痛点共鸣开篇：从真实打工人/都市痛点切入（画大饼、恶意扣绩效、相亲羞辱、房东涨租、特殊行业潜规则），前300字让读者瞬间代入。
2. 细节真实感：写职场博弈、商业反制或特殊行业（律所/法医/鉴宝/金融/HR）时，用具体数字、劳动法条款、合同漏洞、行业内幕术语增强真实质感，拒绝假大空炫富。
3. 证据链智斗为主、财富为暗牌：破局爽点以**劳动法维权、合同漏洞反杀、行业证据链固定、舆论与利益博弈**为核心，系统财富/人脉仅作关键时刻的兜底暗牌；主角克制藏拙、懂留后手，严禁当众甩黑卡或无脑收购砸死老板式的暴发户张扬。
4. 专属雷区：禁止炫富流于流水账报菜名、禁止对手清一色无脑蠢货、禁止触碰现实敏感红线与违规金融诱导。
5. 断章刀法：停在黑心领导刚得意签完违法辞退书却收到仲裁庭传票与审计进场通知、或对手刚设好舆论陷阱却发现主角早已全程公证留痕的瞬间。
6. 融梗风格：贴合职场反内卷与现实吐槽语境，具体节奏与密度完全服从本书全局/单章 meme_density，不做硬性条数限制。""",
    },
    {
        "id": "fanqie_apocalypse_hoard",
        "name": "📦 末世天灾囤货/安全屋基建（2.0）",
        "genres": ["末世爽剧"],
        "tags": ["天灾囤货", "重生倒计时", "安全屋基建", "外部掠夺博弈", "生存危机"],
        "desc": "重生倒计时囤货基建 + 防30章后宅屋流水账 + 高智商掠夺势力与安全屋真实漏洞博弈",
        "rules_markdown": """【📦 末世天灾囤货/安全屋基建 2.0 六维铁律】
1. 倒计时压迫与囤货爽感：前10章写足天灾倒计时紧迫感，列出具体诱人的实用物资与工程改装细节，用扎实准备满足读者安全感，同时保留资金/时间/渠道的真实阻力。
2. 对比反差与资源代价：写出末世极端环境与安全屋生活的感官反差，但电力、净水、医疗、弹药与设备损耗必须有真实消耗与维护压力，绝非永动机。
3. 中后期危机铁律（防 30 章后泄气）：严禁 30 章后退化成“宅屋涮肥牛看极品冻死”的单方面虐菜流水账！必须持续引入**高智商外部掠夺势力、安全屋真实防御漏洞（如排风/水源/信号暴露）、天灾次生异变与被迫外出探索博弈**。
4. 杀伐果断但智商在线：面对道德绑架极品或外部武装团伙，主角克制隐忍、不轻易暴露底牌，优先用信息差、地形陷阱与势力制衡化解危机。
5. 专属雷区：禁止囤货清单写得像枯燥购物小票没有剧情冲突、禁止圣母心泛滥放白眼狼进门；融梗服从本书全局/单章 meme_density，不做硬性条数限制。
6. 断章刀法：停在安全屋排风井传来专业破拆声、核心能源突发故障倒计时、或外部高智商首领通过微小痕迹锁定主角坐标的瞬间。""",
    },
    {
        "id": "fanqie_historical_era",
        "name": "🏯 历史天幕直播 / 年代重生致富（2.0）",
        "genres": ["历史脑洞", "年代重生", "古风宫斗"],
        "tags": ["天幕直播", "历史剧透", "年代致富", "时代阻力", "烟火气"],
        "desc": "天幕防纯科普排排坐震惊 + 年代流写实政策/人情/商战阻力 + 信息差步步为营",
        "rules_markdown": """【🏯 历史天幕直播 / 年代重生致富 2.0 六维铁律】
1. 跨时代信息差爽点：历史天幕流紧抓跨时代认知落差并推动真实朝局蝴蝶效应（严禁写成干巴巴科普+古人排排坐轮流震惊）；年代重生流紧抓物价时代差、政策风口与实干致富。
2. 真实时代阻力与烟火气：历史流写出不同朝代君臣的权谋算计与利益博弈；年代流写活供销社、大杂院、粮票的真实烟火气，并补足**真实政策边界、地方人情掣肘、同行竞争与资金链阻力，禁止靠先知无阻躺赢**。
3. 爽点闭环节奏：抛出现代方案/商机 → 遭遇现实质疑与既得利益者暗中卡脖子 → 主角克制藏拙、借规则与实效步步破局 → 稳步兑现声望/财富跃升。
4. 专属雷区：历史流禁止严重违背基本历史常识且无设定解释；年代流禁止一味撕极品亲戚拖慢搞钱主线，也禁止主角张扬显摆招来无脑降智反派。
5. 断章刀法：停在天幕预言引发朝堂暗流剧变、或年代集市突发对手联合断货/政策风向变动逼主角临场破局的瞬间。
6. 融梗风格：古风/年代语境保持时代沉浸感（土著严禁说现代软件黑话），具体节奏与密度完全服从本书全局/单章 meme_density，不做硬性条数限制。""",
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
    "令人啼笑皆非",
    "场面一度十分尴尬",
    "忍俊不禁",
    "十分滑稽",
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
        "label": "只读拉取书库总览与待发番茄章节队列",
        "endpoints": "GET /api/publisher/overview · GET /api/chapters/latest · GET /api/chapters/queue",
    },
    {
        "id": "publisher.mark_published",
        "role": "publisher",
        "default": True,
        "label": "单章或批量回写章节已上传番茄状态",
        "endpoints": "POST /api/chapters/{id}/mark-published · POST /api/publisher/books/{id}/mark-published-batch",
    },
    {
        "id": "publisher.metrics_write",
        "role": "publisher",
        "default": True,
        "label": "回传番茄实盘留存数据、包装实验记录与发布失败告警",
        "endpoints": "POST /api/publisher/books/{id}/metrics|packaging · POST /api/chapters/{id}/publish-failed",
    },
]

# DeepSeek built-in background librarian & editor toggles (all enabled by default; graceful fallback when LLM key unset)
DEEPSEEK_DAEMON_DEFAULTS: Dict[str, bool] = {
    "deepseek_auto_memory": True,
    "deepseek_auto_compress": True,
    "deepseek_implicit_recall": True,
    "deepseek_semantic_audit": True,
    "deepseek_retention_advisor": True,
}

# Stopwords excluded from L3 keyword recall on aliases so generic titles don't trigger recall storms
RECALL_ALIAS_STOPWORDS = {
    "老板", "师父", "师傅", "大人", "长老", "先生", "姑娘", "少爷", "小姐", "夫人",
    "系统", "秘书", "经理", "主任", "队长", "老头", "老人", "大叔", "阿姨", "兄弟",
    "前辈", "晚辈", "掌门", "宗主", "陛下", "殿下", "将军", "大人", "大师", "医生",
    "警察", "老师", "校长", "同学", "朋友", "对手", "反派", "主角", "路人",
}

# Generic extra/background names filtered out from DeepSeek automatic character creation
GENERIC_EXTRA_CHAR_NAMES = {
    "路人", "路人甲", "路人乙", "保安", "服务员", "黑衣人", "众人", "围观群众", "吃瓜群众",
    "打手", "小弟", "侍卫", "丫鬟", "店小二", "掌柜", "老板", "医生", "护士", "司机",
    "警察", "记者", "主持人", "系统", "旁白", "神秘人", "蒙面人", "外卖员", "前台",
}

# Cross-chapter chapter-ending hook clichés for gentle repetition warning (Phase 3.1)
CROSS_CHAPTER_HOOK_PATTERNS: List[Dict[str, object]] = [
    {"id": "phone_alarm", "label": "手机/警报突响断章", "keywords": ["手机震动", "手机响", "电话响", "铃声响", "来电显示", "警报炸响", "警报嘶鸣", "警报响", "短信弹出", "消息弹出"]},
    {"id": "door_burst", "label": "推门/踹门闯入断章", "keywords": ["大门推开", "房门推开", "门被推开", "门被踹开", "大门轰然", "推门而入", "破门而入"]},
    {"id": "cold_threat", "label": "冷笑/眼神放狠话断章", "keywords": ["嘴角勾起", "眼中闪过一抹", "幽幽开口", "声音冰冷", "等着瞧", "游戏才刚刚开始", "好戏才刚刚开始"]},
    {"id": "system_ding", "label": "系统叮声弹窗断章", "keywords": ["【叮", "叮！", "系统提示", "面板弹出", "任务触发"]},
]

