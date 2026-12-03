# -*- coding: utf-8 -*-
"""
ptbonus - the stage-clear bonus of Phantasmagoria Trues, taken from StageResultSystem.txt (function SetBonus).

  point  = point items collected outside boss fights (itempoint_totalcount)
  multi  = floor(rate items collected outside boss fights) (itemmulti_totalcount)
  sub    = SubRate / 100 / 2, at least 1                       (Terminus: always 1)
  rate   = point * multi * sub                                 (the "clear rate")

  Clear bonus    = rate ^ 2
  Base bonus     = floor(Base / 100) * rate * multi
  Lifeline bonus = ((lives + 1) * 4 + bombs) * 111 * point * rate * stage number

The script contains `if(stagenum==10){floor(itempoint/200);}` for Terminus. That line computes a value and
throws it away, so Terminus uses Base / 100 as well; only the sub rate differs.
Python 3.3+ compatible.
"""
import math

NORMAL_STAGES = [1, 2, 3, 4, 5, 6, 7, 8, 9]
TERMINUS = 10


class Bonus(object):
    def __init__(self):
        self.stage = 0
        self.terminus = False
        self.sub = 1.0
        self.rate = 0.0
        self.clear = 0.0
        self.base = 0.0
        self.lifeline = 0.0
        self.total = 0.0
        self.final_score = 0.0
        self.lines = []


def sub_rate(stage, subrate_pct):
    """The sub-rate factor the result screen uses."""
    if stage == TERMINUS:
        return 1.0
    sub = float(subrate_pct) / 100.0 / 2.0
    return sub if sub >= 1.0 else 1.0


def calc(stage, point_items, rate_items, base, subrate_pct, lives, bombs, score=0):
    b = Bonus()
    b.stage = int(stage)
    b.terminus = b.stage == TERMINUS
    point = max(0, int(point_items))
    multi = max(0, int(math.floor(rate_items)))
    b.sub = sub_rate(b.stage, subrate_pct)
    b.rate = point * multi * b.sub
    b.clear = b.rate * b.rate
    bp = int(math.floor(float(base) / 100.0))
    b.base = bp * b.rate * multi
    life_base = ((max(0, int(lives)) + 1) * 4 + max(0, int(bombs))) * 111
    b.lifeline = life_base * point * b.rate * b.stage
    b.total = b.clear + b.base + b.lifeline
    b.final_score = float(score) + b.total
    b.lines = [
        "Sub rate factor   %s" % (("1 (Terminus ignores the sub rate)") if b.terminus
                                   else "%.4g  (SubRate %d%% / 200, at least 1)" % (b.sub, subrate_pct)),
        "Clear rate        %d x %d x %.4g = %.4f" % (point, multi, b.sub, b.rate),
        "Clear bonus       %.4f ^ 2 = %.0f" % (b.rate, b.clear),
        "Base bonus        %d x %.4f x %d = %.0f" % (bp, b.rate, multi, b.base),
        "Lifeline bonus    (%d x 4 + %d) x 111 x %d x %.4f x %d = %.0f" % (
            lives, bombs, point, b.rate, b.stage, b.lifeline),
        "Total bonus       %.0f" % b.total,
    ]
    if score:
        b.lines.append("Score after bonus %.0f" % b.final_score)
    return b


def needed_rate_items(stage, point_items, subrate_pct, target_rate):
    """Rate items needed so that the clear rate reaches target_rate (1:1 planning)."""
    sub = sub_rate(stage, subrate_pct)
    if point_items <= 0 or sub <= 0:
        return 0
    return int(math.ceil(float(target_rate) / (point_items * sub)))
