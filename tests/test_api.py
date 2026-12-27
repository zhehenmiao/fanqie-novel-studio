import io
from pathlib import Path
from PIL import Image
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    db_file = str(tmp_path / "test_novel_studio.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("ADMIN_PASSWORD", "novelpass")

    from app import config, cover
    config.settings.DB_PATH = db_file
    config.settings.ADMIN_PASSWORD = "novelpass"
    cover.COVER_DIR = tmp_path / "covers"
    cover.COVER_DIR.mkdir(parents=True, exist_ok=True)

    from app.main import app
    with TestClient(app) as c:
        yield c


def test_health_ui_auth_and_settings(client: TestClient):
    assert client.get("/api/health").status_code == 200
    ui = client.get("/")
    assert ui.status_code == 200
    assert "番茄 AI 网文创作工作台" in ui.text

    assert client.get("/api/books").status_code == 401
    login = client.post("/api/auth/login", json={"password": "novelpass"})
    assert login.status_code == 200
    headers = {"X-Admin-Token": login.json()["token"]}

    # Verify default 4 Fanqie Skill presets exist
    skills = client.get("/api/skills", headers=headers).json()["items"]
    assert len(skills) >= 4
    assert any(s["id"] == "fanqie_brainhole" for s in skills)

    # Save dual-model + meme-kb bridge + Publishing Agent API key
    upd = client.put(
        "/api/settings",
        headers=headers,
        json={
            "llm_api_key": "sk-test-novel-123456",
            "llm_outline_model": "deepseek-reasoner",
            "llm_write_model": "deepseek-chat",
            "meme_kb_url": "https://meme.cgzhm.top",
            "api_key": "fns_pub_agent_001",
            "author_name": "阿喵冲浪日记",
        },
    )
    assert upd.status_code == 200
    s = upd.json()["settings"]
    assert s["llm_configured"] is True
    assert s["llm_outline_model"] == "deepseek-reasoner"
    assert s["author_name"] == "阿喵冲浪日记"


def test_full_fanqie_workflow_wizard_meme_bridge_write_sync_revise_and_agent_queue(client: TestClient, monkeypatch):
    from app import main

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    headers = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=headers, json={"api_key": "fns_agent_key_99"})

    # 1. Mock AI Book Wizard -> creates book, Bible, characters, foreshadows, initial outlines, & 600x800 cover
    monkeypatch.setattr(
        main,
        "generate_book_blueprint",
        lambda **kwargs: {
            "title": "宗门全员内卷，我靠吐槽成仙",
            "alt_titles": ["绑定反内卷系统后我直接躺平飞升"],
            "blurb": "社畜陈默穿成修仙宗门杂役，只要当众拆穿长老画饼就能暴涨修为！",
            "tags": ["玄幻脑洞", "系统", "反内卷", "沙雕爽文"],
            "story_bible": "境界：炼气→筑基→金丹。金手指：反内卷吐槽系统，让对手破防即可获得吐槽点兑换修为。",
            "golden_three_eval": "92分：开篇300字冲突明确，反内卷设定极具番茄爽感。",
            "characters": [
                {"name": "陈默", "role": "主角", "realm_or_level": "炼气一层", "location": "外门杂役院", "personality": "嘴毒清醒反内卷"},
                {"name": "王执事", "role": "反派", "realm_or_level": "炼气六层", "location": "外门杂役院", "personality": "爱画大饼"},
            ],
            "foreshadows": [
                {"title": "残缺黑玉佩里的上古吐槽残魂", "details": "主角胸口玉佩在第一次吐槽时微微发烫", "planted_chapter": 1, "priority": "high"},
            ],
            "chapters": [
                {
                    "volume_no": 1, "volume_title": "第一卷 杂役反卷", "chapter_no": 1,
                    "title": "长老画大饼，我当场算时薪",
                    "scene_tags": ["社畜发疯", "装逼打脸"],
                    "outline": "陈默穿越即遇王执事强迫通宵劈柴画大饼，激活反内卷系统当众拆台。",
                    "hook_plan": "王执事气急败坏出手，陈默身上黑玉佩骤然亮起红光！",
                },
                {
                    "volume_no": 1, "volume_title": "第一卷 杂役反卷", "chapter_no": 2,
                    "title": "全宗门都听见我的吐槽弹幕",
                    "scene_tags": ["吐槽无语", "震惊反转"],
                    "outline": "系统升级，方圆百米众人突然都能听见陈默的心声吐槽。",
                    "hook_plan": "高冷大师姐突然停步回头盯住陈默。",
                },
            ],
        },
    )

    wiz = client.post(
        "/api/books/init-wizard",
        headers=headers,
        json={"premise": "996社畜穿越修仙宗门绑定反内卷吐槽系统", "mode": "serial", "genre": "玄幻修仙", "cover_style": "xuanhuan_gold"},
    )
    assert wiz.status_code == 200
    st = client.get(f"/api/tasks/status/{wiz.json()['job_id']}", headers=headers).json()
    assert st["status"] == "success"
    book_id = st["result"]["book"]["id"]

    # Verify 600x800 (3:4) Fanqie cover was auto-generated
    detail = client.get(f"/api/books/{book_id}", headers=headers).json()
    assert detail["book"]["title"] == "宗门全员内卷，我靠吐槽成仙"
    assert len(detail["characters"]) == 2
    assert len(detail["foreshadows"]) == 1
    assert len(detail["chapters"]) == 2
    cov_resp = client.get(detail["book"]["cover_url"])
    assert cov_resp.status_code == 200
    assert Image.open(io.BytesIO(cov_resp.content)).size == (600, 800)

    # 2. Mock meme-kb bridge + chapter writer + state diff extractor
    ch1_id = detail["chapters"][0]["id"]
    monkeypatch.setattr(
        main,
        "fetch_memes_for_chapter",
        lambda **kwargs: {
            "source": "meme-kb",
            "cooled_count": 0,
            "items": [{"term": "草台班子", "meaning": "表面高大上实则糊弄", "example_dialogue": "这宗门就是草台班子", "source_type": "classic"}],
        },
    )
    varied_blocks = (
        "陈默当着全场几十名外门弟子的面，掰着手指头算起灵石时薪，连厨房打杂的灵米补贴都没放过。\n\n"
        "围观的外门弟子先是一愣，随即有人没忍住噗嗤笑出声，场面一下子热闹得像菜市场。\n\n"
        "王执事的脸从铁青涨到猪肝色，袖子底下的手抖得连传音符都差点捏碎。\n\n"
        "“都给我闭嘴！谁再起哄，本月灵石全扣！”大嗓门回荡在柴房院子里，却压不住暗地里的窃窃私语。\n\n"
    )
    sample_prose = (
        "王执事背着手站在柴房门口，唾沫横飞地画着大饼。\n\n"
        "“陈默啊，宗门不会亏待努力的弟子，今晚这三千斤灵木劈完，明年大比说不定有你的名额！”\n\n"
        "陈默低头看了看自己磨出血泡的手掌，心底直接笑出声：合着这修仙大宗也是个草台班子？\n\n"
        + (varied_blocks * 14)
        + "就在王执事暴怒拍出一掌的瞬间，陈默胸口那枚黑玉佩骤然烫得吓人，一道金色弹幕轰然炸开在半空——\n\n"
        "“叮！检测到高浓度画饼，宿主成功触发暴击，修为直升炼气三层！”"
    )
    monkeypatch.setattr(
        main,
        "write_chapter_with_memory",
        lambda **kwargs: {"title": "长老画大饼，我当场算时薪", "content": sample_prose, "used_meme_terms": ["草台班子"]},
    )
    monkeypatch.setattr(
        main,
        "extract_chapter_state_diff",
        lambda **kwargs: {
            "summary": "陈默在杂役院当众拆穿王执事画大饼，激活反内卷系统暴涨至炼气三层，黑玉佩异动。",
            "character_updates": [
                {"name": "陈默", "role": "主角", "realm_or_level": "炼气三层", "location": "外门杂役院", "items_or_abilities": "反内卷吐槽系统、黑玉佩"},
            ],
            "new_foreshadows": [{"title": "高空金色弹幕惊动执法堂", "details": "执法堂长老感应到异常灵气波动", "priority": "high"}],
            "resolved_foreshadows": ["残缺黑玉佩里的上古吐槽残魂"],
        },
    )

    wr = client.post(f"/api/chapters/{ch1_id}/write", headers=headers, json={"auto_sync_state": True, "auto_ready": True})
    assert wr.status_code == 200
    wr_st = client.get(f"/api/tasks/status/{wr.json()['job_id']}", headers=headers).json()
    assert wr_st["status"] == "success"
    ch1 = wr_st["result"]["chapter"]
    assert ch1["word_count"] >= 2000
    assert ch1["quality_report"]["level"] == "green"
    assert ch1["used_meme_terms"] == ["草台班子"]

    # Verify post-chapter state auto-writeback updated character realm & resolved/added foreshadows!
    detail_after = client.get(f"/api/books/{book_id}", headers=headers).json()
    protag = next(c for c in detail_after["characters"] if c["name"] == "陈默")
    assert protag["realm_or_level"] == "炼气三层"
    assert any(f["title"] == "高空金色弹幕惊动执法堂" and f["status"] == "open" for f in detail_after["foreshadows"])
    assert any("黑玉佩" in f["title"] and f["status"] == "resolved" for f in detail_after["foreshadows"])

    # Verify book-level meme cooldown excludes '草台班子' for Chapter 2!
    from app.db import get_book_recent_used_memes
    cooled = get_book_recent_used_memes(book_id=book_id, last_n_chapters=15, exclude_chapter_no=2)
    assert "草台班子" in cooled

    # 3. Verify quality gate catches AI webnovel clichés & revise endpoint polishes it
    from app.writer import evaluate_chapter_quality
    bad_q = evaluate_chapter_quality(
        {"content": "命运的齿轮开始转动，他深邃的眼眸里闪过一丝精光，嘴角勾起一抹不易察觉的弧度，空气仿佛凝固。"},
        detail_after["book"],
    )
    assert bad_q["level"] == "yellow"
    assert len(bad_q["ai_cliches_found"]) >= 3

    # 4. Verify TXT & ZIP export
    txt = client.get(f"/api/books/{book_id}/export/txt", headers=headers)
    assert txt.status_code == 200 and "第1章" in txt.text
    z = client.get(f"/api/books/{book_id}/export/zip", headers=headers)
    assert z.status_code == 200 and z.content[:2] == b"PK"

    # 5. Verify Fanqie Publishing Agent Queue API with Bearer API_KEY + online backup
    agent_headers = {"Authorization": "Bearer fns_agent_key_99"}
    latest = client.get("/api/chapters/latest?status=ready", headers=agent_headers).json()
    assert latest["has_chapter"] is True
    assert latest["item"]["id"] == ch1_id
    assert latest["item"]["book_title"] == "宗门全员内卷，我靠吐槽成仙"

    mk = client.post(
        f"/api/chapters/{ch1_id}/mark-published",
        headers=agent_headers,
        json={"published_url": "https://fanqienovel.com/draft/1"},
    )
    assert mk.status_code == 200 and mk.json()["item"]["status"] == "published"
    assert client.get("/api/chapters/latest?status=ready", headers=agent_headers).json()["has_chapter"] is False

    bk = client.post("/api/maintenance/backup", headers=headers)
    assert bk.status_code == 200 and bk.json()["backup"]["kept_count"] >= 1


def test_server_agent_writing_loop_dual_timeline_deconstruct_and_deep_review(client: TestClient, monkeypatch):
    from app import main

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"api_key": "fns_writer_agent_88"})
    agent_h = {"Authorization": "Bearer fns_writer_agent_88"}

    # 1. Create book & add Dual Timeline secret (Author Truth vs Reader Known)
    b = client.post(
        "/api/books",
        headers=admin_h,
        json={"title": "诡异规则：我靠吐槽破局", "genre": "规则怪谈", "mode": "serial"},
    ).json()["item"]
    book_id = b["id"]

    tl = client.post(
        f"/api/books/{book_id}/timeline",
        headers=admin_h,
        json={
            "chapter_no": 1,
            "in_world_time": "第一夜零点",
            "reader_known": "宿管阿姨贴了三条禁止照镜子的规则",
            "author_truth": "宿管阿姨本身就是镜中世界逃出来的伪人，真正危险的是床底",
            "revealed": False,
        },
    )
    assert tl.status_code == 200

    # 2. Server Agent batch-creates chapter outlines directly (no built-in DeepSeek required!)
    bo = client.post(
        f"/api/agent/books/{book_id}/chapters/batch-outlines",
        headers=agent_h,
        json={
            "chapters": [
                {
                    "chapter_no": 1,
                    "title": "宿舍门后的第三条规则",
                    "scene_tags": ["吐槽无语", "震惊反转"],
                    "outline": "主角半夜醒来看到血红纸条，发现规则自相矛盾。",
                    "hook_plan": "门外响起宿管阿姨温柔的敲门声。",
                }
            ]
        },
    )
    assert bo.status_code == 200 and bo.json()["count"] == 1

    # 3. Server Agent pulls next writing task -> gets full memory pack including Dual Timeline & memes!
    monkeypatch.setattr(
        main,
        "fetch_memes_for_chapter",
        lambda **kwargs: {
            "source": "meme-kb",
            "cooled_count": 0,
            "items": [{"term": "这很难评", "meaning": "委婉吐槽离谱", "example_dialogue": "这规则说实话很难评", "source_type": "classic"}],
        },
    )
    task = client.get(f"/api/agent/next-task?book_id={book_id}&meme_query=吐槽", headers=agent_h).json()
    assert task["has_task"] is True
    assert "严禁提前泄底" in task["memory_context"]
    assert "镜中世界逃出来的伪人" in task["memory_context"]
    assert task["memes"][0]["term"] == "这很难评"
    assert len(task["banned_cliches"]) >= 30
    ch_id = task["chapter"]["id"]

    # 4. Server Agent submits finished chapter + state updates -> quality gate runs & memory DB updates!
    varied_horror = (
        "林舟蹲下身检查门锁划痕，顺手把不锈钢水杯挪到桌角当警戒线。\n\n"
        "走廊里的脚步声一停一顿，像是拖着一只灌满湿泥的旧麻袋在瓷砖上慢慢磨蹭。\n\n"
        "窗外的路灯忽明忽暗，冷白色的光切过地板，把床脚的影子拉得又细又长。\n\n"
        "“第三条说不许照镜子，可洗漱台正对着门缝，这设计简直离谱。”少年压低声音嘀咕了一句。\n\n"
    )
    clean_body = (
        "凌晨零点整，宿舍门缝里塞进一张沾着水渍的红纸。\n\n"
        "林舟眯着眼看完三条宿舍守则，忍不住在心底嘀咕：这宿管的逻辑漏洞比筛子还大，说实话这很难评。\n\n"
        + (varied_horror * 16)
        + "笃、笃、笃。\n\n门外忽然响起宿管阿姨笑吟吟的声音：“同学，你刚才是不是偷看床底了？”"
    )
    sub = client.post(
        f"/api/agent/submit-chapter/{ch_id}",
        headers=agent_h,
        json={
            "title": "宿舍门后的第三条规则",
            "content": clean_body,
            "used_meme_terms": ["这很难评"],
            "summary": "林舟发现宿舍守则矛盾，布置水杯警戒，门外响起宿管诡异敲门声。",
            "character_updates": [{"name": "林舟", "role": "主角", "location": "404宿舍", "items_or_abilities": "血红守则纸条"}],
            "new_foreshadows": [{"title": "床底的抓痕来源", "details": "似乎有人从床底往外爬过", "priority": "high"}],
            "timeline_event": {"in_world_time": "第一夜00:15", "reader_known": "门外宿管怀疑主角看了床底", "author_truth": "床底藏着上一任失踪室友的日记"},
            "status": "ready",
        },
    )
    assert sub.status_code == 200
    s_data = sub.json()
    assert s_data["quality_report"]["level"] == "green"
    assert s_data["state_applied"]["chars_updated"] == 1
    assert s_data["state_applied"]["fs_added"] == 1
    assert s_data["state_applied"]["timeline_added"] == 1

    # Verify next unwritten task is now empty (chapter 1 is already written & ready!)
    assert client.get(f"/api/agent/next-task?book_id={book_id}", headers=agent_h).json()["has_task"] is False

    # 5. Verify 3-Guard Deep Review & Hit Novel Deconstructor (mocked LLM)
    monkeypatch.setattr(
        main,
        "deep_review_chapter",
        lambda **kwargs: {
            "overall_score": 93,
            "verdict": "建议放行",
            "consistency_issues": [],
            "pacing_feedback": "开篇即给规则纸条，章尾敲门反转钩子极强。",
            "ai_flavor_fixes": [],
            "rewrite_instruction": "",
        },
    )
    dr = client.post(f"/api/chapters/{ch_id}/deep-review", headers=admin_h)
    assert dr.status_code == 200
    dr_st = client.get(f"/api/tasks/status/{dr.json()['job_id']}", headers=admin_h).json()
    assert dr_st["status"] == "success"
    assert dr_st["result"]["review"]["overall_score"] == 93

    monkeypatch.setattr(
        main,
        "deconstruct_reference_to_skill",
        lambda **kwargs: {
            "name": "🔥 拆书 · 快节奏规则怪谈流",
            "desc": "短句压迫感 + 弹幕反差吐槽",
            "rules_markdown": "1. 开篇直接亮规则纸条；2. 每500字埋一个逻辑破绽。",
        },
    )
    dc = client.post(
        "/api/skills/deconstruct",
        headers=admin_h,
        json={"sample_text": "这是一段用于测试爆款拆书提炼功能的番茄参考样章文本，包含紧凑对话与反转悬念。" * 5, "genre_hint": "规则怪谈"},
    )
    assert dc.status_code == 200
    dc_st = client.get(f"/api/tasks/status/{dc.json()['job_id']}", headers=admin_h).json()
    assert dc_st["status"] == "success"
    assert "拆书" in dc_st["result"]["skill"]["name"]


def test_dual_agent_rbac_isolation_factions_volumes_and_banned_names(client: TestClient, monkeypatch):
    from app import main
    from app.config import BANNED_OVERUSED_NAMES

    assert "林凡" in BANNED_OVERUSED_NAMES and "叶凡" in BANNED_OVERUSED_NAMES and "苏清雪" in BANNED_OVERUSED_NAMES

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}

    # Configure strictly separated writer_api_key vs publisher_api_key
    upd = client.put(
        "/api/settings",
        headers=admin_h,
        json={
            "writer_api_key": "fnw_secret_writer_only",
            "publisher_api_key": "fnp_secret_pub_only",
        },
    )
    assert upd.status_code == 200
    st = upd.json()["settings"]
    assert st["writer_api_key_configured"] is True
    assert st["publisher_api_key_configured"] is True

    writer_h = {"Authorization": "Bearer fnw_secret_writer_only"}
    pub_h = {"Authorization": "Bearer fnp_secret_pub_only"}

    # 1. Publishing Agent CANNOT open books, alter settings, or pull/submit writing tasks (must get 401!)
    assert client.post("/api/agent/books", headers=pub_h, json={"title": "越权开书"}).status_code == 401
    assert client.get("/api/agent/next-task", headers=pub_h).status_code == 401
    assert client.put("/api/settings", headers=pub_h, json={"author_name": "hacked"}).status_code == 401

    # 2. Writing Agent CAN open a full book with volumes + factions + characters + outlines!
    created = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "修仙界唯一不卷的摸鱼仙尊",
            "genre": "玄幻修仙",
            "story_bible": "境界：炼气→筑基→金丹。金手指：反内卷摸鱼值系统。",
            "volumes": [
                {
                    "volume_no": 1,
                    "title": "外门摸鱼风暴",
                    "target_words": 100000,
                    "main_map": "玄天宗外门灵田",
                    "main_boss": "内卷堂首座周严",
                    "goal": "靠摸鱼反卷晋升内门",
                    "climax": "外门大比当众躺赢打脸周严",
                }
            ],
            "factions": [
                {
                    "name": "玄天宗内卷堂",
                    "kind": "宗门机构",
                    "leaders": "周严",
                    "territory": "外门东峰",
                    "resources": "下品灵石矿",
                    "relation": "敌对",
                }
            ],
            "characters": [
                {"name": "沈砚", "role": "主角", "realm_or_level": "炼气二层", "location": "灵田茅屋"}
            ],
            "chapters": [
                {
                    "volume_no": 1,
                    "volume_title": "第一卷 外门摸鱼风暴",
                    "chapter_no": 1,
                    "title": "周执事催我通宵种灵米",
                    "scene_tags": ["社畜发疯"],
                    "outline": "沈砚在灵田准点收工，周严带人强压加班。",
                    "hook_plan": "沈砚收工打卡瞬间，天降摸鱼功德金光！",
                }
            ],
        },
    )
    assert created.status_code == 200
    c_data = created.json()
    book_id = c_data["book"]["id"]
    assert len(c_data["volumes"]) == 1
    assert len(c_data["factions"]) == 1
    assert c_data["book"]["cover_url"].startswith("/api/covers/")

    # Writing Agent can also upsert extra faction & volume directly, but CANNOT edit system settings
    assert client.put("/api/settings", headers=writer_h, json={"author_name": "nope"}).status_code == 401
    add_fac = client.post(
        f"/api/agent/books/{book_id}/factions",
        headers=writer_h,
        json={"name": "丹霞坊市", "kind": "商盟", "territory": "山脚坊市", "relation": "中立"},
    )
    assert add_fac.status_code == 200

    # 3. Writing Agent pulls next-task -> memory_context MUST include active volume arc, factions, and banned_names!
    monkeypatch.setattr(
        main,
        "fetch_memes_for_chapter",
        lambda **kwargs: {"source": "fallback", "cooled_count": 0, "items": []},
    )
    pack = client.get(f"/api/agent/next-task?book_id={book_id}", headers=writer_h).json()
    assert pack["has_task"] is True
    assert "外门摸鱼风暴" in pack["memory_context"]
    assert "玄天宗内卷堂" in pack["memory_context"]
    assert "丹霞坊市" in pack["memory_context"]
    assert "林凡" in pack["system_prompt"]
    assert "林凡" in pack["banned_names"]
    ch_id = pack["chapter"]["id"]

    # 4. Publishing Agent CANNOT submit chapters (401); Writing Agent CAN submit & update faction state!
    varied_xianxia = (
        "周严脸色铁青地冲过来大喊加练，手里那根紫竹戒尺敲得田埂石头砰砰作响。\n\n"
        "沈砚慢悠悠从袖兜里掏出宗门律令，照着条款一条条大声念了出来，连夜班补贴灵石都没漏。\n\n"
        "田埂边几十名外门杂役先是目瞪口呆，紧接着有人没忍住噗嗤笑出声，场面彻底失控。\n\n"
        "“都给我闭嘴！谁再起哄，本月灵米全扣！”咆哮声回荡在灵田上空，却压不住众人的议论。\n\n"
    )
    body_text = (
        "夕阳西斜，沈砚准点把锄头往田埂上一插，拍了拍手上的灵土。\n\n"
        + (varied_xianxia * 14)
        + "下一秒，一道璀璨金光轰然砸落在灵田中央——"
    )

    assert (
        client.post(f"/api/agent/submit-chapter/{ch_id}", headers=pub_h, json={"content": body_text, "status": "ready"}).status_code
        == 401
    )
    sub = client.post(
        f"/api/agent/submit-chapter/{ch_id}",
        headers=writer_h,
        json={
            "content": body_text,
            "summary": "沈砚准点收工硬刚内卷堂周严，触发摸鱼功德金光。",
            "faction_updates": [{"name": "玄天宗内卷堂", "relation": "死敌", "notes": "被沈砚当众驳了面子"}],
            "status": "ready",
        },
    )
    assert sub.status_code == 200
    assert sub.json()["state_applied"]["factions_updated"] == 1

    # 5. Writing Agent CANNOT call publisher endpoints (401)!
    assert client.get("/api/chapters/latest?status=ready", headers=writer_h).status_code == 401
    assert client.post(f"/api/chapters/{ch_id}/mark-published", headers=writer_h, json={"published_url": "x"}).status_code == 401

    # 6. Publishing Agent CAN read ready queue & mark-published!
    latest = client.get(f"/api/chapters/latest?status=ready&book_id={book_id}", headers=pub_h)
    assert latest.status_code == 200 and latest.json()["has_chapter"] is True
    assert latest.json()["item"]["id"] == ch_id

    pub_ok = client.post(
        f"/api/chapters/{ch_id}/mark-published",
        headers=pub_h,
        json={"published_url": "https://fanqienovel.com/draft/888"},
    )
    assert pub_ok.status_code == 200 and pub_ok.json()["item"]["status"] == "published"


def test_matrix_scheduler_revisions_rollback_advanced_quality_and_pacing_alerts(client: TestClient, monkeypatch):
    from app import main
    from app.writer import evaluate_chapter_quality

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_matrix_key"})
    writer_h = {"Authorization": "Bearer fnw_matrix_key"}

    monkeypatch.setattr(
        main,
        "fetch_memes_for_chapter",
        lambda **kwargs: {"source": "fallback", "cooled_count": 0, "items": []},
    )

    # 1. Multi-Book Matrix Scheduler: 3 books (A healthy, B paused P10, C low-buffer deficit)
    book_a = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "A书_存稿健康",
            "priority": 5,
            "min_buffer_chapters": 1,
            "chapters": [
                {"chapter_no": 1, "title": "A第1章"},
                {"chapter_no": 2, "title": "A第2章"},
            ],
        },
    ).json()
    # Submit chapter 1 of Book A as ready so Book A meets min_buffer_chapters=1
    client.post(
        f"/api/agent/submit-chapter/{book_a['chapters'][0]['id']}",
        headers=writer_h,
        json={"content": "充足存稿正文。" * 100, "status": "ready"},
    )

    # Book B: highest priority P10, 0 ready, BUT paused -> MUST be skipped!
    client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "B书_已暂停测试",
            "priority": 10,
            "min_buffer_chapters": 6,
            "paused": True,
            "chapters": [{"chapter_no": 1, "title": "B第1章"}],
        },
    )

    # Book C: active, 0 ready, min_buffer=6 -> MUST be dispatched FIRST!
    book_c = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "C书_断更告急优先写",
            "priority": 7,
            "min_buffer_chapters": 6,
            "daily_target_chapters": 2,
            "foreshadows": [
                {"title": "神秘青铜罗盘来历", "details": "主角穿越时带在身上", "planted_chapter": 1, "priority": "high"}
            ],
            "chapters": [
                {"chapter_no": 1, "title": "C第1章"},
                {"chapter_no": 2, "title": "C第2章"},
                {"chapter_no": 3, "title": "C第3章"},
                {"chapter_no": 12, "title": "C第12章"},
            ],
        },
    ).json()
    c_book_id = book_c["book"]["id"]
    c_chs = book_c["chapters"]

    overview = client.get("/api/matrix/overview", headers=admin_h).json()
    assert overview["total_books"] == 3
    assert overview["alert_count"] >= 1
    assert overview["items"][0]["title"] == "C书_断更告急优先写"
    assert overview["items"][0]["buffer_alert"] == "critical"

    dispatched = client.get("/api/agent/next-task", headers=writer_h).json()
    assert dispatched["has_task"] is True
    assert dispatched["book"]["id"] == c_book_id
    assert "存稿告急" in dispatched["dispatch_reason"]

    # 2. Chapter Version Snapshots & One-Click Rollback
    ch1_id = c_chs[0]["id"]
    v1_text = "第一版精彩开篇正文，主角一脚踹开院门，全场瞬间鸦雀无声！\n\n" + ("灵田边的风吹得衣袂翻飞，围观杂役齐刷刷倒抽凉气。\n\n" * 10)
    v2_text = "第二版被误改坏的正文内容，节奏拖沓。\n\n" + ("随便写的占位段。\n\n" * 10)
    client.post(f"/api/agent/submit-chapter/{ch1_id}", headers=writer_h, json={"content": v1_text, "emotion_score": 0, "status": "draft"})
    client.post(f"/api/agent/submit-chapter/{ch1_id}", headers=writer_h, json={"content": v2_text, "emotion_score": 0, "status": "draft"})

    revs = client.get(f"/api/chapters/{ch1_id}/revisions", headers=admin_h).json()["items"]
    assert len(revs) == 1
    assert "第一版精彩开篇正文" in revs[0]["content"]

    rb = client.post(f"/api/chapters/{ch1_id}/revisions/{revs[0]['id']}/rollback", headers=admin_h)
    assert rb.status_code == 200
    assert "第一版精彩开篇正文" in rb.json()["item"]["content"]
    revs_after = client.get(f"/api/chapters/{ch1_id}/revisions", headers=admin_h).json()["items"]
    assert len(revs_after) == 2 and revs_after[0]["source"] == "pre_rollback"

    # 3. Advanced Quality Gate: monotone starts + cross-chapter tic repetition + banned cliché character names
    prev_ch_mock = [
        {"chapter_no": 1, "content": "对方瞳孔一缩，退后半步。"},
        {"chapter_no": 2, "content": "掌门见状瞳孔一缩，拍案而起。"},
    ]
    bad_prose = (
        "他走进院子看着林凡和苏清雪。\n\n"
        "他抬手一挥，瞳孔一缩。\n\n"
        "他继续往前走了两步。\n\n"
        "他冷冷看着众人。\n\n"
        "他站在原地一动不动。\n\n"
        "他转头望向天边。"
    )
    q = evaluate_chapter_quality(
        {"chapter_no": 3, "content": bad_prose},
        {"mode": "serial"},
        recent_chapters=prev_ch_mock,
        known_character_names=["沈砚"],
    )
    assert q["level"] == "yellow"
    assert len(q["monotone_starts"]) >= 1
    assert any("瞳孔一缩" in t for t in q["repeated_tics"])
    assert "林凡" in q["banned_names_found"] and "苏清雪" in q["banned_names_found"]

    # 4. Flat 3-Chapter Pacing Red Alert + Overdue High-Priority Foreshadow Alert injected into Chapter 12!
    for idx in (1, 2):
        client.post(
            f"/api/agent/submit-chapter/{c_chs[idx]['id']}",
            headers=writer_h,
            json={"content": "日常买菜走路喝茶的平淡过渡内容。" * 60, "emotion_score": 0, "status": "ready"},
        )
    ch12_pack = client.get(f"/api/agent/writing-pack/{c_chs[3]['id']}", headers=writer_h).json()
    assert any("节奏红灯" in a for a in ch12_pack["pacing_alerts"])
    assert any("伏笔超时提醒" in a for a in ch12_pack["pacing_alerts"])
    assert len(ch12_pack["overdue_foreshadows"]) == 1
    assert "节奏与伏笔强制预警" in ch12_pack["memory_context"]

    # Book overview must NOT count unwritten outlines (e.g., Ch 12 outline when only Ch 1..3 are written) as overdue!
    c_detail = client.get(f"/api/books/{c_book_id}", headers=admin_h).json()
    assert len(c_detail["pacing"]["overdue_foreshadows"]) == 0


def test_toggleable_agent_permissions_and_newly_opened_writer_endpoints(client: TestClient):
    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put(
        "/api/settings",
        headers=admin_h,
        json={"writer_api_key": "fnw_perm_test", "publisher_api_key": "fnp_perm_test"},
    )
    writer_h = {"Authorization": "Bearer fnw_perm_test"}
    pub_h = {"Authorization": "Bearer fnp_perm_test"}

    # 1. Inspect permission catalog via /api/agent/permissions
    p_info = client.get("/api/agent/permissions", headers=writer_h).json()
    assert p_info["permissions"]["writer.cover_render"] is True
    assert p_info["permissions"]["writer.revisions_rollback"] is True
    assert p_info["permissions"]["writer.skills_write"] is True
    assert p_info["permissions"]["writer.delete_items"] is False
    assert p_info["permissions"]["writer.ai_tools"] is False

    # 2. Create book + timeline + foreshadow + 2 revisions
    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "权限动态开关测试书",
            "foreshadows": [{"title": "旧伏笔", "planted_chapter": 1}],
            "chapters": [{"chapter_no": 1, "title": "第一章"}],
        },
    ).json()
    bid = bk["book"]["id"]
    ch_id = bk["chapters"][0]["id"]
    fs_id = bk["foreshadows"][0]["id"]
    ev_id = client.post(
        f"/api/agent/books/{bid}/timeline",
        headers=writer_h,
        json={"chapter_no": 1, "author_truth": "幕后BOSS是院长", "reader_known": "院长很和蔼", "revealed": False},
    ).json()["item"]["id"]

    # 3. Verify all 4 newly opened creative endpoints work by default for WRITER_API_KEY
    assert client.post(f"/api/books/{bid}/cover", headers=writer_h, json={"cover_style": "xuanhuan_gold"}).status_code == 200
    assert client.patch(f"/api/timeline/{ev_id}", headers=writer_h, json={"revealed": True}).json()["item"]["revealed"] is True
    assert client.patch(f"/api/foreshadows/{fs_id}", headers=writer_h, json={"status": "resolved", "resolved_chapter": 1}).json()["item"]["status"] == "resolved"
    assert client.put("/api/skills", headers=writer_h, json={"id": "agent_custom_1", "name": "Agent自创流派", "desc": "测试", "rules_markdown": "规则1"}).status_code == 200

    client.post(f"/api/agent/submit-chapter/{ch_id}", headers=writer_h, json={"content": "版本A正文" * 20, "status": "draft"})
    client.post(f"/api/agent/submit-chapter/{ch_id}", headers=writer_h, json={"content": "版本B正文" * 20, "status": "draft"})
    rev_id = client.get(f"/api/chapters/{ch_id}/revisions", headers=writer_h).json()["items"][0]["id"]
    assert client.post(f"/api/chapters/{ch_id}/revisions/{rev_id}/rollback", headers=writer_h).status_code == 200

    # 4. Default-OFF dangerous permissions MUST return 403 for WRITER_API_KEY
    assert client.delete(f"/api/foreshadows/{fs_id}", headers=writer_h).status_code == 403
    assert client.post(f"/api/chapters/{ch_id}/deep-review", headers=writer_h).status_code == 403

    # 5. Toggle writer.cover_render OFF and writer.delete_items ON via Settings -> takes effect immediately!
    client.put(
        "/api/settings",
        headers=admin_h,
        json={"agent_permissions": {"writer.cover_render": False, "writer.delete_items": True, "publisher.mark_published": False}},
    )
    assert client.post(f"/api/books/{bid}/cover", headers=writer_h, json={"cover_style": "urban_neon"}).status_code == 403
    # Admin STILL retains full access even when Agent permission is unchecked!
    assert client.post(f"/api/books/{bid}/cover", headers=admin_h, json={"cover_style": "urban_neon"}).status_code == 200
    # Delete now works for writer since user ticked it ON
    assert client.delete(f"/api/foreshadows/{fs_id}", headers=writer_h).status_code == 200
    # Publisher mark-published is now blocked with 403 when unchecked!
    assert client.post(f"/api/chapters/{ch_id}/mark-published", headers=pub_h, json={"published_url": "x"}).status_code == 403


def test_p0_p1_p2_production_upgrades(client: TestClient, monkeypatch):
    from app import meme_bridge

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_prod_p012"})
    writer_h = {"Authorization": "Bearer fnw_prod_p012"}

    # P0-1 + P0-2 + P0-3: Book with custom strict word bounds (2200~2450), planned_resolve_chapter=45, and initial timeline_events using `story_time`!
    created = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "生产级门禁测试书",
            "genre": "都市脑洞",
            "meme_intensity": "heavy",
            "target_words_per_chapter": 2300,
            "min_words_per_chapter": 2200,
            "max_words_per_chapter": 2450,
            "foreshadows": [
                {
                    "title": "星曜旧工牌暗码",
                    "details": "表哥三年前留下的工牌藏着密钥",
                    "planted_chapter": 1,
                    "planned_resolve_chapter": 45,
                    "priority": "high",
                }
            ],
            "timeline_events": [
                {
                    "chapter_no": 1,
                    "story_time": "入职第一天傍晚",
                    "reader_known": "主角拿到一张旧工牌",
                    "author_truth": "这张工牌拥有最高机房权限",
                    "revealed": False,
                }
            ],
            "chapters": [
                {"chapter_no": 1, "title": "第一章"},
                {"chapter_no": 12, "title": "第十二章"},
            ],
        },
    ).json()
    bid = created["book"]["id"]
    ch1_id = created["chapters"][0]["id"]
    ch12_id = created["chapters"][1]["id"]
    fs_id = created["foreshadows"][0]["id"]

    # Verify P0-3: initial timeline_events saved AND `story_time` mapped cleanly to `in_world_time`!
    assert len(created["timeline_events"]) == 1
    assert created["timeline_events"][0]["in_world_time"] == "入职第一天傍晚"

    # Verify #7 on-demand writing-pack (no forced random memes) + heavy intensity union floor on explicit preview!
    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "", "api_key": ""})
    pack12 = client.get(f"/api/agent/writing-pack/{ch12_id}", headers=writer_h).json()
    assert pack12["meme_source"] == "optional_reference_only"
    assert "补盲参考词典" in pack12["meme_policy"]
    assert pack12["memes"] == []
    prev12 = client.get(f"/api/books/{bid}/memes/preview?chapter_no=12", headers=admin_h).json()
    assert len(prev12["items"]) >= 12
    # P0-2: Before touching, Ch 12 (planned=45, far away) gives gentle "伏笔推进提醒" + "严禁提前揭晓真相"!
    assert any("伏笔推进提醒" in a and "严禁提前揭晓真相" in a for a in pack12["pacing_alerts"])
    # P2-7: Only 2 outline chapters -> outline_warning is triggered!
    assert "🟠" in pack12["outline_warning"]

    # Verify P0-1 + P1-5: 2658-char chapter exceeds max=2450 -> dry_run catches exact delta & unverified meme WITHOUT mutating DB!
    too_long_block = (
        "电梯门叮的一声打开，走廊里冷白色的灯管照得地砖发亮。\n\n"
        "顾川低头翻着手里那张泛黄的旧工牌，眉头都没抬一下就走过前台。\n\n"
        "茶水间里几个老员工正小声嘀咕着绩效考核的事，见他过来瞬间住了嘴。\n\n"
        "“新来的，总监让你把去年的报销单全核一遍。”领头的男同事甩过来一摞厚文件夹。\n\n"
    )
    too_long_prose = (too_long_block * 22) + "下一秒，旧工牌背面忽然透出一行幽蓝微光！"
    dry = client.post(
        f"/api/agent/submit-chapter/{ch1_id}",
        headers=writer_h,
        json={
            "content": too_long_prose,
            "used_meme_terms": ["根本没出现在正文里的假梗"],
            "status": "ready",
            "dry_run": True,
        },
    ).json()
    assert dry["dry_run"] is True
    assert dry["would_pass_ready"] is False
    assert any("超出上限 2450 字" in iss for iss in dry["quality_report"]["issues"])
    assert "根本没出现在正文里的假梗" in dry["quality_report"]["unverified_memes"]
    # Confirm dry_run did NOT mutate DB chapter content!
    assert client.get(f"/api/books/{bid}", headers=admin_h).json()["chapters"][0]["word_count"] == 0

    # Verify P0-1 Hard `ready` Gate + P1-5 Draft Non-Writeback: submitting non-green with status="ready" force-downgrades to draft & defers state!
    forced = client.post(
        f"/api/agent/submit-chapter/{ch1_id}",
        headers=writer_h,
        json={
            "content": too_long_prose,
            "character_updates": [{"name": "不应在草稿入库的临时角色", "role": "配角"}],
            "status": "ready",
        },
    ).json()
    assert forced["downgraded_to_draft"] is True
    assert forced["chapter"]["status"] == "draft"
    assert forced["state_deferred"] is True
    assert forced["state_applied"]["chars_updated"] == 0

    # Now submit a clean 2280-word chapter with `progressed_foreshadows` & real meme ("草台班子") -> passes green, enters ready, touches foreshadow, & resets 10-ch cooldown!
    clean_block = (
        "电梯门叮的一声打开，走廊里冷白色的灯管照得地砖发亮。\n\n"
        "顾川捏着那张泛黄旧工牌走进茶水间，心底暗笑这部门真是个草台班子。\n\n"
        "几个老员工正围着咖啡机小声吐槽绩效，瞥见他过来齐刷刷闭了嘴。\n\n"
        "“新来的，把去年积压的报销单全核一遍。”主管甩过来一摞厚文件夹。\n\n"
    )
    clean_prose = (clean_block * 20) + "下一秒，旧工牌背面骤然亮起一行幽蓝数字！"
    ok_sub = client.post(
        f"/api/agent/submit-chapter/{ch12_id}",
        headers=writer_h,
        json={
            "content": clean_prose,
            "used_meme_terms": ["草台班子"],
            "progressed_foreshadows": [{"id": fs_id, "note": "工牌背面首次亮起幽蓝暗码"}],
            "timeline_event": {"story_time": "第12章深夜", "reader_known": "工牌发亮", "author_truth": "机房已自动解锁"},
            "status": "ready",
        },
    ).json()
    assert ok_sub["downgraded_to_draft"] is False
    assert ok_sub["chapter"]["status"] == "ready"
    assert ok_sub["quality_report"]["level"] == "green"
    assert ok_sub["state_applied"]["fs_progressed"] == 1
    assert ok_sub["state_applied"]["timeline_added"] == 1

    # Verify P0-2 cooldown reset + P2-8 rich SVG curve markers (`fs_touched`, `quality_score`)!
    detail = client.get(f"/api/books/{bid}", headers=admin_h).json()
    assert len(detail["pacing"]["overdue_foreshadows"]) == 0
    ch12_curve = next(x for x in detail["pacing"]["emotion_curve"] if x["chapter_no"] == 12)
    assert ch12_curve["quality_score"] >= 90
    assert "星曜旧工牌暗码" in ch12_curve["fs_touched"]

    # Verify P1-4 matrix cross-book soft cooldown detects "草台班子" for ANOTHER book!
    from app.db import get_matrix_recent_used_memes
    other_cooled = get_matrix_recent_used_memes(exclude_book_id=bid + 999, days=4)
    assert "草台班子" in other_cooled


def test_custom_cover_upload_auto_fit_and_validation(client: TestClient):
    import base64

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    bk = client.post("/api/books", headers=admin_h, json={"title": "自定义封面测试书"}).json()["item"]
    bid = bk["id"]

    # 1. Create a 1000x1000 square PNG and upload with auto_fit=True -> cropped cleanly to 600x800
    buf = io.BytesIO()
    Image.new("RGBA", (1000, 1000), (220, 60, 40, 255)).save(buf, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    up = client.post(
        f"/api/books/{bid}/cover/upload",
        headers=admin_h,
        json={"image_data": data_url, "auto_fit": True},
    )
    assert up.status_code == 200
    assert up.json()["size"] == [600, 800]
    cov_resp = client.get(up.json()["cover_url"])
    assert cov_resp.status_code == 200
    assert Image.open(io.BytesIO(cov_resp.content)).size == (600, 800)

    # 2. Upload with auto_fit=False -> preserves original square aspect ratio (1000x1000)
    up2 = client.post(
        f"/api/books/{bid}/cover/upload",
        headers=admin_h,
        json={"image_data": data_url, "auto_fit": False},
    )
    assert up2.status_code == 200
    assert up2.json()["size"] == [1000, 1000]

    # 3. Invalid image payload returns 400
    bad = client.post(
        f"/api/books/{bid}/cover/upload",
        headers=admin_h,
        json={"image_data": "data:image/png;base64,bm90LWFuLWltYWdl", "auto_fit": True},
    )
    assert bad.status_code == 400


def test_skill_2_0_global_rules_and_existing_book_rebind(client: TestClient, monkeypatch):
    from app import meme_bridge

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_skill2"})
    writer_h = {"Authorization": "Bearer fnw_skill2"}

    # 1. Verify all 10 built-in 2026 Fanqie 2.0 Skills + global house rules are present
    sk_res = client.get("/api/skills", headers=admin_h).json()
    assert len(sk_res["items"]) >= 10
    assert any(s["id"] == "fanqie_infinite_folklore" for s in sk_res["items"])
    assert any(s["id"] == "fanqie_short_drama_revenge" for s in sk_res["items"])
    assert "全站番茄爆款通用底规" in sk_res["global_writing_rules"]

    # 2. Customize global house rules -> immediately layered onto existing books!
    client.put(
        "/api/skills/global-rules",
        headers=admin_h,
        json={"global_writing_rules": "【自定义全站铁律】每章必须有至少两段真实动作细节。"},
    )
    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "老书升级测试",
            "skill_preset_id": "fanqie_brainhole",
            "chapters": [{"chapter_no": 1, "title": "旧书新章"}],
        },
    ).json()
    bid = bk["book"]["id"]
    ch_id = bk["chapters"][0]["id"]

    # Rebind existing book to new 2026 Skill preset `fanqie_infinite_folklore`
    patch = client.patch(f"/api/books/{bid}", headers=admin_h, json={"skill_preset_id": "fanqie_infinite_folklore"})
    assert patch.status_code == 200 and patch.json()["item"]["skill_preset_id"] == "fanqie_infinite_folklore"

    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "", "api_key": ""})
    pack = client.get(f"/api/agent/writing-pack/{ch_id}", headers=writer_h).json()
    assert "自定义全站铁律" in pack["skill_rules"]
    assert "中式民俗悬疑" in pack["skill_rules"]
    assert "自定义全站铁律" in pack["system_prompt"]

    # 3. Create + delete custom skill, test genre filtering & Writing Agent self-binding Primary + Extra Skills!
    sk_filtered = client.get("/api/skills?genre=规则怪谈", headers=writer_h).json()["items"]
    assert sk_filtered[0]["matched"] is True
    assert "规则怪谈" in sk_filtered[0]["genres"]

    # Writing Agent binds primary + extra stacked skill to the existing book itself!
    bind_res = client.patch(
        f"/api/agent/books/{bid}",
        headers=writer_h,
        json={
            "skill_preset_id": "fanqie_infinite_folklore",
            "extra_skill_ids": ["fanqie_short_drama_revenge", "fanqie_rules_horror"],
        },
    )
    assert bind_res.status_code == 200
    assert bind_res.json()["item"]["extra_skill_ids"] == ["fanqie_short_drama_revenge", "fanqie_rules_horror"]

    pack_stacked = client.get(f"/api/agent/writing-pack/{ch_id}", headers=writer_h).json()
    assert pack_stacked["applied_skill_ids"] == [
        "fanqie_infinite_folklore",
        "fanqie_short_drama_revenge",
        "fanqie_rules_horror",
    ]
    assert "自定义全站铁律" in pack_stacked["skill_rules"]
    assert "中式民俗悬疑" in pack_stacked["skill_rules"]
    assert "短剧化高反转" in pack_stacked["skill_rules"]
    assert "纸条规则具象化" in pack_stacked["skill_rules"]

    client.put(
        "/api/skills",
        headers=admin_h,
        json={"id": "custom_temp_1", "name": "临时流派", "desc": "x", "genres": ["都市脑洞"], "tags": ["测试"], "rules_markdown": "r"},
    )
    assert client.delete("/api/skills/custom_temp_1", headers=admin_h).status_code == 200
    up = client.post("/api/skills/upgrade-defaults", headers=admin_h)
    assert up.status_code == 200 and up.json()["count"] >= 13
    assert any(it["id"] == "fanqie_campus_harem" for it in up.json()["items"])


def test_book_lifecycle_status_writing_paused_completed_dropped(client: TestClient, monkeypatch):
    from app import meme_bridge

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_lifecycle"})
    writer_h = {"Authorization": "Bearer fnw_lifecycle"}
    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "", "api_key": ""})

    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "完结与停更生命周期测试",
            "genre": "都市脑洞",
            "chapters": [{"chapter_no": 1, "title": "第一章测试"}],
        },
    ).json()
    bid = bk["book"]["id"]
    assert bk["book"]["status"] == "writing" and bk["book"]["paused"] == 0

    # Invalid status rejected with 400
    bad = client.patch(f"/api/agent/books/{bid}", headers=writer_h, json={"status": "unknown_state"})
    assert bad.status_code == 400

    # Writing Agent marks book completed -> paused=1, skipped by next-task, no matrix alerts
    r_done = client.patch(f"/api/agent/books/{bid}", headers=writer_h, json={"status": "completed"})
    assert r_done.status_code == 200
    assert r_done.json()["item"]["status"] == "completed"
    assert r_done.json()["item"]["paused"] == 1

    ov_done = client.get("/api/matrix/overview", headers=writer_h).json()
    assert ov_done["alert_count"] == 0
    assert ov_done["outline_alert_count"] == 0
    assert ov_done["items"][0]["buffer_alert"] == "completed"
    assert ov_done["items"][0]["outline_alert"] is False

    nxt_none = client.get("/api/agent/next-task", headers=writer_h).json()
    assert nxt_none["has_task"] is False

    # Mark paused & dropped -> also excluded from next-task and alerts
    for st in ("paused", "dropped"):
        r_st = client.patch(f"/api/agent/books/{bid}", headers=writer_h, json={"status": st})
        assert r_st.status_code == 200
        assert r_st.json()["item"]["status"] == st
        assert r_st.json()["item"]["paused"] == 1
        ov = client.get("/api/matrix/overview", headers=writer_h).json()
        assert ov["items"][0]["buffer_alert"] == st
        assert ov["alert_count"] == 0
        assert client.get("/api/agent/next-task", headers=writer_h).json()["has_task"] is False

    # Resume back to writing -> paused=0, picked up by next-task again
    r_resume = client.patch(f"/api/agent/books/{bid}", headers=writer_h, json={"status": "writing"})
    assert r_resume.status_code == 200
    assert r_resume.json()["item"]["status"] == "writing"
    assert r_resume.json()["item"]["paused"] == 0
    nxt_ok = client.get("/api/agent/next-task", headers=writer_h).json()
    assert nxt_ok["has_task"] is True and nxt_ok["book"]["id"] == bid


def _make_clean_green_prose(seed: str = "周明", ending: str = "门外忽然传来急促的脚步声，谁来了？") -> str:
    """Generate ~2240 Chinese chars passing all Fanqie mobile quality gates cleanly."""
    blocks = []
    leads = ["早", "午", "傍", "夜", "窗", "桌", "楼", "街", "风", "雨", "茶", "灯", "钟", "鞋", "纸", "杯", "椅", "墙", "门", "路"]
    for i in range(32):
        ld = leads[i % len(leads)]
        blocks.append(
            f"{ld}风吹过写字楼玻璃幕墙，{seed}端起搪瓷杯抿了口凉茶，翻开桌角那本发黄的流水账本，"
            f"指尖在第三页的红圈上敲了两下，心里已经把对面的底牌算得七七八八。"
        )
    blocks.append(f"“你确定要把这笔账摊到董事会上？”{seed}眯起眼睛问道。")
    blocks.append(ending)
    return "\n\n".join(blocks)


def test_v3_legacy_migration_backfill_and_100_chapter_funnel_memory(client: TestClient, monkeypatch):
    from app import db as db_mod
    from app import meme_bridge

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_v3_mem"})
    writer_h = {"Authorization": "Bearer fnw_v3_mem"}
    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "", "api_key": ""})

    # 1. Create book with style_anchor & protagonist + 35 historical characters + 100 chapters
    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "百章恒定记忆压测书",
            "genre": "都市脑洞",
            "story_bible": "核心世界观铁律：" + ("经济系统每逢周一结算股权与余额，严禁凭空刷钱。" * 40),
            "style_anchor": "【文风锚点】周明把工牌往桌上一拍，顺手拎起半杯冰美式：“加班可以，三倍工资先到账。”",
            "volumes": [
                {"volume_no": 1, "title": "起势卷", "main_map": "海城写字楼", "main_boss": "钱万贯", "status": "completed"},
                {"volume_no": 2, "title": "商战卷", "main_map": "省城金融街", "main_boss": "郑百川", "status": "active"},
            ],
            "characters": [
                {
                    "name": "周明",
                    "role": "主角",
                    "tier": "supporting",  # Simulate legacy DB row before backfill!
                    "last_seen_chapter": 0,
                    "stats_json": {"cash": 2550000, "in_world_time": "第12周·周三", "inventory": ["青铜怀表"]},
                },
                {
                    "name": "赵无极",
                    "role": "反派",
                    "tier": "archived",
                    "status": "jailed",
                    "aliases": ["血手老怪", "老板", "老"],
                    "milestones": ["第8章：强拆周明老宅反被废修关黑水牢"],
                    "last_seen_chapter": 10,
                },
                {
                    "name": "陈阿婆",
                    "role": "配角",
                    "tier": "archived",
                    "status": "retired",
                    "aliases": ["老板", "老"],  # Only stopword / 1-char alias -> must NOT falsely recall!
                    "last_seen_chapter": 5,
                },
                {
                    "name": "远期配角甲",
                    "role": "配角",
                    "tier": "supporting",
                    "status": "活跃",
                    "last_seen_chapter": 20,  # >15 chapters unseen at Ch 101 -> soft auto-folded!
                },
            ],
        },
    ).json()
    bid = bk["book"]["id"]

    # Seed 30 more supporting/archived characters & 100 written chapters + pyramid summaries
    for idx in range(1, 31):
        db_mod.upsert_character(
            bid,
            {
                "name": f"过场反派{idx:02d}",
                "role": "反派",
                "tier": "archived" if idx <= 20 else "supporting",
                "status": "retired" if idx <= 20 else "活跃",
                "last_seen_chapter": idx * 2,
                "personality": "嚣张跋扈爱挑事" * 5,
                "items_or_abilities": "长篇累赘的过期道具清单" * 6,
            },
        )
    for ch_no in range(1, 101):
        vol_no = 1 if ch_no <= 50 else 2
        db_mod.upsert_chapter(
            bid,
            {
                "volume_no": vol_no,
                "volume_title": "起势卷" if vol_no == 1 else "商战卷",
                "chapter_no": ch_no,
                "title": f"测试第{ch_no}章",
                "outline": f"第{ch_no}章剧情细纲推进。",
                "content": f"周明在第{ch_no}章稳步推进计划。" + ("商场交锋暗流涌动。" * 35),
                "summary": f"第{ch_no}章总结：周明完成阶段布局并打脸对手。",
                "status": "ready",
            },
        )

    # Cold-start backfill promotes legacy protagonist to tier='core' & backfills last_seen_chapter=100!
    bf = client.post(f"/api/books/{bid}/memory-backfill", headers=admin_h)
    assert bf.status_code == 200 and bf.json()["promoted"] >= 1
    chars_after = client.get(f"/api/books/{bid}", headers=writer_h).json()["characters"]
    mc = next(c for c in chars_after if c["name"] == "周明")
    assert mc["tier"] == "core" and mc["last_seen_chapter"] == 100

    # Add Volume 1 summary + Arc summaries
    for s_payload in [
        {"scope": "volume", "volume_no": 1, "start_chapter": 1, "end_chapter": 50, "summary": "第一卷终遗产：周明拿下海城市场，赵无极被关黑水牢。"},
        {"scope": "arc", "volume_no": 2, "start_chapter": 51, "end_chapter": 60, "summary": "第51~60章：周明进军省城金融街并站稳脚跟。"},
        {"scope": "arc", "volume_no": 2, "start_chapter": 61, "end_chapter": 70, "summary": "第61~70章：击溃郑家外围势力。"},
    ]:
        assert client.post(f"/api/agent/books/{bid}/summaries", headers=writer_h, json=s_payload).status_code == 200

    # Add Chapter 101 outline mentioning "老板" (stopword!) and "血手老怪" (valid alias of archived 赵无极!)
    ch101 = db_mod.upsert_chapter(
        bid,
        {
            "volume_no": 2,
            "volume_title": "商战卷",
            "chapter_no": 101,
            "title": "黑水牢旧敌重现",
            "outline": "茶馆老板递来密信，声称血手老怪的旧部已潜入省城准备劫狱报复。",
            "hook_plan": "信封夹层掉出一枚沾血玉牌。",
            "status": "outline",
        },
    )

    pack = client.get(f"/api/agent/writing-pack/{ch101['id']}", headers=writer_h).json()
    mctx = pack["memory_context"]
    mstats = pack["memory_stats"]

    # Default DeepSeek-optimal cap <= 12,000 chars even with 100 chapters & 34 characters!
    assert mstats["max_chars"] == 12000
    assert len(mctx) <= 12000
    assert mstats["total_chars"] == len(mctx) <= 12000

    # Configurable DeepSeek context settings via /api/settings immediately apply & clamp safely
    s_up = client.put(
        "/api/settings",
        headers=admin_h,
        json={
            "memory_context_max_chars": 7500,
            "deepseek_chapter_read_chars": 8500,
            "deepseek_max_output_tokens": 3000,
        },
    ).json()["settings"]
    assert s_up["memory_context_max_chars"] == 7500
    assert s_up["deepseek_chapter_read_chars"] == 8500
    assert s_up["deepseek_max_output_tokens"] == 3000
    pack_compact = client.get(f"/api/agent/writing-pack/{ch101['id']}", headers=writer_h).json()
    assert pack_compact["memory_stats"]["max_chars"] == 7500
    assert len(pack_compact["memory_context"]) <= 7500
    # Restore default 12000 for subsequent checks
    client.put("/api/settings", headers=admin_h, json={"memory_context_max_chars": 12000})
    # L0 style anchor & protagonist ledger always preserved
    assert "文风锚点" in mctx and "2550000" in mctx and "青铜怀表" in mctx
    # Valid alias "血手老怪" unfroze archived 赵无极 WITH his milestone!
    assert "赵无极" in mstats["recalled_chars"]
    assert "强拆周明老宅反被废修关黑水牢" in mctx
    # Stopword "老板" & 1-char "老" did NOT falsely unfreeze 陈阿婆!
    assert "陈阿婆" not in mstats["recalled_chars"]
    # Supporting char unseen >15 chapters was soft auto-folded
    assert mstats["soft_folded_count"] >= 1


def test_v3_deepseek_memory_daemon_guardrails_implicit_recall_and_revert(client: TestClient, monkeypatch):
    from app import db as db_mod
    from app import memory_daemon
    from app import meme_bridge

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put(
        "/api/settings",
        headers=admin_h,
        json={
            "writer_api_key": "fnw_v3_ds",
            "llm_api_key": "sk-mock-deepseek-key",
        },
    )
    writer_h = {"Authorization": "Bearer fnw_v3_ds"}
    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "", "api_key": ""})

    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "记忆管家防幻觉测试",
            "genre": "都市脑洞",
            "characters": [
                {"name": "周明", "role": "主角", "tier": "core", "stats_json": {"cash": 100000, "talisman": "一次性护身符"}},
                {"name": "钱万贯", "role": "重要配角", "tier": "supporting", "aliases": ["老钱"]},
                {
                    "name": "赵无极",
                    "role": "反派",
                    "tier": "archived",
                    "status": "jailed",
                    "milestones": ["第3章：灭门案幕后主谋被关死牢"],
                    "last_seen_chapter": 3,
                },
            ],
            "chapters": [{"chapter_no": i, "title": f"第{i}章"} for i in range(1, 12)],
        },
    ).json()
    bid = bk["book"]["id"]
    villain_id = next(c["id"] for c in bk["characters"] if c["name"] == "赵无极")

    # Seed chapters 1..9 written so chapter 10 triggers automatic 10-ch Arc compression
    for i in range(1, 10):
        db_mod.upsert_chapter(bid, {"chapter_no": i, "title": f"第{i}章", "content": _make_clean_green_prose(), "summary": f"第{i}章摘要", "status": "ready"})

    # Mock DeepSeek JSON responses for (a) post-submit maintenance+audit, (b) 10-ch arc compression, (c) implicit recall
    def _mock_ds(system_prompt: str, user_prompt: str, **kwargs):
        if "记忆路由助手" in system_prompt:
            return {"char_ids": [villain_id], "foreshadow_ids": []}
        if "记忆压缩专家" in system_prompt:
            return {"summary": "第1~10章Arc压缩：周明站稳脚跟并查清钱家旧账。", "key_changes": {"permanent_gains": ["股权10%"]}}
        return {
            "chapter_summary": "第10章自动摘要：周明与老钱合作反杀。",
            "character_updates": [
                # Hallucination attempt: trying to kill & archive tier='core' protagonist -> MUST BE BLOCKED!
                {"name": "周明", "tier": "archived", "status": "dead", "stats_patch": {"cash": 250000, "talisman": None}, "milestone": "收购城东仓库"},
                # Alias dedup: "老钱" -> must merge into 钱万贯, NOT create clone!
                {"name": "老钱", "location": "海城总行", "milestone": "暗中资助周明"},
                # Generic background extras -> MUST BE FILTERED OUT!
                {"name": "路人甲", "role": "配角"},
                {"name": "保安", "role": "配角"},
                # Legitimate new named character
                {"name": "沈青崖", "role": "配角", "location": "古玩街", "milestone": "赠予周明线索"},
            ],
            "audit": {
                "status": "clean",
                "continuity_issues": [],
                "spoiler_risks": [],
                "compliance_warnings": [],
                "ooc_notes": [],
            },
        }

    monkeypatch.setattr(memory_daemon, "_call_deepseek_json", _mock_ds)

    ch10 = next(c for c in bk["chapters"] if c["chapter_no"] == 10)
    sub = client.post(
        f"/api/agent/submit-chapter/{ch10['id']}",
        headers=writer_h,
        json={"content": _make_clean_green_prose(), "status": "ready"},
    )
    assert sub.status_code == 200
    sub_j = sub.json()
    assert sub_j["memory_job_id"]  # Background job triggered

    # Verify results after background job completes (TestClient runs BackgroundTasks synchronously before returning!)
    detail = client.get(f"/api/books/{bid}", headers=writer_h).json()
    chars_map = {c["name"]: c for c in detail["characters"]}
    # 1. Core protagonist protected from death/archive, while valid stats_patch (incl. null delete!) & milestone applied!
    assert chars_map["周明"]["tier"] == "core"
    assert chars_map["周明"]["status"] == "active"
    assert chars_map["周明"]["stats_json"]["cash"] == 250000
    assert "talisman" not in chars_map["周明"]["stats_json"]
    assert any("收购城东仓库" in m for m in chars_map["周明"]["milestones"])
    # Audit recorded the blocked hallucination!
    ch10_after = next(c for c in detail["chapters"] if c["id"] == ch10["id"])
    assert ch10_after["ai_audit_json"]["status"] == "alert"
    assert any("已拦截自动改态" in x for x in ch10_after["ai_audit_json"]["continuity_issues"])

    # 2. Alias dedup & generic extra filtering
    assert "老钱" not in chars_map and chars_map["钱万贯"]["location"] == "海城总行"
    assert "路人甲" not in chars_map and "保安" not in chars_map
    assert "沈青崖" in chars_map

    # 3. Automatic 10-chapter Arc pyramid summary generated!
    assert any(s["scope"] == "arc" and s["start_chapter"] == 1 and s["end_chapter"] == 10 for s in detail["memory_summaries"])

    # 4. Change log recorded & 1-click revert cleanly restores pre-change state + blocks double revert!
    logs = detail["memory_change_logs"]
    assert len(logs) >= 1
    log_id = logs[0]["id"]
    rev = client.post(f"/api/books/{bid}/memory-logs/{log_id}/revert", headers=admin_h)
    assert rev.status_code == 200 and rev.json()["restored_chars"] >= 1 and rev.json()["deleted_chars"] >= 1
    assert client.post(f"/api/books/{bid}/memory-logs/{log_id}/revert", headers=admin_h).status_code == 400
    chars_reverted = {c["name"]: c for c in client.get(f"/api/books/{bid}", headers=writer_h).json()["characters"]}
    assert chars_reverted["周明"]["stats_json"]["cash"] == 100000
    assert "沈青崖" not in chars_reverted

    # 5. Implicit semantic recall unfreezes 赵无极 when Ch 11 outline never mentions his name!
    ch11 = next(c for c in bk["chapters"] if c["chapter_no"] == 11)
    client.patch(
        f"/api/chapters/{ch11['id']}",
        headers=admin_h,
        json={"outline": "当年灭门案的幕后黑手托人从死牢递出一张血书。"},
    )
    pack11 = client.get(f"/api/agent/writing-pack/{ch11['id']}", headers=writer_h).json()
    assert "赵无极" in pack11["memory_stats"]["implicit_recalled_chars"]
    assert "赵无极" in pack11["memory_context"]

    # 6. Implicit recall graceful fallback when DeepSeek raises timeout
    def _boom(*args, **kwargs):
        raise TimeoutError("simulated 5s timeout")

    monkeypatch.setattr(memory_daemon, "_call_deepseek_json", _boom)
    pack11_fb = client.get(f"/api/agent/writing-pack/{ch11['id']}", headers=writer_h)
    assert pack11_fb.status_code == 200 and pack11_fb.json()["memory_stats"]["implicit_recalled_chars"] == []


def test_v3_publisher_unready_lock_metrics_upsert_and_rbac(client: TestClient, monkeypatch):
    from app import memory_daemon
    from app import meme_bridge

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put(
        "/api/settings",
        headers=admin_h,
        json={
            "writer_api_key": "fnw_v3_pubtest",
            "publisher_api_key": "fnp_v3_pubtest",
            "llm_api_key": "sk-mock-key",
        },
    )
    writer_h = {"Authorization": "Bearer fnw_v3_pubtest"}
    pub_h = {"Authorization": "Bearer fnp_v3_pubtest"}
    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "", "api_key": ""})
    # Disable auto-memory for this RBAC test to keep it focused
    client.put("/api/settings", headers=admin_h, json={"deepseek_daemon_flags": {"deepseek_auto_memory": False, "deepseek_auto_compress": False, "deepseek_semantic_audit": False}})

    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={"title": "发布闭环与赛马数据测试", "chapters": [{"chapter_no": 1, "title": "第一章"}]},
    ).json()
    bid = bk["book"]["id"]
    ch_id = bk["chapters"][0]["id"]

    # Submit green ready chapter -> visible in publish queue
    sub = client.post(f"/api/agent/submit-chapter/{ch_id}", headers=writer_h, json={"content": _make_clean_green_prose(), "status": "ready"})
    assert sub.status_code == 200 and sub.json()["chapter"]["status"] == "ready"
    assert len(client.get(f"/api/chapters/queue?book_id={bid}", headers=pub_h).json()["items"]) == 1

    # Unready -> moves to draft + locked_for_edit=True -> excluded from publish queue!
    ur = client.post(f"/api/chapters/{ch_id}/unready", headers=writer_h)
    assert ur.status_code == 200 and ur.json()["item"]["status"] == "draft" and ur.json()["item"]["locked_for_edit"] is True
    assert len(client.get(f"/api/chapters/queue?book_id={bid}", headers=pub_h).json()["items"]) == 0

    # Re-submit ready -> unlocks automatically!
    sub2 = client.post(f"/api/agent/submit-chapter/{ch_id}", headers=writer_h, json={"content": _make_clean_green_prose(), "status": "ready"})
    assert sub2.json()["chapter"]["locked_for_edit"] is False
    assert len(client.get(f"/api/chapters/queue?book_id={bid}", headers=pub_h).json()["items"]) == 1

    # Publish failure reported by publisher -> recorded; Writer cannot call publish-failed (401)
    assert client.post(f"/api/chapters/{ch_id}/publish-failed", headers=writer_h, json={"error": "x"}).status_code == 401
    pf = client.post(f"/api/chapters/{ch_id}/publish-failed", headers=pub_h, json={"error": "番茄风控验证码超时"})
    assert pf.status_code == 200 and pf.json()["item"]["publish_attempts"] == 1

    # Mark published -> auto-clears publish_error & blocks unready (400)!
    mp = client.post(f"/api/chapters/{ch_id}/mark-published", headers=pub_h, json={"published_url": "https://fanqienovel.com/1"})
    assert mp.status_code == 200 and mp.json()["item"]["publish_error"] == ""
    assert client.post(f"/api/chapters/{ch_id}/unready", headers=writer_h).status_code == 400

    # Publishing Agent pushes daily metrics twice for same date -> idempotent UPSERT (1 row) + matrix retention badge!
    assert client.post(f"/api/publisher/books/{bid}/metrics", headers=writer_h, json={"readers_active": 100}).status_code == 401
    m1 = client.post(
        f"/api/publisher/books/{bid}/metrics",
        headers=pub_h,
        json={"record_date": "2026-11-29", "readers_active": 8000, "shelf_count": 2100, "completion_ch1": 62.5, "completion_ch3": 51.0, "completion_ch10": 29.5, "daily_revenue": 180.5},
    )
    m2 = client.post(
        f"/api/publisher/books/{bid}/metrics",
        headers=pub_h,
        json={"record_date": "2026-11-29", "readers_active": 12500, "shelf_count": 3200, "completion_ch1": 64.0, "completion_ch3": 53.0, "completion_ch10": 31.2, "daily_revenue": 265.0},
    )
    assert m1.status_code == 200 and m2.status_code == 200
    bundle = client.get(f"/api/books/{bid}/metrics", headers=writer_h).json()
    assert len(bundle["metrics"]) == 1 and bundle["metrics"][0]["readers_active"] == 12500

    ov = client.get("/api/matrix/overview", headers=writer_h).json()["items"][0]
    assert ov["retention_badge"] == "🔥 建议提权加更"

    # Style anchor extraction & AI retention diagnosis (mocked DeepSeek)
    def _mock_adv(sys_p, user_p, **kwargs):
        if "文风总监" in sys_p:
            return {"style_anchor": "原生文风样本：周明抿茶冷笑，一句顶十句。", "voice_notes": "犀利松弛"}
        return {
            "verdict": "建议提权加更",
            "diagnosis_summary": "完读率极佳，建议拉高日更。",
            "golden_three_fixes": ["保持前300字高密度冲突"],
            "packaging_proposals": [{"title": "测试爆款新书名", "blurb": "测试简介", "angle": "强反差"}],
        }

    monkeypatch.setattr(memory_daemon, "_call_deepseek_json", _mock_adv)
    sa = client.post(f"/api/books/{bid}/extract-style-anchor", headers=writer_h)
    assert sa.status_code == 200 and "原生文风样本" in sa.json()["style_anchor"]
    diag = client.post(f"/api/books/{bid}/retention-diagnosis", headers=admin_h)
    assert diag.status_code == 200 and diag.json()["verdict"] == "建议提权加更"


def test_v3_long_run_hook_dedup_bidirectional_emotion_and_ssot_anchor_export(client: TestClient, tmp_path, monkeypatch):
    import importlib.util
    from app import meme_bridge

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_v3_long"})
    writer_h = {"Authorization": "Bearer fnw_v3_long"}
    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "", "api_key": ""})

    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "长跑质检与SSOT锚点测试",
            "characters": [{"name": "周明", "role": "主角", "stats_json": {"cash": 1000}}],
            "chapters": [{"chapter_no": i, "title": f"第{i}章"} for i in range(1, 6)],
        },
    ).json()
    bid = bk["book"]["id"]

    # Submit 4 consecutive high-climax chapters (emotion_score=4) with repeated "手机震动" endings
    last_qr = {}
    for ch in bk["chapters"][:4]:
        prose = _make_clean_green_prose(ending="桌上的手机震动起来，屏幕弹出一条匿名威胁短信！")
        r = client.post(
            f"/api/agent/submit-chapter/{ch['id']}",
            headers=writer_h,
            json={
                "content": prose,
                "status": "ready",
                "emotion_score": 4,
                "character_updates": [{"name": "周明", "stats_patch": {"cash": 1000 + ch["chapter_no"] * 500}}],
            },
        )
        assert r.status_code == 200
        last_qr = r.json()["quality_report"]
        assert r.json()["stats_diff"][0]["delta"] == 500

    # Gentle hook warning triggered on 3rd/4th repeat WITHOUT degrading green status!
    assert last_qr["level"] == "green"
    assert any("手机/警报突响断章" in w for w in last_qr.get("hook_warnings") or [])

    # 5th chapter is <= Ch 10, so Rule A (after Ch 10) does NOT nag during Golden-10 momentum!
    pack5 = client.get(f"/api/agent/writing-pack/{bk['chapters'][4]['id']}", headers=writer_h).json()
    assert not any("高潮过密防疲劳" in a for a in pack5["pacing_alerts"])
    # Verify emotion_score calibration rubric is injected into system_prompt
    assert "情绪值 emotion_score 严格打分标尺" in pack5["system_prompt"]

    # SSOT anchor-safe export preserves hand-written notes outside STUDIO-SYNC block & renders uniform Chinese status!
    sync_path = Path(r"C:\Users\cheng\.gemini\antigravity\scratch\fanqie-novels-workspace\scripts\studio_sync.py")
    spec = importlib.util.spec_from_file_location("studio_sync_mod", sync_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)

    book_dir = tmp_path / "test_book"
    detail = client.get(f"/api/books/{bid}", headers=writer_h).json()
    # First export creates anchored files
    mod.export_book_docs_to_dir(bid, book_dir, detail_override=detail)
    p03 = book_dir / "03_characters.md"
    p03_text = p03.read_text(encoding="utf-8")
    assert "周明" in p03_text and "3000" in p03_text and "| 活跃 |" in p03_text

    # Add hand-written notes above and below anchors, then re-export -> hand-written notes preserved 100%!
    original = p03_text
    custom_note_top = "<!-- 作者手写顶部备忘：千万别忘了第二卷伏笔 -->\n"
    custom_note_bottom = "\n## ✍️ 手写人物关系草图\n周明 <-> 隐藏导师\n"
    p03.write_text(custom_note_top + original + custom_note_bottom, encoding="utf-8")

    mod.export_book_docs_to_dir(bid, book_dir, detail_override=detail)
    refreshed = p03.read_text(encoding="utf-8")
    assert "作者手写顶部备忘" in refreshed
    assert "手写人物关系草图" in refreshed
    assert "周明" in refreshed


def test_v3_1_refinements_volume_coverage_parallel_meme_stagger_status_slim_and_emotion_rules(client: TestClient, monkeypatch):
    from app import db as db_mod
    from app import memory_daemon
    from app import meme_bridge

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put(
        "/api/settings",
        headers=admin_h,
        json={"writer_api_key": "fnw_v31", "llm_api_key": "sk-mock-v31"},
    )
    writer_h = {"Authorization": "Bearer fnw_v31"}
    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "", "api_key": ""})
    meme_bridge.clear_inflight_meme_leases()

    # Create 3 concurrent books of the SAME genre to test:
    # (1) Volume summary covering 1..10 clears Arc 1..10 compression_alert
    # (2) Parallel next-task pulls across 3 books stagger head memes & apply in-flight soft lease
    # (3) Character status canonical English enum + DeepSeek items_or_abilities slimming (<=180 chars)
    # (4) Emotion Rule A (Ch > 10, 4 consecutive >= 4) & Rule B (Ch > 15, last 10 all > 0)
    book_ids = []
    for idx in range(1, 4):
        res = client.post(
            "/api/agent/books",
            headers=writer_h,
            json={
                "title": f"并行测试书{idx}",
                "genre": "都市脑洞",
                "characters": [
                    {
                        "name": f"主角{idx}",
                        "role": "主角",
                        "status": "活跃",  # legacy Chinese input -> normalized to 'active'
                        "items_or_abilities": "旧流水账战绩描述" * 35,  # > 240 chars -> should slim cleanly
                    },
                    {"name": f"反派{idx}", "role": "反派", "status": "重伤"},
                ],
                "chapters": [{"chapter_no": c, "title": f"第{c}章"} for c in range(1, 18)],
            },
        ).json()
        bid = res["book"]["id"]
        book_ids.append(bid)
        # Verify canonical English status normalization in DB
        chars_m = {c["name"]: c for c in res["characters"]}
        assert chars_m[f"主角{idx}"]["status"] == "active"
        assert chars_m[f"反派{idx}"]["status"] == "injured"

    # Seed Book 2 with 12 written chapters + scope="volume" (1..10) -> NO 1..10 Arc compression alert!
    bid2 = book_ids[1]
    for cno in range(1, 13):
        c_row = db_mod.upsert_chapter(
            bid2,
            {
                "volume_no": 1 if cno <= 10 else 2,
                "chapter_no": cno,
                "title": f"第{cno}章",
                "content": f"第{cno}章正文内容" * 30,
                "summary": f"第{cno}章摘要",
                "status": "ready",
            },
        )
        db_mod.update_chapter(c_row["id"], {"emotion_score": 4 if cno >= 9 else 2})
    assert client.post(
        f"/api/agent/books/{bid2}/summaries",
        headers=writer_h,
        json={"scope": "volume", "volume_no": 1, "start_chapter": 1, "end_chapter": 10, "summary": "第一卷1~10章卷终遗产摘要，完整覆盖第一卷全部主线。"},
    ).status_code == 200

    pack_b2_ch13 = client.get(f"/api/agent/next-task?book_id={bid2}", headers=writer_h).json()
    assert pack_b2_ch13["chapter"]["chapter_no"] == 13
    # Item 1: volume(1..10) satisfies 1..10 coverage -> zero compression alerts!
    assert pack_b2_ch13["compression_alerts"] == []
    # Item 4 Rule A (Ch 13 > 10, last 4 Ch 9..12 all >= 4) -> triggers climax fatigue alert!
    assert any("高潮过密防疲劳" in a for a in pack_b2_ch13["pacing_alerts"])
    # Ch 13 <= 15 -> Rule B (after Ch 15) should NOT fire yet
    assert not any("缺乏波谷蓄力" in a for a in pack_b2_ch13["pacing_alerts"])

    # Push Book 2 to Ch 16 with Ch 6..15 all positive (>0) -> Rule B fires!
    for cno in range(13, 16):
        c_row = db_mod.upsert_chapter(
            bid2,
            {
                "volume_no": 2,
                "chapter_no": cno,
                "title": f"第{cno}章",
                "content": f"第{cno}章正文内容" * 30,
                "summary": f"第{cno}章摘要",
                "status": "ready",
            },
        )
        db_mod.update_chapter(c_row["id"], {"emotion_score": 2})
    pack_b2_ch16 = client.get(f"/api/agent/next-task?book_id={bid2}", headers=writer_h).json()
    assert pack_b2_ch16["chapter"]["chapter_no"] == 16
    assert any("缺乏波谷蓄力" in a for a in pack_b2_ch16["pacing_alerts"])

    # Item 2: Parallel next-task across Book 1, 2, 3 -> head 4 memes do NOT collide!
    meme_bridge.clear_inflight_meme_leases()
    heads = []
    for bid in book_ids:
        pk = client.get(f"/api/agent/next-task?book_id={bid}", headers=writer_h).json()
        heads.append([m["term"] for m in pk["memes"][:4]])
    # Book 1 head-4 vs Book 2 head-4 must have 0 overlap (in-flight lease demotes Book 1's top 6!)
    assert set(heads[0]).isdisjoint(set(heads[1]))
    # Book 2 head-4 vs Book 3 head-4 must also have 0 overlap!
    assert set(heads[1]).isdisjoint(set(heads[2]))

    # Verify default 150,000 signing target & dynamic matrix milestone percentage (and switching to 300k / 20k)
    ov_v31 = client.get("/api/matrix/overview", headers=writer_h).json()["items"]
    b2_ov = next(x for x in ov_v31 if x["id"] == bid2)
    assert b2_ov["signing_target_words"] == 150000
    assert "milestone_pct_signing" in b2_ov and b2_ov["milestone_pct_signing"] == b2_ov["milestone_pct_150k"]
    upd_st = client.patch(f"/api/agent/books/{bid2}", headers=writer_h, json={"signing_target_words": 300000})
    assert upd_st.status_code == 200 and upd_st.json()["item"]["signing_target_words"] == 300000

    # Item 3: DeepSeek daemon slims bloated items_or_abilities to <= 180 chars
    def _mock_slim(sys_p, user_p, **kwargs):
        return {
            "chapter_summary": "第1章摘要",
            "character_updates": [
                {
                    "name": "主角1",
                    "status": "active",
                    "items_or_abilities": "当前核心能力：反内卷账本系统；核心道具：青铜怀表；身份：海城顾问（精简有效版）",
                    "milestone": "完成首单收购",
                }
            ],
            "audit": {"status": "clean", "continuity_issues": [], "spoiler_risks": [], "compliance_warnings": [], "ooc_notes": []},
        }

    monkeypatch.setattr(memory_daemon, "_call_deepseek_json", _mock_slim)
    bid1 = book_ids[0]
    b1_ch1 = client.get(f"/api/books/{bid1}", headers=writer_h).json()["chapters"][0]
    sub = client.post(
        f"/api/agent/submit-chapter/{b1_ch1['id']}",
        headers=writer_h,
        json={"content": _make_clean_green_prose(seed="主角1"), "status": "ready"},
    )
    assert sub.status_code == 200
    b1_mc = next(c for c in client.get(f"/api/books/{bid1}", headers=writer_h).json()["characters"] if c["name"] == "主角1")
    assert len(b1_mc["items_or_abilities"]) <= 180
    assert "反内卷账本系统" in b1_mc["items_or_abilities"]


def test_v3_2_scene_tags_normalization_and_heavy_meme_pool_union_floor(client: TestClient, monkeypatch):
    from app import db as db_mod
    from app import meme_bridge
    from app.config import CHAPTER_SCENES

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_v32"})
    writer_h = {"Authorization": "Bearer fnw_v32"}
    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "", "api_key": ""})
    meme_bridge.clear_inflight_meme_leases()

    # 1. Freeform scene_tags on create_book & batch-outlines auto-normalize into official 10 CHAPTER_SCENES
    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "场景归一化与重度热梗保底测试",
            "genre": "玄幻修仙",
            "meme_intensity": "heavy",
            "chapters": [
                {"chapter_no": 1, "title": "第一章", "scene_tags": ["爆笑迪化", "公费旅游"]},
            ],
        },
    ).json()
    bid = bk["book"]["id"]
    ch1_tags = bk["chapters"][0]["scene_tags"]
    assert ch1_tags and all(t in CHAPTER_SCENES for t in ch1_tags)
    assert "吐槽无语" in ch1_tags and "装逼打脸" in ch1_tags

    bo = client.post(
        f"/api/agent/books/{bid}/chapters/batch-outlines",
        headers=writer_h,
        json={
            "chapters": [
                {"chapter_no": 2, "title": "第二章", "scene_tags": ["嘴炮反杀", "公费旅游", "未知自由词"]},
            ]
        },
    ).json()
    ch2_tags = bo["items"][0]["scene_tags"]
    assert ch2_tags and all(t in CHAPTER_SCENES for t in ch2_tags)
    assert "装逼打脸" in ch2_tags and ("社畜发疯" in ch2_tags or "摆烂自嘲" in ch2_tags)

    # 2. Heavy-intensity book with 8 already-cooled memes still gets >= 12 uncooled memes via explicit preview/union floor!
    cooled_terms = [m["term"] for m in meme_bridge.FALLBACK_MEMES[:8]]
    db_mod.update_chapter(bk["chapters"][0]["id"], {"content": "测试正文" * 20, "used_meme_terms": cooled_terms, "status": "ready"})

    prev2 = client.get(f"/api/books/{bk['book']['id']}/memes/preview?chapter_no=2", headers=admin_h).json()
    returned_terms = [m["term"] for m in prev2["items"]]
    assert len(returned_terms) >= 12
    assert set(returned_terms).isdisjoint(set(cooled_terms))


def test_v3_3_expanded_taxonomy_and_novel_usable_bridge(client: TestClient, monkeypatch):
    import httpx
    from app import meme_bridge
    from app.config import CHAPTER_SCENES, GENRE_TO_MEME_GENRE, normalize_scene_tags

    # 1. Verify 9-genre 1:1 mapping & 12-scene normalization
    assert len(CHAPTER_SCENES) == 12
    assert GENRE_TO_MEME_GENRE["规则怪谈"] == "规则悬疑"
    assert GENRE_TO_MEME_GENRE["历史脑洞"] == "历史架空"
    assert GENRE_TO_MEME_GENRE["年代重生"] == "年代市井"

    norm = normalize_scene_tags(["中式民俗诡异", "天幕直播热评"])
    assert "细思极恐" in norm
    assert "弹幕刷屏" in norm

    # 2. Verify meme_bridge passes novel_usable=1 on every request & defensively drops news_event items
    captured_params = []

    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "total": 2,
                "items": [
                    {
                        "term": "规则就是用来卡Bug的",
                        "meaning": "反向利用规则",
                        "example_dialogue": "倒着走不就行了？",
                        "source_type": "classic",
                        "usage_type": "expression",
                        "novel_usable": True,
                        "genre_tags": ["规则悬疑"],
                        "scene_tags": ["细思极恐"],
                    },
                    {
                        "term": "某明星官宣离婚引发热议",
                        "meaning": "新闻事件",
                        "example_dialogue": "",
                        "source_type": "trending",
                        "usage_type": "news_event",
                        "novel_usable": False,
                        "genre_tags": ["全题材通用"],
                        "scene_tags": ["恋爱吃瓜"],
                    },
                    {
                        "term": "短热榜梗",
                        "meaning": "即使标为网文可用，只要是平台热榜来源也不应被网文抽取",
                        "example_dialogue": "",
                        "source_type": "trending",
                        "usage_type": "expression",
                        "novel_usable": True,
                        "genre_tags": ["全题材通用"],
                        "scene_tags": ["细思极恐"],
                    },
                ],
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None, headers=None):
            captured_params.append((url, dict(params or {})))
            return _FakeResp()

    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "https://meme.test", "api_key": "k"})
    monkeypatch.setattr(httpx, "Client", _FakeClient)
    meme_bridge.clear_inflight_meme_leases()

    res = meme_bridge.fetch_memes_for_chapter(
        book_id=99,
        genre="规则怪谈",
        scene_tags=["中式民俗诡异"],
        query="午夜怪谈",
        current_chapter_no=1,
        meme_intensity="medium",
    )
    assert res["source"] == "meme-kb"
    assert captured_params and all(p.get("novel_usable") == 1 for _, p in captured_params)
    assert all(p.get("source_type") == "classic" for _, p in captured_params)
    assert any(p.get("genre") == "规则悬疑" and p.get("scene") == "细思极恐" for _, p in captured_params)
    terms = [m["term"] for m in res["items"]]
    assert "规则就是用来卡Bug的" in terms
    assert "某明星官宣离婚引发热议" not in terms
    assert "短热榜梗" not in terms

    # 3. Verify PATCH /api/chapters/{id} supports adding/editing/deleting used_meme_terms with dedup
    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    bk = client.post(
        "/api/agent/books",
        headers=admin_h,
        json={"title": "热梗删改测试书", "chapters": [{"chapter_no": 1, "title": "第一章"}]},
    ).json()
    ch_id = bk["chapters"][0]["id"]
    p1 = client.patch(
        f"/api/chapters/{ch_id}",
        headers=admin_h,
        json={"used_meme_terms": ["草台班子", "硬控三秒", "草台班子", "  "]},
    )
    assert p1.status_code == 200
    assert p1.json()["item"]["used_meme_terms"] == ["草台班子", "硬控三秒"]

    p2 = client.patch(
        f"/api/chapters/{ch_id}",
        headers=admin_h,
        json={"used_meme_terms": ["红温破防"]},
    )
    assert p2.status_code == 200
    assert p2.json()["item"]["used_meme_terms"] == ["红温破防"]

    # 4. Verify new built-in absurd comedy Skill 2.0 preset is seeded & injectable into writing-pack
    skills = client.get("/api/skills", headers=admin_h).json()["items"]
    absurd = next((s for s in skills if s["id"] == "fanqie_absurd_comedy"), None)
    assert absurd is not None
    assert "一本正经胡说八道" in absurd["rules_markdown"]
    assert "严禁解释笑点" in absurd["rules_markdown"]
    client.patch(f"/api/books/{bk['book']['id']}", headers=admin_h, json={"skill_preset_id": "fanqie_absurd_comedy"})
    pack = client.get(f"/api/agent/writing-pack/{ch_id}", headers=admin_h).json()
    assert "抽象无厘头" in pack["system_prompt"]
    assert "呆笨捧哏气氛组" in pack["system_prompt"]
    assert "喜剧三拍" in pack["system_prompt"]
    # Soft-density prompt wording: no hard numeric KPI, allows agent self-control
    assert "软浓度融梗指引" in pack["user_prompt"]
    assert "不设硬性条数 KPI" in pack["user_prompt"]

    # 5. Author pre-selected planned_meme_terms overrides auto pool & injects ONLY picked memes
    p_plan = client.patch(
        f"/api/chapters/{ch_id}",
        headers=admin_h,
        json={"planned_meme_terms": ["草台班子", "硬控三秒"]},
    )
    assert p_plan.status_code == 200
    assert p_plan.json()["item"]["planned_meme_terms"] == ["草台班子", "硬控三秒"]
    pack_planned = client.get(f"/api/agent/writing-pack/{ch_id}", headers=admin_h).json()
    assert pack_planned["meme_source"] == "manual_planned"
    assert [m["term"] for m in pack_planned["memes"]] == ["草台班子", "硬控三秒"]
    assert "作者为本章亲挑的指定热梗" in pack_planned["user_prompt"]

    # 6. Curated pinned_only whitelist mode + strict period-genre anachronism guard
    captured_curated = []

    class _CuratedResp:
        status_code = 200

        def json(self):
            return {
                "total": 3,
                "items": [
                    {
                        "term": "草台班子",
                        "meaning": "表面看着高大上其实全靠硬撑",
                        "source_type": "classic",
                        "is_pinned": True,
                        "novel_usable": True,
                        "genre_tags": ["全题材通用"],
                        "scene_tags": ["吐槽无语"],
                    },
                    {
                        "term": "哦对了",
                        "meaning": "英雄联盟主播张顺飞直播回怼口头禅",
                        "source_type": "classic",
                        "is_pinned": True,
                        "novel_usable": True,
                        "genre_tags": ["全题材通用"],
                        "scene_tags": ["阴阳怪气"],
                    },
                    {
                        "term": "冷门未置顶梗",
                        "meaning": "冷门未置顶词",
                        "source_type": "classic",
                        "is_pinned": False,
                        "novel_usable": True,
                        "genre_tags": ["全题材通用"],
                        "scene_tags": ["吐槽无语"],
                    },
                ],
            }

    class _CuratedClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None, headers=None):
            captured_curated.append(dict(params or {}))
            return _CuratedResp()

    monkeypatch.setattr(httpx, "Client", _CuratedClient)
    res_cur = meme_bridge.fetch_memes_for_chapter(
        book_id=101,
        genre="古风宫斗",
        scene_tags=["吐槽无语"],
        current_chapter_no=1,
        curated_only=True,
    )
    assert captured_curated and all(p.get("pinned_only") == "true" for p in captured_curated)
    cur_terms = [m["term"] for m in res_cur["items"]]
    assert "草台班子" in cur_terms
    assert "冷门未置顶梗" not in cur_terms  # unpinned dropped in curated_only mode
    assert "哦对了" not in cur_terms  # anachronistic streamer/LOL meme dropped in 古风宫斗!

    # 7. Verify fanqie_harem_tease Skill 2.0 + character affinity tracking & memory context injection
    harem_skill = next((s for s in client.get("/api/skills", headers=admin_h).json()["items"] if s["id"] == "fanqie_harem_tease"), None)
    assert harem_skill is not None
    assert "高级“不正经”人设" in harem_skill["rules_markdown"]

    c_res = client.post(
        f"/api/books/{bk['book']['id']}/characters",
        headers=admin_h,
        json={"name": "苏晚柠", "role": "女主", "personality": "高冷嘴硬御姐", "relationships": "表面死对头"},
    ).json()["item"]
    assert c_res["affinity"] == 20
    assert c_res["affinity_stage"] == "针锋试探"

    c_up = client.patch(
        f"/api/characters/{c_res['id']}",
        headers=admin_h,
        json={"affinity_delta": 18},
    ).json()["item"]
    assert c_up["affinity"] == 38
    assert c_up["affinity_stage"] == "嘴硬破防"

    pack_aff = client.get(f"/api/agent/writing-pack/{ch_id}", headers=admin_h).json()
    assert "💘亲密度:38/100(嘴硬破防)" in pack_aff["memory_context"]

    # Male ally (bond) and villain (rivalry) automatically get their own relation types & stages
    bro = client.post(
        f"/api/books/{bk['book']['id']}/characters",
        headers=admin_h,
        json={"name": "赵大虎", "role": "重要配角", "affinity": 72},
    ).json()["item"]
    assert bro["affinity_type"] == "bond"
    assert bro["affinity_stage"] == "过命交情"

    boss = client.post(
        f"/api/books/{bk['book']['id']}/characters",
        headers=admin_h,
        json={"name": "玄阴老魔", "role": "反派", "affinity": 80},
    ).json()["item"]
    assert boss["affinity_type"] == "rivalry"
    assert boss["affinity_stage"] == "不死不休"

    # 8. Affinity guardrails:
    #    (a) Protagonist (role containing 主角/男主) ALWAYS stays affinity=-1, affinity_stage=""
    #    (b) DeepSeek memory daemon skips auto-opening affinity on untracked (affinity==-1) supporting/villain chars,
    #        while still updating tracked (affinity>=0) chars & explicitly tagged heroines / core-bond chars.
    from app import memory_daemon

    protag = client.post(
        f"/api/books/{bk['book']['id']}/characters",
        headers=admin_h,
        json={"name": "陈平", "role": "主角/男主", "affinity": 88, "affinity_stage": "自恋"},
    ).json()["item"]
    assert protag["affinity"] == -1
    assert protag["affinity_stage"] == ""

    protag_patch = client.patch(
        f"/api/characters/{protag['id']}",
        headers=admin_h,
        json={"affinity_delta": 15, "affinity_stage": "不应该写入"},
    ).json()["item"]
    assert protag_patch["affinity"] == -1
    assert protag_patch["affinity_stage"] == ""

    untracked_sup = client.post(
        f"/api/books/{bk['book']['id']}/characters",
        headers=admin_h,
        json={"name": "王管事", "role": "配角"},
    ).json()["item"]
    assert untracked_sup["affinity"] == -1

    untracked_vil = client.post(
        f"/api/books/{bk['book']['id']}/characters",
        headers=admin_h,
        json={"name": "黑风寨主", "role": "反派"},
    ).json()["item"]
    assert untracked_vil["affinity"] == -1

    untracked_bond = client.post(
        f"/api/books/{bk['book']['id']}/characters",
        headers=admin_h,
        json={"name": "林青衣", "role": "核心羁绊/青梅", "affinity": -1},
    ).json()["item"]
    assert untracked_bond["affinity"] == -1

    # Prepare chapter content and run memory daemon with mocked DeepSeek response trying to modify everyone's affinity
    client.patch(
        f"/api/chapters/{ch_id}",
        headers=admin_h,
        json={"content": "陈平在宗门大殿与苏晚柠、林青衣、玄阴老魔、王管事及黑风寨主正面交锋，众人情绪剧烈起伏。" * 10, "status": "ready"},
    )
    monkeypatch.setattr(memory_daemon, "has_llm_configured", lambda db_path=None: True)
    monkeypatch.setattr(
        memory_daemon,
        "_call_deepseek_json",
        lambda *args, **kwargs: {
            "chapter_summary": "宗门大殿交锋",
            "character_updates": [
                {"name": "陈平", "role": "主角/男主", "affinity_delta": 10, "affinity_stage": "主角自嗨"},
                {"name": "王管事", "role": "配角", "affinity_delta": 8, "affinity_stage": "略有好感"},
                {"name": "黑风寨主", "role": "反派", "affinity_delta": 12, "affinity_stage": "怀恨在心"},
                {"name": "新路人甲叔", "role": "配角", "affinity_delta": 10, "affinity_stage": "泛泛之交"},
                {"name": "玄阴老魔", "role": "反派", "affinity_delta": 10, "affinity_stage": "彻底破防·死敌"},
                {"name": "林青衣", "role": "核心羁绊/青梅", "affinity_delta": 10, "affinity_stage": "暗生情愫"},
                {"name": "新晋圣女", "role": "女主", "affinity_delta": 10, "affinity_stage": "初见惊艳"},
            ],
            "audit": {"status": "clean", "continuity_issues": [], "spoiler_risks": [], "compliance_warnings": [], "ooc_notes": []},
        },
    )
    daemon_res = memory_daemon.run_post_submit_maintenance(bk["book"]["id"], ch_id, force=True)
    assert daemon_res["ok"] is True

    chars_after = {c["name"]: c for c in client.get(f"/api/books/{bk['book']['id']}", headers=admin_h).json()["characters"]}
    # Protagonist strictly stays -1
    assert chars_after["陈平"]["affinity"] == -1
    assert chars_after["陈平"]["affinity_stage"] == ""
    # Untracked ordinary supporting / villain / newly discovered supporting stay -1 (NOT auto-opened)
    assert chars_after["王管事"]["affinity"] == -1
    assert chars_after["王管事"]["affinity_stage"] == ""
    assert chars_after["黑风寨主"]["affinity"] == -1
    assert chars_after["黑风寨主"]["affinity_stage"] == ""
    assert chars_after["新路人甲叔"]["affinity"] == -1
    assert chars_after["新路人甲叔"]["affinity_stage"] == ""
    # Already tracked villain (80 + 10 = 90) IS updated!
    assert chars_after["玄阴老魔"]["affinity"] == 90
    assert chars_after["玄阴老魔"]["affinity_stage"] == "彻底破防·死敌"
    # Explicitly tagged core bond (15 + 10 = 25) & newly discovered heroine (15 + 10 = 25) ARE updated!
    assert chars_after["林青衣"]["affinity"] == 25
    assert chars_after["林青衣"]["affinity_stage"] == "暗生情愫"
    assert chars_after["新晋圣女"]["affinity"] == 25
    assert chars_after["新晋圣女"]["affinity_stage"] == "初见惊艳"


def test_batch1_dual_track_living_prose_sfx_gate_title_dedup_pinned_memes_and_skills(client: TestClient, monkeypatch):
    import httpx
    from app import meme_bridge
    from app.writer import check_title_pattern_warnings, evaluate_chapter_quality

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_b1_key"})
    writer_h = {"Authorization": "Bearer fnw_b1_key"}

    # 1. #1 Dual-track combat_mode auto-inference + switching + universal anti-arrogance & #2 living-prose rules + Appendix 2 Skill revisions
    bk_combat = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "修仙双轨测试",
            "genre": "玄幻修仙",
            "skill_preset_id": "fanqie_xianxia_dihua",
            "meme_density": "light",
            "chapters": [{"chapter_no": 1, "title": "夜探药园", "meme_density": "none"}],
        },
    ).json()
    assert bk_combat["book"]["combat_mode"] == "combat"
    assert bk_combat["book"]["meme_density"] == "light"
    pack_c = client.get(f"/api/agent/writing-pack/{bk_combat['chapters'][0]['id']}", headers=writer_h).json()
    assert "有金手指千万不能自大张扬" in pack_c["skill_rules"]
    assert "轨 A：有打斗战力系统" in pack_c["skill_rules"]
    assert "提前 5~20 章埋神秘暗线" in pack_c["skill_rules"]
    assert "碾压的底牌" not in pack_c["skill_rules"]
    assert "随手一招" not in pack_c["skill_rules"]

    # Switch to non_combat track and verify Track B rules immediately take effect
    client.patch(f"/api/books/{bk_combat['book']['id']}", headers=admin_h, json={"combat_mode": "non_combat"})
    pack_nc = client.get(f"/api/agent/writing-pack/{bk_combat['chapters'][0]['id']}", headers=writer_h).json()
    assert "轨 B：无打斗轨道" in pack_nc["skill_rules"]
    assert "轨 A：有打斗战力系统" not in pack_nc["skill_rules"]

    # Verify all 13 Skill presets + unified global soft meme_density rule & Appendix 2 fixes
    sk_resp = client.get("/api/skills", headers=admin_h).json()
    assert "meme_density" in sk_resp["global_writing_rules"]
    skills = {s["id"]: s for s in sk_resp["items"]}
    assert len(skills) == 13
    assert "呆笨捧哏气氛组" in skills["fanqie_absurd_comedy"]["rules_markdown"]
    assert "满好感（86–100）防挂件化铁律" in skills["fanqie_harem_tease"]["rules_markdown"]
    assert "2000 字内埋有隐蔽可验证伏笔" in skills["fanqie_short_hit"]["rules_markdown"]

    # 2. #3 Comic onomatopoeia & elongated dash hard gate
    base_good = (
        "沈砚把粗陶茶碗搁在石桌上，指腹蹭过微凉的碗沿。\n\n"
        "山门外的石阶微微发颤，檐下铜铃撞出一串急促的轻响。\n\n"
        "“你——”来人话音卡在喉咙口，盯着院里那口冒热气的铁锅愣住了。\n\n"
        "二徒弟端着木盆走出来，顺手把抹布搭在竹竿上，头也没抬。\n\n"
    ) * 21 + "门外忽然传来一声极轻的叩门声，木门缝里塞进半张带着炭灰味的字条——字条背面画着半枚血印！"
    q_clean = evaluate_chapter_quality({"chapter_no": 1, "title": "半张炭灰纸", "content": base_good}, {"mode": "serial"})
    assert q_clean["onomatopoeia_hits"] == []
    assert q_clean["level"] == "green"

    bad_sfx = base_good + "\n\n轰隆————！！\n\n砰！砰！砰！\n\n剑气劈下，嗡——！地面裂开一道深缝。"
    q_sfx = evaluate_chapter_quality({"chapter_no": 1, "title": "半张炭灰纸", "content": bad_sfx}, {"mode": "serial"})
    assert q_sfx["level"] == "yellow"
    assert len(q_sfx["onomatopoeia_hits"]) >= 3
    assert any("漫画式拟声词" in iss for iss in q_sfx["issues"])

    # 3. #4 Title implicit template dedup in batch-outlines & unit helper
    bo_warn = client.post(
        f"/api/agent/books/{bk_combat['book']['id']}/chapters/batch-outlines",
        headers=writer_h,
        json={
            "chapters": [
                {"chapter_no": 2, "title": "进山采药，顺手抓个奸细", "meme_density": "medium"},
                {"chapter_no": 3, "title": "下山喝茶，顺手端了老巢", "meme_density": "light"},
                {"chapter_no": 4, "title": "回峰睡大觉，竟吓跑长老", "meme_density": "heavy"},
            ]
        },
    ).json()
    assert bo_warn["ok"] is True
    assert len(bo_warn["title_pattern_warnings"]) >= 2
    assert any("逗号二分句" in w for w in bo_warn["title_pattern_warnings"])
    assert any("顺手" in w for w in bo_warn["title_pattern_warnings"])
    assert bo_warn["items"][0]["meme_density"] == "medium"

    colon_and_long_warns = check_title_pattern_warnings(
        ["第一场试炼：夜闯药田", "第二场试炼：巧破迷阵", "第三场试炼全员陷入绝境", "第四场试炼意外捡到密信", "第五场试炼幕后黑手现身"]
    )
    assert any("冒号" in w for w in colon_and_long_warns)
    assert any("超过 8 字" in w for w in colon_and_long_warns)

    # 4. #7 Pinned meme study endpoint + study_note writeback proxy + non-blocking used_meme_terms
    captured_patch = {}

    class _MockResp:
        def __init__(self, payload, status_code=200):
            self._payload = payload
            self.status_code = status_code

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError("http error")

        def json(self):
            return self._payload

    class _MockClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None, headers=None):
            return _MockResp(
                {
                    "total": 1,
                    "items": [
                        {
                            "id": 77,
                            "term": "草台班子",
                            "meaning": "表面高大上实则靠硬撑",
                            "example_dialogue": "合着这大殿也是草台班子？",
                            "study_note": "",
                            "scene_tags": ["吐槽无语"],
                            "genre_tags": ["全题材通用"],
                            "is_pinned": True,
                        }
                    ],
                }
            )

        def patch(self, url, json=None, headers=None):
            captured_patch["url"] = url
            captured_patch["json"] = json
            return _MockResp({"ok": True, "item": {"id": 77, "term": "草台班子", "study_note": (json or {}).get("study_note", "")}})

    monkeypatch.setattr(httpx, "Client", _MockClient)
    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "https://meme.test", "api_key": "k", "curated_only": False})

    pm = client.get(f"/api/agent/memes?pinned_only=true&limit=50&book_id={bk_combat['book']['id']}", headers=writer_h).json()
    assert pm["source"] == "meme-kb"
    assert pm["items"][0]["id"] == 77
    assert pm["items"][0]["study_note"] == ""

    sn = client.patch(
        "/api/agent/memes/77/study-note",
        headers=writer_h,
        json={"study_note": "真实含义：内部松散\n最佳触发场景：看穿大佬底细"},
    )
    assert sn.status_code == 200
    assert captured_patch["url"].endswith("/api/memes/77/study-note")
    assert "内部松散" in sn.json()["item"]["study_note"]

    # Non-blocking used_meme_terms: custom off-catalog meme does NOT block green/ready!
    sub_free = client.post(
        f"/api/agent/submit-chapter/{bk_combat['chapters'][0]['id']}",
        headers=writer_h,
        json={
            "title": "半张炭灰纸",
            "content": base_good,
            "meme_density": "light",
            "used_meme_terms": ["写手自创冷幽默梗"],
            "status": "ready",
        },
    ).json()
    assert sub_free["chapter"]["status"] == "ready"
    assert sub_free["chapter"]["meme_density"] == "light"
    assert sub_free["downgraded_to_draft"] is False


def test_batch2_markdown_gate_lint_rules_polish_published_lock_and_historical_audit(client: TestClient, monkeypatch):
    from app import memory_daemon

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_b2_key", "publisher_api_key": "fnp_b2_key"})
    writer_h = {"Authorization": "Bearer fnw_b2_key"}
    pub_h = {"Authorization": "Bearer fnp_b2_key"}

    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "二批安全门禁测试书",
            "genre": "玄幻修仙",
            "characters": [{"name": "赵无极", "role": "反派", "status": "dead", "realm_or_level": "合体中期"}],
            "chapters": [
                {"chapter_no": 1, "title": "旧章一"},
                {"chapter_no": 2, "title": "最新章二"},
            ],
        },
    ).json()
    bid = bk["book"]["id"]
    ch1_id = bk["chapters"][0]["id"]
    ch2_id = bk["chapters"][1]["id"]

    clean_block = (
        "暮色沉下来，院角那盏油灯的火苗晃了晃，映出石桌上冷透的茶盏。\n\n"
        "顾青把半卷竹简压在砚台下，指节轻轻敲了两下木桌边缘。\n\n"
        "走廊外传来极轻的靴底擦地声，门缝里透进一缕带松烟味的风。\n\n"
        "“师兄，内门长老派人送来一封加急帖。”小徒弟推门进来把信放桌上。\n\n"
    )
    good_prose = (clean_block * 20) + "信纸背面赫然印着半枚带血的青铜印记！"

    # 1. #6 Explicit Markdown artifact gate (NEVER silently stripped!)
    md_prose = good_prose.replace("内门长老", "**化神大圆满**")
    md_res = client.post(
        f"/api/agent/submit-chapter/{ch1_id}",
        headers=writer_h,
        json={"content": md_prose, "status": "ready", "dry_run": True},
    ).json()
    assert md_res["would_pass_ready"] is False
    assert len(md_res["quality_report"]["markdown_hits"]) >= 1
    assert any("Markdown" in iss for iss in md_res["quality_report"]["issues"])

    # Submit both ch1 & ch2 cleanly as ready
    assert client.post(f"/api/agent/submit-chapter/{ch1_id}", headers=writer_h, json={"content": good_prose, "status": "ready"}).json()["chapter"]["status"] == "ready"
    assert client.post(f"/api/agent/submit-chapter/{ch2_id}", headers=writer_h, json={"content": good_prose, "status": "ready"}).json()["chapter"]["status"] == "ready"

    # 2. #6 /api/agent/lint-rules returns clichés, SFX patterns, tics & known characters
    lr = client.get(f"/api/agent/lint-rules?book_id={bid}", headers=writer_h).json()
    assert lr["ok"] is True
    assert "忍俊不禁" in lr["ai_cliches"]
    assert "只见" in lr["cross_chapter_tics"]
    assert "standalone_line" in lr["onomatopoeia_patterns"]
    assert "赵无极" in lr["known_character_names"]

    # 3. #11 Mark ch1 as published -> submit-chapter returns 409 Conflict!
    assert client.post(f"/api/chapters/{ch1_id}/mark-published", headers=pub_h, json={"published_url": "https://fanqie.test/1"}).status_code == 200
    blocked_sub = client.post(
        f"/api/agent/submit-chapter/{ch1_id}",
        headers=writer_h,
        json={"content": good_prose, "status": "ready"},
    )
    assert blocked_sub.status_code == 409

    # 4. #10 + #11 PATCH /api/agent/chapters/{id}/polish updates archived text, skips state, & keeps published locked!
    pol = client.patch(
        f"/api/agent/chapters/{ch1_id}/polish",
        headers=writer_h,
        json={
            "title": "旧章一精修版",
            "content": good_prose,
            "meme_density": "light",
            "status": "draft",
        },
    ).json()
    assert pol["ok"] is True
    assert pol["state_skipped"] is True
    assert pol["published_status_locked"] is True
    assert pol["chapter"]["status"] == "published"
    assert pol["chapter"]["title"] == "旧章一精修版"
    assert pol["chapter"]["meme_density"] == "light"

    # 5. #13 Historical chapter re-check in DeepSeek memory daemon suppresses time-travel dead/realm continuity false alarms!
    captured_prompts = []
    monkeypatch.setattr(memory_daemon, "has_llm_configured", lambda db_path=None: True)

    def _fake_ds(sys_p, user_p, **kwargs):
        captured_prompts.append((sys_p, user_p))
        return {
            "chapter_summary": "旧章精修",
            "character_updates": [{"name": "赵无极", "role": "反派", "status": "active"}],
            "audit": {
                "status": "alert",
                "continuity_issues": ["赵无极已死却在第1章出现（穿越误报）"],
                "spoiler_risks": [],
                "compliance_warnings": [],
                "ooc_notes": [],
            },
        }

    monkeypatch.setattr(memory_daemon, "_call_deepseek_json", _fake_ds)
    hist_res = memory_daemon.run_post_submit_maintenance(bid, ch1_id, force=True)
    assert hist_res["ok"] is True
    assert hist_res["audit"]["historical_safe_mode"] is True
    assert hist_res["audit"]["continuity_issues"] == []
    assert hist_res["audit"]["status"] == "clean"
    assert "历史旧章安全模式" in captured_prompts[0][0]
    # Terminal character status was NOT reverted by historical re-check!
    chars_now = {c["name"]: c for c in client.get(f"/api/books/{bid}", headers=admin_h).json()["characters"]}
    assert chars_now["赵无极"]["status"] == "dead"


def test_batch3_ecg_foreshadow_ids_volumes_anti_zombie_and_clean_export(client: TestClient):
    import io as _io
    import zipfile as _zipfile
    from app import db as db_mod
    from app.writer import analyze_pacing_and_foreshadows

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_b3_key"})
    writer_h = {"Authorization": "Bearer fnw_b3_key"}

    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "三批精细运维测试书",
            "genre": "玄幻修仙",
            "min_emotion": -2,
            "volumes": [
                {"volume_no": 1, "title": "起势卷", "start_chapter": 1, "end_chapter": 10},
                {"volume_no": 2, "title": "风暴卷", "start_chapter": 11, "end_chapter": 25},
            ],
            "characters": [
                {"name": "陆九", "role": "主角", "is_protagonist": True, "affinity": 99},
                {"name": "血影老魔", "role": "反派", "status": "dead", "realm_or_level": "元婴后期"},
            ],
            "foreshadows": [
                {"title": "超长容易打错字的青铜古灯真实来历与幕后师门线索", "planted_chapter": 1, "planned_resolve_chapter": 22, "priority": "high"},
                {"title": "长期沉睡的断剑秘闻", "planted_chapter": 1, "planned_resolve_chapter": 60, "priority": "normal"},
            ],
            "chapters": [{"chapter_no": i, "volume_no": 1 if i <= 10 else 2, "title": f"第{i}章测试"} for i in range(1, 21)],
        },
    ).json()
    bid = bk["book"]["id"]
    fs1_id = bk["foreshadows"][0]["id"]
    fs2_id = bk["foreshadows"][1]["id"]
    ch_by_no = {c["chapter_no"]: c for c in bk["chapters"]}

    # 1. #5 ECG stats: 8+ consecutive non-negative chapters triggers flat reminder; < min_emotion triggers warning
    sample_chs = [{"chapter_no": i, "content": "测试正文" * 20, "word_count": 80, "emotion_score": 2} for i in range(1, 10)]
    p_flat = analyze_pacing_and_foreshadows(sample_chs, [], target_chapter_no=10, min_emotion=-2)
    assert p_flat["ecg_stats"]["consecutive_no_negative"] == 9
    assert any("节奏偏平提醒" in a for a in p_flat["pacing_alerts"])

    sample_dark = [{"chapter_no": i, "content": "测试正文" * 20, "word_count": 80, "emotion_score": -3} for i in range(1, 5)]
    p_dark = analyze_pacing_and_foreshadows(sample_dark, [], target_chapter_no=5, min_emotion=-2)
    assert any("压抑过长警告" in a for a in p_dark["pacing_alerts"])
    assert any("低于情绪深谷底线警告" in a for a in p_dark["pacing_alerts"])

    # 2. #8 Foreshadow upcoming (<=5 ch) & dormant (>=15 ch) in writing-pack + resolve by integer ID!
    pack20 = client.get(f"/api/agent/writing-pack/{ch_by_no[20]['id']}", headers=writer_h).json()
    assert any(u["id"] == fs1_id and u["chapters_left"] == 2 for u in pack20["upcoming_foreshadows"])
    assert any(d["id"] == fs2_id and d["dormant_chapters"] >= 15 for d in pack20["dormant_foreshadows"])

    clean_block = (
        "暮色漫上屋檐，院中石桌上的粗陶壶冒着淡淡白气。\n\n"
        "陆九拎起铜壶给青瓷碗续了半盏温茶，目光落在远处山门。\n\n"
        "台阶下走来两名背剑弟子，脚底石板踩出清晰的沙沙声。\n\n"
        "“师尊，山下那位掌柜送来一只漆盒，说务必亲手交给你。”小徒弟递过木盒。\n\n"
    )
    prose20 = (clean_block * 20) + "漆盒打开的刹那，半枚生锈铁牌竟自行浮空震颤！"
    sub20 = client.post(
        f"/api/agent/submit-chapter/{ch_by_no[20]['id']}",
        headers=writer_h,
        json={
            "content": prose20,
            "progressed_foreshadows": [{"foreshadow_id": fs2_id, "note": "盒中铁牌提及断剑"}],
            "resolved_foreshadows": [fs1_id],
            "status": "ready",
        },
    ).json()
    assert sub20["state_applied"]["fs_progressed"] == 1
    assert sub20["state_applied"]["fs_resolved"] == 1
    fs_after = {f["id"]: f for f in client.get(f"/api/books/{bid}", headers=admin_h).json()["foreshadows"]}
    assert fs_after[fs1_id]["status"] == "resolved"
    assert fs_after[fs1_id]["resolved_chapter"] == 20
    assert fs_after[fs2_id]["last_touched_chapter"] == 20

    # 3. #9 Volume boundary PATCH + volume summary clears compression_alerts cleanly
    vp = client.patch(
        f"/api/agent/books/{bid}/volumes/1",
        headers=writer_h,
        json={"start_chapter": 1, "end_chapter": 8, "title": "起势卷（提前收卷）"},
    )
    assert vp.status_code == 200
    assert vp.json()["item"]["end_chapter"] == 8
    assert vp.json()["item"]["title"] == "起势卷（提前收卷）"

    # Write ch1 (vol 1) & ch11 (vol 2) so vol 1 alert appears, then clear it via volume summary
    db_mod.update_chapter(ch_by_no[1]["id"], {"content": prose20, "status": "ready"})
    db_mod.update_chapter(ch_by_no[11]["id"], {"content": prose20, "status": "ready"})
    alerts_before = client.get(f"/api/books/{bid}", headers=admin_h).json()["compression_alerts"]
    assert any(a["scope"] == "volume" and a["volume_no"] == 1 for a in alerts_before)
    sum_res = client.post(
        f"/api/agent/books/{bid}/summaries",
        headers=writer_h,
        json={"scope": "volume", "volume_no": 1, "start_chapter": 1, "end_chapter": 8, "summary": "第一卷提前收卷：主角智破血影老魔杀局，确立山头地位。"},
    ).json()
    assert not any(a["scope"] == "volume" and a["volume_no"] == 1 for a in sum_res["compression_alerts"])

    # 4. #12 Protagonist hard lock + #14 Dead character anti-zombie lock!
    chars0 = {c["name"]: c for c in client.get(f"/api/books/{bid}", headers=admin_h).json()["characters"]}
    assert chars0["陆九"]["affinity"] == -1 and chars0["陆九"]["is_protagonist"] is True
    dead_id = chars0["血影老魔"]["id"]
    # Try to revive dead villain WITHOUT allow_revive -> blocked!
    z1 = client.patch(
        f"/api/characters/{dead_id}",
        headers=admin_h,
        json={"status": "active", "realm_or_level": "大乘期"},
    ).json()["item"]
    assert z1["status"] == "dead"
    assert z1["realm_or_level"] == "元婴后期"
    # Explicit allow_revive=True unlocks it when author truly intends resurrection
    z2 = client.patch(
        f"/api/characters/{dead_id}",
        headers=admin_h,
        json={"status": "active", "realm_or_level": "残魂重塑", "allow_revive": True},
    ).json()["item"]
    assert z2["status"] == "active"
    assert z2["realm_or_level"] == "残魂重塑"

    # 5. #16 Clean whole-book TXT & per-volume ZIP export strips any <!-- META --> headers
    db_mod.update_chapter(ch_by_no[1]["id"], {"content": '<!-- META {"chapter_no": 1} -->\n\n纯净正文首段。'})
    txt_resp = client.get(f"/api/books/{bid}/export/txt", headers=admin_h)
    assert txt_resp.status_code == 200
    assert "<!-- META" not in txt_resp.text
    assert "纯净正文首段。" in txt_resp.text

    vzip_resp = client.get(f"/api/books/{bid}/export/volumes-zip", headers=admin_h)
    assert vzip_resp.status_code == 200
    with _zipfile.ZipFile(_io.BytesIO(vzip_resp.content)) as zf:
        names = zf.namelist()
        assert len(names) == 2
        assert any("第01卷" in n for n in names)
        assert any("第02卷" in n for n in names)
        v1_txt = zf.read(next(n for n in names if "第01卷" in n)).decode("utf-8")
        assert "<!-- META" not in v1_txt and "纯净正文首段。" in v1_txt


def test_global_rules_one_click_reset_and_nonblocking_style_radar(client: TestClient):
    from app.config import DEFAULT_GLOBAL_WRITING_RULES
    from app.writer import evaluate_chapter_quality

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}

    # 1. Default state reports is_custom_global_rules=False
    s0 = client.get("/api/skills", headers=admin_h).json()
    assert s0["is_custom_global_rules"] is False
    assert "镜头画面感" in s0["global_writing_rules"]
    assert "重量级核心人物" in s0["global_writing_rules"]

    # 2. Customizing global rules sets is_custom_global_rules=True
    put_res = client.put(
        "/api/skills/global-rules",
        headers=admin_h,
        json={"global_writing_rules": "旧版自定义底规：仅测试。"},
    )
    assert put_res.status_code == 200
    assert put_res.json()["is_custom_global_rules"] is True
    assert put_res.json()["global_writing_rules"] == "旧版自定义底规：仅测试。"

    # 3. One-click reset deletes custom override & restores latest official default
    rst = client.post("/api/skills/reset-global-rules", headers=admin_h)
    assert rst.status_code == 200
    assert rst.json()["is_custom_global_rules"] is False
    assert rst.json()["global_writing_rules"] == DEFAULT_GLOBAL_WRITING_RULES.strip()
    s1 = client.get("/api/skills", headers=admin_h).json()
    assert s1["is_custom_global_rules"] is False

    # 4. Non-blocking living-prose style_radar triggers soft tips with ZERO score deduction
    lead_chars = ["林", "陈", "苏", "周", "叶", "赵", "门", "风", "雨", "刀", "灯", "茶", "墙", "瓦", "云", "山"]
    paras = []
    for i in range(50):
        lc = lead_chars[i % len(lead_chars)]
        paras.append(f"{lc}姓掌柜把算盘拨得噼啪响，第{i + 1}笔货款清清楚楚写在账本上，窗外雨点砸在青石阶上溅起水花。")
    # Inject 4 macro-hyperbole words + 2 group-packaging phrases + 3 false-contrast patterns
    # + coined meme tag & corp jargon while all 50 paragraphs stay uniform mid-length (all 6 soft radar channels)
    paras[0] += "剑气万丈冲天，轰然震落瓦片，骤然刮起千里寒风。"
    paras[1] += "众人齐齐抬头，几名弟子异口同声喊出声来。"
    paras[2] += "这不是查账，而是敲打；这不仅仅是一本旧账，更是一道催命符；与其说是核对，不如说是试探。"
    paras[3] += "她摆出一副发疯文学架势，还非要讲什么底层逻辑和赋能抓手。"
    paras[-1] += "「你真以为这本假账能瞒得过今夜的查验？」"
    content = "\n\n".join(paras)

    qr = evaluate_chapter_quality(
        chapter={"chapter_no": 1, "title": "旧账新算", "content": content},
        book={"mode": "serial", "target_words_per_chapter": 2300},
    )
    assert qr["level"] == "green"
    assert qr["score"] == 100
    assert qr["issues"] == []
    assert len(qr["style_radar"]) == 6
    assert any("宏观夸张词" in t for t in qr["style_radar"])
    assert any("多人群体打包" in t for t in qr["style_radar"])
    assert any("生造网络标签词" in t for t in qr["style_radar"])
    assert any("大厂黑话/论文腔" in t for t in qr["style_radar"])
    assert any("翻译腔/假对比" in t for t in qr["style_radar"])
    assert any("AI节拍器" in t for t in qr["style_radar"])

    # Real academic/campus literature terms MUST NOT false-positive on the exact meme-cliche blacklist;
    # adding snappy short beat paragraphs eliminates the AI metronome warning too
    varied_paras = list(paras)
    varied_paras[3] = "林晚晚是汉语言文学大三学生，选修了现当代文学与外国文学，晚上还去文学社值班。"
    for idx in (4, 10, 16, 22, 28):
        varied_paras[idx] = "门锁咔哒响了一声。"
    qr_varied = evaluate_chapter_quality(
        chapter={"chapter_no": 1, "title": "旧账新算", "content": "\n\n".join(varied_paras)},
        book={"mode": "serial", "target_words_per_chapter": 2300},
    )
    assert qr_varied["level"] == "green"
    assert qr_varied["score"] == 100
    assert not any("生造网络标签词" in t for t in qr_varied["style_radar"])
    assert not any("大厂黑话/论文腔" in t for t in qr_varied["style_radar"])
    assert not any("AI节拍器" in t for t in qr_varied["style_radar"])

    # 5. lint-rules endpoint exposes all authoritative style radar word lists & contrast patterns
    lr = client.get("/api/agent/lint-rules", headers=admin_h).json()
    assert "万丈" in lr["style_radar_hyperbole_words"]
    assert "齐齐" in lr["style_radar_group_words"]
    assert len(lr["style_radar_contrast_patterns"]) >= 3
    assert "发疯文学" in lr["style_radar_meme_cliche_words"]
    assert "神经毒舌" in lr["style_radar_meme_cliche_words"]
    assert "底层逻辑" in lr["style_radar_corp_jargon_words"]

    # 6. Lean writing-pack mode (include_prompts=false) strips duplicate system_prompt/user_prompt while exposing book_skill_rules
    bk_res = client.post(
        "/api/agent/books",
        headers=admin_h,
        json={
            "title": "瘦身测试书",
            "genre": "校园二次元",
            "skill_preset_id": "fanqie_campus_harem",
            "combat_mode": "non_combat",
            "chapters": [{"chapter_no": 1, "title": "测试开篇", "outline": "图书馆初遇"}],
        },
    ).json()
    ch1_id = bk_res["chapters"][0]["id"]
    lean_pack = client.get(f"/api/agent/writing-pack/{ch1_id}?include_prompts=false", headers=admin_h).json()
    assert "system_prompt" not in lean_pack
    assert "user_prompt" not in lean_pack
    assert lean_pack["book_skill_rules"]
    assert "轨 B：无打斗轨道" in lean_pack["book_skill_rules"]
    assert "global_rules" in lean_pack and lean_pack["memory_context"]
    full_pack = client.get(f"/api/agent/writing-pack/{ch1_id}", headers=admin_h).json()
    assert "system_prompt" in full_pack and "user_prompt" in full_pack


def test_legacy_volume_title_backfill_and_word_bounds_single_source_of_truth(client: TestClient):
    import io as _io
    import zipfile as _zipfile
    from app import db as db_mod

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_sync_bounds_key"})
    writer_h = {"Authorization": "Bearer fnw_sync_bounds_key"}

    # 1. Create book with custom min_words_per_chapter=2200 while target=2300
    created = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "《老书卷纲兜底与字数同源测试》",
            "mode": "serial",
            "genre": "玄幻修仙",
            "target_words_per_chapter": 2300,
            "min_words_per_chapter": 2200,
            "max_words_per_chapter": 2500,
            "volumes": [
                {"volume_no": 1, "title": "第一卷 我教徒弟劈柴（第1~10章）"},
                {"volume_no": 2, "title": "第二卷 公费旅游（第11~28章）"},
            ],
            "chapters": [
                {"chapter_no": 1, "volume_no": 1, "title": "起手第一章", "outline": "开局"},
                {"chapter_no": 15, "volume_no": 1, "title": "第十五章已到第二卷", "outline": "进二卷但误标1"},
            ],
        },
    ).json()
    bid = created["book"]["id"]

    # Simulate legacy DB rows having start_chapter=0, end_chapter=0 and rerun init_db migration
    with db_mod.get_conn() as conn:
        conn.execute("UPDATE volumes SET start_chapter = 0, end_chapter = 0 WHERE book_id = ?", (bid,))
    db_mod.init_db()
    vols = {v["volume_no"]: v for v in client.get(f"/api/books/{bid}", headers=admin_h).json()["volumes"]}
    assert (vols[1]["start_chapter"], vols[1]["end_chapter"]) == (1, 10)
    assert (vols[2]["start_chapter"], vols[2]["end_chapter"]) == (11, 28)

    # Write content to ch1 & ch15 (both stored with DB volume_no=1) and confirm volumes-zip splits into 2 volumes!
    ch_by_no = {c["chapter_no"]: c for c in created["chapters"]}
    db_mod.update_chapter(ch_by_no[1]["id"], {"content": "第一章正文。" * 450, "status": "ready"})
    db_mod.update_chapter(ch_by_no[15]["id"], {"content": "第十五章正文。" * 450, "status": "ready"})
    zresp = client.get(f"/api/books/{bid}/export/volumes-zip", headers=admin_h)
    assert zresp.status_code == 200
    with _zipfile.ZipFile(_io.BytesIO(zresp.content)) as zf:
        names = sorted(zf.namelist())
        assert len(names) == 2
        assert any("第01卷" in n for n in names) and any("第02卷" in n for n in names)
        assert "第十五章正文" in zf.read(next(n for n in names if "第02卷" in n)).decode("utf-8")

    # 2. Verify lint-rules, writing-pack, and submit-chapter agree on min=2200!
    lr = client.get(f"/api/agent/lint-rules?book_id={bid}", headers=writer_h).json()
    assert lr["word_bounds"] == {"min": 2200, "max": 2500, "target": 2300, "climax_bonus": 150}
    wp = client.get(f"/api/agent/writing-pack/{ch_by_no[1]['id']}", headers=writer_h).json()
    assert wp["word_bounds"] == {"min": 2200, "max": 2500, "target": 2300, "climax_bonus": 150}
    short_2150 = ("阿" * 43 + "。\n\n") * 50  # 2200 chars including punctuation? Wait check length < 2200 and >= 2100
    short_text = ("林姓掌柜在帐房翻了二十遍旧账本，手指点着第三页缺角处。\n\n" * 80)
    # Trim cleanly to ~2150 non-whitespace chars
    compact = "".join(short_text.split())
    assert len(compact) > 2150
    sample_2140 = "\n\n".join(
        f"{'林陈苏周'[i % 4]}姓掌柜翻着第{i + 1}页账本，算盘珠子噼啪响着记下这笔实数，夜雨打在瓦楞上。"
        for i in range(52)
    ) + "\n\n「这账你认还是不认？」"
    sub = client.post(
        f"/api/agent/submit-chapter/{ch_by_no[1]['id']}",
        headers=writer_h,
        json={"title": "起手第一章", "content": sample_2140, "dry_run": True},
    ).json()
    assert sub["quality_report"]["word_bounds"]["min"] == 2200
    assert any("2200" in iss for iss in sub["quality_report"]["issues"])


def test_studio_ai_meme_library_ui_and_legacy_cleanup(client: TestClient, monkeypatch):
    from app import main

    html = client.get("/").text
    assert "📚AI梗库" in html
    assert "🔄 清空重学" in html
    assert "clearStudioMemeNote" in html
    assert "saveStudioMemeNote" in html
    assert "cfgMemeCuratedOnly" not in html
    assert "bmCooldown" not in html
    assert "addPlannedMemeTerms" not in html

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    monkeypatch.setattr(
        main,
        "fetch_pinned_memes_for_agent",
        lambda **kwargs: {
            "ok": True,
            "source": "meme-kb",
            "pinned_only": True,
            "total": 1,
            "items": [{"id": 2379, "term": "灭建国", "study_note": "姓氏+建国造名调侃"}],
        },
    )
    cleared_calls = []
    monkeypatch.setattr(
        main,
        "update_meme_study_note_via_bridge",
        lambda meme_id, study_note: cleared_calls.append((meme_id, study_note)) or {"ok": True, "item": {"id": meme_id, "study_note": study_note}},
    )
    # Also verify main route handler delegates cleanly for Admin token with limit=200
    r_list = client.get("/api/agent/memes?pinned_only=true&limit=200", headers=admin_h)
    assert r_list.status_code == 200 and r_list.json()["items"][0]["id"] == 2379
    r_clr = client.patch("/api/agent/memes/2379/study-note", headers=admin_h, json={"study_note": ""})
    assert r_clr.status_code == 200
    assert len(cleared_calls) == 1 and cleared_calls[0] == (2379, "")


def test_publisher_v34_overview_calibrated_queue_idempotent_and_batch_publish(client: TestClient):
    from app import db as db_mod

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put(
        "/api/settings",
        headers=admin_h,
        json={"writer_api_key": "fnw_pub34_w", "publisher_api_key": "fnp_pub34_p"},
    )
    writer_h = {"Authorization": "Bearer fnw_pub34_w"}
    pub_h = {"Authorization": "Bearer fnp_pub34_p"}

    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "发布接口v34测试书",
            "genre": "都市脑洞",
            "signing_target_words": 10000,
            "blurb": "高转化测试简介",
            "tags": ["都市", "智斗"],
            "volumes": [
                {"volume_no": 1, "title": "第一卷 起势（第1~5章）"},
                {"volume_no": 2, "title": "第二卷 爆发（第6~15章）"},
            ],
            "chapters": [
                {"chapter_no": 1, "volume_no": 1, "title": "第一章", "outline": "开局"},
                {"chapter_no": 8, "volume_no": 1, "title": "第八章误标卷1", "outline": "二卷内容"},
                {"chapter_no": 9, "volume_no": 1, "title": "第九章已锁修稿", "outline": "修稿中"},
                {"chapter_no": 10, "volume_no": 2, "title": "第十章空大纲", "outline": "未写正文"},
            ],
        },
    ).json()
    bid = bk["book"]["id"]
    ch_map = {c["chapter_no"]: c for c in bk["chapters"]}

    # Simulate ch1 & ch8 with stray META header in content and legacy volume_no=1 on ch8; ch9 ready+locked
    db_mod.update_chapter(ch_map[1]["id"], {"content": "第一章纯净正文。" * 350, "status": "ready"})
    db_mod.update_chapter(ch_map[8]["id"], {"content": '<!-- META {"chapter_no": 8} -->\n\n' + ("第八章纯净正文。" * 350), "status": "ready"})
    db_mod.update_chapter(ch_map[9]["id"], {"content": "第九章正被锁定修稿。" * 200, "status": "ready", "locked_for_edit": True})

    # 1. Writer key CANNOT call publisher endpoints (401 Unauthorized)
    assert client.get("/api/publisher/overview", headers=writer_h).status_code == 401
    assert client.post(
        f"/api/publisher/books/{bid}/mark-published-batch",
        headers=writer_h,
        json={"chapter_nos": [1]},
    ).status_code == 401

    # 2. Publisher overview returns signing readiness + calibrated volumes + stats
    ov = client.get("/api/publisher/overview", headers=pub_h)
    assert ov.status_code == 200
    ov_book = next(x for x in ov.json()["items"] if x["id"] == bid)
    assert ov_book["chapters_ready"] == 3
    assert ov_book["chapters_published"] == 0
    assert ov_book["blurb"] == "高转化测试简介"
    assert ov_book["tags"] == ["都市", "智斗"]
    assert ov_book["volumes"][1]["start_chapter"] == 6 and ov_book["volumes"][1]["end_chapter"] == 15

    # 3. Queue skips locked ch9, calibrates ch8 to volume 2, strips stray META, exposes book metadata
    q = client.get(f"/api/chapters/queue?status=ready&book_id={bid}&limit=10", headers=pub_h)
    assert q.status_code == 200
    items = q.json()["items"]
    assert [it["chapter_no"] for it in items] == [1, 8]
    assert items[0]["book_blurb"] == "高转化测试简介"
    assert items[0]["book_tags"] == ["都市", "智斗"]
    assert items[1]["volume_no"] == 2
    assert "第二卷 爆发" in items[1]["volume_title"]
    assert "<!-- META" not in items[1]["content"]

    # 4. Empty outline ch10 rejected by mark-published; valid ch1 idempotent on repeated call
    empty_res = client.post(
        f"/api/chapters/{ch_map[10]['id']}/mark-published",
        headers=pub_h,
        json={"published_url": "x"},
    )
    assert empty_res.status_code == 400
    m1 = client.post(
        f"/api/chapters/{ch_map[1]['id']}/mark-published",
        headers=pub_h,
        json={"published_url": "https://fanqie.test/ch1"},
    )
    assert m1.status_code == 200 and m1.json()["already_published"] is False
    pub_at_1 = m1.json()["item"]["published_at"]
    m1_dup = client.post(
        f"/api/chapters/{ch_map[1]['id']}/mark-published",
        headers=pub_h,
        json={"published_url": "https://fanqie.test/ch1"},
    )
    assert m1_dup.status_code == 200 and m1_dup.json()["already_published"] is True
    assert m1_dup.json()["item"]["published_at"] == pub_at_1

    # 5. Batch mark-published updates ch8, idempotently skips ch1, and reports empty ch10
    batch = client.post(
        f"/api/publisher/books/{bid}/mark-published-batch",
        headers=pub_h,
        json={"chapter_nos": [1, 8, 10], "published_url": "https://fanqie.test/batch"},
    )
    assert batch.status_code == 200
    bd = batch.json()
    assert bd["updated_count"] == 1 and bd["updated_ids"] == [ch_map[8]["id"]]
    assert bd["already_published_count"] == 1
    assert bd["skipped_empty_chapter_nos"] == [10]

    ov2 = next(x for x in client.get("/api/publisher/overview", headers=pub_h).json()["items"] if x["id"] == bid)
    assert ov2["chapters_published"] == 2


def test_skill_primary_addon_split_and_custom_word_counts(client: TestClient):
    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}

    # 1. Verify 13 built-in Skills are cleanly split into 2 universal (通用 Skill) + 11 addon (附加 Skill)
    all_sk = client.get("/api/skills", headers=admin_h).json()
    assert all_sk["primary_count"] == 2
    assert all_sk["addon_count"] == 11
    primary_ids = {s["id"] for s in all_sk["items"] if s["category"] == "primary"}
    assert primary_ids == {"fanqie_brainhole", "fanqie_female_gossip"}

    # Category filter endpoint works cleanly
    only_primary = client.get("/api/skills?category=primary", headers=admin_h).json()
    only_addon = client.get("/api/skills?category=addon", headers=admin_h).json()
    assert len(only_primary["items"]) == 2
    assert len(only_addon["items"]) == 11
    assert all(x["category"] == "primary" for x in only_primary["items"])
    assert all(x["category"] == "addon" for x in only_addon["items"])

    # Saving custom addon Skill persists category="addon"
    sv = client.put(
        "/api/skills",
        headers=admin_h,
        json={
            "id": "custom_addon_test",
            "name": "✨ 测试自定义附加包",
            "category": "addon",
            "desc": "测试附加风味",
            "rules_markdown": "【测试附加】融梗服从 meme_density。",
        },
    )
    assert sv.status_code == 200
    assert sv.json()["item"]["category"] == "addon"
    assert client.delete("/api/skills/custom_addon_test", headers=admin_h).status_code == 200

    # 2. Custom chapter word counts (500~10000) & custom total book target (10k~5M, e.g. 50万 / 200万)
    bk = client.post(
        "/api/books",
        headers=admin_h,
        json={
            "title": "自定义字数长篇",
            "genre": "校园二次元",
            "skill_preset_id": "fanqie_campus_harem",
            "extra_skill_ids": ["fanqie_harem_tease"],
            "target_words_per_chapter": 3200,
            "min_words_per_chapter": 2800,
            "max_words_per_chapter": 3600,
            "signing_target_words": 500000,
        },
    )
    assert bk.status_code == 200
    b_item = bk.json()["item"]
    assert b_item["target_words_per_chapter"] == 3200
    assert b_item["min_words_per_chapter"] == 2800
    assert b_item["max_words_per_chapter"] == 3600
    assert b_item["signing_target_words"] == 500000

    # lint-rules reflects exact custom chapter bounds
    lr = client.get(f"/api/agent/lint-rules?book_id={b_item['id']}", headers=admin_h).json()
    assert lr["word_bounds"] == {"min": 2800, "max": 3600, "target": 3200, "climax_bonus": 150}

    # Updating to short custom chapter target (1200 with auto min/max) & 2M total words works smoothly
    upd = client.patch(
        f"/api/books/{b_item['id']}",
        headers=admin_h,
        json={
            "target_words_per_chapter": 1200,
            "min_words_per_chapter": 0,
            "max_words_per_chapter": 0,
            "signing_target_words": 2000000,
        },
    )
    assert upd.status_code == 200
    assert upd.json()["item"]["signing_target_words"] == 2000000
    lr2 = client.get(f"/api/agent/lint-rules?book_id={b_item['id']}", headers=admin_h).json()
    assert lr2["word_bounds"] == {"min": 1000, "max": 1350, "target": 1200, "climax_bonus": 150}

    # 3. Female-lead protagonist exact-lock check:
    #    - Protagonist (role="主角" or explicit is_protagonist=True) stays locked at affinity=-1
    #    - Female-lead love interest (role="男主" / "男主/腹黑校草") & relatives (role="男主好友" / "主角死党") MUST keep affinity!
    fbk = client.post(
        "/api/books",
        headers=admin_h,
        json={"title": "女频校园甜宠测试", "genre": "现言甜宠", "skill_preset_id": "fanqie_female_gossip", "combat_mode": "non_combat"},
    ).json()["item"]
    fl_protag = client.post(
        f"/api/books/{fbk['id']}/characters",
        headers=admin_h,
        json={"name": "许知夏", "role": "主角/女主", "is_protagonist": True, "affinity": 95},
    ).json()["item"]
    assert fl_protag["is_protagonist"] is True
    assert fl_protag["affinity"] == -1
    assert fl_protag["affinity_stage"] == ""

    fl_ml = client.post(
        f"/api/books/{fbk['id']}/characters",
        headers=admin_h,
        json={"name": "周屿白", "role": "男主/腹黑学神", "affinity": 52, "affinity_stage": "暧昧升温"},
    ).json()["item"]
    assert fl_ml["is_protagonist"] is False
    assert fl_ml["affinity"] == 52
    assert fl_ml["affinity_type"] == "romance"
    assert fl_ml["affinity_stage"] == "暧昧升温"

    fl_ml_friend = client.post(
        f"/api/books/{fbk['id']}/characters",
        headers=admin_h,
        json={"name": "江澈", "role": "男主好友", "affinity": 35, "affinity_type": "bond"},
    ).json()["item"]
    assert fl_ml_friend["is_protagonist"] is False
    assert fl_ml_friend["affinity"] == 35
    assert fl_ml_friend["affinity_type"] == "bond"

    fl_protag_bestie = client.post(
        f"/api/books/{fbk['id']}/characters",
        headers=admin_h,
        json={"name": "林妙妙", "role": "主角闺蜜", "affinity": 78, "affinity_type": "bond"},
    ).json()["item"]
    assert fl_protag_bestie["is_protagonist"] is False
    assert fl_protag_bestie["affinity"] == 78

    # Ensure memory context also renders female-lead ML's romance affinity bar (not skipped by fuzzy "男主" filter)
    from app.writer import build_memory_context_v3
    mem_txt, _ = build_memory_context_v3(
        book=fbk,
        chapters=[],
        characters=[fl_protag, fl_ml, fl_ml_friend, fl_protag_bestie],
        foreshadows=[],
        target_chapter_no=1,
    )
    assert "💘亲密度:52/100" in mem_txt
    assert "🤝羁绊忠诚:35/100" in mem_txt
    assert "🤝羁绊忠诚:78/100" in mem_txt


def test_v36_upgrades_17_to_22(client: TestClient, monkeypatch):
    from app import meme_bridge
    from app.db import detect_missing_compressions, upsert_chapter, upsert_volume
    from app.writer import evaluate_chapter_quality

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_v36_key"})
    writer_h = {"Authorization": "Bearer fnw_v36_key"}

    def _clean_prose(word_target: int, extra_head=None) -> str:
        leads = ["周", "林", "陈", "许", "风", "雨", "灯", "门", "桌", "窗", "书", "茶", "伞", "猫", "钟", "铃"]
        paras = list(extra_head or [])
        i = 0
        while len("".join("".join(paras).split())) < word_target - 30:
            lc = leads[i % len(leads)]
            paras.append(f"{lc}边排练室木门半掩，第{i + 1}排谱架上夹着刚打印的词曲页，走廊暖风带着梧桐叶味吹过。")
            i += 1
        paras.append("「下周一决赛名单，你真打算把压轴曲换掉？」")
        return "\n\n".join(paras)

    # Create a non-combat campus book with climax_max_words_bonus=150
    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "傲娇校园v36实测",
            "genre": "校园二次元",
            "skill_preset_id": "fanqie_female_gossip",
            "extra_skill_ids": ["fanqie_absurd_comedy"],
            "combat_mode": "non_combat",
            "target_words_per_chapter": 2300,
            "climax_max_words_bonus": 150,
            "characters": [
                {"name": "沈清梨", "role": "主角/女主", "is_protagonist": True},
                {"name": "裴知行", "role": "男主/腹黑校草", "affinity": 40, "affinity_type": "romance"},
                {"name": "程小宝", "role": "女主", "tier": "core"},
                {"name": "许清婉", "role": "反派", "affinity": -1, "affinity_type": "rivalry"},
            ],
        },
    ).json()["book"]
    bid = bk["id"]
    assert bk["climax_max_words_bonus"] == 150

    # --- #17: Coverage-based compression_alerts (>=80% per 10-ch window) + PATCH summary ---
    upsert_volume(bid, {"volume_no": 1, "title": "第一卷（第1~35章）", "start_chapter": 1, "end_chapter": 35, "status": "completed"})
    upsert_volume(bid, {"volume_no": 2, "title": "第二卷（第36~70章）", "start_chapter": 36, "end_chapter": 70, "status": "active"})
    for n in range(1, 56):
        upsert_chapter(
            bid,
            {
                "volume_no": 1 if n <= 35 else 2,
                "volume_title": "第一卷" if n <= 35 else "第二卷",
                "chapter_no": n,
                "title": f"第{n}章日常小记",
                "content": "校园排练室灯光微暖，众人认真核对曲目清单。",
                "status": "ready",
            },
        )
    s1 = client.post(
        f"/api/agent/books/{bid}/summaries",
        headers=writer_h,
        json={"scope": "arc", "volume_no": 1, "start_chapter": 1, "end_chapter": 35, "summary": "第一卷校园破冰全纪要"},
    ).json()["item"]
    client.post(
        f"/api/agent/books/{bid}/summaries",
        headers=writer_h,
        json={"scope": "arc", "volume_no": 2, "start_chapter": 36, "end_chapter": 45, "summary": "第36~45章社团备赛"},
    )
    client.post(
        f"/api/agent/books/{bid}/summaries",
        headers=writer_h,
        json={"scope": "arc", "volume_no": 2, "start_chapter": 46, "end_chapter": 55, "summary": "第46~55章寒假回家"},
    )
    # Every 10-ch block (1~10..41~50) has 100% coverage across 1~35 + 36~45 + 46~55 -> ZERO false Arc alerts!
    alerts_before = detect_missing_compressions(bid)
    assert not any(a["scope"] == "arc" for a in alerts_before)
    assert any(a["scope"] == "volume" and a["volume_no"] == 1 for a in alerts_before)

    # Promote summary s1 (1~35) from arc -> volume via new PATCH /summaries/{id} -> ALL alerts cleared!
    p_sum = client.patch(
        f"/api/agent/books/{bid}/summaries/{s1['id']}",
        headers=writer_h,
        json={"scope": "volume", "volume_no": 1},
    )
    assert p_sum.status_code == 200
    assert p_sum.json()["item"]["scope"] == "volume"
    assert p_sum.json()["compression_alerts"] == []

    # --- #21: Trailing title sliding window uses live submitted title (zero 4-chapter lag) + recent_titles in lint-rules ---
    # Write 4 consecutive >8-char titles on Ch56..59, then submit Ch60 with a 5-char short title -> ZERO long-title warning!
    long_titles = [
        "跨年烟花下的离谱表白大事件",
        "寒假返校前夕的神秘快递风波",
        "建模大赛报名表的惊天乌龙事件",
        "图书馆三楼角落的意外碰撞插曲",
    ]
    for offset, lt in enumerate(long_titles):
        upsert_chapter(bid, {"volume_no": 2, "volume_title": "第二卷", "chapter_no": 56 + offset, "title": lt, "content": _clean_prose(2250), "status": "ready"})
    ch60 = upsert_chapter(bid, {"volume_no": 2, "volume_title": "第二卷", "chapter_no": 60, "title": "旧的超级无敌长的占位细纲标题啊", "content": "", "status": "outline"})

    lr_v36 = client.get(f"/api/agent/lint-rules?book_id={bid}", headers=writer_h).json()
    assert len(lr_v36["recent_titles"]) == 9
    assert lr_v36["recent_titles"][-1]["title"] == long_titles[-1]
    assert "【" in lr_v36["skip_lead_chars"]
    assert lr_v36["climax_max_words_bonus"] == 150

    # --- #18 + #19 (symbol leads) + #21 + #22 (rivalry no None->0 noise) via live submit-chapter ---
    sym_head = [
        "【叮——系统提示：检测到宿主体温升高】",
        "【任务要求：十分钟内递出一杯热可可】",
        "【任务奖励：声乐技巧经验+10】",
        "【物理系-周教授】：明早八点实验报告别忘交。",
        "[社团群-程小宝]：晚上火锅谁带蘸料？",
    ]
    ch60_body = _clean_prose(2260, extra_head=sym_head)
    idem_h = {**writer_h, "Idempotency-Key": "v36_idem_ch60_fixed_hash"}
    sub_payload = {
        "title": "河畔烟花夜",  # 5 chars -> immediately breaks the 4-chapter long-title streak!
        "content": ch60_body,
        "status": "ready",
        "emotion_score": 2,
        "character_updates": [
            {"name": "裴知行", "affinity_delta": 5, "stats_patch": {"favor_tokens": 1}},
            {"name": "许清婉", "location": "校门外咖啡馆", "affinity_type": "rivalry", "affinity": 0},
        ],
    }
    sub1 = client.post(f"/api/agent/submit-chapter/{ch60['id']}", headers=idem_h, json=sub_payload)
    assert sub1.status_code == 200
    d1 = sub1.json()
    assert d1["quality_report"]["level"] == "green"
    assert d1["quality_report"]["monotone_runs"] == []
    assert d1["title_pattern_warnings"] == []
    assert not any(sd.get("character") == "许清婉" for sd in d1["stats_diff"])

    # Exact replay with same Idempotency-Key -> idempotent_replay=True,裴知行 affinity incremented ONCE (40 -> 45, NOT 50!)
    sub2 = client.post(f"/api/agent/submit-chapter/{ch60['id']}", headers=idem_h, json=sub_payload)
    assert sub2.status_code == 200
    assert sub2.json().get("idempotent_replay") is True
    chars_now = {c["name"]: c for c in client.get(f"/api/books/{bid}", headers=admin_h).json()["characters"]}
    assert chars_now["裴知行"]["affinity"] == 45
    assert chars_now["许清婉"]["affinity"] == -1

    # --- #22: PATCH /api/characters/{id} fixes role/location/notes/abilities under writer_h ---
    cxb_id = chars_now["程小宝"]["id"]
    fix_cxb = client.patch(
        f"/api/characters/{cxb_id}",
        headers=writer_h,
        json={"role": "核心男配（男主呆萌室友）", "location": "男生宿舍302", "abilities": "烤串达人", "notes": "头号气氛担当"},
    )
    assert fix_cxb.status_code == 200
    assert fix_cxb.json()["item"]["role"] == "核心男配（男主呆萌室友）"
    assert fix_cxb.json()["item"]["items_or_abilities"] == "烤串达人"

    # --- #19: Climax chapter elastic word ceiling (+150 -> 2600) capped at <2 uses per trailing 5 chapters ---
    climax_prose = _clean_prose(2550)
    ch61 = upsert_chapter(bid, {"volume_no": 2, "volume_title": "第二卷", "chapter_no": 61, "title": "帐篷官宣", "content": "", "status": "outline"})
    r61 = client.post(
        f"/api/agent/submit-chapter/{ch61['id']}",
        headers=writer_h,
        json={"title": "帐篷官宣", "content": climax_prose, "status": "ready", "is_climax": True, "emotion_score": 4},
    ).json()
    assert r61["quality_report"]["level"] == "green"
    assert r61["quality_report"]["climax_bonus_applied"] is True
    assert r61["quality_report"]["word_bounds"]["max"] == 2600

    ch62 = upsert_chapter(bid, {"volume_no": 2, "volume_title": "第二卷", "chapter_no": 62, "title": "山顶日出", "content": "", "status": "outline"})
    r62 = client.post(
        f"/api/agent/submit-chapter/{ch62['id']}",
        headers=writer_h,
        json={"title": "山顶日出", "content": climax_prose, "status": "ready", "is_climax": True, "emotion_score": 4},
    ).json()
    assert r62["quality_report"]["level"] == "green"

    # 3rd climax within trailing 5 chapters -> elastic bonus automatically disabled -> exceeds 2450 -> yellow!
    ch63 = upsert_chapter(bid, {"volume_no": 2, "volume_title": "第二卷", "chapter_no": 63, "title": "表白墙爆了", "content": "", "status": "outline"})
    r63 = client.post(
        f"/api/agent/submit-chapter/{ch63['id']}",
        headers=writer_h,
        json={"title": "表白墙爆了", "content": climax_prose, "status": "ready", "is_climax": True, "emotion_score": 4},
    ).json()
    assert r63["quality_report"]["climax_bonus_applied"] is False
    assert r63["quality_report"]["level"] == "yellow"
    assert r63["downgraded_to_draft"] is True

    # --- #20: Book-aware Tier 1/2/3 pinned memes sorting + regex/flexible declared meme check ---
    class _FakeResp:
        status_code = 200
        def json(self):
            return {
                "items": [
                    {"id": 1, "term": "低俗黑话梗", "genre_tags": ["全题材通用"], "tone_flag": "caution", "heat_score": 99, "is_pinned": True},
                    {"id": 2, "term": "炼丹炸炉", "genre_tags": ["修仙玄幻"], "tone_flag": "clean", "heat_score": 98, "is_pinned": True},
                    {"id": 3, "term": "职场甩锅", "genre_tags": ["历史架空"], "tone_flag": "clean", "heat_score": 95, "is_pinned": True},
                    {"id": 4, "term": "灭建国", "genre_tags": ["校园二次元"], "tone_flag": "clean", "heat_score": 90, "is_pinned": True, "match_pattern": r"[\u4e00-\u9fa5]建国", "study_note": "只取姓氏+建国造名句式，严禁死板照搬"},
                ]
            }

    class _FakeClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, *a, **kw): return _FakeResp()

    monkeypatch.setattr(meme_bridge, "get_runtime_meme_kb_config", lambda db_path=None: {"url": "http://fake-meme", "api_key": "k", "curated_only": False})
    monkeypatch.setattr(meme_bridge.httpx, "Client", _FakeClient)

    pm_res = client.get(f"/api/agent/memes?pinned_only=true&book_id={bid}", headers=writer_h).json()
    tiers = [(x["term"], x["relevance_tier"]) for x in pm_res["items"]]
    assert tiers[0] == ("灭建国", 1)
    assert tiers[1] == ("职场甩锅", 2)
    assert {t for t, tier in tiers[2:] if tier == 3} == {"低俗黑话梗", "炼丹炸炉"}

    # Flexible/regex declared meme verification: prose says "周建国" -> declaring "灭建国" passes with ZERO unverified_memes!
    prose_with_zhou = _clean_prose(2250) + "\n\n「周建国，你把谱子拿反了！」"
    qr_meme = evaluate_chapter_quality(
        chapter={"chapter_no": 64, "title": "谱子拿反了", "content": prose_with_zhou, "used_meme_terms": ["灭建国"]},
        book=bk,
        meme_metadata={"灭建国": {"match_pattern": r"[\u4e00-\u9fa5]建国", "study_note": "只取姓氏+建国造名句式"}},
    )
    assert qr_meme["unverified_memes"] == []


def test_v37_anti_inertia_24_to_26(client: TestClient):
    from app.config import DEFAULT_GLOBAL_WRITING_RULES
    from app.db import upsert_chapter

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_v37_key"})
    writer_h = {"Authorization": "Bearer fnw_v37_key"}

    # #24 Backend global_rules includes creative freedom & 100-ch anti-formulaic rules
    assert "置顶梗定位铁律" in DEFAULT_GLOBAL_WRITING_RULES
    assert "used_meme_terms: []" in DEFAULT_GLOBAL_WRITING_RULES
    assert "百章防隐性惯性" in DEFAULT_GLOBAL_WRITING_RULES

    def _clean_body(first_para: str, last_para: str, target_words: int = 2250) -> str:
        leads = list("周林陈许风雨灯门桌窗书茶伞猫钟铃")
        paras = [first_para]
        i = 0
        while len("".join("".join(paras).split())) < target_words - len(last_para):
            paras.append(f"{leads[i % len(leads)]}边教室走廊暖风吹过第{i + 1}扇木窗，黑板报粉笔字在午后光影里清晰可见。")
            i += 1
        paras.append(last_para)
        return "\n\n".join(paras)

    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "百章防惯性测试v37",
            "genre": "校园二次元",
            "skill_preset_id": "fanqie_female_gossip",
            "combat_mode": "non_combat",
            "volumes": [{"volume_no": 1, "title": "第一卷", "start_chapter": 1, "end_chapter": 20}],
            "chapters": [{"chapter_no": n, "volume_no": 1, "title": f"第{n}节日常", "outline": "日常推进"} for n in range(1, 13)],
        },
    ).json()["book"]
    bid = bk["id"]

    # Seed chapters 1..10: 8 of 10 chapters use pinned memes; chapters 8, 9 start with date/weather
    for n in range(1, 11):
        if n == 8:
            first_p = "九月十四日清晨，薄薄一层白雾贴着操场栏杆慢慢散开。"
        elif n == 9:
            first_p = "周二下午，斜照进实验室的阳光把烧杯影子拉得很长。"
        else:
            first_p = f"「第{n}组器材表怎么少了一页？」程知夏把夹板往桌上一拍。"
        upsert_chapter(
            bid,
            {
                "volume_no": 1,
                "chapter_no": n,
                "title": f"测试日常{n}",
                "status": "ready",
                "content": _clean_body(first_p, "「下节课之前，把原件放在我桌上！」"),
                "emotion_score": 2 if n % 3 else -1,
                "used_meme_terms": ["测试梗"] if n <= 8 else [],
            },
        )

    # #26 next-task returns optional_reference_only, meme_policy, recent_openings, and anti-checklist pacing alert (8/10)
    nt = client.get(f"/api/agent/next-task?book_id={bid}&include_prompts=false", headers=writer_h).json()
    assert nt["meme_source"] == "optional_reference_only"
    assert "补盲参考词典" in nt["meme_policy"]
    assert "置顶梗定位铁律" in nt["global_rules"]
    assert "百章防隐性惯性" in nt["global_rules"]
    assert len(nt["recent_openings"]) == 4
    assert any("近10章有 8/10 章使用了置顶梗词表" in a for a in nt["pacing_alerts"])

    # #25 lint-rules exposes recent_openings & new soft radar patterns
    lr = client.get(f"/api/agent/lint-rules?book_id={bid}", headers=writer_h).json()
    assert len(lr["recent_openings"]) == 4
    assert lr["style_radar_opening_weather_pattern"]
    assert lr["style_radar_announcer_ending_pattern"]

    # #25 Submit ch11 with 3rd date/weather opening + announcer ending -> ZERO score deduction, level=green, both soft tips fired!
    ch11_id = nt["chapter"]["id"]
    ch11_body = _clean_body(
        "十月三号，操场北侧的晚风吹动着彩色拉花。",
        "这一夜的蝉鸣里，属于他们崭新的篇章，终于拉开了盛大的序幕！",
    )
    sub11 = client.post(
        f"/api/agent/submit-chapter/{ch11_id}",
        headers=writer_h,
        json={"title": "夜风与拉花", "content": ch11_body, "status": "ready", "emotion_score": 2},
    ).json()
    qr11 = sub11["quality_report"]
    assert qr11["level"] == "green"
    assert qr11["score"] == 100
    assert any("开场同构提醒" in s and "3 章" in s for s in qr11["style_radar"])
    assert any("章尾收口提醒" in s and "崭新的篇章" in s for s in qr11["style_radar"])

    # #25 Submit ch12 breaking opening pattern with dialogue & concrete action ending -> neither soft tip fires!
    nt12 = client.get(f"/api/agent/next-task?book_id={bid}&include_prompts=false", headers=writer_h).json()
    # Now recent 10 (ch2..ch11) has only 7/10 chapters using pinned memes -> anti-checklist alert clears!
    assert not any("使用了置顶梗词表" in a for a in nt12["pacing_alerts"])
    ch12_body = _clean_body(
        "「把这叠报名表先压在保温杯底下！」林舟伸手按住了差点飞走的纸页。",
        "她把半块橘子塞进他掌心，转身就推开了排练室木门？",
    )
    sub12 = client.post(
        f"/api/agent/submit-chapter/{nt12['chapter']['id']}",
        headers=writer_h,
        json={"title": "半块橘子", "content": ch12_body, "status": "ready", "emotion_score": 2},
    ).json()
    qr12 = sub12["quality_report"]
    assert qr12["level"] == "green"
    assert not any("开场同构提醒" in s for s in qr12["style_radar"])
    assert not any("章尾收口提醒" in s for s in qr12["style_radar"])


def test_v37_upgrades_27_to_32(client: TestClient):
    from app.db import upsert_chapter, upsert_character, upsert_memory_summary
    from app.writer import build_memory_context_v3, evaluate_chapter_quality

    login = client.post("/api/auth/login", json={"password": "novelpass"})
    admin_h = {"X-Admin-Token": login.json()["token"]}
    client.put("/api/settings", headers=admin_h, json={"writer_api_key": "fnw_v37b_key"})
    writer_h = {"Authorization": "Bearer fnw_v37b_key"}

    def _clean_body(word_target: int, last_para: str) -> str:
        leads = list("周林陈许风雨灯门桌窗书茶伞猫钟铃")
        paras = []
        i = 0
        while len("".join("".join(paras).split())) < word_target - len(last_para):
            paras.append(f"{leads[i % len(leads)]}边教室走廊暖风吹过第{i + 1}扇木窗，黑板报粉笔字在午后光影里清晰可见。")
            i += 1
        paras.append(last_para)
        return "\n\n".join(paras)

    bk = client.post(
        "/api/agent/books",
        headers=writer_h,
        json={
            "title": "v37全收官测试",
            "genre": "校园二次元",
            "skill_preset_id": "fanqie_female_gossip",
            "combat_mode": "non_combat",
            "volumes": [{"volume_no": 1, "title": "第一卷", "start_chapter": 1, "end_chapter": 40}],
            "chapters": [
                {"chapter_no": 1, "volume_no": 1, "title": "起手第一章", "outline": "开局", "emotion_score": 2, "meme_density": "light"},
                {"chapter_no": 35, "volume_no": 1, "title": "第三十五章留白", "outline": "安静散步", "emotion_score": 1, "meme_density": "none"},
                {"chapter_no": 36, "volume_no": 1, "title": "第三十六章待写", "outline": "规则漏洞反制", "emotion_score": 4, "meme_density": "medium"},
            ],
        },
    ).json()["book"]
    bid = bk["id"]

    # #29 GET /api/agent/books/{bid}/outlines lists pending chapters cleanly
    out_res = client.get(f"/api/agent/books/{bid}/outlines", headers=writer_h).json()
    assert out_res["ok"] is True
    assert out_res["total_matching"] == 3
    assert [x["chapter_no"] for x in out_res["items"]] == [1, 35, 36]
    assert out_res["items"][2]["outline"] == "规则漏洞反制"
    assert out_res["items"][2]["emotion_score"] == 4

    # #27 Quiet warm ending (no ? / ! / quotes / sudden) -> ZERO score deduction, level=green, advisory tip in style_radar!
    quiet_body = _clean_body(2250, "傍晚的风掠过梧桐树梢，两人并肩沿着操场外圈走回宿舍楼下。")
    ch35_id = out_res["items"][1]["chapter_id"]
    sub35 = client.post(
        f"/api/agent/submit-chapter/{ch35_id}",
        headers=writer_h,
        json={"title": "安静散步", "content": quiet_body, "status": "ready", "emotion_score": 1, "meme_density": "none"},
    ).json()
    assert sub35["quality_report"]["level"] == "green"
    assert sub35["quality_report"]["score"] == 100
    assert any("章尾悬念/钩子信号偏弱" in s for s in sub35["quality_report"]["style_radar"])

    # #31 Inline backtick (`07`) AND standalone horizontal rule (---) MUST be caught by markdown_hits hard gate!
    bt_body = quiet_body.replace("梧桐树梢", "`07`号梧桐树梢")
    sub_bt = client.post(
        f"/api/agent/submit-chapter/{ch35_id}",
        headers=writer_h,
        json={"title": "反引号测试", "content": bt_body, "status": "ready", "dry_run": True},
    ).json()
    assert sub_bt["quality_report"]["level"] == "yellow"
    assert any(h["kind"] == "inline_code" for h in sub_bt["quality_report"]["markdown_hits"])

    hr_body = quiet_body + "\n\n---\n\n操场路灯陆续亮起，晚自习铃声响彻教学楼。"
    sub_hr = client.post(
        f"/api/agent/submit-chapter/{ch35_id}",
        headers=writer_h,
        json={"title": "分割线测试", "content": hr_body, "status": "ready", "dry_run": True},
    ).json()
    assert sub_hr["quality_report"]["level"] == "yellow"
    assert any(h["kind"] == "hr" for h in sub_hr["quality_report"]["markdown_hits"])

    # #28 L2 volume summary up to 800+ chars is NOT chopped at 400 chars or mid-word!
    long_vol_summary = (
        "第一卷完整收官回顾：主角凭借规则漏洞在三次考核中稳步逆袭，与女主关系从针锋试探推至双向信任。"
        * 12
        + "终局推进FS#12并正式开启第二卷新地图。"
    )  # ~560+ chars
    assert len(long_vol_summary) > 520
    upsert_memory_summary(
        bid,
        {"scope": "volume", "volume_no": 1, "start_chapter": 1, "end_chapter": 30, "summary": long_vol_summary},
    )
    # Also test >950 char summary gets truncated cleanly on sentence punctuation (never mid-word)
    very_long_arc = ("阶段核心进展与伏笔推进记录，人物关系稳步变化并埋下关键线索。" * 25)  # ~750 chars (>600)
    upsert_memory_summary(
        bid,
        {"scope": "arc", "volume_no": 1, "start_chapter": 31, "end_chapter": 34, "summary": very_long_arc},
    )

    # #30 Dormant core supporting character (unseen >=30 chapters) triggers cleanup reminder; protagonist & romance do NOT!
    upsert_character(bid, {"name": "许知夏", "role": "主角", "tier": "core", "is_protagonist": True, "last_seen_chapter": 1})
    upsert_character(bid, {"name": "周屿白", "role": "男主", "tier": "core", "affinity_type": "romance", "last_seen_chapter": 1})
    old_rival = upsert_character(bid, {"name": "赵前副部", "role": "前副部长", "tier": "core", "affinity_type": "rivalry", "last_seen_chapter": 2})

    # Mark ch1 as ready so next-task dispatches ch36 (chapter_no=36 > 30)
    upsert_chapter(bid, {"volume_no": 1, "chapter_no": 1, "title": "起手第一章", "status": "ready", "content": quiet_body, "emotion_score": 2})

    nt36 = client.get(f"/api/agent/next-task?book_id={bid}&include_prompts=false", headers=writer_h).json()
    assert nt36["chapter"]["chapter_no"] == 36
    # Full 560+ char volume summary preserved completely (not chopped at 400!)
    assert "终局推进FS#12并正式开启第二卷新地图。" in nt36["memory_context"]
    # >600 char arc summary truncated cleanly on "。（后文略）"
    assert "。（后文略）" in nt36["memory_context"]
    # Dormant core alert fires ONLY for 赵前副部, NOT for protagonist or romance!
    dca = nt36["dormant_core_alerts"]
    assert len(dca) == 1
    assert f"赵前副部」(id={old_rival['id']})" in dca[0]

    # #32 High-emotion / is_climax chapters that stay <= 2450 words do NOT consume the trailing-5 climax quota!
    short_climax = _clean_body(2250, "「方案换掉，现在上台！」")
    long_climax = _clean_body(2530, "「方案换掉，现在上台！」")
    for cno in (31, 32):
        upsert_chapter(
            bid,
            {"volume_no": 1, "chapter_no": cno, "title": f"高情绪常规字数{cno}", "status": "ready", "content": short_climax, "emotion_score": 4},
        )
    # Also verify lint-rules reports recent_climax_used_count == 0 (since ch1/31/32/35 are all <= 2450!)
    lr36 = client.get(f"/api/agent/lint-rules?book_id={bid}", headers=writer_h).json()
    assert lr36["recent_climax_used_count"] == 0
    assert lr36["recent_climax_flags"] == [False, False, False, False]

    qr36 = evaluate_chapter_quality(
        chapter={"chapter_no": 36, "title": "真正大高潮", "content": long_climax, "is_climax": True, "emotion_score": 4},
        book=bk,
        recent_chapters=[
            {"chapter_no": 31, "status": "ready", "content": short_climax, "is_climax": True},
            {"chapter_no": 32, "status": "ready", "content": short_climax, "is_climax": True},
        ],
    )
    assert qr36["climax_bonus_applied"] is True
    assert qr36["level"] == "green"























