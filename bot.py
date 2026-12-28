import os, re, json, html, time, ast, operator, threading
from datetime import datetime, timezone, timedelta
import requests
import telebot
from telebot import types
from telebot.apihelper import ApiTelegramException

BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
OWNER_ID = 6838516297

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "settings.json")
DB_LOCK = threading.RLock()
DB = {}

def load_db():
    global DB
    with DB_LOCK:
        if os.path.exists(DB_PATH):
            try:
                with open(DB_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        DB = data
                        return
            except Exception as e:
                print("DB_LOAD_ERR:", e)
        DB = {}

def save_db():
    with DB_LOCK:
        tmp = DB_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(DB, f, ensure_ascii=False, indent=2)
        os.replace(tmp, DB_PATH)

load_db()
bot = telebot.TeleBot(BOT_TOKEN, threaded=True, num_threads=8)

def esc(s):
    return html.escape(str(s if s is not None else ""), quote=True)

def _u16(s):
    return len((s or "").encode("utf-16-le")) // 2

def _nem(s):
    return (s or "").replace("\ufe0f", "").strip()

def _rnc(txt, tok, ov, iv):
    res, d = [], 0
    for p in re.split(r"(<[^>]+>)", txt):
        if p.startswith("<"):
            pl = p.lower()
            if pl.startswith(("<code", "<pre")):
                d += 1
            elif pl.startswith(("</code", "</pre")):
                d = max(0, d - 1)
            res.append(p)
        else:
            res.append(p.replace(tok, iv if d else ov))
    return "".join(res)

def ent_html(text, entities, start_u16=0):
    if not text:
        return ""
    b16 = text.encode("utf-16-le")
    total_u16 = len(b16) // 2
    if start_u16 >= total_u16:
        return ""
    opens, closes = {}, {}
    tag_map = {
        "bold": ("<b>", "</b>"),
        "italic": ("<i>", "</i>"),
        "underline": ("<u>", "</u>"),
        "strikethrough": ("<s>", "</s>"),
        "spoiler": ("<tg-spoiler>", "</tg-spoiler>"),
        "code": ("<code>", "</code>"),
        "pre": ("<pre>", "</pre>"),
    }
    for e in (entities or []):
        eo, el = getattr(e, "offset", 0), getattr(e, "length", 0)
        s_pos, e_pos = max(eo, start_u16), min(eo + el, total_u16)
        if s_pos >= e_pos:
            continue
        tp = getattr(e, "type", "")
        op = cl = None
        if tp in tag_map:
            op, cl = tag_map[tp]
        elif tp == "text_link" and getattr(e, "url", None):
            op, cl = f'<a href="{esc(e.url)}">', "</a>"
        elif tp == "custom_emoji" and getattr(e, "custom_emoji_id", None):
            op, cl = f'<tg-emoji emoji-id="{esc(e.custom_emoji_id)}">', "</tg-emoji>"
        elif tp == "blockquote":
            op, cl = "<blockquote>", "</blockquote>"
        if op and cl:
            opens.setdefault(s_pos, []).append((e_pos, op))
            closes.setdefault(e_pos, []).append((s_pos, cl))
    pts = sorted(set([start_u16, total_u16] + list(opens) + list(closes)))
    out = []
    for i, pt in enumerate(pts):
        if pt in closes:
            for _, cl in sorted(closes[pt], key=lambda x: -x[0]):
                out.append(cl)
        if pt in opens:
            for _, op in sorted(opens[pt], key=lambda x: -x[0]):
                out.append(op)
        if i + 1 < len(pts):
            out.append(esc(b16[pt * 2 : pts[i + 1] * 2].decode("utf-16-le", "ignore")))
    return "".join(out)

def _is_owner(m):
    return getattr(getattr(m, "from_user", None), "id", None) == OWNER_ID

def _is_admin(cid, uid):
    if not uid:
        return False
    if uid == OWNER_ID:
        return True
    try:
        return bot.get_chat_member(cid, uid).status in ("creator", "administrator")
    except Exception:
        return False

def _is_msg_admin(m):
    sc = getattr(m, "sender_chat", None)
    if sc and sc.id == m.chat.id:
        return True
    return _is_admin(m.chat.id, getattr(getattr(m, "from_user", None), "id", None))

def _is_fwd(m):
    return any(getattr(m, k, None) for k in (
        "forward_origin", "forward_date", "forward_from",
        "forward_from_chat", "forward_sender_name"
    ))

DEF_WELCOME = "👋 ကြိုဆိုပါတယ် {username}!"

def render_welcome(u):
    tpl = DB.get("tpl_welcome") or DEF_WELCOME
    uid = getattr(u, "id", 0)
    un = (getattr(u, "username", None) or "").strip()
    fn = (getattr(u, "first_name", None) or "").strip()
    ln = (getattr(u, "last_name", None) or "").strip()
    full = f"{fn} {ln}".strip() or fn or "User"
    du = f"@{un}" if un else full
    href = f"https://t.me/{esc(un)}" if un else (f"tg://user?id={uid}" if uid else "")
    lu = f'<a href="{href}">{esc(du)}</a>' if href else esc(du)
    lh = f'<a href="{href}">{esc(full)}</a>' if href else esc(full)
    out = _rnc(_rnc(tpl, "{username}", lu, esc(du)), "{name}", lh, esc(full))
    return out.replace("{id}", esc(uid))

@bot.message_handler(commands=["setwelcome"])
def cmd_setwelcome(m):
    if not _can_cfg(m): return
    raw = m.text or ""
    cm = re.match(r"^/\S+(?:[ \t]*\r?\n|[ \t]+)?", raw)
    body = raw[cm.end():] if cm else ""
    low = body.strip().lower()
    rm = getattr(m, "reply_to_message", None)
    if low in ("on", "off"):
        with DB_LOCK:
            DB["welcome_off"] = (low == "off")
            save_db()
        bot.reply_to(m, f"✅ Welcome: <b>{'OFF ❌' if low == 'off' else 'ON ✅'}</b>", parse_mode="HTML")
        return
    if low in ("reset", "default", "clear"):
        with DB_LOCK:
            DB.pop("tpl_welcome", None)
            DB.pop("welcome_off", None)
            save_db()
        bot.reply_to(m, "✅ Welcome မူလပြန်ထားပြီးပါပြီ။")
        return
    if body.strip():
        val = ent_html(raw, m.entities, _u16(raw[:cm.end()]))
    elif rm and (getattr(rm, "text", None) or getattr(rm, "caption", None)):
        val = ent_html(rm.text or rm.caption, rm.entities if rm.text else rm.caption_entities, 0)
    else:
        st = "OFF ❌" if DB.get("welcome_off") else "ON ✅"
        bot.reply_to(m, f"Welcome: <b>{st}</b>\nသုံးပုံ: <code>/setwelcome [စာသား]</code> (<code>{{username}}</code> <code>{{name}}</code> <code>{{id}}</code>)\n<code>on</code> | <code>off</code> | <code>reset</code>", parse_mode="HTML")
        return
    with DB_LOCK:
        old = DB.get("tpl_welcome")
        DB["tpl_welcome"] = val
        DB.pop("welcome_off", None)
        save_db()
    try:
        bot.reply_to(m, f"✅ Welcome ပြောင်းပြီး:\n\n{render_welcome(m.from_user)}", parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        with DB_LOCK:
            if old is None: DB.pop("tpl_welcome", None)
            else: DB["tpl_welcome"] = old
            save_db()
        bot.reply_to(m, f"❌ Error: <code>{esc(e)}</code>", parse_mode="HTML")

@bot.message_handler(commands=["forwardblock", "joineddelete", "leftdelete"])
def cmd_toggle_mod(m):
    if not _can_cfg(m): return
    cmd = (m.text or "").split()[0].lstrip("/").split("@")[0].lower()
    key_map = {
        "forwardblock": ("fwd_block_on", "🚫 Forward Block"),
        "joineddelete": ("joined_del_on", "🧹 Joined Delete"),
        "leftdelete": ("left_del_on", "🧹 Left Delete"),
    }
    key, label = key_map[cmd]
    arg = re.sub(r"^/\S+", "", m.text or "", count=1).strip().lower()
    if arg in ("on", "off"):
        with DB_LOCK:
            DB[key] = (arg == "on")
            save_db()
    st = "ON ✅" if DB.get(key, True) else "OFF ❌"
    bot.reply_to(m, f"{label}: <b>{st}</b>\nသုံးပုံ: <code>/{cmd} on</code> | <code>/{cmd} off</code>", parse_mode="HTML")


def _fwd_hit(m):
    if not DB.get("fwd_block_on", True) or m.chat.type not in ("group", "supergroup"):
        return False
    if getattr(m, "is_automatic_forward", False) or not _is_fwd(m):
        return False
    return not _is_msg_admin(m)

_FWD_TYPES = [
    "text","photo","video","document","animation","audio","voice",
    "video_note","sticker","contact","location","venue","poll","dice"
]
@bot.message_handler(content_types=_FWD_TYPES, func=_fwd_hit)
def on_fwd(m):
    try: bot.delete_message(m.chat.id, m.message_id)
    except Exception as e: print("FWD_ERR:", e)

_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub,
    ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.Pow: operator.pow, ast.UAdd: operator.pos, ast.USub: operator.neg,
}
def _eval_node(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
        return n.value
    if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
        return _OPS[type(n.op)](_eval_node(n.operand))
    if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
        l, r = _eval_node(n.left), _eval_node(n.right)
        if isinstance(n.op, ast.Pow) and abs(r) > 100:
            raise ValueError("exp too large")
        return _OPS[type(n.op)](l, r)
    raise ValueError("unsupported")

def calc_expr(expr):
    s = (expr or "").strip().replace(",", "").replace("×", "*").replace("÷", "/").replace("−", "-")
    if not s or len(s) > 80:
        return None
    val = _eval_node(ast.parse(s, mode="eval").body)
    if isinstance(val, float) and val.is_integer():
        return f"{int(val):,}"
    return f"{round(val, 6):,}".rstrip("0").rstrip(".") if isinstance(val, float) else f"{val:,}"


DEF_OPEN = "🟢 <b>Shop is now OPEN!</b>\nOrder တင်လို့ရပါပြီ။"
DEF_CLOSE = "🔴 <b>Shop is now CLOSED!</b>\nဖွင့်ချိန်မှ ပြန်လည်ဆက်သွယ်ပေးပါ။"

def _now_dt():
    return datetime.now(timezone.utc) + timedelta(hours=float(DB.get("tz_offset", 6.5)))

def _parse_hm(t):
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", (t or "").strip().lower())
    if not m: return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if mi > 59: return None
    if ap:
        if not (1 <= h <= 12): return None
        h = (0 if h == 12 else h) if ap == "am" else (12 if h == 12 else h + 12)
    elif h > 23:
        return None
    return f"{h:02d}:{mi:02d}"

def _set_gp_lock(cid, locked):
    al = not locked
    try:
        ch = bot.get_chat(cid)
        cp = getattr(ch, "permissions", None)
        kw = dict(
            can_send_messages=al, can_send_audios=al, can_send_documents=al,
            can_send_photos=al, can_send_videos=al, can_send_video_notes=al,
            can_send_voice_notes=al, can_send_polls=al, can_send_other_messages=al,
            can_add_web_page_previews=al,
            can_change_info=getattr(cp, "can_change_info", False) if cp else False,
            can_invite_users=getattr(cp, "can_invite_users", True) if cp else True,
            can_pin_messages=getattr(cp, "can_pin_messages", False) if cp else False,
        )
        if getattr(ch, "is_forum", False):
            kw["can_manage_topics"] = getattr(cp, "can_manage_topics", False) if cp else False
        bot.set_chat_permissions(cid, types.ChatPermissions(**kw))
    except TypeError:
        bot.set_chat_permissions(cid, types.ChatPermissions(
            can_send_messages=al, can_send_media_messages=al,
            can_send_polls=al, can_send_other_messages=al, can_add_web_page_previews=al
        ))

def _do_shop(cid, locked):
    if int(cid) < 0:
        try: _set_gp_lock(cid, locked)
        except Exception as e: print("LOCK_ERR:", e)
    txt = (DB.get("tpl_close") or DEF_CLOSE) if locked else (DB.get("tpl_open") or DEF_OPEN)
    try: bot.send_message(cid, txt, parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e: print("SHOP_MSG_ERR:", e)

@bot.message_handler(commands=["open", "closed", "close"])
def cmd_shop_now(m):
    if not _is_msg_admin(m): return
    cmd = (m.text or "").split()[0].lstrip("/").split("@")[0].lower()
    if m.chat.type in ("group", "supergroup"):
        with DB_LOCK:
            DB["last_gp"] = m.chat.id
            save_db()
    _do_shop(m.chat.id, cmd in ("closed", "close"))

@bot.message_handler(commands=["setopen", "setclose"])
def cmd_set_sched(m):
    if not _can_cfg(m): return
    cmd = (m.text or "").split()[0].lstrip("/").split("@")[0].lower()
    key = "open" if cmd == "setopen" else "close"
    arg = re.sub(r"^/\S+", "", m.text or "", count=1).strip()
    with DB_LOCK:
        if m.chat.type in ("group", "supergroup"):
            cid = m.chat.id
            DB["last_gp"] = cid
        else:
            cid = DB.get("last_gp")
    if not cid:
        bot.reply_to(m, f"❌ Group ထဲမှာ <code>/{cmd} 08:00</code> လို့ အရင်တစ်ခါပို့ပါ။", parse_mode="HTML")
        return
    if arg.lower() in ("off", "clear", "reset"):
        with DB_LOCK:
            DB.setdefault("sched", {}).setdefault(str(cid), {}).pop(key, None)
            save_db()
        bot.reply_to(m, f"✅ Auto <b>{key}</b> ပိတ်ပြီးပါပြီ။", parse_mode="HTML")
        return
    hm = _parse_hm(arg)
    if not hm:
        cur = (DB.get("sched", {}).get(str(cid), {}).get(key)) or "OFF"
        bot.reply_to(m, f"<b>/{cmd}</b> <code>{cur}</code> (UTC{DB.get('tz_offset',6.5):+g}: <code>{_now_dt().strftime('%H:%M')}</code>)\nသုံးပုံ: <code>/{cmd} 08:00</code> | <code>9pm</code> | <code>off</code> | <code>/set{key}txt</code>", parse_mode="HTML")
        return
    with DB_LOCK:
        sc = DB.setdefault("sched", {}).setdefault(str(cid), {})
        sc[key] = hm
        sc.pop("last_" + key, None)
        save_db()
    bot.reply_to(m, f"✅ Auto <b>{key.upper()}</b>: <code>{hm}</code> (UTC{DB.get('tz_offset',6.5):+g}, အခု: <code>{_now_dt().strftime('%H:%M')}</code>)", parse_mode="HTML")

@bot.message_handler(commands=["setopentxt", "setclosetxt"])
def cmd_set_stxt(m):
    if not _can_cfg(m): return
    raw = m.text or ""
    cmd = raw.split()[0].lstrip("/").split("@")[0].lower()
    k = "tpl_open" if cmd == "setopentxt" else "tpl_close"
    cm = re.match(r"^/\S+(?:[ \t]*\r?\n|[ \t]+)?", raw)
    body = raw[cm.end():] if cm else ""
    rm = getattr(m, "reply_to_message", None)
    if body.strip().lower() in ("reset", "default", "clear"):
        with DB_LOCK:
            DB.pop(k, None)
            save_db()
        bot.reply_to(m, f"✅ <code>/{cmd}</code> မူလပြန်ထားပြီးပါပြီ။", parse_mode="HTML")
        return
    if body.strip():
        val = ent_html(raw, m.entities, _u16(raw[:cm.end()]))
    elif rm and (getattr(rm, "text", None) or getattr(rm, "caption", None)):
        val = ent_html(rm.text or rm.caption, rm.entities if rm.text else rm.caption_entities, 0)
    else:
        bot.reply_to(m, f"သုံးပုံ: <code>/{cmd} [စာသား]</code> သို့ Reply / <code>reset</code>", parse_mode="HTML")
        return
    with DB_LOCK:
        old = DB.get(k)
        DB[k] = val
        save_db()
    try:
        bot.reply_to(m, f"✅ <b>/{cmd}</b> ပြောင်းပြီး:\n\n{val}", parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        with DB_LOCK:
            if old is None: DB.pop(k, None)
            else: DB[k] = old
            save_db()
        bot.reply_to(m, f"❌ Error: <code>{esc(e)}</code>", parse_mode="HTML")

@bot.message_handler(commands=["settz"])
def cmd_settz(m):
    if not _can_cfg(m): return
    try:
        v = float(re.sub(r"^/\S+", "", m.text or "", count=1).strip())
        if not (-12 <= v <= 14): raise ValueError()
        with DB_LOCK:
            DB["tz_offset"] = v
            save_db()
        bot.reply_to(m, f"✅ Timezone <code>UTC{v:+g}</code> (အခု: <code>{_now_dt().strftime('%H:%M')}</code>)", parse_mode="HTML")
    except Exception:
        tz = DB.get("tz_offset", 6.5)
        bot.reply_to(m, f"လက်ရှိ: <code>UTC{tz:+g}</code> (<code>{_now_dt().strftime('%H:%M')}</code>)\nသုံးပုံ: <code>/settz +6.5</code> | <code>/settz +7</code>", parse_mode="HTML")

def _sched_loop():
    while True:
        try:
            dt = _now_dt()
            hm, tk = dt.strftime("%H:%M"), dt.strftime("%Y-%m-%d %H:%M")
            tasks = []
            with DB_LOCK:
                for cs, cfg in list((DB.get("sched") or {}).items()):
                    for act, lk in (("open", False), ("close", True)):
                        if cfg.get(act) == hm and cfg.get("last_" + act) != tk:
                            cfg["last_" + act] = tk
                            save_db()
                            tasks.append((int(cs), lk))
            for cid, lk in tasks:
                _do_shop(cid, lk)
        except Exception as e:
            print("SCHED_ERR:", e)
        time.sleep(20)

def _rx_keys(lst):
    out = []
    for x in (lst or []):
        tp = getattr(x, "type", None)
        if tp == "emoji": out.append(("e", getattr(x, "emoji", "")))
        elif tp == "custom_emoji": out.append(("c", str(getattr(x, "custom_emoji_id", ""))))
        elif tp: out.append((tp, ""))
    return out

def _rx_dbkey(k):
    return f"c:{k[1]}" if k[0] == "c" else f"e:{_nem(k[1])}"

def _rx_disp(v):
    return f'<tg-emoji emoji-id="{esc(v["cid"])}">{esc(v.get("em") or "✨")}</tg-emoji>' if v.get("cid") else esc(v.get("em") or "")

def _pick_rx(m, raw, pos):
    b16, u16 = raw.encode("utf-16-le"), _u16(raw[:pos])
    for e in (getattr(m, "entities", None) or []):
        if e.type == "custom_emoji" and e.offset == u16 and getattr(e, "custom_emoji_id", None):
            eu = e.offset + e.length
            em = b16[e.offset * 2 : eu * 2].decode("utf-16-le", "ignore")
            return f"c:{e.custom_emoji_id}", ("c", str(e.custom_emoji_id)), em, str(e.custom_emoji_id), len(b16[:eu * 2].decode("utf-16-le"))
    tm = re.match(r"([^\s|]+)", raw[pos:])
    if not tm: return None
    em = tm.group(1)
    return f"e:{_nem(em)}", ("e", em), em, None, pos + tm.end()

def _fmt_rx(tpl, rx_k, u):
    tp, val = rx_k
    em = esc(val) if tp == "e" else (f'<tg-emoji emoji-id="{esc(val)}">✨</tg-emoji>' if tp == "c" else "⭐")
    out = tpl.replace("{emoji}", em)
    if u:
        uid = getattr(u, "id", 0)
        un = (getattr(u, "username", None) or "").strip()
        fn = (getattr(u, "first_name", None) or "").strip()
        ln = (getattr(u, "last_name", None) or "").strip()
        full = f"{fn} {ln}".strip() or fn or "User"
        du = f"@{un}" if un else full
        href = f"https://t.me/{esc(un)}" if un else (f"tg://user?id={uid}" if uid else "")
        lu = f'<a href="{href}">{esc(du)}</a>' if href else esc(du)
        lh = f'<a href="{href}">{esc(full)}</a>' if href else esc(full)
        return _rnc(_rnc(out, "{username}", lu, esc(du)), "{name}", lh, esc(full))
    return out.replace("{username}", "Admin").replace("{name}", "Admin")

@bot.message_handler(commands=["setreact"])
def cmd_setreact(m):
    if not _can_cfg(m): return
    raw = m.text or ""
    cm0 = re.match(r"^/\S+", raw)
    after = raw[cm0.end():] if cm0 else ""
    low = after.strip().lower()
    if low in ("on", "off"):
        with DB_LOCK:
            DB["react_off"] = (low == "off")
            save_db()
        bot.reply_to(m, f"✅ React Reply: <b>{'OFF ❌' if low == 'off' else 'ON ✅'}</b>", parse_mode="HTML")
        return
    if low in ("reset", "clear", "clearall"):
        with DB_LOCK:
            DB.pop("react_map", None)
            DB.pop("react_off", None)
            save_db()
        bot.reply_to(m, "✅ React Reply အားလုံး ရှင်းပြီးပါပြီ။")
        return
    ws = re.match(r"^(?:[ \t\xa0]*\r?\n|[ \t\xa0]+)", after)
    if not low or not ws:
        rmap = DB.get("react_map") or {}
        st = "OFF ❌" if DB.get("react_off") else "ON ✅"
        who = DB.get("react_who", "admin")
        bot.reply_to(m, f"React Reply: <b>{st}</b> | Who: <code>{who}</code> | Rules: <b>{len(rmap)}</b>\nသုံးပုံ: <code>/setreact ❤️ done</code>\n<code>/reacts</code> | <code>/delreact [Emoji]</code> | <code>/clearreacts</code> | <code>/setreactwho admin|all</code>", parse_mode="HTML")
        return
    pk = _pick_rx(m, raw, cm0.end() + ws.end())
    if not pk:
        bot.reply_to(m, "❌ သုံးပုံ: <code>/setreact ❤️ done</code>", parse_mode="HTML")
        return
    k, rx_k, em_txt, cid, ri = pk
    ri += re.match(r"^[ \t\xa0]*(?:\|[ \t\xa0]*)?(?:\r?\n)?", raw[ri:]).end()
    rm = getattr(m, "reply_to_message", None)
    if raw[ri:].strip():
        val = ent_html(raw, m.entities, _u16(raw[:ri]))
    elif rm and (getattr(rm, "text", None) or getattr(rm, "caption", None)):
        val = ent_html(rm.text or rm.caption, rm.entities if rm.text else rm.caption_entities, 0)
    else:
        bot.reply_to(m, "❌ Reply စာသား ထည့်ပါ: <code>/setreact ❤️ done</code>", parse_mode="HTML")
        return
    with DB_LOCK:
        rmap = DB.setdefault("react_map", {})
        old = rmap.get(k)
        rmap[k] = {"html": val, "em": em_txt, "cid": cid}
        DB.pop("react_off", None)
        save_db()
    try:
        bot.reply_to(m, f"✅ React {_rx_disp(rmap[k])} သိမ်းပြီး:\n\n{_fmt_rx(val, rx_k, m.from_user)}", parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        with DB_LOCK:
            if old is None: rmap.pop(k, None)
            else: rmap[k] = old
            save_db()
        bot.reply_to(m, f"❌ Error: <code>{esc(e)}</code>", parse_mode="HTML")

@bot.message_handler(commands=["reacts", "delreact", "clearreacts"])
def cmd_rx_mgr(m):
    if not _can_cfg(m): return
    raw = m.text or ""
    cmd = raw.split()[0].lstrip("/").split("@")[0].lower()
    rmap = DB.get("react_map") or {}
    if cmd == "reacts":
        if not rmap:
            bot.reply_to(m, "React rule မရှိသေးပါ။")
            return
        lns = [f"• {_rx_disp(v)} → {esc(re.sub(r'<[^>]+>', '', v.get('html','')).strip()[:50])}" for v in list(rmap.values())]
        bot.reply_to(m, f"📋 <b>React Rules ({len(lns)}):</b>\n" + "\n".join(lns)[:3800], parse_mode="HTML", disable_web_page_preview=True)
        return
    if cmd == "clearreacts":
        with DB_LOCK:
            DB.pop("react_map", None)
            save_db()
        bot.reply_to(m, "✅ React rule အားလုံး ဖျက်ပြီးပါပြီ။")
        return
    cm0 = re.match(r"^/\S+", raw)
    ws = re.match(r"^(?:[ \t\xa0]*\r?\n|[ \t\xa0]+)", raw[cm0.end():] if cm0 else "")
    pk = _pick_rx(m, raw, cm0.end() + ws.end()) if (cm0 and ws) else None
    if not pk:
        bot.reply_to(m, "သုံးပုံ: <code>/delreact [Emoji]</code>", parse_mode="HTML")
        return
    with DB_LOCK:
        item = rmap.pop(pk[0], None)
        if item: save_db()
    if item:
        bot.reply_to(m, f"✅ React {_rx_disp(item)} ဖျက်ပြီးပါပြီ။", parse_mode="HTML")
    else:
        bot.reply_to(m, "❌ အဲ့ Emoji rule မတွေ့ပါ။")

@bot.message_handler(commands=["setreactwho"])
def cmd_rx_who(m):
    if not _can_cfg(m): return
    arg = re.sub(r"^/\S+", "", m.text or "", count=1).strip().lower()
    if arg in ("admin", "all"):
        with DB_LOCK:
            DB["react_who"] = arg
            save_db()
    bot.reply_to(m, f"✅ React Trigger: <b>{DB.get('react_who','admin').upper()}</b> (<code>admin</code> | <code>all</code>)", parse_mode="HTML")

def on_react(r):
    if DB.get("react_off"): return
    old_set = set(_rx_keys(getattr(r, "old_reaction", None)))
    added = [k for k in _rx_keys(getattr(r, "new_reaction", None)) if k not in old_set]
    if not added: return
    u, ac = getattr(r, "user", None), getattr(r, "actor_chat", None)
    if DB.get("react_who", "admin") != "all" and not ((ac and ac.id == r.chat.id) or (u and _is_admin(r.chat.id, u.id))):
        return
    rmap = dict(DB.get("react_map") or {})
    for rx_k in added:
        it = rmap.get(_rx_dbkey(rx_k))
        if not it: continue
        try:
            bot.send_message(r.chat.id, _fmt_rx(it["html"], rx_k, u), parse_mode="HTML", reply_to_message_id=r.message_id, disable_web_page_preview=True)
        except Exception as e:
            print("RX_ERR:", e)

if hasattr(bot, "message_reaction_handler"):
    bot.message_reaction_handler(func=lambda r: True)(on_react)

def _arx_rx_json(cfg):
    if cfg.get("cid"): return [{"type": "custom_emoji", "custom_emoji_id": str(cfg["cid"])}]
    return [{"type": "emoji", "emoji": cfg["em"]}]

def _arx_send(cid, mid, cfg):
    try:
        url = f"https://api.telegram.org/bot{bot.token}/setMessageReaction"
        r = requests.post(url, json={"chat_id": cid, "message_id": mid, "reaction": _arx_rx_json(cfg)}, timeout=5)
        if (r.status_code != 200 or not r.json().get("ok")) and not cfg.get("cid") and "\ufe0f" in cfg.get("em", ""):
            c2 = {"em": cfg["em"].replace("\ufe0f", "")}
            r = requests.post(url, json={"chat_id": cid, "message_id": mid, "reaction": _arx_rx_json(c2)}, timeout=5)
        if r.status_code != 200 or not r.json().get("ok"):
            print("ARX_ERR:", r.text[:160])
    except Exception as e:
        print("ARX_ERR:", e)

def try_autoreact(m):
    if not DB.get("arx_on") or getattr(m, "edit_date", None): return
    cfg = DB.get("arx_emoji")
    if not isinstance(cfg, dict) or not (cfg.get("em") or cfg.get("cid")): return
    if getattr(m, "content_type", None) in ("new_chat_members", "left_chat_member"): return
    if (getattr(m, "text", None) or getattr(m, "caption", None) or "").lstrip().startswith("/"): return
    ct, sc = m.chat.type, DB.get("arx_scope", "gpch")
    if sc == "gp" and ct not in ("group", "supergroup"): return
    if sc == "ch" and ct != "channel": return
    if sc == "gpch" and ct not in ("group", "supergroup", "channel"): return
    if _fwd_hit(m): return
    threading.Thread(target=_arx_send, args=(m.chat.id, m.message_id, dict(cfg)), daemon=True).start()

@bot.message_handler(commands=["autoreact"])
def cmd_autoreact(m):
    if not _can_cfg(m): return
    raw = m.text or ""
    cm0 = re.match(r"^/\S+", raw)
    after = raw[cm0.end():] if cm0 else ""
    arg, low = after.strip(), after.strip().lower()
    if low in ("del", "delete", "clear", "reset"):
        with DB_LOCK:
            DB.pop("arx_emoji", None)
            DB["arx_on"] = False
            save_db()
        bot.reply_to(m, "🗑 Auto React Emoji ဖျက်ပြီး ပိတ်လိုက်ပါပြီ။")
        return
    if low in ("on", "off"):
        with DB_LOCK:
            DB["arx_on"] = (low == "on")
            save_db()
        bot.reply_to(m, f"🤖 Auto React: <b>{'ON ✅' if DB['arx_on'] else 'OFF ❌'}</b>", parse_mode="HTML")
        return
    if low.startswith("where"):
        sp = low.split()
        if len(sp) > 1 and sp[1] in ("gp", "ch", "gpch", "any"):
            with DB_LOCK:
                DB["arx_scope"] = sp[1]
                save_db()
        bot.reply_to(m, f"✅ Auto React Scope: <code>{DB.get('arx_scope','gpch')}</code> (<code>gp</code>|<code>ch</code>|<code>gpch</code>|<code>any</code>)", parse_mode="HTML")
        return
    if not arg:
        cfg = DB.get("arx_emoji") or {}
        em = f'<tg-emoji emoji-id="{esc(cfg["cid"])}">{esc(cfg.get("em") or "✨")}</tg-emoji>' if cfg.get("cid") else esc(cfg.get("em") or "မသတ်မှတ်ရသေး")
        st = "ON ✅" if DB.get("arx_on") else "OFF ❌"
        bot.reply_to(m, f"🤖 Auto React: <b>{st}</b> | Emoji: {em} | Scope: <code>{DB.get('arx_scope','gpch')}</code>\nသုံးပုံ: <code>/autoreact ❤️</code> | <code>on</code> | <code>off</code> | <code>del</code>\n<code>/autoreact where gp|ch|gpch|any</code> | Reply <code>/unreact</code>", parse_mode="HTML")
        return
    ws = re.match(r"^(?:[ \t\xa0]*\r?\n|[ \t\xa0]+)", after)
    pos = (cm0.end() + ws.end()) if (cm0 and ws) else 0
    u16, b16 = _u16(raw[:pos]), raw.encode("utf-16-le")
    cid, em_txt = None, None
    for e in (getattr(m, "entities", None) or []):
        if e.type == "custom_emoji" and e.offset == u16 and getattr(e, "custom_emoji_id", None):
            em_txt = b16[e.offset * 2 : (e.offset + e.length) * 2].decode("utf-16-le", "ignore")
            cid = str(e.custom_emoji_id)
            break
    if not cid:
        em_txt = arg.split()[0]
    with DB_LOCK:
        DB["arx_emoji"] = {"em": em_txt, "cid": cid}
        DB["arx_on"] = True
        save_db()
    disp = f'<tg-emoji emoji-id="{esc(cid)}">{esc(em_txt or "✨")}</tg-emoji>' if cid else esc(em_txt)
    bot.reply_to(m, f"✅ Auto React: <b>ON</b> — {disp} (Scope: <code>{DB.get('arx_scope','gpch')}</code>)", parse_mode="HTML")

@bot.message_handler(commands=["delautoreact", "clearautoreact"])
def cmd_delarx(m):
    if not _can_cfg(m): return
    with DB_LOCK:
        DB.pop("arx_emoji", None)
        DB["arx_on"] = False
        save_db()
    bot.reply_to(m, "🗑 Auto React Emoji ဖျက်ပြီး ပိတ်လိုက်ပါပြီ။")

@bot.message_handler(commands=["unreact"])
def cmd_unreact(m):
    if not _can_cfg(m): return
    rm = getattr(m, "reply_to_message", None)
    if not rm:
        bot.reply_to(m, "Reaction ဖျက်ချင်တဲ့ Post ကို Reply ထောက်ပြီး <code>/unreact</code> ပို့ပါ။", parse_mode="HTML")
        return
    try:
        r = requests.post(f"https://api.telegram.org/bot{bot.token}/setMessageReaction",
            json={"chat_id": m.chat.id, "message_id": rm.message_id, "reaction": []}, timeout=5)
        if r.status_code == 200 and r.json().get("ok"):
            bot.reply_to(m, "✅ Bot Reaction ဖျက်ပြီးပါပြီ။")
        else:
            bot.reply_to(m, f"❌ ဖျက်မရပါ: <code>{esc(r.text[:180])}</code>", parse_mode="HTML")
    except Exception as e:
        bot.reply_to(m, f"❌ Error: <code>{esc(e)}</code>", parse_mode="HTML")

@bot.message_handler(
    content_types=["photo","video","document","animation","audio","voice","video_note","sticker"],
    func=lambda m: not (getattr(m, "caption", None) or "").strip()
)
def on_arx_media(m):
    try_autoreact(m)

if hasattr(bot, "channel_post_handler"):
    @bot.channel_post_handler(content_types=["text","photo","video","document","animation","audio","voice","video_note","sticker"])
    def on_arx_ch(m):
        try_autoreact(m)

@bot.message_handler(commands=["filter"])
def cmd_filter(m):
    if not _can_cfg(m): return
    raw = m.text or ""
    cm = re.match(r"^/\S+(?:[ \t]*\r?\n|[ \t]+)", raw)
    if not cm:
        bot.reply_to(m, "<b>/filter</b> သုံးပုံ:\n• <code>/filter price 2500 ks</code>\n• <code>/filter hi bro | Welcome!</code>\n• စာကို Reply ပြီး <code>/filter price</code>\n• <code>/filters</code> | <code>/delfilter price</code> | <code>/clearfilters</code>", parse_mode="HTML")
        return
    rest, rm = raw[cm.end():], getattr(m, "reply_to_message", None)
    if rm and (getattr(rm, "text", None) or getattr(rm, "caption", None)) and rest.strip() and "|" not in rest:
        trig = rest.strip()
        val = ent_html(rm.text or rm.caption, rm.entities if rm.text else rm.caption_entities, 0)
    elif "|" in rest:
        bar = raw.find("|", cm.end())
        trig, rs = raw[cm.end():bar].strip(), bar + 1
        while rs < len(raw) and raw[rs] in " \t": rs += 1
        if rs < len(raw) and raw[rs] == "\r": rs += 1
        if rs < len(raw) and raw[rs] == "\n": rs += 1
        val = ent_html(raw, m.entities, _u16(raw[:rs]))
    else:
        sm = re.match(r'"([^"]+)"(?:[ \t]+|\r?\n)', rest) or re.match(r"(\S+)(?:[ \t]+|\r?\n)", rest)
        if not sm:
            bot.reply_to(m, "သုံးပုံ: <code>/filter [စာလုံး] [Reply စာသား]</code>", parse_mode="HTML")
            return
        trig = sm.group(1).strip()
        val = ent_html(raw, m.entities, _u16(raw[:cm.end() + sm.end()]))
    k = trig.lower()
    if not k or not val.strip():
        bot.reply_to(m, "❌ Text နဲ့ Reply ၂ ခုလုံး ထည့်ပေးပါ။")
        return
    with DB_LOCK:
        fs = DB.setdefault("filters", {})
        old = fs.get(k)
        fs[k] = val
        save_db()
    try:
        bot.reply_to(m, f"✅ Filter <code>{esc(k)}</code> သိမ်းပြီး:\n\n{val}", parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        with DB_LOCK:
            if old is None: fs.pop(k, None)
            else: fs[k] = old
            save_db()
        bot.reply_to(m, f"❌ Error: <code>{esc(e)}</code>", parse_mode="HTML")

@bot.message_handler(commands=["filters", "delfilter", "stop", "unfilter", "clearfilters"])
def cmd_flt_mgr(m):
    if not _can_cfg(m): return
    cmd = (m.text or "").split()[0].lstrip("/").split("@")[0].lower()
    fs = DB.get("filters") or {}
    if cmd == "filters":
        if not fs:
            bot.reply_to(m, "Filter မရှိသေးပါ။")
            return
        bot.reply_to(m, f"📋 <b>Filters ({len(fs)}):</b>\n" + "\n".join(f"• <code>{esc(k)}</code>" for k in sorted(fs)), parse_mode="HTML")
        return
    if cmd == "clearfilters":
        with DB_LOCK:
            DB.pop("filters", None)
            save_db()
        bot.reply_to(m, "✅ Filter အားလုံး ဖျက်ပြီးပါပြီ။")
        return
    k = re.sub(r"^/\S+", "", m.text or "", count=1).strip().lower()
    if not k:
        bot.reply_to(m, f"သုံးပုံ: <code>/{cmd} [စာလုံး]</code>", parse_mode="HTML")
        return
    with DB_LOCK:
        removed = (DB.get("filters") or {}).pop(k, None)
        if removed is not None: save_db()
    if removed is not None:
        bot.reply_to(m, f"✅ Filter <code>{esc(k)}</code> ဖျက်ပြီးပါပြီ။", parse_mode="HTML")
    else:
        bot.reply_to(m, f"❌ Filter <code>{esc(k)}</code> မတွေ့ပါ။", parse_mode="HTML")

def try_filter(m, txt):
    fs = dict(DB.get("filters") or {})
    if not fs: return False
    low = (txt or "").lower()
    for k, v in sorted(fs.items(), key=lambda x: -len(x[0])):
        if not k: continue
        hit = bool(re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", low)) if re.fullmatch(r"[a-z0-9_ ]+", k) else (k in low)
        if hit:
            try:
                bot.reply_to(m, v, parse_mode="HTML", disable_web_page_preview=True)
                return True
            except Exception:
                return False
    return False


# ML_SRV_START
from concurrent.futures import ThreadPoolExecutor

_MP_URL = "https://api.mobapay.com/api/app_shop"
_MP_HDR = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36",
    "Origin": "https://www.mobapay.com",
    "Referer": "https://www.mobapay.com/",
}
_CC_MAP = {
    "MM": "Myanmar (Burma)", "ID": "Indonesia", "PH": "Philippines", "MY": "Malaysia",
    "SG": "Singapore", "TH": "Thailand", "VN": "Vietnam", "KH": "Cambodia",
    "LA": "Laos", "BN": "Brunei", "RU": "Russia", "BR": "Brazil",
    "US": "United States", "TR": "Turkey", "JP": "Japan", "KR": "South Korea",
    "TW": "Taiwan", "HK": "Hong Kong", "IN": "India", "BD": "Bangladesh",
    "NP": "Nepal", "PK": "Pakistan", "CN": "China", "AU": "Australia",
    "GB": "United Kingdom", "DE": "Germany", "FR": "France", "CA": "Canada",
    "MX": "Mexico", "AR": "Argentina", "CL": "Chile", "CO": "Colombia",
    "PE": "Peru", "KZ": "Kazakhstan", "UA": "Ukraine", "BY": "Belarus",
    "UZ": "Uzbekistan", "SA": "Saudi Arabia", "AE": "United Arab Emirates", "EG": "Egypt",
}

def _mp_fetch_one(uid, zone, cc):
    try:
        r = requests.get(
            _MP_URL,
            params={
                "app_id": "100000", "game_user_key": str(uid), "game_server_key": str(zone),
                "country": cc, "language": "en", "network": "", "net": "",
                "coupon_id": "", "shop_id": "1001",
            },
            headers=_MP_HDR, timeout=8,
        )
        j = r.json() if r.status_code == 200 else {}
        data = j.get("data") or {}
        ui = data.get("user_info") or {}
        ok = (j.get("code") == 0 and ui.get("code") == 0 and bool(ui.get("user_name")))
        reg = (
            ui.get("create_role_country") or ui.get("country") or
            ui.get("reg_country") or ui.get("region") or data.get("country") or ""
        )
        return {"ok": ok, "name": str(ui.get("user_name") or "").strip(), "cc": str(reg).strip().upper(), "raw": data}
    except Exception as e:
        return {"ok": False, "name": "", "cc": "", "err": str(e)}

def check_ml_server(uid, zone):
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_ph = ex.submit(_mp_fetch_one, uid, zone, "PH")
        f_ru = ex.submit(_mp_fetch_one, uid, zone, "RU")
        r_ph, r_ru = f_ph.result(), f_ru.result()
    src = r_ph if r_ph["ok"] else (r_ru if r_ru["ok"] else None)
    if not src:
        return None
    cc = r_ph["cc"] or r_ru["cc"]
    reg = _CC_MAP.get(cc, cc) if cc else "Unknown"
    return {"name": src["name"], "id": str(uid), "server": str(zone), "cc": cc, "region": reg}

def extract_ml_pairs(txt):
    s = (txt or "").strip()
    s = re.sub(r"^(?:[./!]?(?:ml|mlbb|check|server|srv)(?:@\S+)?)\s+", "", s, flags=re.I)
    pat = re.compile(r"(?<!\d)(\d{6,12})(?:[\s\-/:,|]+|\s*\(\s*|\s*(?:server|zone|sv)\s*[:=\-]?\s*)(\d{4,6})\s*\)?(?!\d)", re.I)
    out, seen = [], set()
    for m in pat.finditer(s):
        pair = (m.group(1), m.group(2))
        if pair not in seen:
            seen.add(pair)
            out.append(pair)
        if len(out) >= 5:
            break
    return out
DEF_SRV_TPL = (
    "🔎 <b>MLBB Server Checker</b>\n"
    "━━━━━━━━━━━━━━━\n"
    "👤 Name : <code>{name}</code>\n"
    "🆔 ID : <code>{id}</code>\n"
    "🌐 Server : <code>({server})</code>\n"
    "🏳️ Region : <b>{region}</b>"
)

def _fmt_srv(res):
    tpl = DB.get("tpl_server") or DEF_SRV_TPL
    return (
        tpl.replace("{name}", esc(res["name"]))
           .replace("{ign}", esc(res["name"]))
           .replace("{id}", esc(res["id"]))
           .replace("{server}", esc(res["server"]))
           .replace("{zone}", esc(res["server"]))
           .replace("{region}", esc(res["region"]))
           .replace("{cc}", esc(res["cc"] or "??"))
    )

def _send_srv_pairs(m, pairs):
    for uid, zone in pairs:
        res = check_ml_server(uid, zone)
        if not res:
            bot.reply_to(m, f"❌ Account မတွေ့ပါ: <code>{esc(uid)} ({esc(zone)})</code>", parse_mode="HTML")
            continue
        txt = _fmt_srv(res)
        mk = json.dumps({"inline_keyboard": [[{"text": "📋 Copy", "copy_text": {"text": f"{uid} ({zone})"}}]]})
        try:
            bot.reply_to(m, txt, parse_mode="HTML", reply_markup=mk, disable_web_page_preview=True)
        except Exception:
            bot.reply_to(m, txt, parse_mode="HTML", disable_web_page_preview=True)

def try_ml_server(m, txt):
    pairs = extract_ml_pairs(txt)
    if not pairs:
        return False
    _send_srv_pairs(m, pairs)
    return True


@bot.message_handler(commands=["setservertpl"])
def cmd_set_srv_tpl(m):
    if not _can_cfg(m): return
    raw = m.text or ""
    cm = re.match(r"^/\S+(?:[ \t]*\r?\n|[ \t]+)?", raw)
    body = raw[cm.end():] if cm else ""
    rm = getattr(m, "reply_to_message", None)
    if body.strip().lower() in ("reset", "default", "clear"):
        with DB_LOCK:
            DB.pop("tpl_server", None)
            save_db()
        bot.reply_to(m, "✅ Server Checker Template မူလပြန်ထားပြီးပါပြီ။")
        return
    if body.strip():
        val = ent_html(raw, m.entities, _u16(raw[:cm.end()]))
    elif rm and (getattr(rm, "text", None) or getattr(rm, "caption", None)):
        val = ent_html(rm.text or rm.caption, rm.entities if rm.text else rm.caption_entities, 0)
    else:
        bot.reply_to(m, "သုံးပုံ: <code>/setservertpl [စာ]</code> (သို့ Reply / <code>reset</code>)\nVars: <code>{name}</code> <code>{id}</code> <code>{server}</code> <code>{region}</code>", parse_mode="HTML")
        return
    with DB_LOCK:
        old = DB.get("tpl_server")
        DB["tpl_server"] = val
        save_db()
    try:
        demo = _fmt_srv({"name": "Demo Player", "id": "881608624", "server": "12487", "cc": "MM", "region": "Myanmar (Burma)"})
        bot.reply_to(m, f"✅ ပြောင်းပြီး:\n\n{demo}", parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        with DB_LOCK:
            if old is None: DB.pop("tpl_server", None)
            else: DB["tpl_server"] = old
            save_db()
        bot.reply_to(m, f"❌ Error: <code>{esc(e)}</code>", parse_mode="HTML")


# ML_SRV_END


# FIX_EXTRA_START
from concurrent.futures import ThreadPoolExecutor

def _can_cfg(m):
    uid = getattr(getattr(m, "from_user", None), "id", None)
    if uid == OWNER_ID or (uid and uid in (DB.get("admins") or [])):
        return True
    if getattr(m, "chat", None) and m.chat.type in ("group", "supergroup"):
        return _is_msg_admin(m)
    return False

@bot.message_handler(commands=["addadmin", "deladmin", "admins"])
def cmd_admins(m):
    if not _is_owner(m): return
    cmd = (m.text or "").split()[0].lstrip("/").split("@")[0].lower()
    arg = re.sub(r"^/\S+", "", m.text or "", count=1).strip()
    if cmd == "admins":
        ads = DB.get("admins") or []
        bot.reply_to(m, f"👑 Owner: <code>{OWNER_ID}</code>\n👮 Admins: <code>{ads}</code>", parse_mode="HTML")
        return
    if not arg.isdigit():
        rm = getattr(m, "reply_to_message", None)
        uid = getattr(getattr(rm, "from_user", None), "id", None) if rm else None
    else:
        uid = int(arg)
    if not uid:
        bot.reply_to(m, f"သုံးပုံ: <code>/{cmd} 123456789</code> (သို့ User ကို Reply)", parse_mode="HTML")
        return
    with DB_LOCK:
        ads = list(DB.get("admins") or [])
        if cmd == "addadmin" and uid not in ads: ads.append(uid)
        if cmd == "deladmin" and uid in ads: ads.remove(uid)
        DB["admins"] = ads
        save_db()
    bot.reply_to(m, f"✅ Updated Admins: <code>{ads}</code>", parse_mode="HTML")

def _parse_mp_status(raw):
    si = (raw or {}).get("shop_info") or {}
    shelves = {}
    items = []
    for g in (si.get("good_list") or []):
        items.append(("", g))
    for sh in (si.get("shelf_location") or []):
        st = str(sh.get("title") or sh.get("name") or "").lower()
        sid = sh.get("id")
        if sid is not None: shelves[str(sid)] = st
        for g in (sh.get("goods") or sh.get("good_list") or []):
            items.append((st, g))
    out, pri = {}, {}
    def _set(k, val, p):
        if p >= pri.get(k, -1):
            out[k] = val
            pri[k] = p
    for sh_t, g in items:
        tl = str(g.get("title") or g.get("name") or "").strip().lower()
        sh_name = sh_t or shelves.get(str(g.get("shelf_location") or ""), "")
        gl = g.get("goods_limit")
        has_lim = isinstance(gl, dict) and ("reached_limit" in gl)
        avail = (not bool(gl.get("reached_limit"))) if has_lim else True
        if "twilight" in tl:
            _set("twilight", avail, 2 if has_lim else 1)
        elif "weekly" in tl and "elite" in tl:
            _set("weekly_elite", avail, 2 if has_lim else 1)
        elif "monthly" in tl and "epic" in tl:
            _set("monthly_epic", avail, 2 if has_lim else 1)
        is_2x = (
            bool(re.search(r"(\d+)\s*\+\s*\1\b", tl))
            or any(w in tl for w in ("double", "2x", "first"))
            or any(w in sh_name for w in ("double", "2x", "first", "bonus"))
            or (has_lim and ("diamond" in tl or re.fullmatch(r"\d+", tl)))
        )
        if is_2x:
            mn = re.search(r"(?<!\d)(500|250|150|50)(?!\d)", tl)
            if mn:
                _set("d" + mn.group(1), avail, 2 if has_lim else 1)
    return out, pri, bool(items)

def check_ml_status(uid, zone):
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_ph = ex.submit(_mp_fetch_one, uid, zone, "PH")
        f_ru = ex.submit(_mp_fetch_one, uid, zone, "RU")
        r_ph, r_ru = f_ph.result(), f_ru.result()
    src = r_ph if r_ph["ok"] else (r_ru if r_ru["ok"] else None)
    if not src:
        return None
    s_ph, p_ph, has_ph = _parse_mp_status(r_ph.get("raw")) if r_ph["ok"] else ({}, {}, False)
    s_ru, p_ru, has_ru = _parse_mp_status(r_ru.get("raw")) if r_ru["ok"] else ({}, {}, False)
    merged = {}
    has_any = has_ph or has_ru
    for k in ("twilight", "weekly_elite", "monthly_epic", "d50", "d150", "d250", "d500"):
        if k in s_ph and k in s_ru:
            merged[k] = s_ph[k] if p_ph.get(k, 0) >= p_ru.get(k, 0) else s_ru[k]
        elif k in s_ph:
            merged[k] = s_ph[k]
        elif k in s_ru:
            merged[k] = s_ru[k]
        else:
            merged[k] = False if has_any else None
    cc = r_ph["cc"] or r_ru["cc"]
    reg = _CC_MAP.get(cc, cc) if cc else "Unknown"
    return {"name": src["name"], "id": str(uid), "server": str(zone), "cc": cc, "region": reg, "st": merged}

DEF_STATUS_TPL = (
    "🔎 <b>Status Checker</b>\n"
    "━━━━━━━━━━━━━━━\n"
    "👤 Name : <code>{name}</code>\n"
    "🆔 ID : <code>{id}</code>\n"
    "🌐 Server : <code>({server})</code>\n"
    "🏳️ Region : <b>{region}</b>\n"
    "━━━━━━━━━━━━━━━\n"
    "Twilight Pass : {twilight}\n"
    "Weekly Elite Bundle : {weekly_elite}\n"
    "Monthly Epic Bundle : {monthly_epic}\n\n"
    "💎 <b>Double Diamonds (2x)</b>\n"
    "• 50 Diamonds : {d50}\n"
    "• 150 Diamonds : {d150}\n"
    "• 250 Diamonds : {d250}\n"
    "• 500 Diamonds : {d500}"
)

def _fmt_status(res):
    tpl = DB.get("tpl_status") or DEF_STATUS_TPL
    ok_ic = DB.get("ic_ok") or "✅"
    no_ic = DB.get("ic_no") or "❌"
    def _ic(v): return "❓" if v is None else (ok_ic if v else no_ic)
    st = res["st"]
    out = (
        tpl.replace("{name}", esc(res["name"]))
           .replace("{ign}", esc(res["name"]))
           .replace("{id}", esc(res["id"]))
           .replace("{server}", esc(res["server"]))
           .replace("{zone}", esc(res["server"]))
           .replace("{region}", esc(res["region"]))
           .replace("{cc}", esc(res["cc"] or "??"))
    )
    for k in ("twilight", "weekly_elite", "monthly_epic", "d50", "d150", "d250", "d500"):
        out = out.replace("{" + k + "}", _ic(st.get(k)))
    return out

def _send_status_pairs(m, pairs):
    for uid, zone in pairs:
        res = check_ml_status(uid, zone)
        if not res:
            bot.reply_to(m, f"❌ Account မတွေ့ပါ: <code>{esc(uid)} ({esc(zone)})</code>", parse_mode="HTML")
            continue
        txt = _fmt_status(res)
        mk = json.dumps({"inline_keyboard": [[{"text": "📋 Copy", "copy_text": {"text": f"{uid} ({zone})"}}]]})
        try:
            bot.reply_to(m, txt, parse_mode="HTML", reply_markup=mk, disable_web_page_preview=True)
        except Exception:
            bot.reply_to(m, txt, parse_mode="HTML", disable_web_page_preview=True)

def try_ml_status(m, txt):
    if not re.match(r"^[./!](?:status|st)(?:@\S+)?(?:\s+|$)", txt or "", re.I):
        return False
    body = re.sub(r"^[./!](?:status|st)(?:@\S+)?", "", txt or "", count=1, flags=re.I).strip()
    pairs = extract_ml_pairs(body)
    if not pairs and getattr(m, "reply_to_message", None):
        rm = m.reply_to_message
        pairs = extract_ml_pairs(getattr(rm, "text", None) or getattr(rm, "caption", None) or "")
    if not pairs:
        bot.reply_to(m, "သုံးပုံ: <code>/status 881608624 12487</code> (သို့ Reply <code>/status</code>)", parse_mode="HTML")
        return True
    _send_status_pairs(m, pairs)
    return True

@bot.message_handler(commands=["status", "st"])
def cmd_ml_status(m):
    try_ml_status(m, m.text or "")

@bot.message_handler(commands=["setstatustpl", "setok", "setno"])
def cmd_status_cfg(m):
    if not _can_cfg(m): return
    raw = m.text or ""
    cmd = raw.split()[0].lstrip("/").split("@")[0].lower()
    cm = re.match(r"^/\S+(?:[ \t]*\r?\n|[ \t]+)?", raw)
    body = raw[cm.end():] if cm else ""
    rm = getattr(m, "reply_to_message", None)
    k = {"setstatustpl": "tpl_status", "setok": "ic_ok", "setno": "ic_no"}[cmd]
    if body.strip().lower() in ("reset", "default", "clear"):
        with DB_LOCK:
            DB.pop(k, None)
            save_db()
        bot.reply_to(m, f"✅ <code>/{cmd}</code> မူလပြန်ထားပြီးပါပြီ။", parse_mode="HTML")
        return
    if body.strip():
        val = ent_html(raw, m.entities, _u16(raw[:cm.end()]))
    elif rm and (getattr(rm, "text", None) or getattr(rm, "caption", None)):
        val = ent_html(rm.text or rm.caption, rm.entities if rm.text else rm.caption_entities, 0)
    else:
        bot.reply_to(m, f"သုံးပုံ: <code>/{cmd} [စာသား/Emoji]</code> သို့ Reply / <code>reset</code>", parse_mode="HTML")
        return
    with DB_LOCK:
        DB[k] = val
        save_db()
    bot.reply_to(m, f"✅ <code>/{cmd}</code> သိမ်းပြီး:\n{val}", parse_mode="HTML", disable_web_page_preview=True)

_EV_SEEN = {}
def _ev_once(kind, cid, uid):
    now = time.time()
    for k, ts in list(_EV_SEEN.items()):
        if now - ts > 20:
            _EV_SEEN.pop(k, None)
    key = (kind, cid, uid)
    if key in _EV_SEEN:
        return False
    _EV_SEEN[key] = now
    return True

@bot.message_handler(commands=["leaveban", "autoban"])
def cmd_leaveban(m):
    if not _can_cfg(m): return
    arg = re.sub(r"^/\S+", "", m.text or "", count=1).strip().lower()
    if arg in ("on", "off"):
        with DB_LOCK:
            DB["leave_ban_on"] = (arg == "on")
            save_db()
    st = "ON ✅" if DB.get("leave_ban_on", True) else "OFF ❌"
    bot.reply_to(m, f"🔨 Leave Auto Ban: <b>{st}</b>\nသုံးပုံ: <code>/leaveban on</code> | <code>/leaveban off</code>", parse_mode="HTML")

def _do_welcome_user(cid, u, reply_mid=None):
    if DB.get("welcome_off") or not u or getattr(u, "is_bot", False):
        return
    if not _ev_once("wc", cid, u.id):
        return
    kw = {"reply_to_message_id": reply_mid} if reply_mid else {}
    try:
        bot.send_message(cid, render_welcome(u), parse_mode="HTML", disable_web_page_preview=True, **kw)
    except Exception:
        try:
            bot.send_message(cid, render_welcome(u), parse_mode="HTML", disable_web_page_preview=True)
        except Exception as e:
            print("WC_ERR:", e)

def _do_leave_ban(cid, u, actor_id=None):
    if not DB.get("leave_ban_on", True) or not u or getattr(u, "is_bot", False):
        return
    if actor_id is not None and actor_id != u.id:
        return
    if _is_admin(cid, u.id):
        return
    if not _ev_once("lban", cid, u.id):
        return
    try:
        bot.ban_chat_member(cid, u.id)
    except Exception as e:
        print("LBAN_ERR:", e)

@bot.message_handler(content_types=["new_chat_members"])
def on_new_member(m):
    dj = DB.get("joined_del_on", True)
    for u in (getattr(m, "new_chat_members", None) or []):
        _do_welcome_user(m.chat.id, u, None if dj else m.message_id)
    if dj and m.chat.type in ("group", "supergroup"):
        try: bot.delete_message(m.chat.id, m.message_id)
        except Exception as e: print("JDEL_ERR:", e)

@bot.message_handler(content_types=["left_chat_member"])
def on_left_member(m):
    if m.chat.type in ("group", "supergroup"):
        lu = getattr(m, "left_chat_member", None)
        fu = getattr(m, "from_user", None)
        _do_leave_ban(m.chat.id, lu, getattr(fu, "id", None))
        if DB.get("left_del_on", True):
            try: bot.delete_message(m.chat.id, m.message_id)
            except Exception as e: print("LDEL_ERR:", e)

if hasattr(bot, "chat_member_handler"):
    @bot.chat_member_handler()
    def on_chat_member_upd(u):
        if u.chat.type not in ("group", "supergroup"):
            return
        old_st = getattr(u.old_chat_member, "status", "")
        new_st = getattr(u.new_chat_member, "status", "")
        usr = getattr(u.new_chat_member, "user", None)
        actor = getattr(u, "from_user", None)
        if old_st in ("left", "kicked") and new_st == "member":
            _do_welcome_user(u.chat.id, usr)
        elif old_st in ("member", "restricted") and new_st == "left":
            _do_leave_ban(u.chat.id, usr, getattr(actor, "id", None))
# FIX_EXTRA_END



# FINAL_PACK_START
def _copy_mk(val, use_cid=True):
    lbl = DB.get("copy_btn_txt")
    if lbl == "__OFF__":
        return None
    lbl = lbl or "📋 Copy"
    btn = {"text": lbl, "copy_text": {"text": str(val)}}
    cid = DB.get("copy_btn_cid")
    if use_cid and cid:
        btn["icon_custom_emoji_id"] = str(cid)
    return json.dumps({"inline_keyboard": [[btn]]})

def _reply_copy(m, txt, copy_val):
    mk = _copy_mk(copy_val, use_cid=True)
    try:
        bot.reply_to(m, txt, parse_mode="HTML", reply_markup=mk, disable_web_page_preview=True)
        return
    except Exception:
        pass
    if DB.get("copy_btn_cid"):
        try:
            bot.reply_to(m, txt, parse_mode="HTML", reply_markup=_copy_mk(copy_val, use_cid=False), disable_web_page_preview=True)
            return
        except Exception:
            pass
    bot.reply_to(m, txt, parse_mode="HTML", disable_web_page_preview=True)

@bot.message_handler(commands=["setcopy"])
def cmd_setcopy(m):
    if not _can_cfg(m): return
    raw = m.text or ""
    cm = re.match(r"^/\S+(?:[ \t]*\r?\n|[ \t]+)?", raw)
    body = (raw[cm.end():] if cm else "").strip()
    low = body.lower()
    if low in ("reset", "default"):
        with DB_LOCK:
            DB.pop("copy_btn_txt", None)
            DB.pop("copy_btn_cid", None)
            save_db()
        bot.reply_to(m, "✅ Copy ခလုတ် မူလ (<code>📋 Copy</code>) ပြန်ထားပြီးပါပြီ။", parse_mode="HTML")
        return
    if low in ("off", "hide", "none"):
        with DB_LOCK:
            DB["copy_btn_txt"] = "__OFF__"
            DB.pop("copy_btn_cid", None)
            save_db()
        bot.reply_to(m, "✅ Copy ခလုတ် ပိတ်ပြီးပါပြီ။ (ပြန်ဖွင့်ရန် <code>/setcopy reset</code>)", parse_mode="HTML")
        return
    if not body:
        cur = "OFF" if DB.get("copy_btn_txt") == "__OFF__" else (DB.get("copy_btn_txt") or "📋 Copy")
        bot.reply_to(m, f"လက်ရှိ Copy ခလုတ်: <code>{esc(cur)}</code>\nသုံးပုံ: <code>/setcopy 🌸 Copy</code> | <code>off</code> | <code>reset</code>", parse_mode="HTML")
        return
    cid = None
    start_u16 = _u16(raw[:cm.end()])
    for e in (getattr(m, "entities", None) or []):
        if e.type == "custom_emoji" and e.offset >= start_u16 and getattr(e, "custom_emoji_id", None):
            cid = str(e.custom_emoji_id)
            break
    with DB_LOCK:
        DB["copy_btn_txt"] = body[:32]
        if cid: DB["copy_btn_cid"] = cid
        else: DB.pop("copy_btn_cid", None)
        save_db()
    _reply_copy(m, f"✅ Copy ခလုတ် ပြောင်းပြီး: <code>{esc(body[:32])}</code>", "881608624 (12487)")

def _mp_fetch_one(uid, zone, cc):
    try:
        r = requests.get(
            _MP_URL,
            params={
                "app_id": "100000", "game_user_key": str(uid), "game_server_key": str(zone),
                "country": cc, "language": "en", "network": "", "net": "",
                "coupon_id": "", "shop_id": "1001",
            },
            headers=_MP_HDR, timeout=8,
        )
        j = r.json() if r.status_code == 200 else {}
        data = j.get("data") or {}
        ui = data.get("user_info") or {}
        ok = (j.get("code") == 0 and ui.get("code") == 0 and bool(ui.get("user_name")))
        reg = (
            ui.get("create_role_country") or ui.get("create_country") or
            ui.get("country_code") or ui.get("country") or
            ui.get("reg_country") or ui.get("region") or data.get("country") or ""
        )
        return {"ok": ok, "name": str(ui.get("user_name") or "").strip(), "cc": str(reg).strip().upper(), "raw": data}
    except Exception as e:
        return {"ok": False, "name": "", "cc": "", "err": str(e)}

def check_ml_server(uid, zone):
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_ph = ex.submit(_mp_fetch_one, uid, zone, "PH")
        f_ru = ex.submit(_mp_fetch_one, uid, zone, "RU")
        r_ph, r_ru = f_ph.result(), f_ru.result()
    src = r_ph if r_ph["ok"] else (r_ru if r_ru["ok"] else None)
    cc = r_ph["cc"] or r_ru["cc"]
    if (not src) or (not cc):
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_br = ex.submit(_mp_fetch_one, uid, zone, "BR")
            f_id = ex.submit(_mp_fetch_one, uid, zone, "ID")
            r_br, r_id = f_br.result(), f_id.result()
        if not src:
            src = r_br if r_br["ok"] else (r_id if r_id["ok"] else None)
        if not cc:
            cc = r_br["cc"] or r_id["cc"]
    if not src:
        return None
    reg = _CC_MAP.get(cc, cc) if cc else "Unknown"
    return {"name": src["name"], "id": str(uid), "server": str(zone), "cc": cc, "region": reg}

def _send_srv_pairs(m, pairs):
    for uid, zone in pairs:
        res = check_ml_server(uid, zone)
        if not res:
            bot.reply_to(m, f"❌ Account မတွေ့ပါ: <code>{esc(uid)} ({esc(zone)})</code>", parse_mode="HTML")
            continue
        _reply_copy(m, _fmt_srv(res), f"{uid} ({zone})")

def _send_status_pairs(m, pairs):
    for uid, zone in pairs:
        res = check_ml_status(uid, zone)
        if not res:
            bot.reply_to(m, f"❌ Account မတွေ့ပါ: <code>{esc(uid)} ({esc(zone)})</code>", parse_mode="HTML")
            continue
        _reply_copy(m, _fmt_status(res), f"{uid} ({zone})")

@bot.message_handler(commands=["ml", "check", "server", "srv"])
def cmd_ml_srv(m):
    pairs = extract_ml_pairs(m.text or "")
    if not pairs and getattr(m, "reply_to_message", None):
        rm = m.reply_to_message
        pairs = extract_ml_pairs(getattr(rm, "text", None) or getattr(rm, "caption", None) or "")
    if not pairs:
        bot.reply_to(m, "သုံးပုံ: <code>/ml 881608624 12487</code> (သို့ Reply <code>/ml</code>)", parse_mode="HTML")
        return
    _send_srv_pairs(m, pairs)

@bot.edited_message_handler(
    content_types=["text", "photo", "video", "document"],
    func=lambda m: bool(((getattr(m, "text", None) or getattr(m, "caption", None)) or "").strip())
)
def on_edit_ml(m):
    txt = (getattr(m, "text", None) or getattr(m, "caption", None) or "").strip()
    if try_ml_status(m, txt):
        return
    try_ml_server(m, txt)

@bot.message_handler(commands=["calc", "calculator"])
def cmd_calc(m):
    arg = re.sub(r"^/\S+", "", m.text or "", count=1).strip().rstrip("=").strip()
    if not arg:
        bot.reply_to(m, "သုံးပုံ: <code>1+2</code> တိုက်ရိုက်ပို့ (သို့ <code>/calc (1000+500)*2</code>)", parse_mode="HTML")
        return
    try:
        expr = re.sub(r"(?<=[\d\)])\s*[xX]\s*(?=[\d\(])", "*", arg)
        res = calc_expr(expr)
        _reply_copy(m, f"🧮 <code>{esc(arg)}</code> = <b>{esc(res)}</b>", str(res).replace(",", ""))
    except Exception:
        bot.reply_to(m, "❌ တွက်ချက်မှု ပုံစံ မမှန်ပါ။")

def try_auto_calc(m, txt):
    if not getattr(m, "text", None):
        return False
    raw_s = txt.strip()
    if not raw_s or len(raw_s) > 80:
        return False
    if re.search(r"\d+\s*[\(\[]\d{4,6}[\)\]]", raw_s):
        return False
    if re.fullmatch(r"(?:[1-9]\d{6,11}[-/]\d{4,6}|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}|09[-\s]\d{6,10})", raw_s):
        return False
    disp = raw_s.rstrip("=").strip()
    expr = re.sub(r"(?<=[\d\)])\s*[xX]\s*(?=[\d\(])", "*", disp)
    norm = expr.replace(",", "").replace("×", "*").replace("÷", "/").replace("−", "-").replace("–", "-").replace("—", "-")
    if not re.fullmatch(r"[\d\s.()+\-*/%]+", norm):
        return False
    if not re.search(r"[\d\)]\s*[+\-*/%]\s*[\d\(]", norm):
        return False
    try:
        res = calc_expr(norm)
        if res is None:
            return False
        sp = " = " if " " in disp else "="
        _reply_copy(m, f"{esc(disp)}{sp}<code>{esc(res)}</code>", str(res).replace(",", ""))
        return True
    except Exception:
        return False

@bot.message_handler(commands=["settings", "config"])
def cmd_settings(m):
    if not _can_cfg(m): return
    cid = str(m.chat.id if m.chat.type in ("group", "supergroup") else (DB.get("last_gp") or ""))
    sc = (DB.get("sched") or {}).get(cid, {}) if cid else {}
    yn = lambda v: "ON ✅" if v else "OFF ❌"
    arx_cfg = DB.get("arx_emoji") or {}
    arx_em = arx_cfg.get("em") or "-"
    cp_lbl = "OFF ❌" if DB.get("copy_btn_txt") == "__OFF__" else (DB.get("copy_btn_txt") or "📋 Copy")
    txt = (
        "⚙️ <b>Bot3 Settings Overview</b>\n"
        "━━━━━━━━━━━━━━━\n"
        f"🚫 Forward Block : <b>{yn(DB.get('fwd_block_on', True))}</b>\n"
        f"🧹 Joined Delete : <b>{yn(DB.get('joined_del_on', True))}</b>\n"
        f"🧹 Left Delete : <b>{yn(DB.get('left_del_on', True))}</b>\n"
        f"🔨 Leave Auto Ban : <b>{yn(DB.get('leave_ban_on', True))}</b>\n"
        f"👋 Welcome : <b>{yn(not DB.get('welcome_off'))}</b>\n"
        f"💬 React Reply : <b>{yn(not DB.get('react_off'))}</b> ({len(DB.get('react_map') or {})} rules | {DB.get('react_who','admin')})\n"
        f"🤖 Auto React : <b>{yn(DB.get('arx_on'))}</b> ({esc(arx_em)} | {DB.get('arx_scope','gpch')})\n"
        f"📌 Filters : <b>{len(DB.get('filters') or {})}</b> ခု\n"
        f"🕒 Auto Open / Close : <code>{sc.get('open') or 'OFF'}</code> / <code>{sc.get('close') or 'OFF'}</code>\n"
        f"🌍 Timezone : <code>UTC{DB.get('tz_offset', 6.5):+g}</code> (အခု <code>{_now_dt().strftime('%H:%M')}</code>)\n"
        f"📋 Copy Button : <code>{esc(cp_lbl)}</code>\n"
        f"👮 Extra Admins : <b>{len(DB.get('admins') or [])}</b> ဦး"
    )
    bot.reply_to(m, txt, parse_mode="HTML")

@bot.message_handler(commands=["id", "myid"])
def cmd_id(m):
    u = getattr(m, "from_user", None)
    rm = getattr(m, "reply_to_message", None)
    lines = [
        f"💬 Chat ID: <code>{m.chat.id}</code> (<code>{m.chat.type}</code>)",
        f"👤 Your ID: <code>{getattr(u, 'id', '-')}</code>",
    ]
    if rm and getattr(rm, "from_user", None):
        lines.append(f"↩️ Reply User ID: <code>{rm.from_user.id}</code>")
    cids = []
    for msg in (m, rm):
        if not msg: continue
        for e in (getattr(msg, "entities", None) or getattr(msg, "caption_entities", None) or []):
            if e.type == "custom_emoji" and getattr(e, "custom_emoji_id", None):
                if str(e.custom_emoji_id) not in cids:
                    cids.append(str(e.custom_emoji_id))
    if cids:
        lines.append("✨ Custom Emoji IDs:\n" + "\n".join(f"• <code>{esc(c)}</code>" for c in cids[:10]))
    bot.reply_to(m, "\n".join(lines), parse_mode="HTML")

@bot.message_handler(commands=["start", "help"])
def cmd_help(m):
    txt = (
        "🤖 <b>Bot3 All-in-One Commands</b>\n"
        "━━━━━━━━━━━━━━━\n"
        "<b>🔎 MLBB Checkers</b>\n"
        "• <code>/ml 881608624 12487</code> (သို့ တိုက်ရိုက် <code>ID (Server)</code>)\n"
        "• <code>/status 881608624 12487</code> (သို့ <code>/st</code> / <code>.status</code>)\n"
        "• <code>/setservertpl</code> | <code>/setstatustpl</code> | <code>/setok</code> | <code>/setno</code> | <code>/setcopy</code>\n\n"
        "<b>🛡️ Group Moderation</b>\n"
        "• <code>/forwardblock on|off</code> — Forward Block\n"
        "• <code>/joineddelete on|off</code> — Joined Message ဖျက်\n"
        "• <code>/leftdelete on|off</code> — Left Message ဖျက်\n"
        "• <code>/leaveban on|off</code> — ထွက်သွားရင် Auto Ban\n"
        "• <code>/setwelcome [စာ]</code> — Welcome (<code>on|off|reset</code>)\n\n"
        "<b>🏪 Shop Open / Close</b>\n"
        "• <code>/open</code> | <code>/closed</code> — ချက်ချင်း ဖွင့်/ပိတ်\n"
        "• <code>/setopen 08:00</code> | <code>/setclose 23:00</code> — Auto Schedule\n"
        "• <code>/setopentxt</code> | <code>/setclosetxt</code> | <code>/settz +6.5</code>\n\n"
        "<b>✨ React &amp; Filter</b>\n"
        "• <code>/setreact ❤️ done</code> | <code>/reacts</code> | <code>/delreact</code> | <code>/clearreacts</code> | <code>/setreactwho</code>\n"
        "• <code>/autoreact ❤️</code> | <code>on|off|del</code> | <code>where gp|ch|gpch|any</code> | Reply <code>/unreact</code>\n"
        "• <code>/filter key reply</code> | <code>/filters</code> | <code>/delfilter</code> | <code>/clearfilters</code>\n\n"
        "<b>🧮 Tools &amp; Admin</b>\n"
        "• <code>/calc 1250*3</code> (သို့ တိုက်ရိုက် <code>1+2</code>)\n"
        "• <code>/settings</code> | <code>/id</code> | <code>/addadmin</code> | <code>/deladmin</code> | <code>/admins</code>"
    )
    bot.reply_to(m, txt, parse_mode="HTML")
# FINAL_PACK_END


# REGION_API_START
_REG_NAME_MAP = {
    "myanmar": ("MM", "Myanmar (Burma)"), "burma": ("MM", "Myanmar (Burma)"),
    "indonesia": ("ID", "Indonesia"), "malaysia": ("MY", "Malaysia"),
    "singapore": ("SG", "Singapore"), "singapura": ("SG", "Singapore"),
    "philippines": ("PH", "Philippines"), "filipina": ("PH", "Philippines"),
    "thailand": ("TH", "Thailand"), "vietnam": ("VN", "Vietnam"),
    "cambodia": ("KH", "Cambodia"), "kamboja": ("KH", "Cambodia"),
    "laos": ("LA", "Laos"), "brunei": ("BN", "Brunei"),
    "russia": ("RU", "Russia"), "rusia": ("RU", "Russia"),
    "brazil": ("BR", "Brazil"), "brasil": ("BR", "Brazil"),
    "united states": ("US", "United States"), "usa": ("US", "United States"),
    "amerika serikat": ("US", "United States"), "turkey": ("TR", "Turkey"),
    "turki": ("TR", "Turkey"), "japan": ("JP", "Japan"), "jepang": ("JP", "Japan"),
    "south korea": ("KR", "South Korea"), "korea selatan": ("KR", "South Korea"),
    "india": ("IN", "India"), "bangladesh": ("BD", "Bangladesh"),
    "nepal": ("NP", "Nepal"), "pakistan": ("PK", "Pakistan"),
    "china": ("CN", "China"), "tiongkok": ("CN", "China"),
    "taiwan": ("TW", "Taiwan"), "hong kong": ("HK", "Hong Kong"),
    "australia": ("AU", "Australia"), "united kingdom": ("GB", "United Kingdom"),
    "inggris": ("GB", "United Kingdom"), "germany": ("DE", "Germany"),
    "jerman": ("DE", "Germany"), "france": ("FR", "France"), "prancis": ("FR", "France"),
    "canada": ("CA", "Canada"), "kanada": ("CA", "Canada"),
}

def _norm_reg(val):
    s = re.sub(r"<[^>]+>", "", str(val or "")).strip()
    if not s or s.lower() in ("unknown", "none", "null", "n/a", "-", "error", "undefined"):
        return "", ""
    up = s.upper()
    if len(up) == 2 and up in _CC_MAP:
        return up, _CC_MAP[up]
    lo = s.lower()
    if lo in _REG_NAME_MAP:
        return _REG_NAME_MAP[lo]
    for k, v in _REG_NAME_MAP.items():
        if k in lo:
            return v
    return "", s

def _reg_from_yanjie(uid, zone):
    try:
        r = requests.get(
            "https://yanjiestore.com/submitt.php",
            params={"ID": str(uid), "server": str(zone)},
            headers={"User-Agent": _MP_HDR["User-Agent"]},
            timeout=6,
        )
        if r.status_code != 200:
            return "", ""
        m = re.search(r"(?:Akun Dibuat Negara|Country|Region)\s*[:\-]\s*([^<\n\r]+)", r.text, re.I)
        return _norm_reg(m.group(1)) if m else ("", "")
    except Exception:
        return "", ""

def _reg_from_moogold(uid, zone):
    try:
        r = requests.post(
            "https://moogold.com/wp-content/plugins/id-validation-new/id-validation-ajax.php",
            data={
                "attribute_amount": "Weekly Pass",
                "text-5f6f144f8ffee": str(uid),
                "text-1601115253775": str(zone),
                "quantity": "1",
                "add-to-cart": "15145",
                "product_id": "15145",
                "variation_id": "4690783",
            },
            headers={
                "User-Agent": _MP_HDR["User-Agent"],
                "Referer": "https://moogold.com/product/mobile-legends/",
                "X-Requested-With": "XMLHttpRequest",
            },
            timeout=6,
        )
        if r.status_code != 200:
            return "", ""
        txt = r.text
        try:
            j = r.json()
            txt = str(j.get("message") or j.get("data") or txt)
        except Exception:
            pass
        m = re.search(r"(?:Country|Region|Server)\s*[:\-]\s*([^<\n\r]+)", txt, re.I)
        if m and not re.fullmatch(r"\d+", m.group(1).strip()):
            return _norm_reg(m.group(1))
        return "", ""
    except Exception:
        return "", ""

def _reg_from_isan(uid, zone):
    try:
        r = requests.get(
            "https://api.isan.eu.org/nickname/ml",
            params={"id": str(uid), "zone": str(zone)},
            headers={"User-Agent": _MP_HDR["User-Agent"]},
            timeout=6,
        )
        if r.status_code != 200:
            return "", ""
        j = r.json()
        for k in ("country", "region", "reg", "create_country"):
            if j.get(k):
                cc, reg = _norm_reg(j.get(k))
                if reg:
                    return cc, reg
        return "", ""
    except Exception:
        return "", ""

def _fetch_region_multi(uid, zone):
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = [
            ex.submit(_reg_from_yanjie, uid, zone),
            ex.submit(_reg_from_moogold, uid, zone),
            ex.submit(_reg_from_isan, uid, zone),
        ]
        for f in futs:
            try:
                cc, reg = f.result()
                if reg:
                    return cc, reg
            except Exception:
                pass
    return "", "Unknown"

def check_ml_server(uid, zone):
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_ph = ex.submit(_mp_fetch_one, uid, zone, "PH")
        f_ru = ex.submit(_mp_fetch_one, uid, zone, "RU")
        f_rg = ex.submit(_fetch_region_multi, uid, zone)
        r_ph, r_ru = f_ph.result(), f_ru.result()
        cc, reg = f_rg.result()
    src = r_ph if r_ph["ok"] else (r_ru if r_ru["ok"] else None)
    if not src:
        return None
    if (not reg or reg == "Unknown") and (r_ph["cc"] or r_ru["cc"]):
        c2, g2 = _norm_reg(r_ph["cc"] or r_ru["cc"])
        if g2:
            cc, reg = c2, g2
    return {"name": src["name"], "id": str(uid), "server": str(zone), "cc": cc, "region": reg or "Unknown"}

def check_ml_status(uid, zone):
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_ph = ex.submit(_mp_fetch_one, uid, zone, "PH")
        f_ru = ex.submit(_mp_fetch_one, uid, zone, "RU")
        f_rg = ex.submit(_fetch_region_multi, uid, zone)
        r_ph, r_ru = f_ph.result(), f_ru.result()
        cc, reg = f_rg.result()
    src = r_ph if r_ph["ok"] else (r_ru if r_ru["ok"] else None)
    if not src:
        return None
    s_ph, p_ph, has_ph = _parse_mp_status(r_ph.get("raw")) if r_ph["ok"] else ({}, {}, False)
    s_ru, p_ru, has_ru = _parse_mp_status(r_ru.get("raw")) if r_ru["ok"] else ({}, {}, False)
    merged = {}
    has_any = has_ph or has_ru
    for k in ("twilight", "weekly_elite", "monthly_epic", "d50", "d150", "d250", "d500"):
        if k in s_ph and k in s_ru:
            merged[k] = s_ph[k] if p_ph.get(k, 0) >= p_ru.get(k, 0) else s_ru[k]
        elif k in s_ph:
            merged[k] = s_ph[k]
        elif k in s_ru:
            merged[k] = s_ru[k]
        else:
            merged[k] = False if has_any else None
    return {"name": src["name"], "id": str(uid), "server": str(zone), "cc": cc, "region": reg or "Unknown", "st": merged}
# REGION_API_END

@bot.message_handler(
    content_types=["text","photo","video","document","animation","audio","voice"],
    func=lambda m: bool(((getattr(m, "text", None) or getattr(m, "caption", None)) or "").strip())
)
def on_text(m):
    try_autoreact(m)
    txt = (getattr(m, "text", None) or getattr(m, "caption", None) or "").strip()
    if txt.startswith("/"):
        return
    if try_auto_calc(m, txt):
        return
    if try_ml_status(m, txt):
        return
    if try_ml_server(m, txt):
        return
    try_filter(m, txt)

if __name__ == "__main__":
    if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        raise SystemExit("ERROR: BOT_TOKEN ထည့်ပြီးမှ ပြန် Run ပါ။")
    threading.Thread(target=_sched_loop, daemon=True).start()
    print("BOT3_SERVER_STARTED", flush=True)
    while True:
        try:
            bot.infinity_polling(
                timeout=30, long_polling_timeout=30,
                allowed_updates=["message", "edited_message", "message_reaction", "channel_post", "chat_member"],
            )
        except ApiTelegramException as e:
            if getattr(e, "error_code", None) == 409:
                print("CONFLICT_409", flush=True)
                time.sleep(15)
            else:
                print("TG_ERR:", e, flush=True)
                time.sleep(5)
        except Exception as e:
            print("POLL_ERR:", e, flush=True)
            time.sleep(5)
