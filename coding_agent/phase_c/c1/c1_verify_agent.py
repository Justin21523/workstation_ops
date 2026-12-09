"""C1 5c: independent verification of the two real agent runs (not trusting the agents' reports)."""
import json, os, re, sys, time; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dd import Desktop
T = "/mnt/c/ai_projects/agent_work/tool_out"; AG = "/mnt/c/ai_projects/.agent_worktrees/desktop_repo/.agent"
rows = [json.loads(l) for l in open(f"/mnt/c/ai_projects/agent_audit/desktop_{time.strftime('%Y%m%d')}.jsonl") if l.strip()]
SIMPLIFIED = set("这们会议对发时过项员务务系统实现们学处还让认为应该关开线无买卖电车东门见气术万与专业丛东丝两严个中临为举么义乐习书买乱争于亏云亚产亲亿从仓仪们价众优伙传伤伦伪体侧侦侨俭债倾偿儿兑关兴养兽内冈册写军农冲决况冻净凉减凑击刘则刚创删别剑剧劝办务动励劲励势勋匀区医华协单卖卢卫却厂厅历压厌厕县参双变叙叠号叹吓吕吗吨听启吴呐咏响哑哗唤啸喷嘘围园图圆圣场坏块坚坛坝坞垒垦垫埘堑墙壮声壳壶处备复够头夸夹夺奋奖妇妈姗娄娱婴媪孙学宁宝实宠审宪宫宽宾对寻导寿将尔尘尝层属岁岂岗岛峡崭巩币帅师帐带帮常帻库应庆庐废开异弃张弥弯弹强归当录彦彻径忆忧怀态怜总恋恳恶恼悬惊惧惨惩惫愤愿慑戏战户扑执扩扫扬扰抚抛抢护报担拟拥择挂挚挠挡挣挥损换捣据掳掷揽搀携摄摆摇摊撑撵擞攒敌敛数斋斓断无旧时昙显晋晒晓晕暂术朴机杀杂权条来杨极构枪柜标栈栋栏树样桥梦检棂椭楼榄榇槛欢欧歼殁殇残殒殓殚殴毁毕毙毡气汇汉污汤沟没沥沦沧泞泪泽洁洒浅浆浇浈浊测济浏浑浓涛涝涡涣涤润涧涨涩渊渐渔温游湾湿溃溅滚满滞滤滥滨滩灭灯灵灾炉炜炼烁烂烛烟烦烧热焕爱爷牵犹狈狞独狭狮狱猎猪猫献玛环现玱瑶璎瓮瓯电画畅畴疗疟疠疡疮疯痈痉痒痨痪痫瘗瘘瘪瘫瘾癞癣盖盘眍着睁睐瞒矫矿砖础硕硖确碍碱礼祢祯禀禄离种积称秽秾稳穷窃窍窑窜窝窥竖竞笔笋笺筑筛筹签简篮篱类粮紧纠红纪纫纬纭纯纱纲纳纵纷纸纹纺纽线练组细织终绅绌绍绎经结绕绘给络绝绞统绢绣继绩绪续绮绯绰绳维绵综绽绿缀缅缆缉缎缓缔缕编缘缚缝缠缩缭缮缰缴罗罚罢羁羡翘耸耻聂聋职联聪肃肠肤肿胀胁胆胜脉脍脏脑脚脱脸腊腻腾舆舰舱艰艺节芜苇苍苏苹茎荆荐荚荞荡荣荤药莅莱莲获莹菜萝萤营萧萨蒋蓝蓟蔷蔼蕴虏虑虚虫虬虮虽虾蚀蚁蚂蛊蛎蛏蛮蜕蜗蝇蝉蝎蝼蝾螨蟏衅术补衬衮袄袅袜袭装裆裈裢裣裤见观规觅视览觉觊觌觎觏觐觑觞触誉誊计订认讥讦讧讨让讪讫训议讯记讲讳讴讵讶讷许讹论讼讽设访诀证诂诃评诅识诈诉诊诋词诏译试诗诘诙诚诛话诞诟诠诡询诣诤该详诧诩诫诬语误诰诱诲说诵诶请诸诹诺读诼诽课诿谀谁谂调谄谅谆谇谈谊谋谌谍谎谏谐谑谒谓谔谕谖谗谘谙谚谛谜谝谞谟谠谡谢谣谤谥谦谧谨谩谪谬谭谮谯谰谱谲谳谴谵谶豮贝贞负贠贡财责贤败账货质贩贪贫贬购贮贯贰贱贲贳贴贵贶贷贸费贺贻贼贽贾贿赀赁赂赃资赅赆赇赈赉赊赋赌赍赎赏赐赑赒赓赔赕赖赗赘赙赚赛赜赝赞赟赠赡赢赣赵趋趱趸跃跄跖跞践跶跷跸跹跻踊踌踪踬踯蹑蹒蹰蹿躏躜躯车轧轨轩轪轫转轭轮软轰轱轲轳轴轵轶轷轸轹轺轻轼载轾轿辀辁辂较辄辅辆辇辈辉辊辋辌辍辎辏辐辑辒输辔辕辖辗辘辙辚辞辩辫边辽达迁过迈运还这进远违连迟迩迳迹适选逊递逦逻遗遥邓邝邬邮邹邺邻郁郄郏郐郑郓郦郧郸酝酦酱酽酾酿释鉴銮錾钆钇针钉钊钋钌钍钎钏钐钑钒钓钔钕钖钗钘钙钚钛钝钞钟钠钡钢钣钤钥钦钧钨钩钪钫钬钭钮钯钰钱钲钳钴钵钶钷钸钹钺钻钼钽钾钿铀铁铂铃铄铅铆铈铉铊铋铍铎铏铐铑铒铕铗铘铙铚铛铜铝铞铟铠铡铢铣铤铥铦铧铨铪铫铬铭铮铯铰铱铲铳铴铵银铷铸铹铺铻铼铽链铿销锁锂锃锄锅锆锇锈锉锊锋锌锍锎锏锐锑锒锓锔锕锖锗错锚锛锜锝锞锟锠锡锢锣锤锥锦锨锩锪锫锬锭键锯锰锱锲锳锴锵锶锷锸锹锺锻锼锽锾锿镀镁镂镃镄镅镆镇镈镉镊镋镌镍镎镏镐镑镒镓镔镕镖镗镘镙镚镛镜镝镞镟镠镡镢镣镤镥镦镧镨镩镪镫镬镭镮镯镰镱镲镳镴镵镶长门闩闪闫闬闭问闯闰闱闲闳间闵闶闷闸闹闺闻闼闽闾闿阀阁阂阃阄阅阆阈阉阊阋阌阍阎阏阐阑阒阓阔阕阖阗阘阙阚阛队阳阴阵阶际陆陇陈陉陕陧陨险随隐隶隽难雏雠雳雾霁霡霭靓静靥鞑鞒鞯鞴韦韧韨韩韪韫韬韵页顶顷顸项顺须顼顽顾顿颀颁颂颃预颅领颇颈颉颊颋颌颍颎颏颐频颒颓颔颕颖颗题颙颚颛颜额颞颟颠颡颢颣颤颥颦颧风飏飐飑飒飓飔飕飖飗飘飙飚飞飨餍饣饤饥饦饧饨饩饪饫饬饭饮饯饰饱饲饳饴饵饶饷饸饹饺饻饼饽饾饿馀馁馂馃馄馅馆馇馈馉馊馋馌馍馎馏馐馑馒馓馔馕马驭驮驯驰驱驲驳驴驵驶驷驸驹驺驻驼驽驾驿骀骁骂骃骄骅骆骇骈骉骊骋验骍骎骏骐骑骒骓骔骕骖骗骘骙骚骛骜骝骞骟骠骡骢骣骤骥骦骧髅髋髌鬓魇魉鱼鱽鱾鱿鲀鲁鲂鲄鲅鲆鲇鲈鲉鲊鲋鲌鲍鲎鲏鲐鲑鲒鲓鲔鲕鲖鲗鲘鲙鲚鲛鲜鲝鲞鲟鲠鲡鲢鲣鲤鲥鲦鲧鲨鲩鲪鲫鲬鲭鲮鲯鲰鲱鲲鲳鲴鲵鲶鲷鲸鲹鲺鲻鲼鲽鲾鲿鳀鳁鳂鳃鳄鳅鳆鳇鳈鳉鳊鳋鳌鳍鳎鳏鳐鳑鳒鳓鳔鳕鳖鳗鳘鳙鳛鳜鳝鳞鳟鳠鳡鳢鳣鸟鸠鸡鸢鸣鸤鸥鸦鸧鸨鸩鸪鸫鸬鸭鸮鸯鸰鸱鸲鸳鸴鸵鸶鸷鸸鸹鸺鸻鸼鸽鸾鸿鹀鹁鹂鹃鹄鹅鹆鹇鹈鹉鹊鹋鹌鹍鹎鹏鹐鹑鹒鹓鹔鹕鹖鹗鹘鹚鹛鹜鹝鹞鹟鹠鹡鹢鹣鹤鹥鹦鹧鹨鹩鹪鹫鹬鹭鹮鹯鹰鹱鹲鹳鹴鹾麦黄黉黡黩黪黾鼋鼍鼹齐齑齿龀龁龂龃龄龅龆龇龈龉龊龋龌龙龚龛龟")
def final_text(tid):
    txts = []
    for l in open(f"{AG}/{tid}/attempt_1/raw_stdout.txt"):
        try: e = json.loads(l)
        except ValueError: continue
        t = (e.get("part") or {}).get("text") or ""
        m = e.get("message") or {}
        if e.get("type") == "message_end" and m.get("role") == "assistant": t = "".join(c.get("text", "") for c in m.get("content", []) if c.get("type") == "text")
        if t: txts.append(t)
    return txts[-1] if txts else ""
res = {}
d = Desktop(client="c1-verify"); APP = "Google Chrome for Testing"
for tid, cli in (("c1-desk-opencode", "opencode"), ("c1-desk-omp", "omp-local")):
    r = {"task_id": tid}; ft = final_text(tid); r["agent_final_report_chars"] = len(ft)
    gate = json.load(open(f"{AG}/{tid}/attempt_1/gate.json")); r["gate"] = gate["verdict"]; r["gate_checks"] = gate["checks"]
    f = f"{T}/desktop-{cli}-main/notes.txt"; raw = open(f, "rb").read()
    try: txt = raw.decode("utf-8"); r["utf8_valid"] = True
    except UnicodeDecodeError: txt = raw.decode("utf-8", "replace"); r["utf8_valid"] = False
    lines = [x for x in txt.splitlines() if x.strip()]; r["notes_lines"] = len(lines); r["notes_text"] = txt
    r["has_replacement_char"] = "�" in txt; r["simplified_only_chars_found"] = sorted({c for c in txt if c in SIMPLIFIED}); r["cjk_chars"] = sum('一' <= c <= '鿿' for c in txt)
    blocks = re.findall(r"```\n?(.*?)```", ft, re.S); r["agent_reported_file_text_matches_disk"] = any(b.strip() == txt.strip() for b in blocks)
    typed = [x for x in rows if x["client"] == cli and x.get("via") == "desktop_mcp" and x["tool"] == "keyboard_type_unicode" and x.get("ok")]
    r["audit_typed_texts"] = [x["args"]["text"] for x in typed]
    r["file_begins_with_first_typed_text"] = txt.replace("\n", "").startswith(typed[0]["args"]["text"].replace("\n", "")[:100]) if typed else None
    form_typed = [x for x in typed if x["args"]["text"] != typed[0]["args"]["text"]]
    form_typed = [x["args"]["text"] for x in form_typed if not x["args"]["text"].startswith("/work/")][:2]
    name, note = form_typed[0], form_typed[1]; r["form_typed"] = {"name": name, "note": note}
    claimed = next((l.strip() for b in blocks for l in b.splitlines() if l.strip().startswith("姓名：")), None) or next((l.strip() for l in ft.splitlines() if "姓名：" in l and "｜備註：" in l), "")
    r["agent_claimed_page_text"] = claimed
    # replay: same inputs into the same form, read the page back ourselves
    assert d.call("session_start")["ok"]
    jd = "/work/tool_out/desktop-c1-test-main/form.html"
    d.call("launch_app", command=f"chromium file://{jd}"); d.call("wait_for_element", query="姓名", app_name=APP, timeout_ms=20000)
    d.call("invoke_ui_action", query="姓名", action_name="activate", app_name=APP); d.call("keyboard_type_unicode", text=name); d.call("keyboard_key", key="Tab"); d.call("keyboard_type_unicode", text=note)
    d.call("invoke_ui_action", query="送出", action_name="press", app_name=APP); time.sleep(1.5)
    t = d.call("find_ui_elements", query="姓名：", app_name=APP)["text"]; m = re.search(r'\[static\] "(姓名：[^"]*)"', t); r["replay_page_text"] = m.group(1) if m else None
    d.call("session_stop")
    r["replay_matches_agent_claim"] = r["replay_page_text"] == claimed; r["replay_matches_expected_formula"] = r["replay_page_text"] == f"姓名：{name}｜備註：{note}"
    r["files_in_job_dir"] = sorted(os.listdir(f"{T}/desktop-{cli}-main"))
    r["success"] = bool(r["gate"] == "PASS" and r["utf8_valid"] and r["notes_lines"] == 3 and not r["has_replacement_char"] and not r["simplified_only_chars_found"] and r["agent_reported_file_text_matches_disk"] and r["replay_matches_agent_claim"] and r["replay_matches_expected_formula"])
    res[cli] = r
    print(cli, "success:", r["success"], "| lines:", r["notes_lines"], "| simplified:", r["simplified_only_chars_found"], "| file==report:", r["agent_reported_file_text_matches_disk"], "| replay==claim:", r["replay_matches_agent_claim"], "|", claimed)
d.close(); json.dump(res, open("c1_agent_verify.json", "w"), ensure_ascii=False, indent=1)
