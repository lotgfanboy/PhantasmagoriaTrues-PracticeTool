# -*- coding: utf-8 -*-
"""
ptpractice - the practice settings model for Phantasmagoria Trues.

Everything here comes from the game's own scripts (GameMenuSystem.txt, GameMemorySystem.txt,
GameMainLoopSystem.txt): the practice menu keeps its ten settings in Memory_Others[4..13].
This tool never writes anything else in the save (no unlock flags, no wallpaper, no config).
"""
import os
import shutil
import time

import ptcd

SAVE_NAME = "PhantasmagoriaTrues_save.dat"


class Field(object):
    def __init__(self, ident, others_idx, label, lo, hi, default, step, help_text):
        self.ident = ident          # short id used on the command line and in the bridge
        self.others_idx = others_idx
        self.label = label
        self.lo, self.hi, self.default = lo, hi, default   # the game menu's own range
        self.step = step
        self.help = help_text


FIELDS = [
    Field("red",        4,  "Red gauge level",   0,     3,       0,      1,
          "0-3 -> RED 0 / 5001 / 8001 / 10000"),
    Field("base",       5,  "Base (item value)", 10000, 5000000, 10000,  1000,
          "itempoint; point items score base x rate^2 x subrate/100"),
    Field("multiply",   6,  "Multiply (rate)",   1,     999,     1,      1,
          "itemrate_num, 999 = hyper available"),
    Field("subrate",    7,  "Subrate",           100,   2500,    100,    20,
          "SubRate percentage (100 = x1.00)"),
    Field("lives",      8,  "Lives",             0,     15,      2,      1,
          "remaining lives at stage start"),
    Field("bombs",      9,  "Bombs",             0,     8,       2,      1,
          "bombs at stage start"),
    Field("cycle",      10, "1UP cycle",         0,     50,      0,      1,
          "number of 1UPs already triggered: extend_1up += cycle x step"),
    Field("up_gauge",   11, "1UP gauge %",       0,     99,      0,      1,
          "percent of the current 1UP requirement already collected"),
    Field("bomb_gauge", 12, "Bomb gauge %",      0,     99,      0,      1,
          "percent of the current bomb requirement already collected"),
    Field("graze",      13, "Graze gauge",       0,     199,     0,      1,
          "graze count towards the next break (break at 200)"),
]
FIELD_BY_ID = dict((f.ident, f) for f in FIELDS)

N_OTHERS, N_CONFIG, N_FLAGS = 20, 10, 15

# What the hook adds to a replay (appended to its Memory_Others array, from index 20 on):
#   +0 magic  +1 version  +2 frames waited before the menu  +3 number of logged applications
#   +4..+16 the section request (SECTION_KEYS order)
#   +17.. 8 logged applications of practice values: frame, mask, one value per FIELDS entry
#   then: 1 = final values present, and the final values (FINAL_FIELDS order)
REC_BASE, REC_MAGIC, REC_VERSION, REC_EVENTS = 20, 7777, 1, 8
SECTION_KEYS = ["stage", "part_start", "part_blk", "boss_site", "boss_blk", "boss_part", "boss_step",
                "route", "route_len", "mode", "quick", "boss_bgm", "enter_part"]
FINAL_FIELDS = ["score", "lives", "bombs", "graze", "base", "multiply", "subrate", "red", "cycle",
                "up_gauge", "bomb_gauge", "point_count", "rate_count", "frames"]
REC_EV0 = REC_BASE + 17
REC_EVSIZE = 2 + len(FIELDS)
REC_FIN = REC_EV0 + REC_EVENTS * REC_EVSIZE
REC_END = REC_FIN + 1 + len(FINAL_FIELDS)

# live bridge key per field, e.g. up_gauge -> TR_UpGauge
BRIDGE_KEYS = dict((f.ident, "TR_" + "".join(p.capitalize() for p in f.ident.split("_")))
                   for f in FIELDS)
BRIDGE_SEQ, BRIDGE_MASK = "TR_Seq", "TR_Mask"
BRIDGE_PART, BRIDGE_SITE, BRIDGE_STEP = "TR_PartStart", "TR_BossSite", "TR_BossStep"
BRIDGE_PBLK, BRIDGE_BBLK, BRIDGE_BPART = "TR_PartBlk", "TR_BossBlk", "TR_BossPart"
BRIDGE_ROUTE, BRIDGE_RLEN = "TR_Route", "TR_RouteLen"      # forced left/right choices (bit i = i-th choice, 1 = left)
BRIDGE_ENTER = "TR_EnterPart"                               # part of a branching stage to start in (0 = none)
BRIDGE_BBGM = "TR_BossBgm"                                  # 1 = the chosen boss is a stage boss (its own BGM)
BRIDGE_MARK = "TR_Mark"      # the tool writes 1 after sending; a script restart wipes it back to 0
BRIDGE_MODE, BRIDGE_QUICK = "TR_Mode", "TR_Quick"          # TR_Mode = gamemode+1 for a menu-less start (0 = use the game setting)
# read-only values the hook publishes every frame (the program only reads them)
READ_KEYS = ["TR_R_Lives", "TR_R_Bombs", "TR_R_Graze", "TR_R_UpGauge", "TR_R_BombGauge",
             "TR_R_Cycle", "TR_R_PointCount", "TR_R_RateCount", "TR_R_Red", "TR_R_Mode", "TR_R_Stage", "TR_R_Ver", "TR_R_Frame"]
HOOK_VERSION = 14
CMD_ENDPAT, CMD_GAMEOVER = len(FIELDS), len(FIELDS) + 1     # command bits of TR_Mask (not practice values)


def default_profile():
    return dict((f.ident, f.default) for f in FIELDS)


def clamp_profile(profile, allow_beyond=False):
    out = {}
    for f in FIELDS:
        v = int(round(float(profile.get(f.ident, f.default))))
        if allow_beyond:
            v = max(0, v)       # nothing in the game makes a negative setting meaningful
        else:
            v = max(f.lo, min(f.hi, v))
        out[f.ident] = v
    return out


def _fit(arr, n, fill):
    arr = list(arr) if isinstance(arr, list) else []
    while len(arr) < n:
        arr.append(fill)
    return arr


def read_profile(cd):
    """Practice settings as stored (0 stays 0: the game menu substitutes its own defaults)."""
    others = _fit(cd.get("Memory_Others"), N_OTHERS, 0.0)
    return dict((f.ident, int(others[f.others_idx])) for f in FIELDS)


def apply_profile(cd, profile, allow_beyond=False):
    prof = clamp_profile(profile, allow_beyond)
    others = _fit(cd.get("Memory_Others"), N_OTHERS, 0.0)
    for f in FIELDS:
        others[f.others_idx] = float(prof[f.ident])
    cd.set("Memory_Others", others)
    return prof


def new_save(version=1.2):
    cd = ptcd.CommonData()
    cd.set("Memory_Version", float(version))
    cd.set("Memory_HighScore", [0.0] * 40)
    cd.set("Memory_HighScore_Stage", [0.0] * 40)
    cd.set("Memory_SpellResult_TotalCount", [0.0] * 200)
    cd.set("Memory_SpellResult_GetCount", [0.0] * 200)
    cd.set("Memory_FlagData", [False] * N_FLAGS)
    cd.set("Memory_ConfigData", [3.0, 0.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    cd.set("Memory_Others", [0.0] * N_OTHERS)
    return cd


def load_save(path):
    with open(path, "rb") as f:
        data = f.read()
    return ptcd.parse(data, strict=False), data


def write_save(path, cd, original=None):
    """Write with a timestamped backup. Refuses when the file did not round-trip byte-exact."""
    if os.path.exists(path):
        if original is None:
            with open(path, "rb") as f:
                original = f.read()
        if not ptcd.roundtrip_ok(original):
            raise ValueError("this save file does not re-serialise identically; not touching it")
        shutil.copyfile(path, path + ".bak-" + time.strftime("%Y%m%d-%H%M%S"))
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(ptcd.build(cd))
    if os.path.exists(path):
        os.remove(path)
    os.rename(tmp, path)


class ReplayInfo(object):
    def __init__(self):
        self.how = ""
        self.version = None
        self.profile = None
        self.others = None
        self.warnings = []
        self.record = None


def parse_record(others):
    """What the hook stored in a replay (see REC_BASE): section request, logged applications, final values.
    None when the replay was recorded without the hook."""
    o = list(others or [])
    if len(o) < REC_BASE + 17 or int(round(o[REC_BASE])) != REC_MAGIC:
        return None
    iv = lambda i: int(round(o[i]))
    rec = {"version": iv(REC_BASE + 1), "wait": iv(REC_BASE + 2), "section": {}, "events": [], "final": None}
    for k, name in enumerate(SECTION_KEYS):
        rec["section"][name] = iv(REC_BASE + 4 + k)
    n = min(iv(REC_BASE + 3), REC_EVENTS)
    for i in range(n):
        b = REC_EV0 + i * REC_EVSIZE
        if len(o) < b + REC_EVSIZE:
            break
        mask = iv(b + 1)
        vals = dict((f.ident, iv(b + 2 + bit)) for bit, f in enumerate(FIELDS) if (mask >> bit) & 1)
        rec["events"].append({"frame": iv(b), "values": vals})
    if len(o) >= REC_END and iv(REC_FIN) == 1:
        rec["final"] = dict((name, o[REC_FIN + 1 + k]) for k, name in enumerate(FINAL_FIELDS))
    return rec


def read_replay(path):
    with open(path, "rb") as f:
        data = f.read()
    found, how = ptcd.scan_replay(data)
    info = ReplayInfo()
    info.how = how
    if "Memory_Others" not in found:
        info.warnings.append("no Memory_Others block found: the replay stores no settings, or its "
                             "container is compressed in a way this tool does not know")
        return info
    cd = ptcd.CommonData()
    for k, v in found.items():
        cd.set(k, v)
    info.version = found.get("Memory_Version")
    info.others = _fit(found["Memory_Others"], N_OTHERS, 0.0)
    info.record = parse_record(found["Memory_Others"])
    info.profile = read_profile(cd)
    # slots 10-13 are shared with the unseen-area clear state (Stage6 / StageEx1-3 AreaUnlock)
    for ident in ("cycle", "up_gauge", "bomb_gauge", "graze"):
        f = FIELD_BY_ID[ident]
        if info.profile[ident] > f.hi:
            info.warnings.append("%s = %d is above the practice menu range: that slot is also used "
                                 "by the extra-stage unlock bookkeeping" % (f.label, info.profile[ident]))
    return info
