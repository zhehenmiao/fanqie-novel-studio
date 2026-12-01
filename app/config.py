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

# Controllable meme intensity levels (anti-cringe: upper-bound inspiration, NEVER a forced checklist!)
MEME_INTENSITY_LEVELS: List[Dict[str, str]] = [
    {
        "id": "light",
        "name": "🟢 轻度点缀（0~1个）",
        "guide": "宁缺毋滥！每章最多在极度顺口处自然融入 0~1 个国民级热梗；若本章剧情偏严肃或没有丝滑切入点，直接 0 个不用，绝不破坏沉浸感。",
    },
    {
        "id": "medium",
        "name": "🟡 适度自然（0~2个·推荐）",
        "guide": "宁缺毋滥！每章最多自然融入 0~2 个最契合语境的国民级表达；必须水到渠成地藏进主角内心吐槽或生活化对话，不贴合宁可 0 个也不用。",
    },
    {
        "id": "heavy",
        "name": "🔥 密集沙雕（1~3个）",
        "guide": "沙雕脑洞流上限！每章精选 1~3 个最炸裂的反差梗抖包袱（绝不超过 3 个），重在一本正经胡说八道与语境反差，严禁硬念梗词堆砌。",
    },
    {
        "id": "off",
        "name": "⚪ 关闭融梗",
        "guide": "本章完全不引入网络热梗，纯粹走正剧/悬疑/写实沉浸式网文笔法。",
    },
]

MEME_INTENSITY_MAP = {x["id"]: x for x in MEME_INTENSITY_LEVELS}
PROMPT_MEME_MAX_BY_INTENSITY = {"off": 0, "light": 4, "medium": 5, "heavy": 6}

# Global house style rules automatically layered onto EVERY book (editable in UI -> Skill Library)
DEFAULT_GLOBAL_WRITING_RULES: str = """【全站番茄爆款通用底规（对所有书稿即时生效）】
1. 镜头画面感（短剧化叙事）：少用抽象形容词总结，多用可拍成短剧的动作、微表情、道具特写、环境声效和带火药味的短对话推进。
2. 围观群众层次感：每次打脸或反转，至少写出 2 层旁观者反应（先轻蔑嘲讽 → 再哑口无言/茶杯落地/大佬倒贴），严禁干瘪说“众人震惊极了”。
3. 手机端极致呼吸感：单段严格 35~110 字，对话独立成行，拒绝超过 170 字的大段黑块；段落开头轮换动作/声音/对话/物件/心理，严禁连续 4 段同字开头。
4. 零 AI 机械腔：禁用 41 条 AI 套话黑名单与 20 个菜市场撞车名，控制“微微一笑/眉头一皱/瞳孔一缩/冷笑一声”等微动作绝不跨章复读。"""

# Built-in Fanqie Novel 2.0 Writing Skill Presets (10 full-track 2026 presets)
DEFAULT_SKILL_PRESETS: List[Dict[str, str]] = [
    {
        "id": "fanqie_brainhole",
        "name": "🍅 番茄男频脑洞/反套路（2.0）",
        "genres": ["都市脑洞", "玄幻修仙", "校园二次元"],
        "tags": ["黄金三章", "系统", "脑洞", "反套路", "嘴炮", "松弛感"],
        "desc": "黄金三章 + 300字出冲突 + 1000字亮金手指 + 松弛嘴炮反套路 + 强断章钩子",
        "rules_markdown": """【🍅 番茄男频脑洞/反套路 2.0 六维铁律】
1. 开篇黄金钩子：第1章前300字直接抛主角离谱困境或反常识开局，严禁写世界观历史说明书；前1000字亮出核心金手指，第1~3章完成首次公开打脸闭环。
2. 爽点升级循环：新地图/新反派施压 → 主角松弛感反套路破局 → 围观破防震惊 → 系统/能力可视化结算奖励 → 引出更大舞台。
3. 人设与对话质感：主角拒绝憋屈圣母与装深沉，保持“嘴毒清醒/松弛老六/有仇当场报”的活人感，台词短促带梗带刺。
4. 专属雷区：禁止开局水2000字背景设定、禁止反派无脑送人头降智、禁止主角拿到外挂后藏着掖着不兑现爽感。
5. 断章刀法：单章四段式（15%承接→30%冲突→40%反转打脸→15%断章），停在异变突发、大人物现身或底牌刚掀开一半的那一秒。
6. 融梗姿势：优先将热梗化入主角内心OS、系统吐槽弹窗或吃瓜配角对话，绝不硬拗解释梗义。""",
    },
    {
        "id": "fanqie_absurd_comedy",
        "name": "🤪 抽象无厘头 / 疯癫反套路喜剧（2.0）",
        "genres": ["都市脑洞", "玄幻修仙", "末世爽剧", "规则怪谈", "校园二次元", "历史脑洞", "现言甜宠"],
        "tags": ["抽象无厘头", "疯癫反套路", "一本正经胡说八道", "跨频道对话", "三拍喜剧", "去AI尬笑"],
        "desc": "庄严外壳×离谱内核 + 三拍直角拐弯 + 已读乱回跨频道对话 + 严禁解释笑点 + 疯癫为表爽点为骨",
        "rules_markdown": """【🤪 抽象无厘头 / 疯癫反套路喜剧 2.0 八维铁律】
1. 一本正经胡说八道（庄严外壳 × 离谱内核）：世界观、反派和仪式越庄严，主角用最市井、最打工人、最荒诞的底层逻辑硬核解构时反差越炸裂（如用《劳动法》/拼多多砍一刀/物业催缴逻辑硬刚宗门老祖、末世BOSS或诡异规则）；主角必须全程极度认真、逻辑自洽，绝不自己先笑场。
2. 喜剧三拍刀法（铺预期 → 顺半步 → 直角拐弯）：每个包袱先铺1~2句正经氛围建立读者预期，再突然用离谱细节一刀劈歪，最后用极度冷静的大白话收口；单章每400~600字必须有一次笑点换挡或预期反转，节奏绝不拖泥带水。
3. 跨频道对话（已读乱回 / 鸡同鸭讲推进剧情）：反派按苦大仇深或灭门装逼剧本念狠话，主角全程在“算成本/干饭/卡系统Bug/维权索赔”频道严肃接茬，双方各说各话却严丝合缝推进打脸与主线。
4. 严禁解释笑点 & 严禁 AI 尬笑（死线铁律）：绝对禁止写“场面十分滑稽”“众人忍俊不禁”“令人啼笑皆非”“他觉得很好笑”或括号吐槽注释！好笑只能靠具体的荒诞物理细节与对手石化的生理反应（如捏碎茶杯、掏速效救心丹发现装的是薄荷糖、CPU烧干当场沉默三秒）来呈现。
5. 疯癫为表、爽点为骨（防段子散架）：抽象无厘头绝不是无主线灌水段子合集！本章70%以上的离谱操作必须直接兑现成真实收益（反杀强敌、白嫖至宝、收编大佬、触发系统暴击或推进主线），笑完立刻爽到。
6. 反套路拆旧梗：遇经典老套桥段一律反着拆——反派放狠话先开录音算精神损失费、退婚流当场核算彩礼加折旧费、绝境悟道选择先卡机制漏洞再反手举报给天道。
7. 去 AI 味画面动作：禁绝“空气仿佛凝固”“嘴角勾起弧度”“不是X而是Y”排比腔；全程短句快切，用荒诞精准的动作代替情绪形容（如“他神色肃穆地从储物戒掏出一把生锈菜刀，顺手拍了根黄瓜”）。
8. 抽象断章刀法：章尾停在主角刚掏出更离谱的道具/方案、反派被逼到精神失常刚想掀桌子、或主角一句胡说八道竟然一语成谶引发惊天异象的那一秒。""",
    },
    {
        "id": "fanqie_harem_tease",
        "name": "💘 痞帅不正经 / 多女主极限拉扯（2.0）",
        "genres": ["都市脑洞", "玄幻修仙", "末世爽剧", "规则怪谈", "校园二次元", "历史脑洞", "古风宫斗", "年代重生", "现言甜宠"],
        "tags": ["多女主修罗场", "痞帅不正经", "极限推拉", "反差御姐", "反撩坏女人", "亲密度进阶"],
        "desc": "平时嘴贫不正经×大事狠辣护短 + 反差女主互撩不花瓶 + 7:3 事业与拉扯双线 + 合规性张力修罗场",
        "rules_markdown": """【💘 痞帅不正经 / 多女主极限拉扯 2.0 七维铁律（可作主/副 Skill 叠加）】
1. 高级“不正经”人设（严禁油腻普信）：男主平时嘴贫松弛、爱顺口占便宜、擅长借正经借口（递文件/上药/挡风/系安全带）压近半步说双关浑话，把高冷女角色逗到耳尖发红自己却装无辜；但真到护短或翻盘时一秒收起吊儿郎当，狠辣兜底——反差感就是最大荷尔蒙。
2. 女主也有“不正经/反撩”灵魂（拒绝花瓶同质化）：多女主必须占据不同情感生态位——高冷嘴硬御姐（越讲规矩越经不起逗）× 妖孽反撩坏女人（比男主还不正经、主动飙骚话试探）× 白切黑/黏人护短型（表面乖巧或毒舌、吃起醋来暗戳戳宣示主权），各有独立主线与手腕。
3. 彻底消灭“公事公办同事腔”：男女对手戏严禁连续 5 句以上纯汇报工作！每谈几句正事，必须自然夹带眼神停顿、语气调侃、专属昵称或暗戳戳的偏心试探。
4. 7:3 事业与暧昧双线缠绕：70% 照常推进打脸/破局/搞钱主线，30% 把不正经撩拨与修罗场嵌进办事间隙、独处瞬间或危机刚解除时，绝不干水纯谈恋爱拖节奏。
5. 修罗场撞车张力：多女主同框或消息隔空撞车时，重点写语带双关的软刀子呛声、抢座/递茶/整理衣领等宣示主权的小动作，以及男主端水翻车或反将一军的喜剧爽感。
6. 亲密度阶梯推进（拒绝初见无脑白给）：严格参照人物档案中的「亲密度与情感阶段」（针锋试探 0-20 → 嘴硬破防 21-45 → 暧昧升温 46-65 → 暗中吃醋·修罗场 66-85 → 双向拿捏·死心塌地 86-100），层层推进，绝不失忆退回陌生同事！
7. 番茄合规拉扯红线：严禁低俗露骨与强迫描写；所有性张力全靠呼吸距离、指尖轻触、耳尖发烫、眼神拉丝、口是心非与事后嘴硬来呈现，稳过审且极度上头。""",
    },
    {
        "id": "fanqie_infinite_folklore",
        "name": "🌀 无限流/生存游戏/中式民俗悬疑（2026王牌）",
        "genres": ["规则怪谈", "末世爽剧", "玄幻修仙"],
        "tags": ["无限流", "中式民俗", "生存游戏", "高智商局中局", "群像", "克苏鲁"],
        "desc": "《十日终焉/斩神》式高智商局中局 + 东方民俗诡异 + 群像生死博弈",
        "rules_markdown": """【🌀 无限流/生存游戏/中式民俗悬疑 2.0 六维铁律】
1. 规则闭环开篇：副本开局前500字必须亮出清晰、带致命漏洞的“游戏规则/民俗禁忌”，让读者能同步参与推理博弈。
2. 感官压迫与中式恐怖：善用红灯笼、纸人、戏腔、香灰味、旧钟声、视线死角等东方民俗意象营造细思极恐，短句快切拉高心跳。
3. 高智商爽点循环：表面死局压迫 → 队友犯错触发代价（立规则威信）→ 主角抓到文字/人性漏洞反向做局 → 绝地反杀副本BOSS或幕后黑手。
4. 群像刻画：每个副本至少塑造1~2个有鲜明执念、弱点或反转身份的同行者，不要写成清一色工具人。
5. 专属雷区：严禁主角靠凭空开挂“突然猜中答案”，所有破局线索必须在前文埋过可验证细节；双时间线未揭晓前绝不提前泄底。
6. 断章刀法：停在倒计时归零前1秒、新一条矛盾规则浮现、或身旁最信任队友露出非人破绽的瞬间。""",
    },
    {
        "id": "fanqie_short_drama_revenge",
        "name": "🎬 短剧化高反转/大女主虐渣马甲（红果高适配）",
        "genres": ["现言甜宠", "古风宫斗", "都市脑洞"],
        "tags": ["红果短剧", "强反转", "大女主", "虐渣", "掉马甲", "不内耗"],
        "desc": "绑定红果短剧节奏：冲突极速外化、身份信息差、不内耗当场报仇、密集掉马打脸",
        "rules_markdown": """【🎬 短剧化高反转/大女主虐渣马甲 2.0 六维铁律】
1. 镜头感黄金开局：第一幕直接切入最具戏剧张力的公开名场面（退婚宴/家宴逼宫/庆功宴抢功/认亲现场），前200字亮明恶人与羞辱动作。
2. 极速情绪对抗：主角内核极度清醒、绝不内耗忍气吞声、有仇隔夜都不等——反击干脆利落，台词金句频出，极适合短剧高光切片。
3. 信息差掉马爽点：充分利用“全员以为她是落魄土包子/软柿子 vs 幕后顶级大佬/真千金/核心技术掌权人”的巨大反差，层层剥马甲。
4. 节奏密度：每600~800字必须有一次语言交锋或小反转，严禁冗长心理独白与无意义日常灌水。
5. 专属雷区：严禁原谅渣男/极品亲戚、严禁靠男主全权代打（主角自己必须是破局核心）、严禁写拖泥带水的误会戏超过2章。
6. 断章刀法：停在大佬推门鞠躬喊出主角隐藏身份、监控录像当众投屏、或反派刚签完卖身契脸色骤变的瞬间。""",
    },
    {
        "id": "fanqie_female_gossip",
        "name": "🌸 番茄女频吃瓜/发疯心声流（2.0）",
        "genres": ["现言甜宠", "古风宫斗"],
        "tags": ["偷听心声", "恋综吃瓜", "发疯文学", "穿书", "反差喜剧", "团宠"],
        "desc": "全员偷听心声/恋综吃瓜/穿书逆袭，表面淡定+内心狂刷弹幕反差喜剧",
        "rules_markdown": """【🌸 番茄女频吃瓜/发疯心声流 2.0 六维铁律】
1. 反差人设开篇：女主表面岁月静好/咸鱼摆烂，内心弹幕疯狂吃瓜吐槽，前500字制造“她以为没人听见 vs 全场大佬/全家听得一清二楚”的爆笑名场面。
2. 吃瓜爽点循环：新人物登场装白莲/吹牛 → 女主心声精准剧透黑料/绿帽/破产倒计时 → 旁观当事人手抖喷茶/当场核实 → 极品社死+女主莫名被团宠加薪。
3. 对话与苏感细节：交锋台词机灵带梗；男主/盟友的偏爱用具体护短动作体现（递水、挡刀、默默补刀），不写空洞甜腻情话。
4. 专属雷区：禁止女主真圣母帮极品洗白、禁止为了搞笑完全丢掉主线成长、禁止心声刷屏却没有旁人听见后的连锁反应。
5. 断章刀法：停在女主内心刚准备曝下一个更大秘辛、或高冷男主突然凑近顺着她心声接话的那一秒。
6. 融梗姿势：心声区天然适合融入吃瓜/发疯热梗，但每次控制在1~2句神补刀，避免堆砌出戏。""",
    },
    {
        "id": "fanqie_rules_horror",
        "name": "🕯️ 番茄规则怪谈/国运智斗（2.0）",
        "genres": ["规则怪谈"],
        "tags": ["规则纸条", "国运直播", "弹幕减压", "逻辑破局", "职场反制诡异"],
        "desc": "诡异规则纸条 + 逻辑陷阱破局 + 外界直播间弹幕反差减压",
        "rules_markdown": """【🕯️ 番茄规则怪谈/国运智斗 2.0 六维铁律】
1. 纸条规则具象化：规则条款必须带明确编号、文字陷阱或相互矛盾的真假条款，让读者跟着主角一起找漏洞。
2. 紧张与反差双线：副本内用声音、温度、倒影等细节拉满窒息压迫感；穿插3~5条简短外界直播弹幕（从绝望吐槽到狂刷666）制造情绪宣泄口。
3. 智斗破局爽点：主角善用规则反制诡异（比如用规则A逼诡异遵守规则B，或反向给诡异签劳动合同/发考勤表），打出高智商喜剧或压迫反杀。
4. 专属雷区：禁止弹幕篇幅超过正文的20%喧宾夺主、禁止规则逻辑前后吃书。
5. 断章刀法：停在敲门声响起第3下、灯突然熄灭、或纸条背面浮现红字追加条款的瞬间。
6. 融梗姿势：把热梗主要放在外界弹幕和主角冷静毒舌的内心吐槽里，诡异实体本身保持诡谲严肃以维持反差张力。""",
    },
    {
        "id": "fanqie_short_hit",
        "name": "⚡ 番茄爆款短故事（1万字强反转 2.0）",
        "genres": ["现言甜宠", "古风宫斗", "都市脑洞", "规则怪谈"],
        "tags": ["短故事", "1万字", "第一人称", "三幕反转", "快节奏"],
        "desc": "前100字抓眼球，第一人称强代入，每1500字一次大反转，专攻短故事爆款",
        "rules_markdown": """【⚡ 番茄 1 万字爆款短故事 2.0 六维铁律】
1. 黄金第一屏：前100字必须抛出炸裂冲突现场或反常识第一人称宣言（如“我死在婚礼前夜，重生后第一件事是给渣男和闺蜜买了同款墓地”）。
2. 极致信息密度：砍掉一切多余路人甲与过场寒暄，全篇紧咬核心恩怨与秘密剥洋葱，每1500字必须有一次实质性剧情反转。
3. 强情绪共鸣：优先第一人称，把委屈/背叛/荒诞感写透，再把反击布局写得滴水不漏、大快人心。
4. 专属雷区：禁止慢热铺垫、禁止支线发散、禁止结局强行说教或留烂尾。
5. 结构节奏：第1幕抛痛点与布局（25%）→ 第2幕连环设局诱敌（35%）→ 第3幕公开总爆发与终极反转（30%）→ 干脆回味收尾（10%）。
6. 融梗姿势：以锐利金句和情绪反差为主，点缀1~2个贴合语境的犀利吐槽梗即可。""",
    },
    {
        "id": "fanqie_xianxia_dihua",
        "name": "☯️ 玄幻迪化/苟道宗门反套路",
        "genres": ["玄幻修仙"],
        "tags": ["迪化流", "苟道", "宗门反差", "沙雕喜剧", "脑补大能"],
        "desc": "主角真摆烂/真苟命 vs 全宗门疯狂脑补成隐世大能，喜剧反差+越级打脸",
        "rules_markdown": """【☯️ 玄幻迪化/苟道宗门反套路 2.0 六维铁律】
1. 核心信息差：主角每一步行为都有极度接地气的真实动机（想准点下班/怕死/省灵石），但落在宗门长老、圣女或敌对老祖眼里全被自动脑补成“绝世高人的无上布局”。
2. 双重视角反差：写完主角朴实无华的动作后，紧跟一段旁观大佬的“过度解读心理戏”，反差越大笑点越炸。
3. 实力底气兜底：搞笑归搞笑，主角必须有真实能保命/碾压的底牌（如系统暴击、被动满级功法、误打误撞练成神体），关键时刻能实打实镇压全场。
4. 境界与资源清晰：严格遵守设定圣经里的灵气境界、丹药、宗门阶层，升级突破要有明确异象与围观震撼。
5. 专属雷区：禁止只靠嘴炮脑补从不真动手、禁止所有配角都用同一套台词脑补导致审美疲劳。
6. 断章刀法：停在主角随手一招引发天劫异象、或敌宗老祖刚放完狠话却被主角院里一条狗吓跪的瞬间。""",
    },
    {
        "id": "fanqie_urban_tycoon",
        "name": "💰 都市神豪/职场反内卷特殊行业",
        "genres": ["都市脑洞"],
        "tags": ["职场反内卷", "神豪返现", "劳动法", "特殊行业", "阶层逆袭"],
        "desc": "系统返现/劳动法硬刚黑心老板/特殊行业秘闻，真实痛点+消费与阶层逆袭爽感",
        "rules_markdown": """【💰 都市神豪/职场反内卷 2.0 六维铁律】
1. 痛点共鸣开篇：从真实打工人/都市痛点切入（画大饼、恶意扣绩效、相亲羞辱、房东涨租、特殊行业潜规则），前300字让读者瞬间血压拉满代入。
2. 细节真实感：写神豪消费、职场博弈或特殊行业（律所/法医/鉴宝/金融/HR）时，用具体数字、合同条款、行业内幕术语增强真实质感，拒绝假大空炫富。
3. 态度前后反差：先写势力眼领导/势利亲戚/拜金前任的嘴脸，再写主角亮出返现账单/收购协议/铁证后对方的光速变脸与悔青肠子。
4. 专属雷区：禁止炫富流于流水账报菜名、禁止触碰现实敏感红线与违规金融诱导。
5. 断章刀法：停在老板嚣张签完开除协议却收到新董事长任命通知、或银行到账短信连响十声的瞬间。
6. 融梗姿势：非常适合融入职场黑话、反内卷、大厂吐槽类热梗，让主角像嘴替一样帮读者出气。""",
    },
    {
        "id": "fanqie_apocalypse_hoard",
        "name": "📦 末世天灾囤货/安全屋基建",
        "genres": ["末世爽剧"],
        "tags": ["天灾囤货", "重生倒计时", "安全屋基建", "打脸极品邻居", "杀伐果断"],
        "desc": "重生倒计时疯狂囤物资清单 + 堡垒级安全屋升级 + 打脸道德绑架极品邻居",
        "rules_markdown": """【📦 末世天灾囤货/安全屋基建 2.0 六维铁律】
1. 倒计时压迫与囤货爽感：前10章写足“距离极寒/高温/酸雨降临还有X天”的紧迫感，列出具体诱人的囤货清单（热腾腾火锅、静音发电机、防弹玻璃、净水系统），用丰盈物资满足读者安全感。
2. 对比反差拉满：天灾降临后，屋外零下六十度惨叫连天、啃压缩饼干，屋内主角吹暖气涮肥牛喝冰阔落，感官对比越强烈越上头。
3. 杀伐果断不圣母：面对前期嘲讽主角、灾后上门道德绑架借粮抢房的极品亲戚与邻居，绝不心软，防盗电网/监控反杀干脆利落。
4. 基建与探索递进：从单人安全屋 → 升级防御/种植能源自循环 → 外出搜寻稀缺科技/异能晶核 → 建立势力秩序，确保10万字后有持续主线。
5. 专属雷区：禁止囤货清单写得像枯燥购物小票没有剧情冲突、禁止圣母心泛滥放白眼狼进门。
6. 断章刀法：停在安全屋红外警报深夜骤响、极品邻居带着暴徒撬门触发陷阱、或天灾第二阶段异变降临的瞬间。""",
    },
    {
        "id": "fanqie_historical_era",
        "name": "🏯 历史天幕直播 / 年代重生致富",
        "genres": ["历史脑洞", "年代重生", "古风宫斗"],
        "tags": ["天幕直播", "历史剧透", "年代致富", "信息差", "烟火气"],
        "desc": "天幕剧透历史引发古人君臣震惊，或七八零年代靠信息差与烟火气逆袭暴富",
        "rules_markdown": """【🏯 历史天幕直播 / 年代重生致富 2.0 六维铁律】
1. 跨时代信息差爽点：历史天幕流紧抓“现代常识/未来科技/历史意难平剧透”与古人认知的巨大落差；年代重生流紧抓“物价时代差、政策风口、先知商机”。
2. 群像反应与时代烟火气：历史流写出始皇/汉武/李世民/朱元璋等不同朝代君臣性格各异的震惊与争论；年代流写活供销社、大杂院、粮票、第一桶金的真实烟火气。
3. 爽点闭环节奏：抛出现代事物/商业奇招 → 众人质疑嘲笑 → 现实效果降维打击（亩产翻倍/大炮轰鸣/日进斗金）→ 全场跪服或极品亲戚眼红破防。
4. 专属雷区：历史流禁止严重违背基本历史常识且无设定解释；年代流禁止一味撕极品亲戚拖慢搞钱主线，每2~3章必须有实打实的财富/地位跃升。
5. 断章刀法：停在天幕刚亮出下一位千古一帝黑历史标题、或年代集市突发工商/竞争对手截胡反被主角反杀的瞬间。
6. 融梗姿势：古风/年代语境以轻度克制融梗为主，多放在主角内心现代吐槽或天幕现代弹幕里，保持历史与年代沉浸感。""",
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

