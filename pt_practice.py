#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
PT Practice - practice tool for Phantasmagoria Trues (Danmakufu 0.12m), in the spirit of THprac.

  python pt_practice.py                       GUI (attaches to th_dnh.exe by itself)
  python pt_practice.py --demo                GUI on a simulated game
  python pt_practice.py status                what it can see (game, folders, save file)
  python pt_practice.py profile show|set ...  edit the practice settings in the save file
  python pt_practice.py replay FILE [--apply] read the settings stored in a replay
  python pt_practice.py bonus --stage N ...   stage clear bonus calculator (Terminus has its own rules)
  python pt_practice.py install|uninstall|preview  the script hook (sections + live bridge)
  python pt_practice.py selftest

Python 3.3+ (Python 3.4 runs on Windows XP).
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ptbonus
import ptcd
import ptgame
import ptlive
import pthotkey
import ptoverlay
import ptpatch
import ptpractice as P

INI = os.path.join(HERE, "pt_practice.ini")


# ----------------------------------------------------------------------------------
# settings + discovery
# ----------------------------------------------------------------------------------
def load_ini():
    d = {}
    try:
        with open(INI) as f:
            for line in f:
                if "=" in line:
                    k, v = line.rstrip("\r\n").split("=", 1)
                    d[k.strip()] = v
    except IOError:
        pass
    return d


PERSIST = [True]


def save_ini(d):
    if not PERSIST[0]:
        return
    try:
        with open(INI, "w") as f:
            for k in sorted(d):
                f.write("%s=%s\n" % (k, d[k]))
    except IOError:
        pass


def find_game_roots(start, depth=4):
    """Folders that contain GameData/SystemData, searched downwards from start."""
    found = []
    start = os.path.abspath(start)

    def walk(p, d):
        if d > depth or len(found) > 8:
            return
        if os.path.isdir(os.path.join(p, "GameData", "SystemData")):
            found.append(p)
            return
        try:
            names = sorted(os.listdir(p))
        except OSError:
            return
        for n in names:
            q = os.path.join(p, n)
            if os.path.isdir(q) and not n.startswith("."):
                walk(q, d + 1)
    walk(start, 0)
    return found


def find_save(root_or_dnh):
    """Locate PhantasmagoriaTrues_save.dat near the game."""
    cands = []
    base = os.path.abspath(root_or_dnh)
    for d in (base, os.path.dirname(base), os.path.dirname(os.path.dirname(base))):
        p = os.path.join(d, P.SAVE_NAME)
        if os.path.exists(p) and p not in cands:
            cands.append(p)
    for dp, dn, fn in os.walk(base):
        if dp[len(base):].count(os.sep) > 4:
            dn[:] = []
        if P.SAVE_NAME in fn:
            p = os.path.join(dp, P.SAVE_NAME)
            if p not in cands:
                cands.append(p)
    return cands


KEY_DEFAULTS = [("window", "F1"), ("overlay", "F2"), ("apply", "F5"), ("section", "F6"), ("endpat", "F3"),
                ("gameover", "F4")]
INI_KEY = {"window": "hotkey", "overlay": "overlay_key"}        # names used by older versions
KEY_LABELS = {"window": "Open / hide this window", "overlay": "Show / hide the live window",
              "apply": "Apply practice values", "section": "Apply the section",
              "endpat": "End the boss pattern / spellcard", "gameover": "Instant game over (to replay saving)"}


# ----------------------------------------------------------------------------------
# controller (no GUI; used by the CLI, the GUI and the tests)
# ----------------------------------------------------------------------------------
class Controller(object):
    def __init__(self, demo=False):
        self.demo = demo
        self.sim = ptlive.SimGame() if demo else None
        self.proc = None
        self.pid = 0
        self.exe_path = ""
        self.status_text = "not attached"
        self.live = None
        self.bridge = None
        self.ini = load_ini()
        self.game_root = self.ini.get("game_root", "")
        self.save_path = self.ini.get("save_path", "")
        self.auto_install = self.ini.get("auto_install", "1") != "0"
        self.score_style = self.ini.get("score_style", "jp") if self.ini.get("score_style") in ptoverlay.STYLES else "comma"
        self.overlay_on = self.ini.get("overlay", "1") != "0"
        self.keep_setup = self.ini.get("keep_setup", "0") == "1"
        z = self.ini.get("zone", "0")
        self.zone = int(z) if z in ("0", "1", "2") else 0              # Standard / Advanced / Unlimited
        self.keys = {}
        for name, dflt in KEY_DEFAULTS:
            self.keys[name] = pthotkey.normalize(self.ini.get(INI_KEY.get(name, "key_" + name), dflt)) or dflt
        self.armed = None            # last section + values sent, re-sent after a restart of the script
        self.auto_tried = False
        self.last_status = None

    # --- attach ---------------------------------------------------------
    def attach(self):
        if self.demo:
            self.live, self.bridge = self.sim.live, ptlive.Bridge(self.sim.live)
            self.status_text = "demo mode (simulated game)"
            return True
        if sys.platform != "win32":
            self.status_text = "live attach needs Windows (use --demo to try the interface)"
            return False
        procs = ptgame.find_processes("th_dnh.exe")
        if not procs:
            self.status_text = "waiting for th_dnh.exe ..."
            return False
        pid, path = procs[0]
        try:
            proc = ptgame.WinProcess(pid, writable=True)
        except OSError as ex:
            self.status_text = str(ex)
            return False
        why = ptgame.check_version(proc.read)
        if why:
            proc.close()
            self.status_text = "version check failed: " + why
            return False
        self.proc, self.pid, self.exe_path = proc, pid, path
        self.live = ptgame.LiveCommonData(proc.read, proc.write)
        self.bridge = ptlive.Bridge(self.live)
        self.status_text = "attached to pid %d" % pid
        if path and not self.game_root:
            roots = find_game_roots(os.path.dirname(path))
            if not roots:
                roots = find_game_roots(os.path.dirname(os.path.dirname(path)), 3)
            if roots:
                self.set_game_root(roots[0])
        return True

    def detach(self, why="detached"):
        if self.proc:
            self.proc.close()
        self.proc, self.live, self.bridge, self.pid = None, None, None, 0
        self.status_text = why
        self.auto_tried = False

    # --- hook commands ------------------------------------
    def hook_ready(self):
        st = self.last_status
        return bool(st and st.get("ok") and st.get("hook") and self.bridge is not None)

    def command(self, which):
        """which: 'endpat' or 'gameover'. Needs the hook. Returns a message for the log."""
        if not self.hook_ready():
            return "needs the hook running in the game (restart the script after it is installed)"
        st = self.last_status.get("read", {})
        if not st.get("TR_R_Stage"):
            return "no stage is running"
        bit = P.CMD_ENDPAT if which == "endpat" else P.CMD_GAMEOVER
        r = self.bridge.send_command(bit)
        if r:
            return "problem: " + str(r)
        return "boss pattern ended" if which == "endpat" else "game over requested"

    def rebind(self, name, spec):
        """Bind a key text such as 'Ctrl+F5' to an action. A key already used by another action is swapped over.
        Returns (ok, message)."""
        spec = pthotkey.normalize(spec)
        if spec is None:
            return False, "not a valid key"
        old = self.keys[name]
        msg = "%s = %s" % (KEY_LABELS[name], spec)
        for other, cur in list(self.keys.items()):
            if other != name and cur == spec:
                self.keys[other] = old
                self.set_pref(INI_KEY.get(other, "key_" + other), old)
                msg += " (%s now uses %s)" % (KEY_LABELS[other], old)
        self.keys[name] = spec
        self.set_pref(INI_KEY.get(name, "key_" + name), spec)
        return True, msg

    def set_pref(self, key, value):
        self.ini[key] = value
        save_ini(self.ini)

    def set_auto_install(self, on):
        self.auto_install = bool(on)
        self.ini["auto_install"] = "1" if on else "0"
        save_ini(self.ini)

    def autoinstall(self, status, log):
        """Install (or refresh) the script hook once the running game is recognised as Phantasmagoria Trues.
        Returns True when something was installed."""
        if self.auto_tried or not self.auto_install or not status or not status.get("ok"):
            return False
        if not status.get("is_pt"):
            return False                    # some other Danmakufu script
        self.auto_tried = True
        if not self.game_root or not ptpatch.find_root(self.game_root):
            log("Phantasmagoria Trues detected, but its GameData folder is unknown: set the game folder "
                "on the Game tab and the hook will be installed")
            self.auto_tried = False
            return False
        if not ptpatch.is_pt_tree(self.game_root):
            log("the game folder does not hold the scripts this tool knows; hook not installed")
            return False
        if not ptpatch.needs_install(self.game_root):
            if not status.get("hook"):
                log("hook is installed on disk but not active in the running game: restart the script in Danmakufu")
            return False
        try:
            probs = ptpatch.install(self.game_root, log)
        except Exception as ex:
            log("automatic hook install failed: %s" % ex)
            return False
        for p in probs:
            log("note: " + p)
        log("Phantasmagoria Trues detected: hook installed. Restart the script in Danmakufu to activate it.")
        return True

    def poll(self):
        if self.demo:
            self.sim.tick()
        if self.proc is not None and not self.proc.alive():
            self.detach("game closed")
        if self.bridge is None:
            return None
        st = self.bridge.status()
        self.last_status = st
        return st

    def game_running(self):
        if self.demo:
            return False
        return bool(ptgame.find_processes("th_dnh.exe"))

    # --- folders -------------------------------------------------------
    def set_game_root(self, root):
        self.game_root = root
        self.ini["game_root"] = root
        if not self.save_path or not os.path.exists(self.save_path):
            c = find_save(root)
            if c:
                self.save_path = c[0]
                self.ini["save_path"] = c[0]
        save_ini(self.ini)

    def set_save_path(self, p):
        self.save_path = p
        self.ini["save_path"] = p
        save_ini(self.ini)

    # --- save file ------------------------------------------------------
    def load_save(self):
        if not self.save_path or not os.path.exists(self.save_path):
            raise IOError("no save file selected")
        cd, raw = P.load_save(self.save_path)
        if not ptcd.roundtrip_ok(raw):
            raise ValueError("the save file does not re-serialise identically; refusing to edit it")
        return cd, raw

    def write_save(self, profile, beyond=False):
        """Only Memory_Others[4..13] (the practice settings) is changed; nothing else in the save."""
        cd, raw = self.load_save()
        P.apply_profile(cd, profile, beyond)
        P.write_save(self.save_path, cd, raw)

    # --- hook ------------------------------------------------------------
    def hook_installed(self):
        return bool(self.game_root) and ptpatch.is_installed(ptpatch.find_root(self.game_root) or "")

    def stage_report(self):
        return ptpatch.stage_report(self.game_root)


# ----------------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------------
def cmd_status(args):
    c = Controller()
    print("python:", sys.version.split()[0])
    procs = ptgame.find_processes("th_dnh.exe")
    print("th_dnh.exe:", "%d running" % len(procs) if procs else "not running")
    for pid, path in procs:
        print("  pid %d  %s" % (pid, path))
    root = args.game or c.game_root
    if root:
        print("game folder:", root)
        r = ptpatch.find_root(root)
        print("GameData:", "found" if r else "not found", "| hook installed:", ptpatch.is_installed(r) if r else "n/a",
              "| hook version:", ptpatch.hook_version(r) if r else "n/a", "(current %d)" % P.HOOK_VERSION)
        for s in find_save(root):
            print("save file:", s)
    return 0


def _profile_from_args(args, base):
    prof = dict(base)
    for f in P.FIELDS:
        v = getattr(args, f.ident, None)
        if v is not None:
            prof[f.ident] = v
    return prof


def cmd_profile(args):
    c = Controller()
    if args.save:
        c.set_save_path(args.save)
    if not c.save_path:
        print("give --save PATH (PhantasmagoriaTrues_save.dat)")
        return 2
    cd, raw = c.load_save()
    cur = P.read_profile(cd)
    if args.action == "show":
        for f in P.FIELDS:
            print("%-18s %8d   (menu range %d..%d)" % (f.label, cur[f.ident], f.lo, f.hi))
        return 0
    if c.game_running() and not args.force:
        print("th_dnh.exe is running: it rewrites this file when it exits. Close it or use --force.")
        return 3
    prof = _profile_from_args(args, cur)
    c.write_save(prof, args.beyond)
    print("saved (backup kept next to the file)")
    return 0


def cmd_replay(args):
    info = P.read_replay(args.file)
    print("found via:", info.how or "nothing")
    for w in info.warnings:
        print("warning:", w)
    if info.profile is None:
        return 1
    for f in P.FIELDS:
        print("%-18s %8d" % (f.label, info.profile[f.ident]))
    rec = info.record
    if rec:
        print("PT Practice record: section %r, frames waited %d" % (rec["section"], rec["wait"]))
        for ev in rec["events"]:
            print("  frame %d applied %r" % (ev["frame"], ev["values"]))
        if rec["final"]:
            print("final values:", ", ".join("%s=%s" % (k, rec["final"][k]) for k in P.FINAL_FIELDS))
    if args.apply:
        c = Controller()
        if args.save:
            c.set_save_path(args.save)
        c.write_save(info.profile, True)
        print("applied to", c.save_path)
    return 0


def cmd_bonus(args):
    if args.stage == ptbonus.TERMINUS:
        print("[Terminus: the sub rate is ignored]")
    b = ptbonus.calc(args.stage, args.points, args.rates, args.base, args.subrate, args.lives, args.bombs,
                     args.score)
    print("\n".join(b.lines))
    return 0


def cmd_hook(args):
    root = args.game or Controller().game_root
    if not root:
        print("give --game PATH (the folder that contains GameData)")
        return 2
    if args.action == "preview":
        for l in ptpatch.preview(root):
            print(l)
    elif args.action == "install":
        probs = ptpatch.install(root, print)
        for p in probs:
            print("note:", p)
        print("installed. Restart the script in Danmakufu so it is re-read.")
    else:
        print("removed" if ptpatch.uninstall(root, print) else "nothing to remove")
    return 0


# ----------------------------------------------------------------------------------
# self test
# ----------------------------------------------------------------------------------
def selftest():
    import shutil
    import tempfile
    PERSIST[0] = False
    fails = []

    def check(cond, msg):
        print(("PASS  " if cond else "FAIL  ") + msg)
        if not cond:
            fails.append(msg)

    # codec
    cd = P.new_save()
    raw = ptcd.build(cd)
    check(ptcd.roundtrip_ok(raw), "common data file round-trips byte for byte")
    check(raw.startswith(b"COMMON_DATA\x00"), "header is COMMON_DATA\\0")
    check(not ptcd.roundtrip_ok(b"garbage"), "garbage is rejected")
    check(not ptcd.roundtrip_ok(raw[:-3]), "truncated file is rejected")
    cdj = ptcd.CommonData([["s", "日本語"], ["b", True], ["r", 1.5], ["a", [1.0, [2.0, False]]]])
    cj = ptcd.parse(ptcd.build(cdj))
    check(ptcd.as_text(cj.get("s")) == "日本語" and cj.get("b") is True and cj.get("a")[1][1] is False,
          "strings, bools, nested arrays survive")

    # practice model
    prof = P.default_profile()
    prof.update(base=1234567, subrate=3000, multiply=999, lives=9)
    c1 = P.apply_profile(cd, prof)
    check(c1["base"] == 1234567 and c1["subrate"] == 2500 and c1["lives"] == 9, "menu ranges are enforced by default")
    c2 = P.apply_profile(cd, prof, allow_beyond=True)
    check(c2["subrate"] == 3000 and c2["base"] == 1234567, "--beyond lifts the menu limits")
    check(P.read_profile(cd)["subrate"] == 3000, "profile reads back")
    check(not hasattr(P, "set_wallpaper") and not hasattr(P, "unlock_all"),
          "wallpaper and unlock editing no longer exist")

    # save file I/O with backup
    d = tempfile.mkdtemp()
    sp = os.path.join(d, P.SAVE_NAME)
    orig = P.new_save()
    orig.set("Memory_FlagData", [True, False] * 7 + [True])
    orig.set("Memory_ConfigData", [3.0, 0.0, 1.0, 1.0, 1.0, 0.0, 2.0, 0.0, 0.0, 0.0])
    P.write_save(sp, orig)
    c = Controller()
    c.set_save_path(sp)
    c.ini = {}
    c.write_save(prof, True)
    cdx, rawx = c.load_save()
    check(P.read_profile(cdx)["base"] == 1234567, "write_save edits the practice values")
    check(cdx.get("Memory_FlagData") == orig.get("Memory_FlagData")
          and cdx.get("Memory_ConfigData") == orig.get("Memory_ConfigData"),
          "unlock flags and wallpaper in the save are left exactly as they were")
    only = [k for k in cdx.keys() if cdx.get(k) != orig.get(k)]
    check(only == ["Memory_Others"], "only Memory_Others changed in the save (%s)" % ",".join(only))
    check(any(".bak-" in n for n in os.listdir(d)), "a backup is kept")
    with open(sp, "wb") as f:
        f.write(raw[:-3])
    try:
        c.load_save()
        ok = False
    except ValueError:
        ok = True
    check(ok, "a file that does not round-trip is not edited")

    # replay scan (raw and compressed containers, with junk around)
    import zlib
    cdr = P.new_save()
    P.apply_profile(cdr, {"base": 77000, "multiply": 555, "subrate": 240, "lives": 4, "bombs": 2,
                          "cycle": 6, "up_gauge": 40, "bomb_gauge": 30, "graze": 120}, True)
    blob = ptcd.build(cdr)[12:]
    for name, data in (("raw", b"RPY\x00" * 20 + blob + b"tail"),
                       ("zlib", b"HDR" + zlib.compress(b"\x00" * 7 + blob))):
        p = os.path.join(d, "r.dat")
        with open(p, "wb") as f:
            f.write(data)
        info = P.read_replay(p)
        check(info.profile is not None and info.profile["base"] == 77000 and info.profile["graze"] == 120,
              "replay settings extracted (%s container)" % name)
    # a replay carrying the hook's record: request, logged values, final values
    rec_arr = list(cdr.get("Memory_Others"))
    rec_arr = (rec_arr + [0.0] * 20)[:20] + [7777.0, 1.0, 12.0, 2.0] + \
        [8.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 5.0, 3.0, 2.0, 1.0, 0.0, 0.0]
    ev_ = [6.0, 3.0] + [0.0, 50000.0] + [0.0] * 8, [131.0, 3.0] + [0.0, 50000.0] + [0.0] * 8
    for e_ in ev_:
        rec_arr += list(e_)
    rec_arr += [0.0] * (P.REC_EVSIZE * (P.REC_EVENTS - 2))
    rec_arr += [1.0, 123456789012.0, 2.0, 1.0, 40.0, 61000.0, 5.0, 300.0, 2.0, 3.0, 55.0, 12.0, 900.0, 800.0, 3600.0]
    cdx = P.new_save()
    cdx.set("Memory_Others", rec_arr)
    pr_ = os.path.join(d, "rr.dat")
    with open(pr_, "wb") as f:
        f.write(b"RPY" + ptcd.build(cdx)[12:])
    ri_ = P.read_replay(pr_)
    rc_ = ri_.record
    check(rc_ is not None and rc_["wait"] == 12 and rc_["section"]["stage"] == 8 and rc_["section"]["route_len"] == 3
          and len(rc_["events"]) == 2 and rc_["events"][1]["frame"] == 131
          and rc_["events"][0]["values"] == {"red": 0, "base": 50000}
          and rc_["final"] is not None and rc_["final"]["score"] == 123456789012 and rc_["final"]["frames"] == 3600,
          "the hook's replay record (request, logged values, final values) is read: %r" % (rc_,))
    check(P.read_replay(p).record is None, "a replay without the hook's record reports none")
    with open(p, "wb") as f:
        f.write(b"nothing here" * 10)
    check(P.read_replay(p).profile is None, "a file with no settings is reported, not guessed")

    # score formats, overlay layout
    check(ptoverlay.fmt_score(12345678901234, "jp") == u"12\u5146" u"3456\u5104" u"7890\u4e07" u"1234\u70b9"
          and ptoverlay.fmt_score(10 ** 16 + 5, "jp") == u"1\u4eac" u"5\u70b9"
          and ptoverlay.fmt_score(0, "jp") == u"0\u70b9" and ptoverlay.fmt_score(10000, "jp") == u"1\u4e07" u"\u70b9",
          "Japanese score format (kanji after each four digits)")
    check(ptoverlay.fmt_score(12345678901234, "comma") == u"12,345,678,901,234"
          and ptoverlay.fmt_score(999, "comma") == u"999", "comma score format")
    check(ptoverlay.place_beside((100, 50, 740, 530), 180, 160, 1920, 1080) == (744, 50)
          and ptoverlay.place_beside((1500, 50, 1900, 530), 180, 160, 1920, 1080)[0] == 1316,
          "overlay sits right of the game window, or left when the screen edge is in the way")

    # lives offset, commands, defaults
    import ptlive as _pl
    ht = ptpatch.hook_text() if hasattr(ptpatch, "hook_text") else ""
    check("ExtendPlayer(v+1-GetPlayerLife)" in ht and 'TR_R_Lives",GetPlayerLife-1' in ht,
          "lives: the hook sets and reports the lives shown on screen (engine value minus one)")
    check("tr_kill=90" in ht and 'SetCommonData("TR_EndNow",1)' in ht and "ShootDownPlayer" in ht,
          "hook: game over and end-pattern commands exist")
    gsim = _pl.SimGame()
    cc = Controller(demo=True)
    cc.attach()
    cc.poll()
    check(cc.command("gameover").startswith("no stage") or cc.command("gameover").startswith("needs"), "commands refuse without a running stage")
    gsim.tick()
    check(gsim.live.find("TR_R_Frame")[0] is not None, "frame counter is published")
    br = _pl.Bridge(gsim.live)
    check(not br.send_command(P.CMD_ENDPAT), "command bit is sent")
    gsim.tick()
    check(gsim.commands == [P.CMD_ENDPAT], "hook sees the end-pattern command")
    br.send_command(P.CMD_GAMEOVER)
    gsim.tick()
    check(gsim.commands == [P.CMD_ENDPAT, P.CMD_GAMEOVER], "hook sees the game-over command")
    dp = P.default_profile()
    check([dp[k] for k in ("red", "base", "multiply", "subrate", "lives", "bombs")] == [0, 10000, 1, 100, 2, 2],
          "default practice values")

    # key bindings
    import pthotkey as _hk
    check(_hk.normalize("ctrl+shift+a") == "Ctrl+Shift+A" and _hk.normalize("f5") == "F5" and _hk.normalize("num5") == "Num5"
          and _hk.normalize("Space") == "Space" and _hk.normalize("nonsense") is None, "key texts parse and normalise")
    held = set()
    fake = lambda vk: 0x8000 if vk in held else 0
    b_ = _hk.parse("Ctrl+F5")
    held.update([0x74])
    check(_hk.is_down(b_, fake)[0] is False and _hk.is_down(_hk.parse("F5"), fake)[0] is True,
          "plain F5 fires without Ctrl, Ctrl+F5 does not")
    held.update([0x11])
    check(_hk.is_down(b_, fake)[0] is True and _hk.is_down(_hk.parse("F5"), fake)[0] is False,
          "modifiers must match exactly")
    held.clear()
    held.update([0x41, 0x10])
    check(_hk.poll_capture(fake) == "Shift+A", "key capture reads the held combination")
    ck = Controller(demo=True)
    ok1, _m = ck.rebind("endpat", "Ctrl+Space")
    ok2, _m = ck.rebind("gameover", "Ctrl+Space")
    check(ok1 and ok2 and ck.keys["gameover"] == "Ctrl+Space" and ck.keys["endpat"] == "F4" and not ck.rebind("apply", "zzz")[0],
          "binding a key that is taken swaps the two; invalid keys are refused")
    check(set(ck.keys) == set(n for n, _d in KEY_DEFAULTS) and len(set(ck.keys.values())) == len(ck.keys),
          "every action has its own key")
    # gauge stall and bullet clip
    check("tr_stall=0;}" in ht and "EnemyHitCount" in ht and ptpatch.STALL_FRAMES > 100000,
          "multiplier gauge is held until an item is collected or an enemy is hit")

    # restart marker: set by every send, blanked by a restart of the script, so a send is never repeated while it is intact
    gm = _pl.SimGame()
    bm = _pl.Bridge(gm.live)
    gm.tick()
    st0 = bm.status()
    check(st0["mark"] == 0.0, "marker starts blank")
    bm.send_section(2, quick=False)
    check(bm.status()["mark"] == 1.0, "a send leaves the marker set (menu not skipped: quick flag stays 0)")
    check(bm.status()["quick"] == 0.0, "quick flag alone cannot tell a restart (it is 0 here too)")
    # label picture
    import ptlabel
    png_, how_ = ptlabel.make_png()
    check(png_[:8] == b"\x89PNG\r\n\x1a\n" and how_ in ("fallback", ptlabel.FACE), "practice tool label picture is available")
    check("TR_DrawLabel" in ht and "PT_PracticeTool.png" in ht, "hook draws the practice tool label")

    # clear bonus
    b4 = ptbonus.calc(4, 1000, 1000, 300000, 400, 3, 2, 5)
    check(b4.sub == 2 and b4.rate == 2000000 and b4.clear == 4e12 and b4.base == 6e12
          and b4.lifeline == 18 * 111 * 1000 * 2000000 * 4 and b4.final_score == 5 + b4.total,
          "clear bonus: normal stage formulas")
    b10 = ptbonus.calc(10, 1000, 1000, 300000, 400, 3, 2, 0)
    check(b10.sub == 1 and b10.rate == 1000000 and b10.lifeline == 18 * 111 * 1000 * 1000000 * 10
          and b10.base == 3000 * 1000000 * 1000, "clear bonus: Terminus ignores the sub rate")
    check(ptbonus.calc(2, 10, 10, 10000, 100, 0, 0).sub == 1.0 and ptbonus.calc(2, 10, 10, 10000, 300, 0, 0).sub == 1.5,
          "sub rate factor is SubRate/200 floored at 1")

    # live layer on a synthetic image
    g = ptlive.SimGame()
    b = ptlive.Bridge(g.live)
    st = b.status()
    check(ptgame.check_version(g.proc.read) is None and st["bridge"] and st["hud"]["Score"] == 1234567.0,
          "live reader walks the common-data list")
    check(ptgame.check_version(ptgame.build_image([], with_code=False).read) is not None,
          "version guard rejects a foreign image")
    pr = P.default_profile()
    pr.update(base=654321, subrate=500, lives=7, cycle=3, up_gauge=50, graze=150, multiply=999)
    check(b.send_profile(pr) == [], "bridge write succeeds")
    g.tick()
    check(g.vars["itempoint"] == 654321 and g.vars["lives"] == 7 and g.vars["graze"] == 150
          and g.vars["extend_1up"] == 1550 and g.vars["itempoint_getcount"] == 775
          and g.vars["subrate"] == 500, "simulated hook applies every field")
    n = len(g.applied)
    g.tick()
    check(len(g.applied) == n, "the hook applies a command once per sequence number")
    check(b.send_profile(pr, only=["bombs"]) == [] and (g.tick() or True) and g.applied[-1][0] == "bombs"
          and len(g.applied) == n + 1, "only the chosen field is applied")
    st2 = b.status()
    check(st2["is_pt"] and st2["hook"] and st2["read"]["TR_R_Lives"] == 7, "status recognises the game and the running hook")
    got = ptlive.live_to_profile(st2)
    check(got["base"] == 654321 and got["lives"] == 7 and got["subrate"] == 500 and got["graze"] == 150
          and got["cycle"] == 3 and got["multiply"] == 999, "live values can be copied into practice values")
    rows = ptoverlay.overlay_rows(st2, "jp")
    check(rows and rows[0][0] == "Score" and rows[0][1].endswith(u"\u70b9") and any(r_[0] == "Point items" for r_ in rows),
          "overlay rows carry the score in the chosen format and the hook values")
    check(b.send_section(8, boss_site=801, boss_blk=0, boss_part=6, route=[1, 1, 0], mode=1, quick=True) == []
          and g.live.reals(["TR_Route", "TR_RouteLen", "TR_Quick", "TR_Mode"])[0] ==
          {"TR_Route": 3.0, "TR_RouteLen": 3.0, "TR_Quick": 1.0, "TR_Mode": 2.0}
          and b.status()["quick"] == 1.0, "route bits, difficulty and the quick-start flag reach the game")
    check(b.send_section(10, boss_site=1003, boss_blk=1, boss_part=8, boss_step=2) == []
          and g.live.reals(["TR_BossSite", "TR_BossPart", "TR_Stage"])[0]["TR_BossSite"] == 1003.0,
          "section keys are written through the bridge")
    cx = Controller()
    cx.ini = {}
    cx.game_root = ""
    msgs = []
    check(cx.autoinstall(st2, msgs.append) is False and msgs, "auto-install waits for a known game folder")
    img2 = ptgame.build_image([("TR_Seq", 0.0), ("TR_Mask", 0.0), ("TR_Base", 0.0)], shared=("TR_Base",))
    l2 = ptgame.LiveCommonData(img2.read, img2.write)
    check("shared" in l2.write_real("TR_Base", 1.0, tries=2), "a shared value is never written")
    check("allow list" in g.live.write_real("Rate", 1.0), "keys outside the allow list are refused")

    # patcher on the real script tree when available, else on a miniature
    root = tempfile.mkdtemp()
    gd = os.path.join(root, "GameData")
    src = os.environ.get("PT_SCRIPT_TREE", "")
    if src and os.path.isdir(src):
        shutil.copytree(src, gd)
        import hashlib

        def snap():
            h = {}
            for dp, dn, fn in os.walk(root):
                for f in fn:
                    pth = os.path.join(dp, f)
                    h[os.path.relpath(pth, root)] = hashlib.md5(open(pth, "rb").read()).hexdigest()
            return h
        before = snap()
        probs = ptpatch.install(root)
        check(probs == [], "hook installs into the real script tree")
        for n_, nm in ptpatch.STAGE_FILES.items():
            t = ptpatch.read_text(os.path.join(gd, "StageData", nm + ".txt"))
            m = ptpatch.mask_code(t)
            if m.count("{") != m.count("}") or m.count("(") != m.count(")"):
                fails.append("unbalanced " + nm)
        check(not [f for f in fails if f.startswith("unbalanced")], "patched stage scripts stay balanced")
        hk = ptpatch.mask_code(ptpatch.read_text(os.path.join(gd, "SystemData", "PracticeHook.txt")))
        check(hk.count("{") == hk.count("}") and hk.count("(") == hk.count(")"), "hook script is balanced")
        rep = ptpatch.stage_report(root)
        check(rep[4]["blocks"] == [["Part1", "Part2", "Part3"], ["Part2", "Part1", "Part4"],
                                   ["Part1", "Part2", "Part3"]], "stage 4 route blocks are found")
        check(ptpatch.is_pt_tree(root) is True, "the script tree is recognised as Phantasmagoria Trues")
        check(ptpatch.hook_version(root) == P.HOOK_VERSION and not ptpatch.needs_install(root),
              "installed hook carries the current version marker")
        tph = ptpatch.read_text(os.path.join(gd, "StageData", "StagePh.txt"))
        s4 = ptpatch.read_text(os.path.join(gd, "StageData", "Stage4.txt"))
        check("TR_Wind;" in s4 and "PlaySE(se[SE_WIND])" not in s4.split("function Stage4")[1].split("function Part1")[0],
              "Stage 4 wind sound goes through the hook")
        check(all("TR_Warn;" in ptpatch.read_text(os.path.join(gd, "StageData", n + ".txt"))
                  for n in ("Stage1", "Stage4", "StagePh")), "Warning goes through the hook")
        hk = ptpatch.read_text(os.path.join(gd, "SystemData", "PracticeHook.txt"))
        ex2t = ptpatch.read_text(os.path.join(gd, "StageData", "StageEx2.txt"))
        check("TR_TW(tr_g1,50);" in ex2t and "task zako_f1(let bx,let by,let spd,let ag,let l,let wt)\n\t{ let tr_g"
              in ex2t.replace("\r\n", "\n"), "zako-spawning tasks stop after a fast-forward ends")
        _bl = ptpatch.stage_report(root, 0)[8]["bosses"][0]["steps"]
        check(_bl[:3] == ["Nonspell 1", "Spellcard 1", "Spellcard 2"] and all("Remilia" not in x_ for x_ in _bl),
              "step labels are nonspells and spellcards only: %r" % (_bl,))
        check("if(!tr_ff&&!tr_nozako){CreateEnemyFromFile" in hk and "tr_nozako=true;" in hk
              and "function TR_TW" in hk, "stage boss silences zakos")
        for zi, want in ((0, ["Left route: start", "Right route: start"]), (1, ["Left route: start", "Right route: start"])):
            labs = [p["label"] for p in ptpatch.stage_report(root, zi)[4]["parts"]]
            check(all(w in labs for w in want) and not any("No route" in l_ for l_ in labs),
                  "Stage 4 lists left and right routes in zone %d" % zi)
        check([p["label"] for p in ptpatch.stage_report(root, 2)[4]["parts"]][0].startswith("Unlimited"),
              "Stage 4 Unlimited has no routes")
        ex2 = [p["label"] for p in ptpatch.stage_report(root, 0)[8]["parts"]]
        check(len(ex2) == 17 and "Part 8A" in ex2 and "Part 11B" in ex2 and "Part 12 (boss part)" in ex2,
              "Unseen Area 2 lists every part of the tree (A/B places)")
        check([f.default for f in P.FIELDS if f.ident in ("red", "base", "multiply", "subrate", "lives", "bombs")]
              == [0, 10000, 1, 100, 2, 2], "practice defaults")
        check("if(TR_PartGo(2,1,2)){if(TR_Entry(2)){TR_Music(0,BGM_PLAY);SetShotAutoDeleteClip(32,32,32,32);}Part2;}" in tph
              and "if(TR_PartGo(5,1,5)){if(TR_Entry(5)){TR_Music(1,BGM_PLAY);SetShotAutoDeleteClip(32,32,32,32);}Part5;}" in tph
              and "if(TR_PartGo(1,1,1)){Part1;}" in tph,
              "Terminus restores BGM 0 at part 2 and BGM 1 from part 4 on")
        gl = ptpatch.read_text(os.path.join(gd, "SystemData", "GameLocalData.txt"))
        check("function wait(let n){if(tr_ff){yield;}" in gl, "wait() is patched for fast-forward")
        hk_t = ptpatch.read_text(os.path.join(gd, "SystemData", "PracticeHook.txt"))
        check("TR_Variant" in hk_t and "Aya_Plural_TR1.txt" in hk_t and "StringToArray" not in hk_t,
              "boss spell-group variants are written as fixed paths (no runtime string building)")
        for nm in ("Stage1", "Stage2", "Stage3", "Stage4", "Stage5", "Stage6", "StageEx1", "StageEx2",
                   "StageEx3", "StagePh"):
            tt = ptpatch.mask_code(ptpatch.read_text(os.path.join(gd, "StageData", nm + ".txt")))
            check("CreateEnemyFromFile" not in tt, "%s: every enemy spawn goes through TR_Zako" % nm)
        ids = sorted(b["gid"] for n_ in rep for b in rep[n_]["bosses"])
        check(len(ids) == len(set(ids)) and all("TR_Boss(" in ptpatch.read_text(
            os.path.join(gd, "StageData", ptpatch.STAGE_FILES[i // 100] + ".txt")) for i in ids),
            "boss site ids are unique across stages")
        t4 = ptpatch.read_text(os.path.join(gd, "StageData", "Stage4.txt"))
        tex2 = ptpatch.read_text(os.path.join(gd, "StageData", "StageEx2.txt"))
        check("AreaSelect" not in ptpatch.mask_code(t4).replace("TR_Area", "") and t4.count("TR_Area") == 1
              and tex2.count("TR_Area") == 9, "left/right route choices go through TR_Area")
        sbt = ptpatch.read_text(os.path.join(gd, "SystemData", "SystemBase.txt"))
        check("TR_Menu;" in sbt and "\tGameMenu;" not in sbt, "GameMenu; is replaced by the quick-start wrapper")
        r0, r2 = ptpatch.stage_report(root, 0), ptpatch.stage_report(root, 2)
        check(sorted(r2) == [1, 2, 3, 4, 5, 6, 10] and sorted(r0) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
              "Unlimited hides the Unseen Areas; Terminus is always listed")
        names3 = [b["label"] for b in r0[3]["bosses"]]
        names3u = [b["label"] for b in r2[3]["bosses"]]
        check(len(names3) == 2 and "midboss" in names3[0] and "Chen" in names3[0] and "Nue" in names3u[0]
              and len(names3u) == 2, "Stage 3 lists one midboss per zone (the one that exists there)")
        check(len(r2[6]["bosses"]) == 2 and len(r0[6]["bosses"]) == 1 and r2[6]["bosses"][1]["bgm"] == 2,
              "Stage 6 lists Shinki's final spell only on Unlimited, with its own BGM")
        st6 = ptpatch.read_text(os.path.join(gd, "StageData", "Stage6.txt"))
        check("TR_Or(602,gamemode==2&&fullsequence_flg)" in st6 and "TR_Or(602,itempoint>=900000)" in st6,
              "Stage 6: the final-spell conditions are forced when that boss is chosen")
        hkx = ptpatch.read_text(os.path.join(gd, "SystemData", "PracticeHook.txt"))
        glx = ptpatch.read_text(os.path.join(gd, "SystemData", "GameLocalData.txt"))
        check("if(tr_ff){yield;}" in glx, "wait() still yields once per call while fast-forwarding (no endless loops)")
        check("function TR_Music" in hkx and "TR_Music(2,BGM_PLAY)" in ptpatch.read_text(
            os.path.join(gd, "StageData", "StagePh.txt")) and "TR_Rush" in ptpatch.read_text(
            os.path.join(gd, "StageData", "Stage6.txt")), "music and rushing-effect calls go through the hook")
        s4r = rep[4]
        check([p_["label"] for p_ in s4r["parts"]][::3] == ["Left route: start", "Right route: start",
                                                           "Unlimited (no routes): start"],
              "Stage 4 routes are named by direction, Unlimited has none")
        check(all("Sakuya" in b["label"] or "Utsuho" in b["label"] for b in s4r["bosses"] if "Unlimited" in b["label"])
              and not any("Unlimited" in p_["label"] and p_["routes"] for p_ in s4r["parts"]),
              "Unlimited entries carry no route choice")
        e2 = rep[8]["bosses"]
        check(all(b["routes"] for b in e2), "every Unseen Area 2 boss has route choices")
        mid = [b for b in e2 if b["part"] == 6][0]["routes"]
        check(all(len(r_["bits"]) == 3 for r_ in mid) and len(mid) == 2
              and sorted(tuple(r_["bits"]) for r_ in mid) == [(0, 0, 1), (1, 1, 0)],
              "Part 6 mid-boss: the two routes (0>1>4>6 and 0>2>5>6) give three forced choices each")
        s4 = rep[4]
        check([p_["routes"][0]["bits"] if p_["routes"] else None for p_ in s4["parts"]][::3] == [[1], [0], None],
              "Stage 4 route blocks map to left / right / no choice")
        t1 = ptpatch.read_text(os.path.join(gd, "StageData", "Stage1.txt"))
        check("TR_Entry(2)){SetShotAutoDeleteClip(32,32,32,32);}Part2;" in t1,
              "Stage 1 part 2 start restores the 32px bullet clip the skipped boss would have set")
        check("SetShotAutoDeleteClip" not in ptpatch.read_text(os.path.join(gd, "StageData", "Stage4.txt")),
              "stages without a skipped boss get no clip change")
        check(os.path.exists(os.path.join(gd, "ImageData", ptpatch.LABEL_NAME)) and
              "TR_DrawLabel;" in ptpatch.read_text(os.path.join(gd, "SystemData", "GameBackGroundSystem.txt")),
              "install writes the practice tool label and draws it")
        ptpatch.install(root)       # second install must not stack patches
        t4 = ptpatch.read_text(os.path.join(gd, "StageData", "Stage4.txt"))
        check(t4.count("TR_PartGo(") == 9 and "TR_Boss(TR_Boss" not in t4 and t4.count("TR_StageInit") == 1,
              "re-install is idempotent")
        ptpatch.uninstall(root)
        check(snap() == before and not os.path.exists(os.path.join(gd, "ImageData", ptpatch.LABEL_NAME)),
              "uninstall restores every file byte for byte and removes the label")
    else:
        print("SKIP  patcher tests on the real scripts (set PT_SCRIPT_TREE to the GameData folder)")
    variant = ptpatch.make_variant(
        "#ScriptPathData\r\n#ScriptPath[.\\a.txt]\r\n#ScriptNextStep\r\n#ScriptPath[.\\b.txt]\r\n"
        "#ScriptNextStep\r\n#ScriptPath[.\\c.txt]\r\n#EndScriptPathData\r\n", 1)
    check("a.txt" not in variant and "b.txt" in variant and "c.txt" in variant, "plural variant drops the first step")

    # enemy queue
    import ptqueue
    img_ = ptqueue.build_image({0: {"id": 1, "path": "C:\\g\\GameData\\SystemData\\SetExtendItem.txt"},
                                2: {"id": 2, "path": "C:\\g\\GameData\\EnemyData\\Zako\\Stage4\\Enemy043.txt"},
                                5: {"id": 3, "path": "C:\\g\\x.txt", "vanish": 1}})
    check(ptqueue.check_version(img_.read) is None, "queue: the fake image passes the version check")
    sn_ = ptqueue.decode_snapshot(img_.read)
    check(sn_.ok and sorted(e.slot for e in sn_.enemies) == [0, 2, 5], "queue: slots decoded")
    ptqueue.classify(sn_, ptqueue.DEFAULT_CANCELLERS, lambda p_: "Enemy043" in p_)
    b_ = sn_.by_slot()
    check(b_[0].canceller and b_[2].zero and b_[2].exposed and not b_[5].zero, "queue: canceller / zero-delay / exposed")
    check(ptqueue.cell_style(b_[2])[0] == ptqueue.COLORS["zero"] and ptqueue.cell_style(None)[0] == ptqueue.COLORS["empty"],
          "queue: zero-delay enemies get their own colour")
    zt_ = ("task MainThread_Standard{ let delay=10; SetEnemyShot01(1,2,3,4,5,delay);}\n"
           "task MainThread_Unlimited{ let delay=0; SetEnemyShot01(1,2,3,4,5,delay);}\n")
    check(ptqueue.zero_delay_modes(zt_) == set([2]), "queue: zero delay found per difficulty thread")
    if src and os.path.isdir(src):
        sc_ = ptqueue.DelayScan(os.path.dirname(gd))
        p43 = os.path.join(src, "EnemyData", "Zako", "Stage4", "Enemy043.txt")
        sc_.mode = 2
        z2_ = sc_.is_zero(p43)
        sc_.mode = 0
        check(z2_ and not sc_.is_zero(p43), "queue: Enemy043 has zero-delay shots on Unlimited only")

    print("\n%d failure(s)" % len(fails))
    return 1 if fails else 0


# ----------------------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------------------
def run_gui(args):
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
    except ImportError:
        print("tkinter is not available; use the command line (see --help)")
        return 2

    ctl = Controller(demo=args.demo)
    COL = dict(bg="#1e2228", panel="#262b33", fg="#d7dce2", dim="#8a94a0", ok="#7fc27f", warn="#e8b04a",
               bad="#d9675d")

    root = tk.Tk()
    root.title("PT Practice - Phantasmagoria Trues")
    root.configure(bg=COL["bg"])
    # 635 px wide, as tall as the screen allows (title bar and taskbar are left free)
    root.geometry("635x%d+0+0" % max(480, root.winfo_screenheight() - 70))
    root.minsize(560, 420)
    st = ttk.Style()
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    st.configure(".", background=COL["bg"], foreground=COL["fg"], fieldbackground=COL["panel"])
    st.configure("TNotebook", background=COL["bg"])
    st.configure("TNotebook.Tab", background="#313843", foreground=COL["fg"], padding=(6, 4))
    st.map("TNotebook.Tab", background=[("selected", "#3b4a63")])
    for w in ("TLabel", "TCheckbutton", "TFrame", "TLabelframe", "TLabelframe.Label"):
        st.configure(w, background=COL["bg"], foreground=COL["fg"])
    st.configure("TButton", background="#313843", foreground=COL["fg"])
    st.configure("Dim.TLabel", foreground=COL["dim"])

    def spin(parent, var, lo, hi, step, width=10):
        return tk.Spinbox(parent, from_=lo, to=hi, increment=step, textvariable=var, width=width,
                          bg=COL["panel"], fg=COL["fg"], buttonbackground="#313843", relief="flat",
                          insertbackground=COL["fg"])

    log_box = None

    def log(msg):
        if log_box is not None:
            log_box.configure(state="normal")
            log_box.insert("end", time.strftime("%H:%M:%S  ") + msg + "\n")
            log_box.see("end")
            log_box.configure(state="disabled")

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=8, pady=(8, 4))

    def remember(var, key):
        """Every change of a Tk variable is stored in the ini file (restored at the next start)."""
        var.trace("w", lambda *_a: ctl.set_pref(key, str(var.get())))

    # ---- Game tab -----------------------------------------------------
    t_game = ttk.Frame(nb)
    nb.add(t_game, text="Game")
    status_lbl = ttk.Label(t_game, text="...", font=("Tahoma", 10, "bold"))
    status_lbl.pack(anchor="w", padx=10, pady=(10, 2))
    hook_lbl = ttk.Label(t_game, text="", style="Dim.TLabel")
    hook_lbl.pack(anchor="w", padx=10)
    hud = {}
    hf = ttk.LabelFrame(t_game, text="Live values read from the game")
    hf.pack(fill="x", padx=10, pady=10)
    hud_items = [(k, ptlive.HUD_LABELS[k]) for k in ptlive.HUD_KEYS] + list(ptlive.READ_LABELS)
    hud_cells = []
    for k, lab in hud_items:
        l1 = ttk.Label(hf, text=lab)
        hud[k] = ttk.Label(hf, text="-", width=12 if k != "Score" else 22)
        hud_cells.append((l1, hud[k]))
    hud_cols = {"n": 0}

    def layout_hud(_e=None):
        """As many label/value pairs per row as the window is wide (1 to 3)."""
        w = hf.winfo_width()
        n = 3 if w >= 700 else (2 if w >= 400 else 1)
        if n == hud_cols["n"]:
            return
        hud_cols["n"] = n
        for c in range(6):
            hf.columnconfigure(c, weight=1 if c % 2 else 0)
        for i, (l1, l2) in enumerate(hud_cells):
            l1.grid(row=i // n, column=(i % n) * 2, sticky="e", padx=(8, 4), pady=2)
            l2.grid(row=i // n, column=(i % n) * 2 + 1, sticky="w")
    hf.bind("<Configure>", layout_hud)
    layout_hud()
    ff = ttk.LabelFrame(t_game, text="Files")
    ff.pack(fill="x", padx=10, pady=4)
    root_var = tk.StringVar(value=ctl.game_root)
    save_var = tk.StringVar(value=ctl.save_path)
    ttk.Label(ff, text="Game folder (contains GameData)").grid(row=0, column=0, sticky="w", padx=8, pady=4)
    tk.Entry(ff, textvariable=root_var, width=20, bg=COL["panel"], fg=COL["fg"], relief="flat",
             insertbackground=COL["fg"]).grid(row=0, column=1, padx=4, sticky="we")

    def pick_root():
        d = filedialog.askdirectory(title="Folder that contains GameData")
        if d:
            r = ptpatch.find_root(d)
            root_var.set(r or d)
            ctl.set_game_root(r or d)
            save_var.set(ctl.save_path)
            refresh_hook()
    ttk.Button(ff, text="Browse...", command=pick_root).grid(row=0, column=2, padx=4)
    ttk.Label(ff, text="Save file").grid(row=1, column=0, sticky="w", padx=8, pady=4)
    tk.Entry(ff, textvariable=save_var, width=20, bg=COL["panel"], fg=COL["fg"], relief="flat",
             insertbackground=COL["fg"]).grid(row=1, column=1, padx=4, sticky="we")
    ff.columnconfigure(1, weight=1)

    def pick_save():
        f = filedialog.askopenfilename(title="PhantasmagoriaTrues_save.dat",
                                       filetypes=[("dat", "*.dat"), ("all", "*.*")])
        if f:
            save_var.set(f)
            ctl.set_save_path(f)
    ttk.Button(ff, text="Browse...", command=pick_save).grid(row=1, column=2, padx=4)
    bf = ttk.Frame(t_game)
    bf.pack(fill="x", padx=10, pady=8)

    def refresh_hook():
        if not ctl.game_root:
            hook_lbl.configure(text="Script hook: choose the game folder first")
        elif ctl.hook_installed():
            act = ""
            if ctl.last_status is not None:
                act = ("  - running in the game" if ctl.last_status.get("hook")
                       else "  - restart the script in Danmakufu to activate it")
            hook_lbl.configure(text="Script hook: installed (v%d)%s" % (ptpatch.hook_version(
                ptpatch.find_root(ctl.game_root)), act))
        else:
            hook_lbl.configure(text="Script hook: not installed (it is installed automatically once the game "
                                    "is detected)" if ctl.auto_install else "Script hook: not installed")

    def do_install():
        ctl.set_game_root(root_var.get())
        try:
            ctl.set_auto_install(True)
            auto_var.set(True)
            probs = ptpatch.install(ctl.game_root, log)
            log("hook installed. Restart the script in Danmakufu.")
            for p in probs:
                log("note: " + p)
        except Exception as ex:
            messagebox.showerror("Install failed", str(ex))
        refresh_hook()
        load_sections()

    def do_uninstall():
        try:
            ctl.set_auto_install(False)
            auto_var.set(False)
            log("hook removed (automatic install switched off)" if ptpatch.uninstall(ctl.game_root, log)
                else "nothing to remove")
        except Exception as ex:
            messagebox.showerror("Uninstall failed", str(ex))
        refresh_hook()
    auto_var = tk.BooleanVar(value=ctl.auto_install)

    def on_auto():
        ctl.set_auto_install(auto_var.get())
        ctl.auto_tried = False
    ttk.Checkbutton(t_game, text="Install the hook automatically when Phantasmagoria Trues is detected",
                    variable=auto_var, command=on_auto).pack(anchor="w", padx=14)
    disp = ttk.LabelFrame(t_game, text="Display")
    disp.pack(fill="x", padx=10, pady=6)
    style_var = tk.StringVar(value=ctl.score_style)
    overlay_var = tk.BooleanVar(value=ctl.overlay_on)

    def on_style():
        ctl.set_pref("score_style", style_var.get())
        recalc()
    ttk.Label(disp, text="Score format").grid(row=0, column=0, sticky="w", padx=8, pady=3)
    ttk.Radiobutton(disp, text=u"Japanese  (12\u5146 3456\u5104 7890\u4e07 1234\u70b9)", variable=style_var, value="jp",
                    command=on_style).grid(row=0, column=1, sticky="w")
    ttk.Radiobutton(disp, text="Normal  (12,345,678,901,234)", variable=style_var, value="comma",
                    command=on_style).grid(row=1, column=1, sticky="w")
    ttk.Checkbutton(disp, text="Show the live values window next to the game", variable=overlay_var,
                    command=lambda: ctl.set_pref("overlay", "1" if overlay_var.get() else "0")
                    ).grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=3)
    t_keys = ttk.Frame(nb)
    nb.add(t_keys, text="Hotkeys")
    hk = ttk.LabelFrame(t_keys, text="Click Change, then press the key or combination (Ctrl / Shift / Alt + key)")
    hk.pack(fill="x", padx=10, pady=10)
    keyvars = {}
    cap = {"on": False}

    def capture(name):
        if sys.platform != "win32":
            messagebox.showinfo("Change key", "Capturing keys needs Windows.")
            return
        import ctypes
        g = ctypes.windll.user32.GetAsyncKeyState
        top = tk.Toplevel(root)
        top.title("Change key")
        top.transient(root)
        ttk.Label(top, text="%s\n\nPress the new key or combination.\nEsc cancels." % KEY_LABELS[name],
                  justify="center").pack(padx=30, pady=20)
        cap["on"] = True
        st = {"armed": False}

        def done():
            cap["on"] = False
            top.destroy()

        def poll():
            if not cap["on"]:
                return
            try:
                spec = pthotkey.poll_capture(g)
            except Exception:
                spec = None
            if not st["armed"]:
                st["armed"] = spec is None            # first wait until everything is released
            elif spec == "Esc":
                done()
                return
            elif spec:
                ok, msg = ctl.rebind(name, spec)
                for n_, v_ in keyvars.items():
                    v_.set(ctl.keys[n_])
                    state["keys"][n_] = True           # the key is still down: do not fire the action
                refresh_key_labels()
                log(msg)
                done()
                return
            top.after(25, poll)
        top.protocol("WM_DELETE_WINDOW", done)
        top.after(25, poll)

    for i, (name, _d) in enumerate(KEY_DEFAULTS):
        kv = tk.StringVar(value=ctl.keys[name])
        keyvars[name] = kv
        ttk.Label(hk, text=KEY_LABELS[name], wraplength=200, justify="left").grid(row=i, column=0, sticky="w", padx=8, pady=2)
        ttk.Entry(hk, textvariable=kv, state="readonly", width=14).grid(row=i, column=1, sticky="w")
        ttk.Button(hk, text="Change", width=7, command=lambda n=name: capture(n)).grid(row=i, column=2, padx=2)
        ttk.Button(hk, text="Default", width=7,
                   command=lambda n=name, d=_d: (ctl.rebind(n, d), [keyvars[k].set(ctl.keys[k]) for k in keyvars],
                                                 refresh_key_labels())).grid(row=i, column=3)
    ttk.Button(bf, text="Install hook", command=do_install).pack(side="left", padx=4)
    ttk.Button(bf, text="Remove hook", command=do_uninstall).pack(side="left", padx=4)
    ttk.Button(bf, text="Reattach", command=lambda: ctl.detach("reattaching")).pack(side="left", padx=4)

    # ---- Practice tab -------------------------------------------------
    t_prac = ttk.Frame(nb)
    nb.add(t_prac, text="Values")
    pvars = {}
    beyond = tk.BooleanVar(value=ctl.ini.get("pv_beyond", "1") != "0")
    beyond.trace("w", lambda *_a: ctl.set_pref("pv_beyond", "1" if beyond.get() else "0"))
    grid = ttk.Frame(t_prac)
    grid.pack(fill="x", padx=10, pady=10)
    for i, f in enumerate(P.FIELDS):
        v = tk.StringVar(value=ctl.ini.get("pv_" + f.ident, str(f.default)))
        pvars[f.ident] = v
        remember(v, "pv_" + f.ident)
        ttk.Label(grid, text=f.label).grid(row=i, column=0, sticky="w", pady=3)
        spin(grid, v, 0, 99999999, f.step).grid(row=i, column=1, padx=8)
        ttk.Label(grid, text="(menu range %d-%d)" % (f.lo, f.hi), style="Dim.TLabel").grid(row=i, column=2, sticky="w")
    ttk.Checkbutton(t_prac, text="Allow values beyond the in-game menu range (written to the save)",
                    variable=beyond).pack(anchor="w", padx=10)

    def read_profile_vars():
        prof = {}
        for f in P.FIELDS:
            try:
                prof[f.ident] = int(float(pvars[f.ident].get()))
            except ValueError:
                raise ValueError("%s is not a number" % f.label)
        return prof

    def set_profile_vars(prof):
        for f in P.FIELDS:
            pvars[f.ident].set(str(prof[f.ident]))

    def live_apply():
        try:
            prof = P.clamp_profile(read_profile_vars(), beyond.get())
        except ValueError as ex:
            messagebox.showerror("Practice values", str(ex))
            return
        if ctl.bridge is None:
            log("not attached to a game")
            return
        probs = ctl.bridge.send_profile(prof)
        if ctl.armed is not None:
            ctl.armed["profile"] = prof
        log("sent to the running game" if not probs else "problems: " + "; ".join(probs))

    def save_apply():
        try:
            prof = read_profile_vars()
            if ctl.game_running() and not messagebox.askyesno(
                    "Game is running", "th_dnh.exe rewrites the save file when it exits and would undo "
                    "this. Write anyway?"):
                return
            ctl.set_save_path(save_var.get())
            ctl.write_save(prof, beyond.get())
            log("practice values written to the save file")
        except Exception as ex:
            messagebox.showerror("Save", str(ex))

    def save_read():
        try:
            ctl.set_save_path(save_var.get())
            cd, _ = ctl.load_save()
            set_profile_vars(P.read_profile(cd))
            log("values read from the save file")
        except Exception as ex:
            messagebox.showerror("Save", str(ex))
    row = ttk.Frame(t_prac)
    row.pack(fill="x", padx=10, pady=10)
    btn_apply = ttk.Button(row, text="Apply to running game", command=live_apply)
    btn_apply.pack(side="left", padx=4)
    def defaults_btn():
        set_profile_vars(P.default_profile())
        log("practice values set back to the defaults (rank 0, base 10000, multiply 1, subrate 100, lives 2, bombs 2); "
            "press Apply to send them")
    ttk.Button(row, text="Default values", command=defaults_btn).pack(side="left", padx=4)
    row_b = ttk.Frame(t_prac)
    row_b.pack(fill="x", padx=10, pady=2)
    ttk.Button(row_b, text="Write to save file", command=save_apply).pack(side="left", padx=4)
    ttk.Button(row_b, text="Read from save file", command=save_read).pack(side="left", padx=4)

    def copy_live():
        st_ = ctl.last_status
        if st_ is None or not st_.get("ok"):
            log("not attached to a game: nothing to copy")
            return
        got = ptlive.live_to_profile(st_)
        if not got:
            log("no live values available yet")
            return
        for ident, v in got.items():
            pvars[ident].set(str(v))
        names = ", ".join(P.FIELD_BY_ID[i].label for i in sorted(got, key=lambda x: [f.ident for f in P.FIELDS].index(x)))
        log("copied live values into the practice values: " + names)
        if not st_.get("hook"):
            log("hook not running: only base, rate, multiply and red gauge could be read "
                "(lives, bombs, graze, gauges and cycle need the hook)")
    row2 = ttk.Frame(t_prac)
    row2.pack(fill="x", padx=10, pady=2)
    ttk.Button(row2, text="Copy live values into these fields", command=copy_live).pack(side="left", padx=4)

    # ---- Sections tab ---------------------------------------------------
    t_sec = ttk.Frame(nb)
    nb.add(t_sec, text="Section")
    sec = {"report": {}, "stage_keys": [], "items": []}
    stage_var, step_var = tk.StringVar(), tk.StringVar()
    top = ttk.Frame(t_sec)
    top.pack(fill="x", padx=10, pady=4)
    ZONES = ["Standard", "Advanced", "Unlimited"]
    zone_var = tk.StringVar(value=ZONES[ctl.zone])
    ttk.Label(top, text="Zone").pack(side="left")
    cb_zone = ttk.Combobox(top, textvariable=zone_var, state="readonly", width=12, values=ZONES)
    cb_zone.pack(side="left", padx=(8, 16))
    ttk.Label(top, text="Stage").pack(side="left")
    cb_stage = ttk.Combobox(top, textvariable=stage_var, state="readonly", width=34)
    cb_stage.pack(side="left", padx=8)

    def zone_idx():
        return ZONES.index(zone_var.get()) if zone_var.get() in ZONES else 0

    def on_zone(_e=None):
        ctl.zone = zone_idx()
        ctl.set_pref("zone", str(ctl.zone))
        load_sections()
    mid = ttk.Frame(t_sec)
    mid.pack(fill="both", expand=True, padx=10, pady=4)
    lb = tk.Listbox(mid, height=13, bg=COL["panel"], fg=COL["fg"], selectbackground="#3b4a63", bd=0,
                    highlightthickness=0, exportselection=False, font=("Tahoma", 10))
    lb.pack(side="left", fill="both", expand=True)
    sb = ttk.Scrollbar(mid, orient="vertical", command=lb.yview)
    sb.pack(side="left", fill="y")
    lb.configure(yscrollcommand=sb.set)
    stepf = ttk.Frame(t_sec)
    stepf.pack(fill="x", padx=10, pady=4)
    ttk.Label(stepf, text="Boss: start from").pack(side="left")
    cb_step = ttk.Combobox(stepf, textvariable=step_var, state="disabled", width=30)
    cb_step.pack(side="left", padx=8, fill="x", expand=True)
    route_var = tk.StringVar()
    keep_var = tk.BooleanVar(value=ctl.keep_setup)
    routef = ttk.Frame(t_sec)
    routef.pack(fill="x", padx=10, pady=4)
    ttk.Label(routef, text="Left / right route").pack(side="left")
    cb_route = ttk.Combobox(routef, textvariable=route_var, state="disabled", width=30)
    cb_route.pack(side="left", padx=8, fill="x", expand=True)
    ttk.Checkbutton(t_sec, text="Keep this setup when the script restarts (skips the menu)", variable=keep_var,
                    command=lambda: ctl.set_pref("keep_setup", "1" if keep_var.get() else "0")
                    ).pack(anchor="w", padx=10)
    info_lbl = ttk.Label(t_sec, text="")             # never shown: kept so the selection code stays simple

    def load_sections():
        if not ctl.game_root or not ptpatch.find_root(ctl.game_root):
            return
        try:
            sec["report"] = ptpatch.stage_report(ctl.game_root, zone_idx())
        except Exception as ex:
            log("could not read the stage scripts: %s" % ex)
            return
        sec["stage_keys"] = sorted(sec["report"])
        cb_stage["values"] = ["%d  %s" % (k, ptpatch.STAGE_NAMES[k]) for k in sec["stage_keys"]]
        cur = stage_var.get()
        if sec["stage_keys"] and (not cur or cur not in cb_stage["values"]):
            want = [v for v in cb_stage["values"] if v.split()[0] == ctl.ini.get("sec_stage", "")]
            stage_var.set(want[0] if want else cb_stage["values"][0])
        on_stage()

    def cur_stage():
        s_ = stage_var.get()
        return int(s_.split()[0]) if s_ else 0

    def on_stage(_e=None):
        r = sec["report"].get(cur_stage())
        lb.delete(0, "end")
        sec["items"] = []
        if not r:
            return
        for p in r["parts"]:
            sec["items"].append(("part", p))
            lb.insert("end", "Section:  " + p["label"])
        for b in r["bosses"]:
            sec["items"].append(("boss", b))
            lb.insert("end", "Boss:  " + b["label"].split(":", 1)[1].strip() if False else "Boss:  " + b["label"])
        ctl.set_pref("sec_stage", str(cur_stage()))
        if sec["items"]:
            idx = 0
            for i_, (k_, d_) in enumerate(sec["items"]):
                if k_ + ":" + d_["label"] == ctl.ini.get("sec_item", ""):
                    idx = i_
                    break
            else:
                ctl.ini["sec_route"] = ctl.ini["sec_step"] = "0"
            lb.selection_clear(0, "end")
            lb.selection_set(idx)
            lb.see(idx)
        on_item(restore=True)

    def sel_item():
        c = lb.curselection()
        if not c or c[0] >= len(sec["items"]):
            return None
        return sec["items"][c[0]]

    def pick_saved(cb, key):
        try:
            i_ = int(ctl.ini.get(key, "0"))
            vals_ = list(cb["values"])
            if 0 <= i_ < len(vals_):
                return vals_[i_]
        except ValueError:
            pass
        return None

    def on_item(_e=None, restore=False):
        it = sel_item()
        if it is None:
            return
        kind, d = it
        if not restore:
            ctl.ini["sec_item"] = kind + ":" + d["label"]
            ctl.ini["sec_route"] = "0"
            ctl.ini["sec_step"] = "0"
            ctl.set_pref("sec_item", ctl.ini["sec_item"])
        else:
            ctl.set_pref("sec_item", kind + ":" + d["label"])
        rts = d.get("routes", [])
        cb_route["values"] = ["%d  %s" % (i + 1, r_["label"]) for i, r_ in enumerate(rts)]
        if rts:
            route_var.set((pick_saved(cb_route, "sec_route") if restore else None) or cb_route["values"][0])
            cb_route.configure(state="readonly")
        else:
            route_var.set("")
            cb_route.configure(state="disabled")
        if kind == "boss":
            st_ = d["steps"]
            vals = ["0  start of the fight" + ("  (%s)" % st_[0] if st_ else "")]
            for i, lab in enumerate(st_[1:], start=1):
                vals.append("%d  %s" % (i, lab))
            cb_step["values"] = vals
            step_var.set((pick_saved(cb_step, "sec_step") if restore else None) or vals[0])
            cb_step.configure(state="readonly")
            extra = ""
            if d["ff"]:
                extra = (" This boss sits on a branching route: the stage is fast-forwarded from its start and "
                         "the left/right choices below are made for you.")
            elif rts:
                extra = " The stage's left/right choice is made for you."
            info_lbl.configure(text="Skips everything before this boss, plays its BGM, and holds the multiply "
                                    "gauge for 3x its normal time." + extra)
        else:
            cb_step.configure(state="disabled")
            cb_step["values"] = []
            step_var.set("")
            info_lbl.configure(text="Skips the earlier parts (and any mid-boss in them), restores the BGM that "
                                    "should be playing there, and holds the multiply gauge for 3x its normal "
                                    "time." if d["k"] > 1 else "Normal start of the stage.")
    lb.bind("<<ListboxSelect>>", on_item)
    cb_route.bind("<<ComboboxSelected>>", lambda _e: ctl.set_pref("sec_route", str(cb_route.current())))
    cb_step.bind("<<ComboboxSelected>>", lambda _e: ctl.set_pref("sec_step", str(cb_step.current())))
    cb_stage.bind("<<ComboboxSelected>>", on_stage)
    cb_zone.bind("<<ComboboxSelected>>", on_zone)

    def chosen_route(d):
        rts = d.get("routes", [])
        if not rts or not route_var.get():
            return None
        return rts[int(route_var.get().split()[0]) - 1]["bits"]

    def section_args():
        """Everything send_section needs for the current selection, or None."""
        it = sel_item()
        if it is None:
            return None
        kind, d = it
        mode = zone_idx()
        if kind == "part":
            return dict(stage=cur_stage(), part_start=d["k"], part_blk=d["blk"], enter_part=d.get("enter", 0),
                        route=chosen_route(d), mode=mode,
                        _what=d["label"])
        step = int(step_var.get().split()[0]) if step_var.get() else 0
        return dict(stage=cur_stage(), boss_site=d["gid"], boss_blk=d["blk"], boss_part=d["part"], boss_step=step,
                    route=chosen_route(d), mode=mode, boss_bgm=d.get("bgm") is not None,
                    _what=d["label"] + (", from " + step_var.get().split(None, 1)[1] if step else ""))

    def send_armed(args, quiet=False):
        a_ = dict((k, v) for k, v in args.items() if not k.startswith("_"))
        probs = ctl.bridge.send_section(quick=keep_var.get(), **a_)
        if not quiet:
            log(("section set: %s - %s" % (args["_what"], "restart the stage and it starts here directly"
                 if keep_var.get() else "now start stage %d from the practice menu" % args["stage"]))
                if not probs else "problems: " + "; ".join(probs))
        return probs

    def sec_apply(clear=False):
        if ctl.bridge is None:
            log("not attached to a game")
            return
        if clear is True:
            ctl.armed = None
            probs = ctl.bridge.send_section(0)
            log("section cleared (the menu is back)" if not probs else "problems: " + "; ".join(probs))
            return
        args = section_args()
        if args is None:
            log("pick a starting point first")
            return
        ctl.armed = {"section": args, "profile": None}
        if cur_stage() == 10:
            log("Terminus has no zones: it always runs in its own mode")
        if not send_armed(args) and keep_var.get():
            # the practice values go along, so a restart restores them too
            try:
                prof = P.clamp_profile(read_profile_vars(), beyond.get())
                ctl.armed["profile"] = prof
                ctl.bridge.send_profile(prof)
            except ValueError:
                pass
    sr = ttk.Frame(t_sec)
    sr.pack(fill="x", padx=10, pady=8)
    btn_sec = ttk.Button(sr, text="Apply section", command=sec_apply)
    btn_sec.pack(side="left", padx=4)
    ttk.Button(sr, text="Clear", command=lambda: sec_apply(True)).pack(side="left", padx=4)

    # ---- Replay tab ------------------------------------------------------
    t_rep = ttk.Frame(nb)
    nb.add(t_rep, text="Replay")
    rep_txt = tk.Text(t_rep, height=18, bg=COL["panel"], fg=COL["fg"], bd=0, font=("Courier New", 9))
    rep_info = {"info": None}

    def describe_section(rec):
        sec_ = rec["section"]
        if not sec_["stage"]:
            return ["section: none (normal start from the menu)"]
        lines = ["section: %s" % ptpatch.STAGE_NAMES.get(sec_["stage"], "stage %d" % sec_["stage"])]
        if sec_["stage"] != 10:
            lines[0] += ", zone " + (ZONES[sec_["mode"] - 1] if sec_["mode"] in (1, 2, 3) else "from the game menu")
        label = ""
        try:
            rep_ = ptpatch.stage_report(ctl.game_root, None).get(sec_["stage"]) if ctl.game_root else None
        except Exception:
            rep_ = None
        if rep_:
            if sec_["boss_site"]:
                for b_ in rep_["bosses"]:
                    if b_["gid"] == sec_["boss_site"]:
                        label = b_["label"] + ("  (start-from entry %d)" % sec_["boss_step"] if sec_["boss_step"] else "")
            else:
                for p_ in rep_["parts"]:
                    if p_["k"] == sec_["part_start"] and p_["blk"] == (sec_["part_blk"] or p_["blk"]):
                        label = p_["label"]
                        break
        if not label:
            label = ("boss %d" % sec_["boss_site"]) if sec_["boss_site"] else ("part %d" % sec_["part_start"])
        lines.append("start:   " + label)
        if sec_["route_len"]:
            lines.append("route:   " + " ".join("L" if (sec_["route"] >> i_) & 1 else "R" for i_ in range(sec_["route_len"])))
        lines.append("menu:    %s" % ("skipped (quick start)" if sec_["quick"] else "played through"))
        return lines

    def open_replay():
        f = filedialog.askopenfilename(title="Replay file", filetypes=[("replay", "*.dat"), ("all", "*.*")])
        if not f:
            return
        info = P.read_replay(f)
        rep_info["info"] = info
        rep_txt.configure(state="normal")
        rep_txt.delete("1.0", "end")
        lines = ["file: %s" % f, "found via: %s" % (info.how or "nothing")]
        lines += ["warning: " + w for w in info.warnings]
        if info.profile:
            lines += ["", "STARTING VALUES (practice menu settings stored in the replay)"]
            for fld in P.FIELDS:
                lines.append("  %-18s %10d" % (fld.label, info.profile[fld.ident]))
            rec = info.record
            if rec is None:
                lines += ["", "No PT Practice record: this replay was recorded without the hook, so the values",
                          "applied during the run, the section and the final values are not in it."]
            else:
                lines += ["", "PT PRACTICE RECORD (the hook plays the replay back with exactly this)"]
                lines += ["  " + l_ for l_ in describe_section(rec)]
                lines.append("  frames waited before the start: %d" % rec["wait"])
                if rec["events"]:
                    lines.append("  values applied by PT Practice:")
                    for ev in rec["events"]:
                        sec_t = ev["frame"] / 60.0
                        lines.append("    frame %6d (%d:%04.1f)  %s" % (ev["frame"], int(sec_t // 60), sec_t % 60, ", ".join(
                            "%s %d" % (P.FIELD_BY_ID[k_].label, v_) for k_, v_ in sorted(ev["values"].items()))))
                else:
                    lines.append("  no values were applied by PT Practice")
                fin = rec["final"]
                lines += ["", "FINAL VALUES (end of the run)"]
                if fin is None:
                    lines.append("  not stored")
                else:
                    secs = fin["frames"] / 60.0
                    lines += ["  %-18s %s" % ("Score", ptoverlay.fmt_score(fin["score"], style_var.get())),
                              "  %-18s %10d" % ("Lives", fin["lives"]), "  %-18s %10d" % ("Bombs", fin["bombs"]),
                              "  %-18s %10d" % ("Graze gauge", fin["graze"]), "  %-18s %10d" % ("Base", fin["base"]),
                              "  %-18s %10d" % ("Multiply", fin["multiply"]), "  %-18s %10d" % ("Subrate", fin["subrate"]),
                              "  %-18s %10d" % ("Red level", fin["red"]), "  %-18s %10d" % ("1UP cycle", fin["cycle"]),
                              "  %-18s %10d" % ("1UP gauge %", fin["up_gauge"]),
                              "  %-18s %10d" % ("Bomb gauge %", fin["bomb_gauge"]),
                              "  %-18s %10d" % ("Point items", fin["point_count"]),
                              "  %-18s %10d" % ("Rate items", fin["rate_count"]),
                              "  %-18s %d:%04.1f" % ("Time", int(secs // 60), secs % 60)]
        rep_txt.insert("end", "\n".join(lines))
        rep_txt.configure(state="disabled")

    def use_replay():
        info = rep_info["info"]
        if not info or not info.profile:
            log("open a replay first")
            return
        prof = dict(info.profile)
        if info.record:
            for ev in info.record["events"]:
                prof.update(ev["values"])
        set_profile_vars(prof)
        beyond.set(True)
        nb.select(t_prac)
        log("replay values loaded into the Practice tab")
    rb = ttk.Frame(t_rep)
    rb.pack(fill="x", padx=10, pady=10)
    ttk.Button(rb, text="Open replay...", command=open_replay).pack(side="left", padx=4)
    ttk.Button(rb, text="Use these values", command=use_replay).pack(side="left", padx=4)
    rep_txt.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    # ---- Enemy queue tab -----------------------------------------------------------
    import ptqueue
    t_q = ttk.Frame(nb)
    nb.add(t_q, text="Queue")
    SQ, GAP = 22, 3
    qcv = tk.Canvas(t_q, width=16 * (SQ + GAP) + GAP, height=16 * (SQ + GAP) + GAP, bg=COL["bg"],
                    highlightthickness=0)
    qcv.pack(padx=12, pady=(12, 4))
    qcells = []
    for i_ in range(256):
        x_, y_ = GAP + (i_ % 16) * (SQ + GAP), GAP + (i_ // 16) * (SQ + GAP)
        qcells.append(qcv.create_rectangle(x_, y_, x_ + SQ, y_ + SQ, fill=ptqueue.COLORS["empty"],
                                           outline=ptqueue.COLORS["empty"], width=2))
    qleg = ttk.Frame(t_q)
    qleg.pack(padx=12, pady=2)
    for txt_, key_ in (("enemy", "enemy"), ("zero-delay shots", "zero"), ("canceller", "canceller"),
                       ("vanishing", "gone")):
        tk.Label(qleg, text="  ", bg=ptqueue.COLORS[key_]).pack(side="left", padx=(8, 3))
        ttk.Label(qleg, text=txt_).pack(side="left")
    tk.Label(qleg, text="  ", bg=COL["bg"], highlightthickness=2,
             highlightbackground=ptqueue.COLORS["exposed"]).pack(side="left", padx=(12, 3))
    ttk.Label(qleg, text="runs after a canceller").pack(side="left")
    q_info = ttk.Label(t_q, text="", style="Dim.TLabel")
    q_info.pack(padx=12, pady=2)
    qs = {"snap": None, "scan": ptqueue.DelayScan(ctl.game_root), "cache": {}, "checked": None, "last": None}

    def q_hover(e_):
        c_, r_ = (e_.x - GAP) // (SQ + GAP), (e_.y - GAP) // (SQ + GAP)
        sn_ = qs["snap"]
        if sn_ is None or not (0 <= c_ < 16 and 0 <= r_ < 16):
            return
        en_ = sn_.by_slot().get(r_ * 16 + c_)
        q_info.configure(text="slot %d  %s" % (r_ * 16 + c_, "free" if en_ is None else
                                                en_.short + ("   (zero-delay shots)" if en_.zero else "")))
    qcv.bind("<Motion>", q_hover)

    def q_demo_reader():
        if "demo" not in qs:
            sl_ = {0: {"id": 1, "path": "C:\\g\\GameData\\SystemData\\SetExtendItem.txt"}}
            for k_ in range(1, 11):
                sl_[k_] = {"id": k_ + 1, "path": "C:\\g\\GameData\\EnemyData\\Zako\\Stage4\\Enemy04%d.txt" % (k_ % 6 + 1)}
            sl_[13] = {"id": 40, "path": "C:\\g\\GameData\\EnemyData\\Zako\\Stage4\\Enemy043.txt", "vanish": 1}
            qs["demo"] = ptqueue.build_image(sl_)
            for k_ in (3, 7):
                qs["scan"].cache[sl_[k_]["path"]] = set([ptqueue.ALL])
        return qs["demo"].read

    def queue_tick():
        try:
            if nb.select() == str(t_q):
                rd_ = q_demo_reader() if ctl.demo else (ctl.proc.read if ctl.proc is not None else None)
                if rd_ is None:
                    snap_ = None
                    q_info.configure(text="not attached to a game")
                else:
                    if not ctl.demo and qs["checked"] is not ctl.proc:
                        qs["checked"] = ctl.proc
                        qs["why"] = ptqueue.check_version(rd_)
                    snap_ = ptqueue.decode_snapshot(rd_, qs["cache"]) if not qs.get("why") or ctl.demo else None
                    if qs.get("why") and not ctl.demo:
                        q_info.configure(text=qs["why"])
                    elif snap_ is not None and not snap_.ok:
                        q_info.configure(text=snap_.error)
                        snap_ = None
                qs["scan"].game_root = ctl.game_root
                st_ = ctl.last_status or {}
                md_ = (st_.get("read") or {}).get("TR_R_Mode")
                qs["scan"].mode = int(md_) if md_ is not None and st_.get("hook") else None
                qs["snap"] = snap_
                bys_ = {} if snap_ is None else snap_.by_slot()
                if snap_ is not None:
                    ptqueue.classify(snap_, ptqueue.DEFAULT_CANCELLERS, qs["scan"].is_zero)
                for i_, c_ in enumerate(qcells):
                    fill_, line_ = ptqueue.cell_style(bys_.get(i_))
                    key_ = (fill_, line_)
                    if qs["last"] is None or qs["last"][i_] != key_:
                        qcv.itemconfigure(c_, fill=fill_, outline=line_ or fill_)
                        if qs["last"] is None:
                            qs["last"] = [None] * 256
                        qs["last"][i_] = key_
        except Exception as ex:
            q_info.configure(text="error: %s" % ex)
        root.after(50, queue_tick)

    # ---- Bonus tab ---------------------------------------------------------------
    t_bon = ttk.Frame(nb)
    nb.add(t_bon, text="Bonus")
    bvars = dict((k, tk.StringVar(value=v)) for k, v in (
        ("points", "0"), ("rates", "0"), ("base", "10000"), ("subrate", "100"), ("lives", "2"), ("bombs", "2"),
        ("score", "0")))
    for k_, v_ in bvars.items():
        v_.set(ctl.ini.get("bon_" + k_, v_.get()))
        remember(v_, "bon_" + k_)
    mode_var = tk.StringVar(value=ctl.ini.get("bon_mode", "normal"))
    remember(mode_var, "bon_mode")
    bstage_var = tk.StringVar()
    mf = ttk.LabelFrame(t_bon, text="Which rules")
    mf.pack(fill="x", padx=10, pady=(10, 4))

    def set_mode():
        if mode_var.get() == "terminus":
            cb_bstage["values"] = ["10  Terminus (Ph)"]
        else:
            cb_bstage["values"] = ["%d  %s" % (n_, ptpatch.STAGE_NAMES[n_]) for n_ in ptbonus.NORMAL_STAGES]
        bstage_var.set(cb_bstage["values"][0])
        recalc()
    ttk.Radiobutton(mf, text="Stages 1-6, Unseen Areas (sub rate: SubRate / 200, min 1)",
                    variable=mode_var, value="normal", command=set_mode).grid(row=0, column=0, sticky="w", padx=8)
    ttk.Radiobutton(mf, text="Terminus (sub rate is ignored, always 1)", variable=mode_var, value="terminus",
                    command=set_mode).grid(row=1, column=0, sticky="w", padx=8)
    cb_bstage = ttk.Combobox(mf, textvariable=bstage_var, state="readonly", width=14)
    cb_bstage.grid(row=0, column=1, rowspan=2, padx=12)
    bg_ = ttk.Frame(t_bon)
    bg_.pack(fill="x", padx=10, pady=4)
    for i, (k, lab) in enumerate((("points", "Point items collected"), ("rates", "Rate items collected"),
                                  ("base", "Base"), ("subrate", "Rate (subrate %)"), ("lives", "Lives left"),
                                  ("bombs", "Bombs left"), ("score", "Score before bonus"))):
        ttk.Label(bg_, text=lab).grid(row=i // 2, column=(i % 2) * 2, sticky="e", padx=(8, 4), pady=3)
        spin(bg_, bvars[k], 0, 999999999999, 1, 11).grid(row=i // 2, column=(i % 2) * 2 + 1, sticky="w")
    bon_txt = tk.Text(t_bon, height=11, width=40, bg=COL["panel"], fg=COL["fg"], bd=0, font=("Courier New", 9))
    bon_txt.pack(fill="x", padx=10, pady=6)

    def recalc(*_a):
        try:
            vals = dict((k, float(v.get())) for k, v in bvars.items())
            st_ = int(bstage_var.get().split()[0]) if bstage_var.get() else 1
            b = ptbonus.calc(st_, vals["points"], vals["rates"], vals["base"], int(vals["subrate"]),
                             int(vals["lives"]), int(vals["bombs"]), vals["score"])
            text = "\n".join(b.lines)
            st_style = style_var.get()
            text += u"\n\nTotal bonus (%s)  %s" % ("JP" if st_style == "jp" else "normal",
                                                    ptoverlay.fmt_score(b.total, st_style))
            if vals["score"]:
                text += u"\nScore after bonus   %s" % ptoverlay.fmt_score(b.final_score, st_style)
        except ValueError:
            text = "(enter numbers)"
        bon_txt.configure(state="normal")
        bon_txt.delete("1.0", "end")
        bon_txt.insert("end", text)
        bon_txt.configure(state="disabled")
    for v in bvars.values():
        v.trace("w", recalc)
    bstage_var.trace("w", recalc)
    remember(bstage_var, "bon_stage")
    _bs = ctl.ini.get("bon_stage", "")
    set_mode()
    if _bs in list(cb_bstage["values"]):
        bstage_var.set(_bs)

    def bonus_from_live():
        st_ = ctl.last_status
        if st_ is None or not st_.get("ok"):
            log("not attached to a game")
            return
        h, r = st_["hud"], st_["read"]
        for key, val in (("base", h.get("ItemPoint")), ("subrate", h.get("SubRate")), ("score", h.get("Score")),
                         ("points", r.get("TR_R_PointCount")), ("rates", r.get("TR_R_RateCount")),
                         ("lives", r.get("TR_R_Lives")), ("bombs", r.get("TR_R_Bombs"))):
            if val is not None and (st_.get("hook") or key in ("base", "subrate", "score")):
                bvars[key].set(str(int(val)))
        log("bonus inputs filled from the running game" + ("" if st_.get("hook") else
            " (item counts, lives and bombs need the hook)"))
    bb = ttk.Frame(t_bon)
    bb.pack(fill="x", padx=10, pady=4)
    ttk.Button(bb, text="Fill from running game", command=bonus_from_live).pack(side="left", padx=4)

    # ---- log -----------------------------------------------------------------
    log_box = tk.Text(root, height=6, bg=COL["panel"], fg=COL["fg"], bd=0, font=("Courier New", 9),
                      state="disabled")
    log_box.pack(fill="x", padx=8, pady=(0, 8))

    # ---- small live window next to the game ---------------------------------------
    ov = {"win": None, "names": None, "vals": None, "sig": None}

    def overlay_hide():
        if ov["win"] is not None and ov["win"].state() != "withdrawn":
            ov["win"].withdraw()

    def overlay_update(s_):
        rect = None
        if overlay_var.get() and s_ is not None:
            rect = (100, 100, 740, 580) if ctl.demo else ptoverlay.game_window_rect(ctl.pid)
        rows = ptoverlay.overlay_rows(s_, style_var.get()) if rect else []
        if rect and not ctl.demo and ptoverlay.foreground_pid() not in (ctl.pid, os.getpid()):
            rows = []               # another program is in front: stay out of its way
        if not rect or not rows:
            overlay_hide()
            return
        if ov["win"] is None:
            w = tk.Toplevel(root)
            w.overrideredirect(True)
            try:
                w.attributes("-topmost", True)
                w.attributes("-alpha", 0.92)
            except tk.TclError:
                pass
            w.configure(bg=COL["panel"])
            ov["names"] = tk.Label(w, bg=COL["panel"], fg=COL["dim"], font=("Tahoma", 9), justify="left",
                                   anchor="nw")
            ov["vals"] = tk.Label(w, bg=COL["panel"], fg=COL["fg"], font=("Tahoma", 9, "bold"), justify="left",
                                  anchor="nw")
            ov["names"].grid(row=0, column=0, padx=(8, 6), pady=6, sticky="nw")
            ov["vals"].grid(row=0, column=1, padx=(0, 8), pady=6, sticky="nw")
            ov["win"] = w
        w = ov["win"]
        sig = (tuple(rows), rect)
        if sig == ov["sig"] and w.state() != "withdrawn":
            return
        ov["sig"] = sig
        ov["names"].configure(text="\n".join(r_[0] for r_ in rows))
        ov["vals"].configure(text="\n".join(r_[1] for r_ in rows))
        w.update_idletasks()
        x, y = ptoverlay.place_beside(rect, w.winfo_reqwidth(), w.winfo_reqheight(), root.winfo_screenwidth(),
                                      root.winfo_screenheight())
        w.geometry("+%d+%d" % (x, y))
        if w.state() == "withdrawn":
            w.deiconify()

    win = {"shown": True}

    def front_window():
        root.deiconify()
        root.lift()
        if sys.platform == "win32":
            try:
                ptoverlay.force_foreground(ptoverlay.toplevel_hwnd(root))
            except Exception:
                pass
        try:
            root.focus_force()
        except tk.TclError:
            pass
        win["shown"] = True

    def toggle_window():
        """F1: show the window and take the keyboard focus (which also pauses the game); press again to hide.
        When the window is open but behind the game, F1 brings it to the front instead of hiding it."""
        if not win["shown"] or root.state() in ("withdrawn", "iconic"):
            front_window()
            return
        front = True
        if sys.platform == "win32":
            try:
                front = ptoverlay.is_foreground(ptoverlay.toplevel_hwnd(root))
            except Exception:
                front = True
        if front:
            root.withdraw()
            win["shown"] = False
        else:
            front_window()

    def toggle_overlay():
        overlay_var.set(not overlay_var.get())
        ctl.set_pref("overlay", "1" if overlay_var.get() else "0")
        if not overlay_var.get():
            overlay_hide()
        log("live window %s" % ("shown" if overlay_var.get() else "hidden"))

    def resend_if_restarted(s_):
        """After a restart of the script the TR_* values are blank again: put the armed setup back.
        A real restart wipes the marker AND starts the hook's frame counter over (it is in the first few seconds of
        a run, or lower than before); a blank marker deep into a run is not a restart and is left alone."""
        fr = (s_ or {}).get("read", {}).get("TR_R_Frame")
        last = state.get("last_frame")
        if fr is not None:
            state["last_frame"] = fr
        a_ = ctl.armed
        if not a_ or not keep_var.get() or not s_ or not s_.get("bridge"):
            return
        if s_.get("mark") != 0.0:           # still 1: nothing was wiped, nothing to send again
            return
        if fr is None or not (fr < 300 or (last is not None and fr < last)):
            return                          # the frame counter is far into a run: values were not lost by a restart
        now = time.time()
        if now - state["last_resend"] < 1.0:
            return
        state["last_resend"] = now
        if a_.get("profile"):
            ctl.bridge.send_profile(a_["profile"])
        probs = send_armed(a_["section"], quiet=True)
        ctl.bridge.set_mark()
        log("script restart detected: section and values sent again" if not probs else
            "re-send problems: " + "; ".join(probs))

    def on_close():
        if ctl.game_root:
            try:
                ptpatch.uninstall(ctl.game_root)
            except Exception:
                pass
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)
    import atexit

    def remove_hook_at_exit():
        """Last resort for any other way the program ends (the hook must never stay behind)."""
        try:
            if ctl.game_root and ptpatch.is_installed(ptpatch.find_root(ctl.game_root)):
                ptpatch.uninstall(ctl.game_root)
        except Exception:
            pass
    atexit.register(remove_hook_at_exit)

    # ---- loop -------------------------------------------------------------------
    state = {"last_attach": 0.0, "keys": {}, "last_resend": 0.0, "last_frame": None}

    def act_endpat():
        log(ctl.command("endpat"))

    def act_gameover():
        log(ctl.command("gameover"))

    def refresh_key_labels():
        btn_apply.configure(text="Apply to running game  (%s)" % ctl.keys["apply"])
        btn_sec.configure(text="Apply section  (%s)" % ctl.keys["section"])

    actions = {"window": toggle_window, "overlay": toggle_overlay, "apply": live_apply, "section": sec_apply,
               "endpat": act_endpat, "gameover": act_gameover}

    def hotkeys():
        if sys.platform != "win32" or cap["on"]:
            return
        try:
            import ctypes
            g = ctypes.windll.user32.GetAsyncKeyState
            for name, fn in actions.items():
                bind = pthotkey.parse(ctl.keys[name])
                if bind is None:
                    continue
                down, tapped = pthotkey.is_down(bind, g)
                # a tap shorter than one polling interval is caught by bit 0
                if (down and not state["keys"].get(name)) or (not down and tapped):
                    fn()
                state["keys"][name] = down
        except Exception:
            pass

    def hot_tick():
        hotkeys()
        root.after(25, hot_tick)
    root.after(200, queue_tick)

    def tick():
        now = time.time()
        try:
            if ctl.bridge is None and now - state["last_attach"] > 1.0:
                state["last_attach"] = now
                if ctl.attach():
                    log(ctl.status_text)
                    if ctl.game_root and not root_var.get():
                        root_var.set(ctl.game_root)
                        save_var.set(ctl.save_path)
                        refresh_hook()
                        load_sections()
            s = ctl.poll()
            if s is None:
                status_lbl.configure(text="* " + ctl.status_text, foreground=COL["warn"])
                for k in hud:
                    hud[k].configure(text="-")
            else:
                if s["ok"]:
                    note = "bridge ready" if s["bridge"] else "bridge not active (hook missing or script not restarted)"
                    if s["shared"]:
                        note += "; shared values: " + ", ".join(s["shared"])
                    status_lbl.configure(text="* %s | %s" % (ctl.status_text, note), foreground=COL["ok"])
                else:
                    status_lbl.configure(text="* %s | %s" % (ctl.status_text, s["error"]), foreground=COL["warn"])
                for k in hud:
                    v = s["hud"].get(k) if k in s["hud"] else s["read"].get(k)
                    if k == "Score":
                        hud[k].configure(text=ptoverlay.fmt_score(v, style_var.get()))
                    else:
                        hud[k].configure(text="-" if v is None else ("%.0f" % v))
                if ctl.autoinstall(s, log):
                    refresh_hook()
                    load_sections()
                resend_if_restarted(s)
                rd_ = s.get("read", {})
                if s.get("hook") and rd_.get("TR_R_Stage") and rd_.get("TR_R_Stage") != 10 and \
                        rd_.get("TR_R_Mode") in (0.0, 1.0, 2.0) and int(rd_["TR_R_Mode"]) != zone_idx() and \
                        state.get("warned") != int(rd_["TR_R_Mode"]):
                    state["warned"] = int(rd_["TR_R_Mode"])
                    log("the game is running %s but the Zone box says %s: the section list may not match" % (
                        ZONES[int(rd_["TR_R_Mode"])], ZONES[zone_idx()]))
            overlay_update(s if (s is not None and s.get("ok")) else None)
        except Exception as ex:     # never let the UI die
            status_lbl.configure(text="error: %s" % ex, foreground=COL["bad"])
        root.after(100, tick)

    refresh_hook()
    load_sections()
    if ctl.save_path:
        try:
            cd, _ = ctl.load_save()
            set_profile_vars(dict((f.ident, int(ctl.ini["pv_" + f.ident]) if ctl.ini.get("pv_" + f.ident, "").isdigit()
                                   else (P.read_profile(cd)[f.ident] or f.default)) for f in P.FIELDS))
        except Exception:
            pass
    try:
        nb.select(int(ctl.ini.get("tab", "0")))
    except Exception:
        pass
    nb.bind("<<NotebookTabChanged>>", lambda _e: ctl.set_pref("tab", str(nb.index(nb.select()))))
    refresh_key_labels()
    root.after(100, tick)
    root.after(25, hot_tick)
    root.mainloop()
    return 0


# ----------------------------------------------------------------------------------
def build_parser():
    ap = argparse.ArgumentParser(description="PT Practice for Phantasmagoria Trues (dnh 0.12m)")
    ap.add_argument("--demo", action="store_true", help="GUI on a simulated game")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("status")
    s.add_argument("--game")
    s = sub.add_parser("profile")
    s.add_argument("action", choices=["show", "set"])
    s.add_argument("--save")
    s.add_argument("--force", action="store_true")
    s.add_argument("--beyond", action="store_true", help="allow values outside the game menu's range")
    for f in P.FIELDS:
        s.add_argument("--" + f.ident.replace("_", "-"), dest=f.ident, type=int, help=f.help)
    s = sub.add_parser("replay")
    s.add_argument("file")
    s.add_argument("--apply", action="store_true", help="write the replay's values into the save file")
    s.add_argument("--save")
    for name in ("install", "uninstall", "preview"):
        s = sub.add_parser(name)
        s.add_argument("--game")
    s = sub.add_parser("bonus", help="stage clear bonus calculator")
    s.add_argument("--stage", type=int, required=True, help="1-9, or 10 for Terminus")
    s.add_argument("--points", type=int, required=True, help="point items collected (outside boss fights)")
    s.add_argument("--rates", type=int, required=True, help="rate items collected (outside boss fights)")
    s.add_argument("--base", type=int, default=10000)
    s.add_argument("--subrate", type=int, default=100)
    s.add_argument("--lives", type=int, default=3)
    s.add_argument("--bombs", type=int, default=2)
    s.add_argument("--score", type=int, default=0)
    sub.add_parser("selftest")
    sub.add_parser("gui")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "selftest":
        return selftest()
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "profile":
        return cmd_profile(args)
    if args.cmd == "replay":
        return cmd_replay(args)
    if args.cmd == "bonus":
        return cmd_bonus(args)
    if args.cmd in ("install", "uninstall", "preview"):
        args.action = args.cmd
        return cmd_hook(args)
    return run_gui(args)


if __name__ == "__main__":
    sys.exit(main())
