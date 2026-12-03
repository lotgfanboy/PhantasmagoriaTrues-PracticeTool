# -*- coding: utf-8 -*-
"""ptlive - live control of a running game: status readout and the TR_* command bridge."""

import ptgame
import ptpractice as P

# game common-data key -> label shown in the program (the game's own names are different)
HUD_KEYS = ["Score", "ItemPoint", "SubRate", "Rate", "RED"]
HUD_LABELS = {"Score": "Score", "ItemPoint": "Base", "SubRate": "Rate", "Rate": "Multiply", "RED": "Red gauge"}
# values the hook publishes: key -> label
READ_LABELS = [("TR_R_PointCount", "Point items"), ("TR_R_RateCount", "Rate items"),
               ("TR_R_Lives", "Lives"), ("TR_R_Bombs", "Bombs"), ("TR_R_Graze", "Graze"),
               ("TR_R_UpGauge", "1UP gauge %"), ("TR_R_BombGauge", "Bomb gauge %"),
               ("TR_R_Cycle", "1UP cycle")]


def live_to_profile(status):
    """Practice values that can be filled from a status() result. Returns {field_ident: int}."""
    out = {}
    hud, rd = status.get("hud", {}), status.get("read", {})

    def num(v):
        return None if v is None else int(round(v))
    if num(hud.get("ItemPoint")) is not None:
        out["base"] = num(hud["ItemPoint"])
    if num(hud.get("SubRate")) is not None:
        out["subrate"] = num(hud["SubRate"])
    if num(hud.get("Rate")) is not None:
        out["multiply"] = max(1, num(hud["Rate"]))
    red = hud.get("RED")
    if red is not None:
        out["red"] = 3 if red >= 10000 else 2 if red >= 8001 else 1 if red >= 5001 else 0
    if status.get("hook"):
        for key, ident in (("TR_R_Lives", "lives"), ("TR_R_Bombs", "bombs"), ("TR_R_Graze", "graze"),
                           ("TR_R_UpGauge", "up_gauge"), ("TR_R_BombGauge", "bomb_gauge"),
                           ("TR_R_Cycle", "cycle"), ("TR_R_Red", "red")):
            if rd.get(key) is not None:
                out[ident] = num(rd[key])
    return out


class Bridge(object):
    def __init__(self, live):
        self.live = live

    def status(self):
        """Returns dict: ok, error, hud{key:value}, bridge(bool: TR_Seq present)."""
        ents, err = self.live.entries()
        d = dict((e.key, e) for e in ents)
        hud = dict((k, d[k].value if k in d and d[k].vtype == 0 else None) for k in HUD_KEYS)
        rd = dict((k, d[k].value if k in d and d[k].vtype == 0 else None) for k in P.READ_KEYS)
        hook_ver = rd.get("TR_R_Ver")
        return {"ok": not err, "error": err, "hud": hud, "read": rd, "bridge": P.BRIDGE_SEQ in d,
                "mark": d[P.BRIDGE_MARK].value if P.BRIDGE_MARK in d and d[P.BRIDGE_MARK].vtype == 0 else None,
                "quick": d[P.BRIDGE_QUICK].value if P.BRIDGE_QUICK in d and d[P.BRIDGE_QUICK].vtype == 0 else None,
                "play_mode": d["PlayMode"].value if "PlayMode" in d and d["PlayMode"].vtype == 0 else None,
                "hook": bool(hook_ver) and int(hook_ver) == P.HOOK_VERSION,
                "hook_version": int(hook_ver) if hook_ver else 0,
                # the running script keeps these in common data: this is how we know it is Phantasmagoria Trues
                "is_pt": any(k in d for k in ("Memory_Others", "Memory_ConfigData", "Memory_FlagData")),
                "shared": [k for k, e in d.items() if k.startswith("TR_") and e.refcount != 1]}

    def _put(self, key, value):
        return self.live.write_real(key, value)

    def send_profile(self, profile, only=None):
        """Write the chosen fields then bump the sequence. Returns list of problems."""
        problems = []
        cur, err = self.live.find(P.BRIDGE_SEQ)
        if cur is None:
            return ["bridge keys are not present yet (is the hook installed and a stage or menu running? %s)" % err]
        mask = 0
        for bit, f in enumerate(P.FIELDS):
            if only is not None and f.ident not in only:
                continue
            r = self._put(P.BRIDGE_KEYS[f.ident], profile[f.ident])
            if r:
                problems.append("%s: %s" % (f.label, r))
            else:
                mask |= 1 << bit
        if mask == 0:
            return problems or ["nothing to send"]
        r = self._put(P.BRIDGE_MASK, mask)
        if r:
            return problems + ["mask: " + r]
        cur, _ = self.live.find(P.BRIDGE_SEQ)
        nxt = (int(cur.value) + 1) % 1000000
        r = self._put(P.BRIDGE_SEQ, nxt)
        if r:
            problems.append("seq: " + r)
        self.set_mark()
        return problems

    def set_mark(self):
        """Tells us later whether the script was restarted (a restart blanks every TR_ value, this one included)."""
        return self._put(P.BRIDGE_MARK, 1)

    def send_command(self, bit):
        """One-shot hook command (P.CMD_ENDPAT / P.CMD_GAMEOVER): a mask with just that bit, then a new sequence."""
        cur, err = self.live.find(P.BRIDGE_SEQ)
        if cur is None:
            return "bridge keys are not present (%s)" % err
        r = self._put(P.BRIDGE_MASK, 1 << bit)
        if r:
            return "mask: " + r
        return self._put(P.BRIDGE_SEQ, (int(cur.value) + 1) % 1000000)

    def send_section(self, stage, part_start=1, part_blk=0, boss_site=0, boss_blk=0, boss_part=0, boss_step=0,
                     route=None, mode=None, quick=False, boss_bgm=False, enter_part=0):
        """route: list of 0/1 choices (1 = left) that replace the stage's left/right selections, or None.
        mode: gamemode to start in (None = the game's own difficulty setting).
        quick: when True the game skips its menu after a restart and starts this section directly."""
        problems = []
        bits = 0
        for i, b in enumerate(route or []):
            if b:
                bits |= 1 << i
        for key, v in ((P.BRIDGE_PART, part_start), (P.BRIDGE_PBLK, part_blk), (P.BRIDGE_SITE, boss_site),
                       (P.BRIDGE_BBLK, boss_blk), (P.BRIDGE_BPART, boss_part), (P.BRIDGE_STEP, boss_step),
                       (P.BRIDGE_BBGM, 1 if boss_bgm else 0), (P.BRIDGE_ENTER, enter_part), (P.BRIDGE_ROUTE, bits), (P.BRIDGE_RLEN, len(route or [])), (P.BRIDGE_MODE, 0 if mode is None else mode + 1),
                       ("TR_Stage", stage), (P.BRIDGE_QUICK, 1 if (quick and stage) else 0)):
            r = self._put(key, v)
            if r:
                problems.append("%s: %s" % (key, r))
        self.set_mark()
        return problems


# ----------------------------------------------------------------------------------
# a tiny stand-in for the game + hook, for --demo and for tests
# ----------------------------------------------------------------------------------
class SimGame(object):
    """Mimics what PracticeHook.txt does each frame, on a synthetic memory image."""

    def __init__(self):
        keys = ["TR_Seq", "TR_Mask", "TR_Stage", "TR_PartStart", "TR_PartBlk", "TR_BossSite", "TR_BossBlk",
                "TR_BossPart", "TR_BossStep", "TR_Route", "TR_RouteLen", "TR_Mode", "TR_Quick", "TR_BossBgm", "TR_EnterPart", "TR_Mark"] + [P.BRIDGE_KEYS[f.ident] for f in P.FIELDS] + list(P.READ_KEYS)
        vals = [("Score", 1234567.0), ("SubRate", 100.0), ("Rate", 100.0),
                ("ItemPoint", 10000.0), ("RED", 0.0), ("Memory_Others", 0.0)] + [(k, 0.0) for k in keys]
        self.img = ptgame.build_image(vals)
        self.proc = ptgame.ImageProc(self.img)
        self.live = ptgame.LiveCommonData(self.proc.read, self.proc.write)
        self.last_seq = 0
        self.vars = dict(itempoint=10000, itemrate_num=100, subrate=100, lives=2, bombs=3,
                         extend_1up=1400, itempoint_getcount=0, itemmulti_getcount=0,
                         graze=0, red=0, extend_bomb=1000)
        self.applied = []
        self.frame = 0
        self.commands = []

    def _real(self, key):
        return self.live.reals([key])[0][key]

    def _set(self, key, v):
        e, _ = self.live.find(key)
        self.img.write(e.rep + 0x18, __import__("struct").pack("<d", float(v)))

    def publish(self):
        v = self.vars
        up = int(v["itempoint_getcount"] * 100 / v["extend_1up"])
        bg = int(v["itemmulti_getcount"] * 100 / v["extend_bomb"])
        for key, val in (("TR_R_Ver", P.HOOK_VERSION), ("TR_R_Lives", v["lives"]), ("TR_R_Bombs", v["bombs"]),
                         ("TR_R_Graze", v["graze"]), ("TR_R_UpGauge", up), ("TR_R_BombGauge", bg),
                         ("TR_R_Cycle", (v["extend_1up"] - 1400) // 50), ("TR_R_PointCount", v.get("pcount", 0)),
                         ("TR_R_RateCount", v.get("rcount", 0)), ("TR_R_Red", v["red"]), ("TR_R_Mode", 0), ("TR_R_Stage", 0), ("TR_R_Frame", self.frame)):
            self._set(key, val)

    def tick(self):
        self.frame += 1
        self.publish()
        seq = self._real("TR_Seq")
        if seq == self.last_seq:
            return
        self.last_seq = seq
        mask = int(self._real("TR_Mask"))
        for bit in (P.CMD_ENDPAT, P.CMD_GAMEOVER):
            if (mask >> bit) & 1:
                self.commands.append(bit)
        for bit, f in enumerate(P.FIELDS):
            if not (mask >> bit) & 1:
                continue
            v = self._real(P.BRIDGE_KEYS[f.ident])
            self.applied.append((f.ident, v))
            if f.ident == "base":
                self.vars["itempoint"] = v
                self._set("ItemPoint", v)
            elif f.ident == "multiply":
                self.vars["itemrate_num"] = v
                self._set("Rate", v)
            elif f.ident == "subrate":
                self.vars["subrate"] = v
                self._set("SubRate", v)
            elif f.ident == "lives":
                self.vars["lives"] = v
            elif f.ident == "bombs":
                self.vars["bombs"] = v
            elif f.ident == "cycle":
                self.vars["extend_1up"] = 1400 + v * 50
            elif f.ident == "up_gauge":
                self.vars["itempoint_getcount"] = int(v / 100.0 * self.vars["extend_1up"])
            elif f.ident == "bomb_gauge":
                self.vars["itemmulti_getcount"] = int(v / 100.0 * self.vars["extend_bomb"])
            elif f.ident == "graze":
                self.vars["graze"] = v
            elif f.ident == "red":
                self.vars["red"] = v
