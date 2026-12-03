# -*- coding: utf-8 -*-
"""
ptpatch - installs the trainer hook into the Phantasmagoria Trues scripts (GameData folder).

What it changes (always with a backup, always reversible):
  * adds GameData/SystemData/PracticeHook.txt  (the live bridge + section jumping)
  * SystemBase.txt         : one #include_function line for the hook
  * GameMainLoopSystem.txt : one call  TR_Poll;  per frame
  * GameLocalData.txt      : wait(n) returns at once while a jump is fast-forwarding
  * SystemBase.txt         : GameMenu;  becomes  TR_Menu;  (quick start without the menu when armed)
  * StageN.txt             : TR_StageInit; at the top of the stage function
                             body-level 'PartN;' calls become  if(TR_PartGo(..)){ [music fix] PartN;}
                             CreateEnemyBossFromFile(..)  becomes  TR_Boss(.., id)
                             CreateEnemyFromFile(..)      becomes  TR_Zako(..)
                             AreaSelect (left/right route choice) becomes TR_Area
  * Boss/*_Plural_TRk.txt  : copies of boss 'plural' scripts with the first k steps removed

Files are handled as raw bytes (latin-1 round trip) so Shift-JIS text is never altered.
Python 3.3+ compatible.
"""
import os
import re
import shutil

import ptpractice

HOOK_REL = "GameData/SystemData/PracticeHook.txt"
LABEL_NAME = "PT_PracticeTool.png"
LABEL_REL = "GameData/ImageData/" + LABEL_NAME
GBG_REL = "GameData/SystemData/GameBackGroundSystem.txt"
GBG_OLD = "DrawSystem_RedGuage;"
GBG_NEW = "DrawSystem_RedGuage; TR_DrawLabel; //"
BACKUP_DIR = "GameData/PT_Backup"
MANIFEST = BACKUP_DIR + "/manifest.txt"
MARK = "PT_TRAINER"
STAGE_FILES = {            # stage number (menu_playstage) -> file
    1: "Stage1", 2: "Stage2", 3: "Stage3", 4: "Stage4", 5: "Stage5", 6: "Stage6",
    7: "StageEx1", 8: "StageEx2", 9: "StageEx3", 10: "StagePh",
}
STAGE_NAMES = {1: "Stage 1", 2: "Stage 2", 3: "Stage 3", 4: "Stage 4", 5: "Stage 5", 6: "Stage 6",
               7: "Unseen Area 1 (Ex1)", 8: "Unseen Area 2 (Ex2)", 9: "Unseen Area 3 (Ex3)",
               10: "Terminus (Ph)"}
MAX_STEPS = 29
REC_BASE, REC_MAGIC, REC_EVENTS = ptpractice.REC_BASE, ptpractice.REC_MAGIC, ptpractice.REC_EVENTS
REC_EV0, REC_FIN = ptpractice.REC_EV0, ptpractice.REC_FIN
STALL_FRAMES = 1000000      # the multiplier gauge is held until an item is collected or an enemy is hit
FF_LIMIT = 1800             # fast-forward gives up after 30 seconds
NL = "\r\n"


# ----------------------------------------------------------------------------------
# text helpers
# ----------------------------------------------------------------------------------
def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("latin-1")


def write_text(path, text):
    with open(path, "wb") as f:
        f.write(text.encode("latin-1"))


def mask_code(text):
    """Same-length copy of text where comments and string literals are blanked with spaces
    (newlines kept), so brace/paren scanning cannot be fooled by them."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if two == "//":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif two == "/*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join(ch if ch in "\r\n" else " " for ch in text[i:j]))
            i = j
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"' and text[j] != "\n":
                j += 1
            j = min(n, j + 1)
            out.append('"' + " " * (j - i - 2) + '"' if j - i >= 2 else " " * (j - i))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def match_brace(masked, open_idx):
    depth = 0
    for i in range(open_idx, len(masked)):
        ch = masked[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def first_args(masked, text, call_end):
    """text[call_end] is just after '('. Returns (arg1_text, index_after_arg1) or None."""
    depth = 0
    i = call_end
    while i < len(masked):
        ch = masked[i]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            if depth == 0:
                return text[call_end:i], i
            depth -= 1
        elif ch == "," and depth == 0:
            return text[call_end:i], i
        i += 1
    return None


# ----------------------------------------------------------------------------------
# stage analysis
# ----------------------------------------------------------------------------------
class StageInfo(object):
    def __init__(self):
        self.func = ""
        self.open_idx = -1
        self.blocks = []        # per route block: list of part names in call order
        self.sites = []         # dicts: idx, arg, cands, gm, path, part (int), blk (1-based, 0 = unknown), pos
        self.boss_files = []    # unique relative paths (from the boss array)
        self.part_regions = {}  # part call start -> source ranges the part skips over
        self.part_edits = []    # (start, end, indent, name, k, blk, bgm_stmt)
        self.boss_edits = []    # (call_start, name_end, paren_close, idx)
        self.zako_edits = []    # (start, end)
        self.area_edits = []    # (start, end) of every AreaSelect use (the left/right route choice)
        self.graph = {}         # part number -> [(bit or None, target part number)]
        self.block_route = {}   # block ordinal -> [bit]  (route chosen by an AreaSelect before the blocks)
        self.root_part = None
        self.cond_edits = {}    # (cond_start, cond_end) -> [("or"|"not", site idx)]  conditions forced for a jump
        self.music_edits = []   # (start, end, track, command) SetMusic(bgm[N],CMD) statements
        self.rush_edits = []    # (start, end) of RushingEffect statements
        self.warn_edits = []    # (start, end) of Warning statements (the boss warning picture + sound)
        self.task_edits = []    # (start, end, text): zako-spawning tasks stop when a fast-forward ends under them
        self.wind_edits = []    # (start, end) of PlaySE(se[SE_WIND]) (Stage 4 intro)
        self.block_modes = {}   # block ordinal -> [gamemode values the block can run in]
        self.enter_edits = []   # (pos, part number): TR_Enter(n) goes at the start of every part function (graph stages)


_PART_RE = re.compile(r"^([ \t]*)(Part\d+)[ \t]*;(?=[ \t]*\r?$)", re.M)
_BOSS_ARR_RE = re.compile(r"let\s+boss\s*=\s*\[(.*?)\]\s*;", re.S)
_STR_RE = re.compile(r'"([^"]*)"')
_MUSIC_RE = re.compile(r"SetMusic\s*\(\s*bgm\s*\[\s*(\d+)\s*\]\s*,\s*BGM_(PLAY|FADEOUT_\d+|DELETE)\s*\)")


def _music_events(masked, a, b):
    return [(m.start(), int(m.group(1)), m.group(2)) for m in _MUSIC_RE.finditer(masked, a, b)]


def _music_state(events):
    cur = None
    for _, n, cmd in sorted(events):
        if cmd == "PLAY":
            cur = n
        elif cur == n:          # FADEOUT_x / DELETE of the playing track
            cur = None
    return cur


def _block_of(masked, open_idx, pos):
    stack = []
    for i in range(open_idx, pos):
        if masked[i] == "{":
            stack.append(i)
        elif masked[i] == "}" and stack:
            stack.pop()
    return stack[-1] if stack else open_idx


def _match_paren(masked, open_paren):
    depth = 0
    for i in range(open_paren, len(masked)):
        if masked[i] == "(":
            depth += 1
        elif masked[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return -1



# ---- conditions around a boss call: which difficulties reach it, which conditions must be forced ------
class _Unk(object):
    """A value the trainer cannot know (a game flag): every test with it is assumed possible."""
    def __bool__(self):
        return True
    __nonzero__ = __bool__

    def _u(self, *a):
        return _Unk()
    __eq__ = __ne__ = __lt__ = __le__ = __gt__ = __ge__ = _u
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = __rtruediv__ = _u
    __mod__ = __rmod__ = __neg__ = __call__ = __getitem__ = _u
    __hash__ = None


class _Env(dict):
    def __missing__(self, key):
        return _Unk()


def _not(v):
    return v if isinstance(v, _Unk) else (not v)


_COND_OK = re.compile(r"^[\w\s&|!=<>()+\-*/.%\[\],]*$")


def eval_cond(cond, gamemode):
    """True/False for the condition at this difficulty; True when it depends on something unknown."""
    c = cond.strip()
    if not _COND_OK.match(c):
        return True
    c = re.sub(r"!(?!=)\s*([A-Za-z_]\w*(?:\([^()]*\))?)", r"NOT(\1)", c)
    c = c.replace("&&", " and ").replace("||", " or ")
    c = re.sub(r"\btrue\b", "True", c)
    c = re.sub(r"\bfalse\b", "False", c)
    env = _Env(gamemode=gamemode, NOT=_not, tuning_supermode=0)
    try:
        return bool(eval(c, {"__builtins__": {}}, env))
    except Exception:
        return True


def _paren_open_back(masked, close_idx):
    depth = 0
    for i in range(close_idx, -1, -1):
        if masked[i] == ")":
            depth += 1
        elif masked[i] == "(":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _brace_open_back(masked, close_idx):
    depth = 0
    for i in range(close_idx, -1, -1):
        if masked[i] == "}":
            depth += 1
        elif masked[i] == "{":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _if_before(masked, o):
    """For the '{' at o: ('if', cond, cs, ce) when it is an if-body, ('else', [(cond, cs, ce)...]) when it is an
    else-body (conditions of the if / else-if chain, all false), or None."""
    pre = masked[:o].rstrip()
    if pre.endswith(")"):
        po = _paren_open_back(masked, len(pre) - 1)
        if po < 0:
            return None
        head = masked[:po].rstrip()
        if head.endswith("if"):
            return ("if", masked[po + 1:len(pre) - 1], po + 1, len(pre) - 1)
        return None
    if pre.endswith("else"):
        chain = []
        q = masked[:len(pre) - 4].rstrip()
        while q.endswith("}"):
            bo = _brace_open_back(masked, len(q) - 1)
            if bo < 0:
                break
            r = _if_before(masked, bo)
            if r is None or r[0] != "if":
                break
            chain.append((r[1], r[2], r[3]))
            h = masked[:bo].rstrip()
            h = masked[:_paren_open_back(masked, len(h) - 1)].rstrip() if h.endswith(")") else h
            if h.endswith("else"):          # an else-if: keep walking up the chain
                q = h[:-4].rstrip()
            else:
                break
        return ("else", chain) if chain else None
    return None


def enclosing_conditions(masked, lo, pos):
    """Conditions around masked[pos] inside the function starting at lo: [(must_be_true, cond, cs, ce)]."""
    stack = []
    for i in range(lo, pos):
        if masked[i] == "{":
            stack.append(i)
        elif masked[i] == "}" and stack:
            stack.pop()
    out = []
    for o in stack:
        r = _if_before(masked, o)
        if r is None:
            continue
        if r[0] == "if":
            out.append((True, r[1], r[2], r[3]))
        else:
            for cond, cs, ce in r[1]:
                out.append((False, cond, cs, ce))
    return out


def _cond_ok(cond, g, want):
    v = eval_cond(cond, g)
    if v == want:
        return True
    # a condition that depends on a game flag (AreaSelect, ...) is optimistic-True here: it may still be False
    return bool(v) and not want and bool(set(_IDENT.findall(cond)) - set(_KNOWN))


def modes_for(conds, valid):
    return [g for g in valid if all(_cond_ok(c, g, want) for want, c, _s, _e in conds)]


_IDENT = re.compile(r"[A-Za-z_]\w*")
_KNOWN = ("gamemode", "true", "false", "tuning_supermode")   # tuning_supermode is a hidden tuning option: off


def _unknown_cond(cond):
    names = set(_IDENT.findall(cond)) - set(_KNOWN)
    return bool(names) and "AreaSelect" not in names


def analyze_stage(text, stage_func, valid_modes=(0, 1, 2)):
    info = StageInfo()
    info.func = stage_func
    masked = mask_code(text)
    m = re.search(r"^function\s+%s\s*\r?\n?\s*\{" % re.escape(stage_func), masked, re.M)
    if not m:
        return info
    open_idx = masked.index("{", m.start())
    close_idx = match_brace(masked, open_idx)
    if close_idx < 0:
        return info
    info.open_idx = open_idx
    limit = close_idx
    for mm in re.finditer(r"^[ \t]*(?:function|task)\s+\w+", masked[open_idx:close_idx], re.M):
        limit = open_idx + mm.start()
        break

    # part function bodies: name -> (open, close)
    pfun = {}
    for fm in re.finditer(r"^[ \t]*function\s+(Part\d+)\b[^{]*\{", masked[open_idx:close_idx], re.M):
        o = open_idx + fm.end() - 1
        c = match_brace(masked, o)
        if c > 0:
            pfun[fm.group(1)] = (o, c)

    # body-level part calls grouped by enclosing block
    calls = {}          # block id -> [(start, end, indent, name)]
    for pm in _PART_RE.finditer(masked, open_idx, limit):
        if text[pm.start():pm.end()].lstrip().startswith("//"):
            continue
        b = _block_of(masked, open_idx, pm.start())
        calls.setdefault(b, []).append((pm.start(), pm.end(), pm.group(1), pm.group(2)))
    bids = sorted(calls)
    info.blocks = [[c[3] for c in calls[b]] for b in bids]
    ordinal = dict((b, i + 1) for i, b in enumerate(bids))

    # background music that has to be restored when earlier parts are skipped
    for b in bids:
        cl = calls[b]
        ev0 = _music_events(masked, b + 1, cl[0][0])
        cur0 = _music_state(ev0)
        for k, (s, e, indent, name) in enumerate(cl, start=1):
            stmt = ""
            regs = []
            if k > 1:
                regs.append((b + 1, cl[0][0]))
                ev = list(ev0)
                for j in range(k - 1):
                    pn = cl[j][3]
                    if pn in pfun:
                        regs.append(pfun[pn])
                    regs.append((cl[j][1], cl[j + 1][0]))
                    if pn in pfun:
                        ev += _music_events(masked, pfun[pn][0], pfun[pn][1])
                    ev += _music_events(masked, cl[j][1], cl[j + 1][0])
                cur = _music_state(ev)
                if cur is not None and cur != cur0:
                    stmt = "TR_Music(%d,BGM_PLAY);" % cur
                elif cur is None and cur0 is not None:
                    stmt = "TR_Music(%d,BGM_FADEOUT_5);" % cur0
            info.part_regions[s] = regs
            info.part_edits.append((s, e, indent, name, k, ordinal[b], stmt))

    # boss array (relative paths)
    am = _BOSS_ARR_RE.search(masked)
    arr = []
    if am:
        for s_ in _STR_RE.findall(text[am.start(1):am.end(1)]):
            if "Boss" in s_:
                arr.append(s_.replace("\\", "/"))
    info.boss_files = sorted(set(arr))

    dead = []
    for tm in re.finditer(r"^[ \t]*function\s+test\b[^{]*\{", masked, re.M):
        o = masked.index("{", tm.start())
        c = match_brace(masked, o)
        if c > 0:
            dead.append((o, c))
    part_blocks = {}
    for i, names in enumerate(info.blocks, start=1):
        for k, nm in enumerate(names, start=1):
            part_blocks.setdefault(nm, i)
    site = 0
    for bm in re.finditer(r"CreateEnemyBossFromFile\s*\(", masked):
        if any(a < bm.start() < b_ for a, b_ in dead):
            continue
        got = first_args(masked, text, bm.end())
        if got is None:
            continue
        pclose = _match_paren(masked, bm.end() - 1)
        if pclose < 0:
            continue
        arg, endpos = got
        site += 1
        cands, gm = [], False
        im = re.match(r"\s*boss\s*\[\s*(gamemode\s*\+\s*)?(\d+)\s*\]\s*$", arg) or \
            re.match(r"\s*boss\s*\[\s*(gamemode)\s*\]\s*$", arg)
        if im:
            groups = im.groups()
            n0 = int(groups[1]) if len(groups) > 1 and groups[1] else 0
            if groups[0]:
                gm = True
                cands = arr[n0:n0 + 4]
            elif n0 < len(arr):
                cands = [arr[n0]]
        part, blk = 0, 0
        for pn, (po, pc) in pfun.items():
            if po < bm.start() < pc:
                part = int(pn[4:])
                blk = part_blocks.get(pn, 0)
        if part == 0:
            bb = _block_of(masked, open_idx, bm.start())
            blk = ordinal.get(bb, 0)
        conds = enclosing_conditions(masked, open_idx, bm.start())
        modes = modes_for(conds, valid_modes)
        # the boss's own music: the first PLAY after the call, inside the same function, before the next boss
        fend = close_idx
        for pn, (po, pc) in pfun.items():
            if po < bm.start() < pc:
                fend = pc
        mm_ = _MUSIC_RE.search(masked, pclose, fend)
        nxt = re.search(r"CreateEnemyBossFromFile\s*\(", masked[pclose:fend])
        bgm_n = None
        while mm_ is not None and mm_.group(2) != "PLAY":
            mm_ = _MUSIC_RE.search(masked, mm_.end(), fend)
        if mm_ is not None and (nxt is None or mm_.start() < pclose + nxt.start()):
            bgm_n = int(mm_.group(1))
        for want, cond, cs, ce in conds:
            if _unknown_cond(cond):
                info.cond_edits.setdefault((cs, ce), []).append(("or" if want else "not", site))
        info.sites.append({"idx": site, "arg": arg.strip(), "cands": cands, "gm": gm,
                           "path": cands[0] if len(cands) == 1 else "",
                           "part": part, "blk": blk, "pos": bm.start(), "modes": modes, "bgm": bgm_n})
        info.boss_edits.append((bm.start(), bm.end() - 1, pclose, site))

    for zm in re.finditer(r"CreateEnemyFromFile(?=\s*\()", masked):
        info.zako_edits.append((zm.start(), zm.end()))
    for mu in _MUSIC_RE.finditer(masked, open_idx, close_idx):
        info.music_edits.append((mu.start(), mu.end(), int(mu.group(1)), "BGM_" + mu.group(2)))
    for rm in re.finditer(r"\bRushingEffect\b(?=\s*;)", masked[open_idx:close_idx]):
        info.rush_edits.append((open_idx + rm.start(), open_idx + rm.end()))
    for wm in re.finditer(r"\bWarning\b(?=\s*;)", masked[open_idx:close_idx]):
        info.warn_edits.append((open_idx + wm.start(), open_idx + wm.end()))
    _task_edits(info, masked, open_idx, close_idx)
    for wm in re.finditer(r"PlaySE\s*\(\s*se\s*\[\s*SE_WIND\s*\]\s*\)", masked[open_idx:close_idx]):
        info.wind_edits.append((open_idx + wm.start(), open_idx + wm.end()))
    for b in bids:
        info.block_modes[ordinal[b]] = modes_for(enclosing_conditions(masked, open_idx, b + 1), valid_modes)
    for am_ in re.finditer(r"\bAreaSelect\b", masked[open_idx:close_idx]):
        info.area_edits.append((open_idx + am_.start(), open_idx + am_.end()))
    _analyze_routes(info, masked, open_idx, close_idx, pfun, bids, ordinal)
    return info


_TASK_RE = re.compile(r"^[ \t]*task\s+\w+[^{;]*\{", re.M)
_SPAWN_RE = re.compile(r"\bzako\w*\s*\(|\bCreateEnemyFromFile\s*\(")


def _task_edits(info, masked, lo, hi):
    """A task that spawns enemies and was started during a fast-forward would go on spawning after the jump
    (a rush of enemies out of nowhere). Its waits are replaced by TR_TW, which stops the task for good when
    the fast-forward it was started in has ended."""
    spans = []
    for tm in _TASK_RE.finditer(masked, lo, hi):
        o = tm.end() - 1
        c = match_brace(masked, o)
        if c > 0:
            spans.append((o, c))
    for k, (o, c) in enumerate(spans, start=1):
        inner = [(a, b) for (a, b) in spans if o < a and b < c]
        own = []
        pos = o + 1
        for a, b in sorted(inner):
            own.append((pos, a))
            pos = b + 1
        own.append((pos, c))
        if not any(_SPAWN_RE.search(masked, a, b) for a, b in own):
            continue
        info.task_edits.append((o + 1, o + 1, " let tr_g%d=tr_gen;" % k))
        for a, b in own:
            for wm in re.finditer(r"\bwait\s*\(", masked[a:b]):
                info.task_edits.append((a + wm.start(), a + wm.end(), "TR_TW(tr_g%d," % k))


_AREA_IF = re.compile(r"if\s*\(\s*AreaSelect\s*\)\s*\{")


def _branch_parts(masked, o):
    """Part numbers called in the if-body starting at '{' o and in its else-body (or None)."""
    c = match_brace(masked, o)
    if c < 0:
        return None
    tm = re.match(r"\s*else\s*\{", masked[c + 1:])
    if not tm:
        return (o, c, None, None)
    eo = c + 1 + tm.end() - 1
    ec = match_brace(masked, eo)
    return (o, c, eo, ec)


def _analyze_routes(info, masked, open_idx, close_idx, pfun, bids, ordinal):
    # (a) a choice made in the stage body itself, before the route blocks (Stage 4)
    spans = [(po, pc) for (po, pc) in pfun.values()]
    for im in _AREA_IF.finditer(masked, open_idx, close_idx):
        if any(a < im.start() < b for a, b in spans):
            continue
        br = _branch_parts(masked, im.end() - 1)
        if br is None:
            continue
        o, c, eo, ec = br
        for b in bids:
            if o <= b <= c:
                info.block_route[ordinal[b]] = [1]
            elif eo is not None and eo <= b <= ec:
                info.block_route[ordinal[b]] = [0]
    # (b) choices made inside part functions (Unseen Area 2): a graph of parts
    for pn, (po, pc) in pfun.items():
        num = int(pn[4:])
        edges = []
        inside = []
        for im in _AREA_IF.finditer(masked, po, pc):
            br = _branch_parts(masked, im.end() - 1)
            if br is None:
                continue
            o, c, eo, ec = br
            inside.append((o, c))
            if eo is not None:
                inside.append((eo, ec))
            for bit, (a, b) in ((1, (o, c)), (0, (eo, ec))):
                if a is None:
                    continue
                for pm in re.finditer(r"\bPart(\d+)\s*;", masked[a:b]):
                    edges.append((bit, int(pm.group(1))))
        for pm in re.finditer(r"\bPart(\d+)\s*;", masked[po:pc]):
            pos = po + pm.start()
            if not any(a < pos < b for a, b in inside):
                edges.append((None, int(pm.group(1))))
        if edges:
            info.graph[num] = edges
    if info.blocks and info.graph:
        info.root_part = int(info.blocks[0][0][4:])
        for pn, (po, pc) in pfun.items():
            if int(pn[4:]) != info.root_part:
                info.enter_edits.append((po + 1, int(pn[4:])))


_STEPS = (2, 2, 4, 4)       # column step of each left/right choice in the route tree of Unseen Area 2


def graph_positions(info, width=16):
    """Every place of the route tree: {(part, column): [(chain label, bits)]}. The tree of Unseen Area 2 is a
    lattice (columns 0..16); the outermost parts of a row wrap to the middle. Parts that sit in two columns
    (Part 7, 8, 10, 11) are the A / B variants."""
    out = {}

    def walk(node, col, chain, bits, depth):
        key = (node, col)
        lab = " > ".join(chain + [str(node)])
        lst = out.setdefault(key, [])
        if not any(b == bits for _l, b in lst):
            lst.append((lab, bits))
        for bit, nxt in info.graph.get(node, []):
            if bit is None:
                walk(nxt, col, chain + [str(node)], bits, depth)
                continue
            step = _STEPS[depth] if depth < len(_STEPS) else _STEPS[-1]
            c = col + (-step if bit else step)
            if c < 0 or c > width:
                c = width // 2
            walk(nxt, c, chain + ["%d(%s)" % (node, "L" if bit else "R")], bits + [bit], depth + 1)
    if info.root_part is not None:
        walk(info.root_part, width // 2, [], [], 0)
    return out


def graph_part_entries(info):
    """Selectable parts of a branching stage: [{label, part, routes}], in part order, A/B when a part has
    several places in the tree."""
    pos = graph_positions(info)
    cols = {}
    for (p, c) in pos:
        cols.setdefault(p, []).append(c)
    res = []
    for p in sorted(cols):
        if p == info.root_part:
            continue
        cs = sorted(cols[p])
        if p == max(cols):              # the final part is one place however it is reached
            allr = []
            for c in cs:
                allr += pos[(p, c)]
            res.append({"label": "Part %d (boss part)" % p, "part": p,
                        "routes": [{"label": l, "bits": b} for l, b in allr][:12]})
            continue
        for i, c in enumerate(cs):
            lab = "Part %d%s" % (p, "AB"[i] if len(cs) > 1 and i < 2 else "")
            res.append({"label": lab, "part": p,
                        "routes": [{"label": l, "bits": b} for l, b in pos[(p, c)]][:12]})
    return res


def routes_to(info, target, limit=12):
    """All left/right choice sequences that lead from the first part to part `target`.
    Returns [(chain label, [bits])]."""
    out = []

    def walk(node, chain, bits, seen):
        if len(out) >= limit:
            return
        if node == target:
            out.append((chain, bits))
            return
        for bit, nxt in info.graph.get(node, []):
            if nxt in seen:
                continue
            tag = "" if bit is None else ("(L)" if bit else "(R)")
            walk(nxt, chain + [("%d%s" % (node, tag))], bits + ([] if bit is None else [bit]), seen | set([nxt]))
    if info.root_part is not None:
        walk(info.root_part, [], [], set([info.root_part]))
    res = []
    for chain, bits in out:
        res.append((" > ".join(chain + [str(target)]), bits))
    return res


def site_order(info):
    """Site dicts in the order the fights happen (best effort)."""
    def key(s):
        if s["blk"] and s["part"]:
            names = info.blocks[s["blk"] - 1]
            pn = "Part%d" % s["part"]
            k = names.index(pn) + 1 if pn in names else 90
            return (s["blk"], k, s["pos"])
        if s["blk"]:
            return (s["blk"], 80, s["pos"])
        return (99, 99, s["pos"])
    return sorted(info.sites, key=key)


# ----------------------------------------------------------------------------------
# boss plural scripts
# ----------------------------------------------------------------------------------
def plural_steps(text):
    """Returns (prefix, [step texts], suffix) or None when the file has no plural data."""
    m1 = re.search(r"#ScriptPathData[^\r\n]*\r?\n", text)
    m2 = re.search(r"#EndScriptPathData", text)
    if not m1 or not m2 or m2.start() < m1.end():
        return None
    body = text[m1.end():m2.start()]
    parts = re.split(r"^[ \t]*#ScriptNextStep[ \t]*\r?\n?", body, flags=re.M)
    return text[:m1.end()], [p for p in parts], text[m2.start():]


_SCRIPT_LINE = re.compile(r"^[ \t]*#ScriptPath\[\.\\([^\]]+)\][^\r\n]*\r?\n?", re.M)


def plural_entries(text):
    """Every nonspell and every spellcard of a plural boss file, in fight order:
    [(step index, script index in the step, label)]. The first one is the start of the fight."""
    ps = plural_steps(text)
    if ps is None:
        return []
    out = []
    non = spl = 0
    for si, step in enumerate(ps[1]):
        for j, m in enumerate(_SCRIPT_LINE.finditer(step)):
            name = m.group(1)
            if re.search(r"_Normal\d*\.", name):
                non += 1
                out.append((si, j, "Nonspell %d" % non))
            elif re.search(r"_Spell\d*\.", name):
                spl += 1
                out.append((si, j, "Spellcard %d" % spl))
    return out


def step_labels(text):
    return [lab for _si, _j, lab in plural_entries(text)]


def make_variant_at(text, si, j):
    """The plural file starting at script j of step si: earlier steps and the nonspells / spellcards before
    that script are dropped (waits and the like stay)."""
    ps = plural_steps(text)
    if ps is None or si >= len(ps[1]):
        return None
    pre, steps, suf = ps
    step = steps[si]
    kept, last = [], 0
    for k, m in enumerate(_SCRIPT_LINE.finditer(step)):
        if k < j and re.search(r"_(Normal|Spell)\d*\.", m.group(1)):
            kept.append(step[last:m.start()])
            last = m.end()
    kept.append(step[last:])
    rest = ["".join(kept)] + steps[si + 1:]
    return pre + (NL + "#ScriptNextStep" + NL).join(x.strip("\r\n") + NL for x in rest) + suf


def make_variant(text, k):
    ps = plural_steps(text)
    if ps is None or k >= len(ps[1]):
        return None
    pre, steps, suf = ps
    rest = steps[k:]
    return pre + (NL + "#ScriptNextStep" + NL).join(s.strip("\r\n") + NL for s in rest) + suf


def boss_title(path):
    b = path.replace("\\", "/").split("/")[-1]
    return b.replace(".txt", "").replace("_Plural", "")


# ----------------------------------------------------------------------------------
# the hook script
# ----------------------------------------------------------------------------------
def _dnh_path(rel):
    return '"' + rel.replace("/", "\\") + '"'


def hook_text(table=None):
    """table: {gid: {"gm": bool, "cands": [(relpath, steps_available)]}} - boss variants known to exist."""
    import ptpractice as P
    table = table or {}
    L = []
    a = L.append
    a("// " + MARK + " live bridge v%d - generated by pt_practice. Remove with: pt_practice uninstall" % P.HOOK_VERSION)
    a("// The trainer writes TR_* common-data values and this file reads them; it also publishes TR_R_* read-outs.")
    a("let tr_last_seq=0;")
    a("let tr_zero=0;")
    a("let tr_pow=[1,2,4,8,16,32,64,128,256,512,1024,2048];")
    a("let tr_endt=0;")
    a("let tr_lbl=false;")
    a("let tr_kill=0;")
    a("let tr_ff=false;")
    a("let tr_ffc=0;")
    a("let tr_reached=false;")
    a("let tr_entered=false;")
    a("let tr_entry_k=-1;")
    a("let tr_stall=0;")
    a("let tr_lasts=-1;")
    a("let tr_route_i=0;")
    a("let tr_bgm_n=-1;")
    a("let tr_nobgm=false;")
    a("let tr_nozako=false;")
    a("let tr_gen=0;")
    a("let tr_c=[0,1,0,0,0,0,0,0,0,0,0,0,0];    // the section request as it was at the start (kept for the replay)")
    a("let tr_frame=0;")
    a("let tr_replay=false;")
    a("let tr_wait_n=0;")
    a("let tr_ev=[];")
    a("let tr_nev=0;")
    a("let tr_pvals=[0,0,0,0,0,0,0,0,0,0];")
    a("let tr_fin=[0,0,0,0,0,0,0,0,0,0,0,0,0,0];")
    a("let tr_last_n=-1;")
    a("let tr_sec=false;")
    a("let tr_started=false;")
    a("let tr_pend=0;")
    a("let tr_apply_t=0;")
    a("let tr_apply_n=0;")
    a("let tr_pub=[" + ",".join(["-12345"] * len(P.READ_KEYS)) + "];")
    a("")
    keys = ["TR_Seq", "TR_Mask", "TR_Stage", "TR_PartStart", "TR_PartBlk", "TR_BossSite", "TR_BossBlk",
            "TR_BossPart", "TR_BossStep", "TR_Route", "TR_RouteLen", "TR_Mode", "TR_Quick", "TR_BossBgm", "TR_EnterPart", "TR_Mark"] + \
           [P.BRIDGE_KEYS[f.ident] for f in P.FIELDS] + list(P.READ_KEYS)
    a("function TR_Ensure")
    a("{")
    a("\tif(GetCommonDataDefault(\"TR_Seq\",-1)==-1)")
    a("\t{")
    for k in keys:
        a("\t\tSetCommonData(\"%s\",tr_zero+0);" % k)
    a("\t}")
    a("}")
    a("")
    a("function TR_Bit(let m,let i)")
    a("{")
    a("\treturn floor(m/tr_pow[i])%2==1;")
    a("}")
    a("")
    a("function TR_B1")
    a("{")
    a("\tlet b1=1400;")
    a("\talternative(gamemode)")
    a("\tcase(0){b1=1400;}")
    a("\tcase(1){b1=1000;}")
    a("\tcase(2){b1=1200;}")
    a("\tothers{b1=1500;}")
    a("\treturn b1;")
    a("}")
    a("")
    a("function TR_St1")
    a("{")
    a("\tlet st=50;")
    a("\talternative(gamemode)")
    a("\tcase(0){st=50;}")
    a("\tcase(1){st=100;}")
    a("\tcase(2){st=50;}")
    a("\tothers{st=150;}")
    a("\treturn st;")
    a("}")
    a("")
    a("function TR_Put(let i,let key,let v)")
    a("{")
    a("\tif(tr_pub[i]!=v)")
    a("\t{")
    a("\t\ttr_pub[i]=v;")
    a("\t\tSetCommonData(key,v+0);")
    a("\t}")
    a("}")
    a("")
    a("function TR_Publish")
    a("{")
    a("\tlet red=0;")
    a("\tif(red_num>=10000){red=3;}")
    a("\telse if(red_num>=8001){red=2;}")
    a("\telse if(red_num>=5001){red=1;}")
    a("\tlet up=0;")
    a("\tif(extend_1up>0){up=floor(itempoint_getcount*100/extend_1up);}")
    a("\tlet bg=0;")
    a("\tif(extend_bomb>0){bg=floor(itemmulti_getcount*100/extend_bomb);}")
    a("\tlet cy=floor((extend_1up-TR_B1)/TR_St1);")
    a("\tif(cy<0){cy=0;}")
    a("\ttr_fin=[score,GetPlayerLife-1,GetPlayerBomb,GetGraze,itempoint,itemrate_num,subrate,red,cy,up,bg,itempoint_totalcount,floor(itemmulti_totalcount),tr_frame];")
    a("\tTR_Put(0,\"TR_R_Lives\",GetPlayerLife-1);")
    a("\tTR_Put(12,\"TR_R_Frame\",tr_frame);")
    a("\tTR_Put(1,\"TR_R_Bombs\",GetPlayerBomb);")
    a("\tTR_Put(2,\"TR_R_Graze\",GetGraze);")
    a("\tTR_Put(3,\"TR_R_UpGauge\",up);")
    a("\tTR_Put(4,\"TR_R_BombGauge\",bg);")
    a("\tTR_Put(5,\"TR_R_Cycle\",cy);")
    a("\tTR_Put(6,\"TR_R_PointCount\",itempoint_totalcount);")
    a("\tTR_Put(7,\"TR_R_RateCount\",floor(itemmulti_totalcount));")
    a("\tTR_Put(8,\"TR_R_Red\",red);")
    a("\tTR_Put(9,\"TR_R_Mode\",gamemode);")
    a("\tTR_Put(10,\"TR_R_Stage\",menu_playstage);")
    a("\tTR_Put(11,\"TR_R_Ver\",%d);" % P.HOOK_VERSION)
    a("}")
    a("")
    a("function TR_Live(let k,let d)")
    a("{")
    a("\treturn GetCommonDataDefault(k,d)+0;")
    a("}")
    a("")
    a("// the request of the program (section, zone, route ...) as it is right now")
    a("function TR_Snap")
    a("{")
    a("\ttr_c=[TR_Live(\"TR_Stage\",0),TR_Live(\"TR_PartStart\",1),TR_Live(\"TR_PartBlk\",0),TR_Live(\"TR_BossSite\",0),TR_Live(\"TR_BossBlk\",0),TR_Live(\"TR_BossPart\",0),TR_Live(\"TR_BossStep\",0),TR_Live(\"TR_Route\",0),TR_Live(\"TR_RouteLen\",0),TR_Live(\"TR_Mode\",0),TR_Live(\"TR_Quick\",0),TR_Live(\"TR_BossBgm\",0),TR_Live(\"TR_EnterPart\",0)];")
    a("}")
    a("")
    a("function TR_FieldVals")
    a("{")
    a("\treturn [" + ",".join('TR_Live(\"%s\",0)' % P.BRIDGE_KEYS[f.ident] for f in P.FIELDS) + "];")
    a("}")
    a("")
    a("// every application of practice values is logged (frame, mask, values): the replay carries the log")
    a("function TR_Do(let m,let vals)")
    a("{")
    a("\tif(tr_nev<%d){tr_ev=tr_ev~[tr_frame,m]~vals;tr_nev++;}" % REC_EVENTS)
    a("\tTR_Apply(m,vals);")
    a("}")
    a("")
    a("function TR_Poll")
    a("{")
    a("\tTR_Ensure;")
    a("\ttr_frame++;")
    a("\tif(IsReplay)")
    a("\t{")
    a("\t\tif(tr_replay)")
    a("\t\t{")
    a("\t\t\tascent(e in 0..%d)" % REC_EVENTS)
    a("\t\t\t{")
    a("\t\t\t\tlet o=%d+e*%d;" % (REC_EV0, 2 + len(P.FIELDS)))
    a("\t\t\t\tif(memory_others[o+1]>0&&memory_others[o]==tr_frame)")
    a("\t\t\t\t{")
    a("\t\t\t\t\tlet vs=[];")
    a("\t\t\t\t\tascent(k in 0..%d){vs=vs~[memory_others[o+2+k]];}" % len(P.FIELDS))
    a("\t\t\t\t\tTR_Apply(memory_others[o+1],vs);")
    a("\t\t\t\t}")
    a("\t\t\t}")
    a("\t\t}")
    a("\t}")
    a("\telse")
    a("\t{")
    a("\t\tlet seq=GetCommonDataDefault(\"TR_Seq\",0)+0;")
    a("\t\tif(seq!=tr_last_seq)")
    a("\t\t{")
    a("\t\t\ttr_last_seq=seq;")
    a("\t\t\tif(tr_started){TR_Do(TR_Live(\"TR_Mask\",0),TR_FieldVals);}")
    a("\t\t\telse{tr_pend=TR_Live(\"TR_Mask\",0)%1024;tr_pvals=TR_FieldVals;}")
    a("\t\t}")
    a("\t\tif(tr_apply_t>0)")
    a("\t\t{")
    a("\t\t\ttr_apply_t--;")
    a("\t\t\tif(tr_apply_t==0)")
    a("\t\t\t{")
    a("\t\t\t\tTR_Do(tr_pend,tr_pvals);")
    a("\t\t\t\ttr_apply_n--;")
    a("\t\t\t\tif(tr_apply_n>0){tr_apply_t=125;}")
    a("\t\t\t}")
    a("\t\t}")
    a("\t}")
    a("\tif(tr_ff)")
    a("\t{")
    a("\t\ttr_ffc++;")
    a("\t\tif(tr_ffc>%d){TR_FFEnd;}" % FF_LIMIT)
    a("\t}")
    a("\tif(tr_stall>0)")
    a("\t{")
    a("\t\ttr_stall--;")
    a("\t\tmultiply_num=1000;")
    a("\t\tmultiply_delay=10000;")
    a("\t\tlet tr_sum=itempoint_getcount+itemmulti_getcount+itempoint;")
    a("\t\tif(!tr_ff)")
    a("\t\t{")
    a("\t\t\tif(tr_lasts>=0&&tr_sum!=tr_lasts){tr_stall=0;}")
    a("\t\t\tif(GetCommonDataDefault(\"EnemyHitCount\",0)+0>0){tr_stall=0;}")
    a("\t\t}")
    a("\t\ttr_lasts=tr_sum;")
    a("\t}")
    a("\tif(tr_endt>0)")
    a("\t{")
    a("\t\ttr_endt--;")
    a("\t\tif(tr_endt==0){SetCommonData(\"TR_EndNow\",0);}")
    a("\t}")
    a("\tif(tr_kill>0)")
    a("\t{")
    a("\t\ttr_kill--;")
    a("\t\tif(tr_kill==89){SetAllowedContinueCount(0);if(GetPlayerLife>1){ExtendPlayer(1-GetPlayerLife);}}")
    a("\t\tif(tr_kill%20==9&&GetPlayerLife>0){ShootDownPlayer;}")
    a("\t}")
    a("\tTR_Publish;")
    a("}")
    a("")
    a("function TR_Apply(let m,let vals)")
    a("{")
    for bit, f in enumerate(P.FIELDS):
        a("\tif(TR_Bit(m,%d))" % bit)
        a("\t{")
        a("\t\tlet v=vals[%d];" % bit)
        if f.ident == "red":
            a("\t\talternative(v)")
            a("\t\tcase(0){red_num=0;}")
            a("\t\tcase(1){red_num=5001;}")
            a("\t\tcase(2){red_num=8001;}")
            a("\t\tothers{red_num=10000;}")
        elif f.ident == "base":
            a("\t\titempoint=v;")
        elif f.ident == "multiply":
            a("\t\tif(v<1){v=1;}")
            a("\t\tif(v>999){v=999;}")
            a("\t\titemrate_num=v;")
            a("\t\tmultiply_num=1000;")
            a("\t\tmultiply_delay=10000;")
        elif f.ident == "subrate":
            a("\t\tsubrate=v;")
            a("\t\tSetCommonData(\"SubRate\",v+0);")
        elif f.ident == "lives":
            a("\t\tExtendPlayer(v+1-GetPlayerLife);")
        elif f.ident == "bombs":
            a("\t\tAddBomb(v-GetPlayerBomb);")
        elif f.ident == "cycle":
            a("\t\textend_1up=TR_B1+v*TR_St1;")
        elif f.ident == "up_gauge":
            a("\t\titempoint_getcount=floor(v/100*extend_1up);")
        elif f.ident == "bomb_gauge":
            a("\t\titemmulti_getcount=floor(v/100*extend_bomb);")
        elif f.ident == "graze":
            a("\t\tAddGraze(v-GetGraze);")
        a("\t}")
    a("\ttr_lasts=-1;")
    a("\tif(TR_Bit(m,%d))" % P.CMD_ENDPAT)
    a("\t{")
    a("\t\tSetCommonData(\"TR_EndNow\",1);")
    a("\t\ttr_endt=4;")
    a("\t}")
    a("\tif(TR_Bit(m,%d))" % P.CMD_GAMEOVER)
    a("\t{")
    a("\t\ttr_kill=90;")
    a("\t}")
    a("}")
    a("")
    a("function TR_DrawLabel")
    a("{")
    a("\tif(!tr_lbl){LoadGraphic(current_tex~\"%s\");tr_lbl=true;}" % LABEL_NAME)
    a("\tlet a=255;")
    a("\tif(GetPlayerY>maxY-60){a=255+((maxY-60)-GetPlayerY)*4;}")
    a("\tif(a<0){a=0;}")
    a("\tSetTexture(current_tex~\"%s\");" % LABEL_NAME)
    a("\tSetAlpha(a);")
    a("\tSetColor(255,255,255);")
    a("\tSetGraphicScale(1,1);")
    a("\tSetGraphicRect(0,0,112,16);")
    a("\tDrawGraphic((minX+maxX)/2+4,maxY-9);")
    a("\tSetAlpha(255);")
    a("}")
    a("")
    a("function TR_Gate")
    a("{")
    a("\treturn menu_playstage>0&&menu_playstage==GetCommonDataDefault(\"TR_Stage\",0);")
    a("}")
    a("")
    a("function TR_StageInit")
    a("{")
    a("\ttr_ff=false;")
    a("\ttr_ffc=0;")
    a("\ttr_reached=false;")
    a("\ttr_entered=false;")
    a("\ttr_entry_k=-1;")
    a("\ttr_stall=0;")
    a("\ttr_lasts=-1;")
    a("\ttr_route_i=0;")
    a("\ttr_bgm_n=-1;")
    a("\ttr_nobgm=false;")
    a("\ttr_last_n=-1;")
    a("\ttr_nozako=false;")
    a("\ttr_sec=false;")
    a("\ttr_started=true;")
    a("\tif(!IsReplay){TR_Snap;}")
    a("\tif(TR_Gate)")
    a("\t{")
    a("\t\tif(GetCommonDataDefault(\"TR_BossSite\",0)+0>0||GetCommonDataDefault(\"TR_PartStart\",1)+0>1||GetCommonDataDefault(\"TR_EnterPart\",0)+0>0||GetCommonDataDefault(\"TR_RouteLen\",0)+0>0)")
    a("\t\t{")
    a("\t\t\ttr_sec=true;")
    a("\t\t\ttr_stall=%d;" % STALL_FRAMES)
    a("\t\t\ttr_ff=true;")
    a("\t\t\tif(GetCommonDataDefault(\"TR_BossSite\",0)+0>0){tr_nobgm=true;}")
    a("\t\t}")
    a("\t}")
    a("\tif(!IsReplay&&tr_pend>0&&!tr_ff){tr_apply_t=6;tr_apply_n=1;}")
    a("}")
    a("")
    a("// the left/right route choice: forced bits from the program, otherwise the player's own choice")
    a("function TR_Area")
    a("{")
    a("\tlet r=0;")
    a("\tif(TR_Gate&&tr_route_i<GetCommonDataDefault(\"TR_RouteLen\",0)+0)")
    a("\t{")
    a("\t\tif(TR_Bit(GetCommonDataDefault(\"TR_Route\",0)+0,tr_route_i)){r=1;}")
    a("\t\ttr_route_i++;")
    a("\t}")
    a("\telse{r=AreaSelect;}")
    a("\treturn r;")
    a("}")
    a("")
    a("// replaces GameMenu; when the program has armed a quick start, the menu is skipped.")
    a("// The frames waited here and the request are stored in the replay and repeated when it is played back.")
    a("function TR_Menu")
    a("{")
    a("\tTR_Ensure;")
    a("\tlet have=false;")
    a("\tif(IsReplay)")
    a("\t{")
    a("\t\ttr_replay=true;")
    a("\t\tif(length(memory_others)>%d&&memory_others[%d]==%d)" % (REC_BASE + 16, REC_BASE, REC_MAGIC))
    a("\t\t{")
    a("\t\t\thave=true;")
    a("\t\t\ttr_wait_n=memory_others[%d];" % (REC_BASE + 2))
    a("\t\t\ttr_c=[" + ",".join("memory_others[%d]" % (REC_BASE + 4 + k) for k in range(13)) + "];")
    a("\t\t\tlet w=0;")
    a("\t\t\twhile(w<tr_wait_n){yield;w++;}")
    a("\t\t}")
    a("\t}")
    a("\telse")
    a("\t{")
    a("\t\tlet w=0;")
    a("\t\twhile(w<40&&TR_Live(\"TR_Quick\",0)==0){yield;w++;}")
    a("\t\ttr_wait_n=w;")
    a("\t\tTR_Snap;")
    a("\t\ttr_pvals=TR_FieldVals;")
    a("\t}")
    a("\tif(tr_c[10]>0&&tr_c[0]>0)")
    a("\t{")
    a("\t\tmenu_playstage=tr_c[0];")
    a("\t\tif(menu_playstage==10){gamemode=3;}")
    a("\t\telse")
    a("\t\t{")
    a("\t\t\tlet m=tr_c[9];")
    a("\t\t\tif(m>0){gamemode=m-1;}")
    a("\t\t\telse if(tuning_difficulty<3){gamemode=tuning_difficulty;}")
    a("\t\t\telse{gamemode=0;}")
    a("\t\t}")
    a("\t\tmenu_flg=false;")
    a("\t\tfullsequence_flg=false;")
    a("\t\talternative(gamemode)")
    a("\t\tcase(0){extend_1up=1400;extend_bomb=1000;}")
    a("\t\tcase(1){extend_1up=1000;extend_bomb=1400;}")
    a("\t\tcase(2){extend_1up=1200;extend_bomb=1400;}")
    a("\t\tcase(3){extend_1up=1500;extend_bomb=1500;itempoint=500000;}")
    a("\t\tif(!IsReplay)")
    a("\t\t{")
    a("\t\t\ttr_last_seq=GetCommonDataDefault(\"TR_Seq\",0)+0;")
    a("\t\t\ttr_pend=TR_Live(\"TR_Mask\",0)%1024;")
    a("\t\t}")
    a("\t}")
    a("\telse{GameMenu;}")
    a("}")
    a("")
    a("// what MemorySave stores in the replay file: the request, the frames waited, every application of")
    a("// practice values (frame, mask, values) and the final values of the run")
    a("function TR_ReplayOthers(let base)")
    a("{")
    a("\tlet r=base;")
    a("\twhile(length(r)<%d){r=r~[0];}" % REC_BASE)
    a("\tr=r~[%d,%d,tr_wait_n,tr_nev]~tr_c;" % (REC_MAGIC, ptpractice.REC_VERSION))
    a("\tr=r~tr_ev;")
    a("\tlet pad=%d-tr_nev;" % REC_EVENTS)
    a("\twhile(pad>0){r=r~[%s];pad--;}" % ",".join(["0"] * ptpractice.REC_EVSIZE))
    a("\tr=r~[1]~tr_fin;")
    a("\treturn r;")
    a("}")
    a("")
    a("// called in front of every body-level PartN; call: false = skip that part")
    a("function TR_PartGo(let k,let bid,let pn)")
    a("{")
    a("\tlet r=true;")
    a("\tif(TR_Gate)")
    a("\t{")
    a("\t\tif(GetCommonDataDefault(\"TR_BossSite\",0)+0>0)")
    a("\t\t{")
    a("\t\t\tlet bb=GetCommonDataDefault(\"TR_BossBlk\",0)+0;")
    a("\t\t\tlet bp=GetCommonDataDefault(\"TR_BossPart\",0)+0;")
    a("\t\t\tif(bb==0){tr_ff=true;}")
    a("\t\t\telse if(bb==bid&&!tr_reached)")
    a("\t\t\t{")
    a("\t\t\t\tif(bp>0&&pn==bp){tr_reached=true;tr_ff=true;}")
    a("\t\t\t\telse{r=false;tr_ff=true;}")
    a("\t\t\t}")
    a("\t\t}")
    a("\t\telse")
    a("\t\t{")
    a("\t\t\tif(GetCommonDataDefault(\"TR_PartBlk\",0)+0==bid&&k<GetCommonDataDefault(\"TR_PartStart\",1)+0){r=false;}")
    a("\t\t}")
    a("\t\tif(r&&tr_entry_k<0)")
    a("\t\t{")
    a("\t\t\ttr_entry_k=k;")
    a("\t\t\tif(GetCommonDataDefault(\"TR_BossSite\",0)+0==0&&GetCommonDataDefault(\"TR_EnterPart\",0)+0==0){TR_FFEnd;}")
    a("\t\t}")
    a("\t}")
    a("\treturn r;")
    a("}")
    a("")
    a("// true once, for the first part that really runs after parts were skipped (music is restored there)")
    a("function TR_Entry(let k)")
    a("{")
    a("\tlet r=false;")
    a("\tif(TR_Gate&&!tr_entered&&tr_entry_k==k&&k>1&&GetCommonDataDefault(\"TR_BossBgm\",0)+0==0)")
    a("\t{")
    a("\t\ttr_entered=true;")
    a("\t\tr=true;")
    a("\t}")
    a("\treturn r;")
    a("}")
    a("")
    a("// start of every part of a branching stage: the chosen part ends the fast-forward")
    a("function TR_Enter(let n)")
    a("{")
    a("\tif(TR_Gate&&tr_ff&&n==GetCommonDataDefault(\"TR_EnterPart\",0)+0&&tr_route_i>=GetCommonDataDefault(\"TR_RouteLen\",0)+0){TR_FFEnd;}")
    a("}")
    a("")
    a("// the fast-forward is over: tasks that were started during it must not go on")
    a("function TR_FFEnd")
    a("{")
    a("\tif(tr_ff)")
    a("\t{")
    a("\t\ttr_ff=false;")
    a("\t\ttr_gen++;")
    a("\t\tif(!IsReplay&&tr_pend>0){tr_apply_t=6;tr_apply_n=1;}")
    a("\t}")
    a("}")
    a("")
    a("function TR_TW(let g,let n)")
    a("{")
    a("\twait(n);")
    a("\tif(g!=tr_gen){loop{yield;}}")
    a("}")
    a("")
    a("function TR_Zako(let f,let x,let y,let a,let b,let c)")
    a("{")
    a("\tif(!tr_ff&&!tr_nozako){CreateEnemyFromFile(f,x,y,a,b,c);}")
    a("}")
    a("")
    a("// the boss warning picture + sound is left out while a jump fast-forwards to a boss")
    a("function TR_Warn")
    a("{")
    a("\tif(!tr_ff){Warning;}")
    a("}")
    a("")
    a("// the Stage 4 wind sound is left out when a section / route is chosen")
    a("function TR_Wind")
    a("{")
    a("\tif(!tr_sec){PlaySE(se[SE_WIND]);}")
    a("}")
    a("")
    a("function TR_Variant(let p,let id,let step)")
    a("{")
    a("\tlet r=p;")
    a("\tlet d=GetCurrentScriptDirectory~\".\\GameData\\EnemyData\\\";")
    for gid in sorted(table):
        ent = table[gid]
        if not any(n for _, n in ent["cands"]):
            continue
        a("\tif(id==%d)" % gid)
        a("\t{")
        for gi, (rel, nsteps) in enumerate(ent["cands"]):
            if not nsteps:
                continue
            cond = "gamemode==%d" % gi if ent["gm"] else "true"
            a("\t\tif(%s)" % cond)
            a("\t\t{")
            for k in range(1, nsteps + 1):
                vrel = rel[:-4] + "_TR%d.txt" % k
                a("\t\t\tif(step==%d){r=d~%s;}" % (k, _dnh_path(vrel)))
            a("\t\t}")
        a("\t}")
    a("\treturn r;")
    a("}")
    a("")
    a("function TR_Boss(let p,let x,let y,let a,let b,let c,let id,let bn)")
    a("{")
    a("\tlet q=p;")
    a("\tlet go=true;")
    a("\tif(TR_Gate)")
    a("\t{")
    a("\t\tlet sel=GetCommonDataDefault(\"TR_BossSite\",0)+0;")
    a("\t\tif(sel>0)")
    a("\t\t{")
    a("\t\t\tif(id==sel)")
    a("\t\t\t{")
    a("\t\t\t\tTR_FFEnd;")
    a("\t\t\t\ttr_nobgm=false;")
    a("\t\t\t\ttr_stall=%d;" % STALL_FRAMES)
    a("\t\t\t\tq=TR_Variant(p,id,GetCommonDataDefault(\"TR_BossStep\",0)+0);")
    a("\t\t\t\tif(bn>=0&&GetCommonDataDefault(\"TR_BossBgm\",0)+0>0)")
    a("\t\t\t\t{")
    a("\t\t\t\t\ttr_bgm_n=bn;")
    a("\t\t\t\t\ttr_nozako=true;")
    a("\t\t\t\t\tSetMusic(bgm[bn],BGM_PLAY);")
    a("\t\t\t\t}")
    a("\t\t\t\telse if(tr_last_n>=0){SetMusic(bgm[tr_last_n],BGM_PLAY);}")
    a("\t\t\t}")
    a("\t\t\telse if(tr_ff){go=false;}")
    a("\t\t}")
    a("\t\telse if(tr_ff){go=false;}")
    a("\t}")
    a("\tif(go){CreateEnemyBossFromFile(q,x,y,a,b,c);}")
    a("}")
    a("")
    a("// every SetMusic(bgm[N],cmd) of the stage scripts goes through here. While a jump fast-forwards to a boss the")
    a("// music is only remembered; the boss's own start plays it, so the BGM begins together with the boss script")
    a("function TR_Music(let n,let c)")
    a("{")
    a("\tif(c==BGM_PLAY&&tr_bgm_n==n){tr_bgm_n=-1;}")
    a("\telse if(tr_ff&&tr_nobgm)")
    a("\t{")
    a("\t\tif(c==BGM_PLAY){tr_last_n=n;}else{tr_last_n=-1;}")
    a("\t}")
    a("\telse{SetMusic(bgm[n],c);}")
    a("}")
    a("")
    a("// the rushing-effect intro is skipped while a jump fast-forwards")
    a("function TR_Rush")
    a("{")
    a("\tif(!tr_ff){RushingEffect;}")
    a("}")
    a("")
    a("// conditions around a chosen boss are forced so that the boss is reached whatever the game state is")
    a("function TR_Or(let id,let c)")
    a("{")
    a("\tlet r=c;")
    a("\tif(TR_Gate&&GetCommonDataDefault(\"TR_BossSite\",0)+0==id){r=true;}")
    a("\treturn r;")
    a("}")
    a("")
    a("function TR_Not(let id,let c)")
    a("{")
    a("\tlet r=c;")
    a("\tif(TR_Gate&&GetCommonDataDefault(\"TR_BossSite\",0)+0==id){r=false;}")
    a("\treturn r;")
    a("}")
    a("")
    text = NL.join(L) + NL
    # the request is read once (TR_Snap, or from the replay) and every later use reads that copy
    idx = dict((k, i) for i, k in enumerate(["Stage", "PartStart", "PartBlk", "BossSite", "BossBlk", "BossPart",
                                             "BossStep", "Route", "RouteLen", "Mode", "Quick", "BossBgm",
                                             "EnterPart"]))
    text = re.sub(r'GetCommonDataDefault\("TR_(%s)",-?\d+\)(?:\+0)?' % "|".join(idx),
                  lambda m: "tr_c[%d]" % idx[m.group(1)], text)
    return text


# ----------------------------------------------------------------------------------
# install / uninstall
# ----------------------------------------------------------------------------------
class PatchError(Exception):
    pass


def find_root(path):
    """Accept the game folder, the GameData folder, or a path inside it."""
    p = os.path.abspath(path)
    for _ in range(6):
        if os.path.isdir(os.path.join(p, "GameData", "SystemData")):
            return p
        if os.path.basename(p).lower() == "gamedata" and os.path.isdir(os.path.join(p, "SystemData")):
            return os.path.dirname(p)
        np_ = os.path.dirname(p)
        if np_ == p:
            break
        p = np_
    return None


def _p(root, rel):
    return os.path.join(root, *rel.split("/"))


def is_installed(root):
    return os.path.exists(_p(root, MANIFEST))


def hook_version(root):
    """Version number of the installed hook file, 0 when none."""
    try:
        t = read_text(_p(root, HOOK_REL))
    except IOError:
        return 0
    m = re.match(r"//\s*" + MARK + r" live bridge v(\d+)", t)
    return int(m.group(1)) if m else 1


def needs_install(root):
    import ptpractice as P
    r = find_root(root) if root else None
    return bool(r) and (not is_installed(r) or hook_version(r) != P.HOOK_VERSION)


def is_pt_tree(root):
    """True when this folder holds the Phantasmagoria Trues scripts this patcher understands."""
    r = find_root(root) if root else None
    if not r:
        return False
    try:
        sb = read_text(_p(r, "GameData/SystemData/SystemBase.txt"))
        ml = read_text(_p(r, "GameData/SystemData/GameMainLoopSystem.txt"))
        gl = read_text(_p(r, "GameData/SystemData/GameLocalData.txt"))
    except IOError:
        return False
    return ("GameMainLoopSystem.txt" in sb and "itempoint" in ml and "function wait(" in gl
            and os.path.exists(_p(r, "GameData/StageData/Stage1.txt")))


def _backup(root, rel, manifest):
    src = _p(root, rel)
    dst = _p(root, BACKUP_DIR + "/" + rel)
    if not os.path.isdir(os.path.dirname(dst)):
        os.makedirs(os.path.dirname(dst))
    if not os.path.exists(dst):
        shutil.copyfile(src, dst)
    manifest.append("M " + rel)


def preview(root):
    """Describe what install would do, without touching anything."""
    root = find_root(root)
    if not root:
        raise PatchError("GameData folder not found")
    lines = []
    for num, name in sorted(STAGE_FILES.items()):
        rel = "GameData/StageData/%s.txt" % name
        if not os.path.exists(_p(root, rel)):
            lines.append("%s: file missing" % rel)
            continue
        info = analyze_stage(_pristine(root, rel), name)
        lines.append("%s: %d part call(s) in %d route block(s), %d boss call(s), %d enemy spawn(s)" % (
            rel, len(info.part_edits), len(info.blocks), len(info.sites), len(info.zako_edits)))
    return lines


WAIT_OLD = "function wait(let n){loop(n){yield;}}"
BOSS_OLD = "if(spelltimer<=0){AddLife(-GetEnemyLife);}"
BOSS_NEW = ('if(spelltimer<=0){AddLife(-GetEnemyLife);} '
            'if(GetCommonDataDefault("TR_EndNow",0)+0==1){SetCommonData("TR_EndNow",0);AddLife(-GetEnemyLife);} //' + MARK)
WAIT_NEW = "function wait(let n){if(tr_ff){yield;}else{loop(n){yield;}}} //" + MARK


def install(root, log=None):
    root = find_root(root)
    if not root:
        raise PatchError("GameData folder not found next to the given path")
    log = log or (lambda s: None)
    if is_installed(root):
        uninstall(root, log)
    manifest = []
    problems = []

    def need(rel):
        if not os.path.exists(_p(root, rel)):
            raise PatchError("expected file is missing: " + rel)

    # 1. includes
    rel = "GameData/SystemData/SystemBase.txt"
    need(rel)
    t = read_text(_p(root, rel))
    anchor = '#include_function".\\GameData\\SystemData\\GameMainLoopSystem.txt";'
    if anchor not in t:
        raise PatchError("SystemBase.txt does not contain the expected include list")
    _backup(root, rel, manifest)
    t = t.replace(anchor, anchor + NL + '#include_function".\\GameData\\SystemData\\PracticeHook.txt"; //' + MARK, 1)
    gm = re.findall(r"^[ \t]*GameMenu;", t, re.M)
    if len(gm) != 1:
        raise PatchError("SystemBase.txt: expected exactly one 'GameMenu;' call, found %d" % len(gm))
    t = re.sub(r"^([ \t]*)GameMenu;", r"\1TR_Menu; //" + MARK, t, count=1, flags=re.M)
    write_text(_p(root, rel), t)
    log("patched " + rel)

    # 2. per-frame call
    rel = "GameData/SystemData/GameMainLoopSystem.txt"
    need(rel)
    t = read_text(_p(root, rel))
    a2 = 'subrate=GetCommonDataDefault("SubRate",100);'
    if a2 not in t:
        raise PatchError("GameMainLoopSystem.txt does not contain the expected SubRate line")
    _backup(root, rel, manifest)
    t = t.replace(a2, a2 + NL + "\tTR_Poll; //" + MARK, 1)
    write_text(_p(root, rel), t)
    log("patched " + rel)

    # 3. wait() fast-forward
    rel = "GameData/SystemData/GameLocalData.txt"
    need(rel)
    t = read_text(_p(root, rel))
    if WAIT_OLD not in t:
        raise PatchError("GameLocalData.txt does not contain the expected wait() definition")
    _backup(root, rel, manifest)
    write_text(_p(root, rel), t.replace(WAIT_OLD, WAIT_NEW, 1))
    log("patched " + rel)

    # 3b. the replay file carries the request, the logged values and the final values
    rel = "GameData/SystemData/GameMemorySystem.txt"
    need(rel)
    t = read_text(_p(root, rel))
    a3 = 'SetCommonData("Memory_Others",replay_others);'
    if t.count(a3) != 1:
        raise PatchError("GameMemorySystem.txt does not contain the expected replay save line")
    _backup(root, rel, manifest)
    write_text(_p(root, rel), t.replace(a3, 'SetCommonData("Memory_Others",TR_ReplayOthers(replay_others)); //' + MARK, 1))
    log("patched " + rel)

    # 3b2. the "Practice tool" label drawn between the gauges (shows in every recording made with this tool)
    need(GBG_REL)
    t = read_text(_p(root, GBG_REL))
    if GBG_OLD not in t:
        raise PatchError("GameBackGroundSystem.txt does not contain the expected gauge drawing call")
    _backup(root, GBG_REL, manifest)
    write_text(_p(root, GBG_REL), t.replace(GBG_OLD, GBG_NEW + MARK, 1))
    import ptlabel
    png, how = ptlabel.make_png()
    os.makedirs(os.path.dirname(_p(root, LABEL_REL)), exist_ok=True)
    with open(_p(root, LABEL_REL), "wb") as f:
        f.write(png)
    manifest.append("A " + LABEL_REL)
    log("practice tool label written (%s)" % how)

    # 3c. "end this pattern now": the boss main loop obeys the TR_EndNow flag set by the hook
    rel = "GameData/EnemyData/EnemyBossMainLoop.txt"
    need(rel)
    t = read_text(_p(root, rel))
    if BOSS_OLD not in t:
        raise PatchError("EnemyBossMainLoop.txt does not contain the expected pattern-end line")
    _backup(root, rel, manifest)
    write_text(_p(root, rel), t.replace(BOSS_OLD, BOSS_NEW, 1))
    log("patched " + rel)

    # 4. stages
    table = {}
    for num, name in sorted(STAGE_FILES.items()):
        rel = "GameData/StageData/%s.txt" % name
        if not os.path.exists(_p(root, rel)):
            problems.append("missing " + rel)
            continue
        t = read_text(_p(root, rel))
        info = analyze_stage(t, name, valid_modes(num))
        if info.open_idx < 0:
            problems.append("could not find function %s in %s" % (name, rel))
            continue
        edits = [(info.open_idx + 1, info.open_idx + 1, " TR_StageInit;")]
        for (s, e, indent, pname, k, blk, stmt) in info.part_edits:
            # a boss sets the bullet clip to 32 for good; jumping past one has to leave the same clip behind
            skipped_boss = any(r[0] <= st_["pos"] < r[1] for r in info.part_regions.get(s, []) for st_ in info.sites)
            if skipped_boss:
                stmt += "SetShotAutoDeleteClip(32,32,32,32);"
            pre = "if(TR_Entry(%d)){%s}" % (k, stmt) if stmt else ""
            edits.append((s, e, "%sif(TR_PartGo(%d,%d,%d)){%s%s;}" % (indent, k, blk, int(pname[4:]), pre, pname)))
        bgm_of = dict((x["idx"], x["bgm"]) for x in info.sites)
        for (s, e, pclose, site) in info.boss_edits:
            edits.append((s, e, "TR_Boss"))
            bn = bgm_of.get(site)
            edits.append((pclose, pclose, ",%d,%d" % (num * 100 + site, -1 if bn is None else bn)))
        for (cs, ce), wraps in info.cond_edits.items():
            new = t[cs:ce]
            seen = []
            for kind, idx in wraps:
                if (kind, idx) in seen:
                    continue
                seen.append((kind, idx))
                new = "TR_%s(%d,%s)" % ("Or" if kind == "or" else "Not", num * 100 + idx, new)
            edits.append((cs, ce, new))
        for (s, e, n_, cmd) in info.music_edits:
            edits.append((s, e, "TR_Music(%d,%s)" % (n_, cmd)))
        for (s, e) in info.rush_edits:
            edits.append((s, e, "TR_Rush"))
        for (s, e) in info.zako_edits:
            edits.append((s, e, "TR_Zako"))
        edits.extend(info.task_edits)
        for (s, e) in info.warn_edits:
            edits.append((s, e, "TR_Warn"))
        for (s, e) in info.wind_edits:
            edits.append((s, e, "TR_Wind"))
        for (pos_, n_) in info.enter_edits:
            edits.append((pos_, pos_, " TR_Enter(%d);" % n_))
        for (s, e) in info.area_edits:
            edits.append((s, e, "TR_Area"))
        _backup(root, rel, manifest)
        for s, e, rep in sorted(edits, key=lambda x: (x[0], x[1]), reverse=True):
            t = t[:s] + rep + t[e:]
        t = "//" + MARK + " patched stage script (backup in GameData/PT_Backup)" + NL + t
        write_text(_p(root, rel), t)
        log("patched %s (%d part call(s), %d boss call(s), %d spawn(s))" % (
            rel, len(info.part_edits), len(info.boss_edits), len(info.zako_edits)))

        # plural variants for every boss file this stage lists
        steps_avail = {}
        for rp in info.boss_files:
            src_rel = "GameData/EnemyData/" + rp
            if not os.path.exists(_p(root, src_rel)) or not src_rel.endswith(".txt"):
                continue
            st = read_text(_p(root, src_rel))
            ents = plural_entries(st)
            made = 0
            for v_, (si_, j_, _lab) in enumerate(ents[:MAX_STEPS + 1]):
                if v_ == 0:
                    continue
                v = make_variant_at(st, si_, j_)
                if v is None:
                    continue
                vrel = src_rel[:-4] + "_TR%d.txt" % v_
                write_text(_p(root, vrel), v)
                made = v_
                if ("A " + vrel) not in manifest:
                    manifest.append("A " + vrel)
            steps_avail[rp] = made
        for s in info.sites:
            if s["cands"]:
                table[num * 100 + s["idx"]] = {"gm": s["gm"],
                                               "cands": [(c, steps_avail.get(c, 0)) for c in s["cands"]]}

    # 5. hook file (after the stages: it needs the list of variants)
    write_text(_p(root, HOOK_REL), hook_text(table))
    manifest.append("A " + HOOK_REL)
    mdir = _p(root, BACKUP_DIR)
    if not os.path.isdir(mdir):
        os.makedirs(mdir)
    with open(_p(root, MANIFEST), "w") as f:
        f.write("\n".join(manifest) + "\n")
    return problems


def uninstall(root, log=None):
    root = find_root(root)
    if not root:
        raise PatchError("GameData folder not found")
    log = log or (lambda s: None)
    mf = _p(root, MANIFEST)
    if not os.path.exists(mf):
        return False
    with open(mf) as f:
        entries = [l.strip() for l in f if l.strip()]
    for e in entries:
        kind, rel = e[0], e[2:]
        if kind == "M":
            b = _p(root, BACKUP_DIR + "/" + rel)
            if os.path.exists(b):
                shutil.copyfile(b, _p(root, rel))
                log("restored " + rel)
        elif kind == "A":
            if os.path.exists(_p(root, rel)):
                os.remove(_p(root, rel))
                log("removed " + rel)
    shutil.rmtree(_p(root, BACKUP_DIR), ignore_errors=True)
    return True


def _pristine(root, rel):
    t = read_text(_p(root, rel))
    if MARK in t:
        b = _p(root, BACKUP_DIR + "/" + rel)
        if os.path.exists(b):
            t = read_text(b)
    return t


def valid_modes(stage_num):
    """Difficulty values (gamemode) a stage can be played in."""
    if stage_num == 10:
        return (3,)             # Terminus
    if stage_num in (7, 8, 9):
        return (0, 1)           # Unseen Areas are not reachable on Unlimited
    return (0, 1, 2)


ZONE_NAMES = {0: "Standard", 1: "Advanced", 2: "Unlimited"}


def block_name(info, blk):
    """Name of a route block. Stage 4 has a left route, a right route (Standard / Advanced) and a block
    without any route choice (Unlimited, or super mode); other stages have a single block."""
    if not info.block_route:
        return "Route %d" % blk if len(info.blocks) > 1 else ""
    bits = info.block_route.get(blk)
    if bits is None:
        return "Unlimited (no routes)" if info.block_modes.get(blk) == [2] else "No route choice"
    return "Left route" if bits[0] else "Right route"


def _block_routes(info, blk):
    bits = info.block_route.get(blk)
    if bits is None:
        return []
    return [{"label": block_name(info, blk), "bits": bits}]


def stage_report(root, mode=None):
    """For the GUI (mode = difficulty 0/1/2 to show only what exists there, None = everything).
    {stage_num: {'blocks': [[Part..]], 'parts': [...], 'bosses': [...]}}

    parts : {label, k, blk, name}                  jump to a part (everything before it is skipped)
    bosses: {label, gid, blk, part, ff, steps}     jump to a boss; steps = labels of its spell groups
    """
    root = find_root(root)
    out = {}
    for num, name in sorted(STAGE_FILES.items()):
        rel = "GameData/StageData/%s.txt" % name
        if not os.path.exists(_p(root, rel)):
            continue
        info = analyze_stage(_pristine(root, rel), name, valid_modes(num))
        if mode is not None and num != 10 and mode not in valid_modes(num):
            continue
        multi = len(info.blocks) > 1
        parts = []
        for bi, names in enumerate(info.blocks, start=1):
            if mode is not None and info.block_modes.get(bi) is not None and mode not in info.block_modes[bi] \
                    and num != 10:
                continue
            for k, nm in enumerate(names, start=1):
                if multi:
                    lab = "%s: %s" % (block_name(info, bi), "start" if k == 1 else "part %d" % k)
                else:
                    lab = "Stage start" if k == 1 else "Part %d start" % k
                parts.append({"label": lab, "k": k, "blk": bi, "name": nm,
                              "routes": _block_routes(info, bi),
                              "mode": 2 if info.block_modes.get(bi) == [2] else None})
        if info.graph:
            for ge in graph_part_entries(info):
                parts.append({"label": ge["label"], "k": 1, "blk": 1, "name": "Part%d" % ge["part"],
                              "routes": ge["routes"], "mode": None, "enter": ge["part"]})
        bosses = []
        steps_cache = {}
        shown = [s for s in site_order(info) if mode is None or num == 10 or mode in s["modes"]]
        for n_, s in enumerate(shown, start=1):
            labels = []
            for c in s["cands"]:
                if c not in steps_cache:
                    sp = _p(root, "GameData/EnemyData/" + c)
                    steps_cache[c] = step_labels(read_text(sp)) if os.path.exists(sp) else []
                if len(steps_cache[c]) > len(labels):
                    labels = steps_cache[c]
            names = []
            for gi, c in enumerate(s["cands"]):
                if s["gm"] and mode is not None and gi != mode and num != 10:
                    continue
                if s["gm"] and mode is None and gi not in s["modes"]:
                    continue
                tt = boss_title(c)
                if tt not in names:
                    names.append(tt)
            title = " / ".join(names) or s["arg"]
            if not s["blk"]:
                where = "fast-forward from the stage start"
            elif s["part"]:
                where = "in part %d" % s["part"]
            else:
                where = "after the last part"
            if info.block_route and s["blk"]:
                where += ", " + block_name(info, s["blk"])
            where = ("stage boss, " if s["bgm"] is not None else "midboss, ") + where
            if s["blk"]:
                routes = _block_routes(info, s["blk"])
            elif s["part"] and info.graph:
                routes = [{"label": lab_, "bits": bits_} for lab_, bits_ in routes_to(info, s["part"])]
            else:
                routes = []
            bosses.append({"label": "Boss %d: %s  (%s)" % (n_, title, where), "gid": num * 100 + s["idx"],
                           "blk": s["blk"], "part": s["part"], "ff": s["blk"] == 0,
                           "steps": labels[:MAX_STEPS + 1], "routes": routes, "bgm": s["bgm"],
                           "mode": 2 if info.block_modes.get(s["blk"]) == [2] else None})
        out[num] = {"blocks": info.blocks, "parts": parts, "bosses": bosses}
    return out
