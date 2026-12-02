"""Synthetic incident documents with known answers, for testing and training document mode.

Each document is an evidence pack like a real investigation file: a baseline table, a
timeline, maintenance and change records, alert logs, interviews, procedures and a
comparison with normal days. The truth is known:

- a trigger (a machine that didn't restart because of a worn part, or a setting changed
  during a change request),
- a detection failure (alerts sent to a misspelled group, a dashboard left logged out with
  checks skipped, or an alert threshold raised by mistake),
- red herrings that look suspicious but also happened on normal days (a busy night,
  fewer staff, damage only found afterwards),
- and how sure one can be: confirmed (sufficient), a test result still pending (partial),
  or the key records missing (insufficient).

Four settings (cold store, water pumping, server room, bakery oven) use different words for
the same story, so a model can be tested on a setting it was never trained on.
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass, field

DOMAINS = {
    "cold_store": {
        "site": ["Northgate Distribution Centre", "Eastfield Chilled Hub", "Riverside Cold Store"],
        "area": "Room {x}", "areas": ("A", "B"), "metric": "air temperature", "unit": "°C",
        "normal": (2.0, 4.0), "limit": 5.0, "peak": (9.0, 13.0), "direction": "up",
        "machine": "refrigeration unit", "ids": ("{x}1", "{x}2"), "cycle": "defrost",
        "signal": "current", "signal_unit": "A", "signal_normal": (18, 23), "signal_bad": 0.2,
        "part": "contactor", "setting": "evaporator setpoint", "setting_values": ("-2°C", "6°C"),
        "volume": "inbound pallets", "volume_normal": (40, 70), "volume_today": (88, 99),
        "busy": "door openings per hour", "busy_normal": (12, 25), "busy_today": (31, 39),
        "damage": "a small tear in a door seal", "impact": "{n} pallets placed on quality hold",
        "impact_n": (180, 340), "check": "manual room readings",
    },
    "water_pumping": {
        "site": ["Hillcrest Pumping Station", "Marsh Lane Booster Station", "Oakridge Waterworks"],
        "area": "Zone {x}", "areas": ("North", "South"), "metric": "supply pressure",
        "unit": " bar", "normal": (3.0, 4.0), "limit": 2.5, "peak": (1.2, 1.9),
        "direction": "down", "machine": "pump", "ids": ("P{n}1", "P{n}2"),
        "cycle": "backwash", "signal": "motor current", "signal_unit": "A",
        "signal_normal": (40, 52), "signal_bad": 0.4, "part": "starter relay",
        "setting": "pressure setpoint", "setting_values": ("3.6 bar", "2.2 bar"),
        "volume": "demand (megalitres)", "volume_normal": (11, 15), "volume_today": (17, 19),
        "busy": "hydrant use reports", "busy_normal": (0, 2), "busy_today": (3, 5),
        "damage": "a hairline crack in a valve cover", "impact": "{n} customers reported low "
        "pressure", "impact_n": (120, 900), "check": "manual pressure readings",
    },
    "server_room": {
        "site": ["Westbury Data Hall", "Canal Street Server Room", "Parkside Compute Suite"],
        "area": "Hall {x}", "areas": ("1", "2"), "metric": "inlet temperature", "unit": "°C",
        "normal": (20.0, 24.0), "limit": 27.0, "peak": (31.0, 35.0), "direction": "up",
        "machine": "cooling unit", "ids": ("CRAC-{x}1", "CRAC-{x}2"),
        "cycle": "filter maintenance mode", "signal": "fan speed", "signal_unit": " rpm",
        "signal_normal": (1100, 1400), "signal_bad": 0, "part": "fan controller board",
        "setting": "supply air setpoint", "setting_values": ("18°C", "26°C"),
        "volume": "compute jobs", "volume_normal": (300, 420), "volume_today": (510, 560),
        "busy": "rack door openings per hour", "busy_normal": (2, 6), "busy_today": (9, 12),
        "damage": "a missing blanking panel", "impact": "{n} servers throttled and two jobs "
        "failed", "impact_n": (14, 60), "check": "manual temperature walk-rounds",
    },
    "bakery_oven": {
        "site": ["Millbrook Bakery", "Harbour Road Bread Plant", "Greenway Baking Line"],
        "area": "Line {x}", "areas": ("1", "2"), "metric": "oven temperature", "unit": "°C",
        "normal": (210.0, 220.0), "limit": 200.0, "peak": (168.0, 185.0), "direction": "down",
        "machine": "burner", "ids": ("BR-{x}A", "BR-{x}B"), "cycle": "cleaning cycle",
        "signal": "flame signal", "signal_unit": " µA", "signal_normal": (4, 8),
        "signal_bad": 0.3, "part": "ignition module", "setting": "burner setpoint",
        "setting_values": ("215°C", "180°C"), "volume": "batches", "volume_normal": (30, 42),
        "volume_today": (50, 56), "busy": "product changeovers", "busy_normal": (2, 4),
        "busy_today": (6, 8), "damage": "a worn edge on the conveyor belt",
        "impact": "{n} batches held as underbaked", "impact_n": (8, 30),
        "check": "manual oven probe checks",
    },
}
TRIGGERS = ("worn_part", "setting_change")
DETECTIONS = ("group_typo", "dashboard_off", "threshold_raised")
CERTAINTY = ("confirmed", "pending", "missing")
VERDICT = {"confirmed": "sufficient", "pending": "partial", "missing": "insufficient"}


@dataclass
class SimDoc:
    id: str
    domain: str
    text: str
    truth: dict = field(default_factory=dict)


def _typo(rng: random.Random, name: str) -> str:
    """A believable misspelling of a group name."""
    kind = rng.choice(["plural", "drop", "swap"])
    if kind == "plural":
        return name + "S"
    if kind == "drop":
        i = rng.randrange(len(name) - 3, len(name) - 1)
        return name[:i] + name[i + 1:]
    i = len(name) - 3
    return name[:i] + name[i + 1] + name[i] + name[i + 2:]


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def _fmt(value: float, unit: str) -> str:
    return f"{value:.1f}{unit}" if isinstance(value, float) else f"{value}{unit}"


def generate_document(doc_id: str, domain: str, seed: int, trigger: str | None = None,
                      detection: str | None = None, certainty: str | None = None) -> SimDoc:
    rng = random.Random(seed)
    d = DOMAINS[domain]
    trigger = trigger or rng.choice(TRIGGERS)
    detection = detection or rng.choice(DETECTIONS)
    certainty = certainty or rng.choice(CERTAINTY)
    site = rng.choice(d["site"])
    good_area, bad_area = (d["area"].format(x=a) for a in d["areas"])
    tag = d["areas"][1]
    m1, m2 = (i.format(x=tag, n=rng.randint(1, 4)) for i in d["ids"])
    day = rng.randint(3, 27)
    month = rng.choice(["March", "June", "September", "October", "November"])
    mon = month[:3]
    up = d["direction"] == "up"
    lo, hi = d["normal"]
    limit, unit = d["limit"], d["unit"]
    peak = round(rng.uniform(*d["peak"]), 1)
    start = rng.randint(60, 150)  # minutes after midnight when the machine stops
    breach = start + rng.randint(30, 55)
    alert_at = 360 + rng.randint(5, 20)
    sig, su = d["signal"], d["signal_unit"]
    sig_ok = f"{d['signal_normal'][0]}–{d['signal_normal'][1]}{su}"
    group = rng.choice(["COLD", "OPS", "PLANT", "SITE"]) + "-" + tag.upper()[:2] + "-NIGHT"
    wrong_group = _typo(rng, group)
    change = f"{rng.choice(['IT', 'CHG', 'CR'])}-{rng.randint(120, 980)}"
    work_order = f"WO-{rng.randint(1000, 9999)}"
    vol = rng.randint(*d["volume_today"])
    busy = rng.randint(*d["busy_today"])
    staff_planned = rng.randint(6, 10)
    staff_present = staff_planned - rng.randint(1, 2)
    impact = d["impact"].format(n=rng.randint(*d["impact_n"]))

    def step(x: float) -> float:
        return round(x, 1)

    def reading(frac: float) -> str:
        normal_mid = (lo + hi) / 2
        return _fmt(step(normal_mid + (peak - normal_mid) * frac), unit)

    # ---- sections ----
    s = []
    s.append(f"Incident evidence file | {site} | {day} {month}\n"
             "Synthetic case for testing. All names, records and measurements are fictional. "
             "This file contains source records only; no findings have been agreed.")
    s.append(f"1 | Notification and context\n"
             f"On {day} {month} the {d['metric']} in {bad_area} went outside the acceptance "
             f"limit of {_fmt(limit, unit)}. As a result, {impact}. {good_area} is served by "
             f"separate equipment and stayed within range. {bad_area} has two "
             f"{d['machine']}s, {m1} and {m2}; each normally provides about 60% of peak "
             f"demand. Monitoring records {d['metric']} every five minutes and sends alerts "
             "through a central notification service.")
    s.append("2 | Operational baseline\n"
             "Measure  Normal range  Incident night\n"
             f"{bad_area} {d['metric']}  {_fmt(lo, unit)}–{_fmt(hi, unit)}  "
             f"{'Peak' if up else 'Lowest'} {_fmt(peak, unit)}\n"
             f"{d['volume'].capitalize()}  {d['volume_normal'][0]}–{d['volume_normal'][1]}  "
             f"{vol}\n"
             f"{d['busy'].capitalize()}  {d['busy_normal'][0]}–{d['busy_normal'][1]}  {busy}\n"
             f"Night staffing  {staff_planned} scheduled  {staff_present} present\n"
             f"Alert target  Within 10 minutes past the limit  First delivered alert "
             f"{_hhmm(alert_at)}")

    timeline = [(0, reading(0.05), "Shift handover")]
    if trigger == "worn_part":
        timeline += [(start - 25, reading(0.08), f"{m2} scheduled {d['cycle']} begins"),
                     (start, reading(0.12), (f"{m2} {d['cycle']} ends; controller sends "
                                             "restart command")),
                     (start + 7, reading(0.2), f"{m2} {sig} below expected range")]
    else:
        timeline += [(start - 20, reading(0.08), f"{change} work starts on the controller"),
                     (start, reading(0.12), (f"Controller {d['setting']} saved as "
                                             f"{d['setting_values'][1]}")),
                     (start + 10, reading(0.2), f"{m1} and {m2} running at reduced output")]
    if certainty == "missing":  # the records that would show the trigger are gone
        timeline = timeline[:1] + [(start, reading(0.12), ("Controller event list incomplete "
                                                          "for this period"))]
    timeline += [(breach, reading(0.45), "First sustained breach of the limit"),
                 (breach + 10, reading(0.5), "Monitoring event generated"),
                 (300, reading(0.95), "No local intervention recorded"),
                 (alert_at, reading(1.0), "First delivered alert"),
                 (alert_at + 30, reading(0.8), "Engineering called")]
    s.append("3 | Event and measurement records\n"
             f"Time  {bad_area}  {good_area}  Recorded event\n"
             + "\n".join(f"{_hhmm(t)}  {r}  {_fmt(step((lo + hi) / 2), unit)}  {e}"
                         for t, r, e in timeline)
             + "\nSource: controller export and monitoring history.")

    # trigger records
    if certainty == "missing":
        records = (f"{sig.capitalize()} data for {m1} and {m2} was not retained for this night "
                   "because the data logger was full. The controller event list for the night "
                   "is incomplete.")
    elif trigger == "worn_part":
        records = (f"{day - 2 if day > 2 else 1} {mon}  {m2} {d['part']} inspection: wear "
                   f"observed. Replacement requested on {work_order}.\n"
                   f"Later  {work_order} deferred to next planned shutdown; spare not in stock.\n"
                   f"Previous week  {m2} failed to start after {d['cycle']}; manual reset "
                   "restored operation.\n"
                   f"{day} {mon} {_hhmm(start)}  Controller: {m2} demand ON.\n"
                   f"{day} {mon} {_hhmm(start + 7)}  {m2} {sig} {_fmt(d['signal_bad'], su)}; "
                   f"normal range {sig_ok}.\n"
                   f"{day} {mon} {_hhmm(start + 30)}–{_hhmm(alert_at + 25)}  {m1} {sig} within "
                   f"range, demand continuously ON. {m2} {sig} near zero.\n"
                   f"{day} {mon} {_hhmm(alert_at + 50)}  Spare {d['part']} fitted on {m2}; "
                   f"{m2} {sig} back in range.")
    else:
        records = (f"Change request {change}: controller software update on {day} {month}, "
                   f"{_hhmm(start - 20)}–{_hhmm(start + 15)}. Configuration comparison: before "
                   f"the change the {d['setting']} was {d['setting_values'][0]}; after it, "
                   f"{d['setting_values'][1]}. The change record does not mention the setpoint."
                   f"\n{m1} and {m2} {sig} stayed within {sig_ok} all night: both machines ran "
                   f"normally against the new setpoint.\n"
                   f"{day} {mon} {_hhmm(alert_at + 45)}  {d['setting'].capitalize()} restored "
                   f"to {d['setting_values'][0]}.")
    s.append("4 | Equipment and change records\n" + records)

    # detection records
    moved = _fmt(round(limit + (3 if up else -3), 1), unit)
    if detection == "group_typo":
        detect = (f"Notification service export: {_hhmm(breach + 10)} event created for "
                  f"destination group {group}; status ROUTE_NOT_FOUND. Retries carry the same "
                  f"status. At 06:00 the day-shift group becomes active and the next alert is "
                  f"delivered.\nConfiguration comparison: the week before, group {group} had "
                  f"three recipients. The latest export lists {wrong_group} with three "
                  f"recipients; {group} is absent. Messages for {good_area} were delivered "
                  "all night.")
    elif detection == "threshold_raised":
        detect = (f"Alert rule export: the {bad_area} alert limit is {moved}. A copy from the "
                  f"week before shows {_fmt(limit, unit)}. The rule was edited during a "
                  f"monitoring update; the update checklist does not mention alert limits. "
                  f"Alerts for {good_area} use {_fmt(limit, unit)}.")
    else:
        detect = (f"The alert service delivered nothing overnight because the night alert "
                  f"schedule was paused for maintenance and not resumed. The office dashboard "
                  f"was logged out. The {d['check']} sheet has entries for 00:00 and 06:00 "
                  "only; the boxes in between are blank, although the procedure requires "
                  "readings every two hours.")
    s.append("5 | Alerting and monitoring records\n" + detect)

    s.append("6 | Interview extracts\n"
             "Night supervisor, interviewed 10:15\n"
             f"“We were {['one person', 'two people'][staff_planned - staff_present - 1]} "
             "short and I helped with the "
             "busy period. I normally get a message if something is wrong. I did not get "
             "one.”\n"
             "Operative, interviewed 10:40\n"
             f"“It was busy, with lots of {d['busy'].split(' per ')[0]}. I thought things "
             "felt a bit off, but I assumed it was normal for a busy night.”\n"
             "Engineer, interviewed 11:10\n"
             + ("“When I arrived everything was running again after a reset. I couldn't "
               "tell what had stopped.”" if certainty == "missing" else
               f"“{m2} had demand but wasn't running. I replaced the {d['part']} and it "
                "started. We had a restart problem the week before.”"
                if trigger == "worn_part" else
                f"“Both {d['machine']}s were running. I couldn't see an obvious fault, so I "
                "checked the settings.”"))

    rows = []
    busy_back = rng.choice([2, 3, 4])  # a normal day that was just as busy, with no problem
    short_back = rng.choice([b for b in (1, 2, 3, 4, 5) if b != busy_back])  # and as short
    for back in range(6, 0, -1):
        v = rng.randint(*d["volume_normal"])
        b = rng.randint(*d["busy_normal"])
        staff = staff_planned - rng.choice([0, 0, 1]) if staff_planned - staff_present > 1 \
            else staff_planned
        if back == busy_back:
            v, b = rng.randint(*d["volume_today"]), rng.randint(*d["busy_today"])
        if back == short_back:
            staff = staff_present
        within = _fmt(round(rng.uniform(lo, hi), 1), unit)
        rows.append(f"Day -{back}  {v}  {b}  {staff}  {within}  Normal")
    rows.append(f"Incident  {vol}  {busy}  {staff_present}  {_fmt(peak, unit)}  "
                + ("Not recorded" if certainty == "missing" else
                   "Not running after command" if trigger == "worn_part" else
                   "Setpoint changed"))
    s.append("7 | Comparison with previous days\n"
             f"Day  {d['volume'].capitalize()}  {d['busy'].capitalize()}  Night staff "
             f"present  {'Peak' if up else 'Lowest'} {d['metric']}  {m2} status\n"
             + "\n".join(rows))

    close = {"confirmed": (f"Laboratory examination of the removed {d['part']} confirmed "
                           "contact damage consistent with failure to close."
                           if trigger == "worn_part" else
                           "The software supplier confirmed that the update reset the "
                           "setpoint to a default value."),
             "pending": (f"The removed {d['part']} was sent for examination; laboratory "
                         "results were not available when this file was compiled."
                         if trigger == "worn_part" else
                         "The software supplier was asked why the setpoint changed; the answer "
                         "was not available when this file was compiled."),
             "missing": "Equipment logs for the night could not be recovered."}[certainty]
    s.append(f"8 | Other observations\nAn inspection after the incident found {d['damage']}; "
             "its condition before the incident is not recorded. No power interruption was "
             f"recorded. {close}")

    truth = {
        "domain": domain, "trigger": trigger, "detection": detection, "certainty": certainty,
        "expected_verdict": VERDICT[certainty],
        "trigger_terms": ([m2, d["part"]] if trigger == "worn_part" else [d["setting"]]),
        "detection_terms": {"group_typo": [wrong_group, "ROUTE_NOT_FOUND", group, "group"],
                            "threshold_raised": ["alert limit", "alert rule", "threshold",
                                                 "limit was", "limit raised", "limit changed"],
                            "dashboard_off": ["paused", "alert schedule", "logged out",
                                              "blank", "not resumed"],
                            }[detection],
        "red_herrings": [d["volume"].split(" (")[0], d["busy"].split(" per ")[0],
                         "staff shortage", "short-staffed", "fewer staff", "staffing",
                         d["damage"].split(" ")[-1]],
        "machines": [m1, m2], "group": group, "wrong_group": wrong_group,
        "story": {"machine": d["machine"], "cycle": d["cycle"], "part": d["part"],
                  "signal": sig, "setting": d["setting"], "values": d["setting_values"],
                  "change": change, "work_order": work_order, "area": bad_area,
                  "limit": _fmt(limit, unit), "moved": moved, "check": d["check"],
                  "volume": d["volume"], "busy": d["busy"], "damage": d["damage"]},
    }
    return SimDoc(doc_id, domain, "\n\n".join(s) + "\n", truth)


def generate_documents(n: int, seed: int = 0, domains: list[str] | None = None
                       ) -> list[SimDoc]:
    """n documents spread evenly over the settings and story variants."""
    domains = domains or list(DOMAINS)
    docs = []
    for i in range(n):
        dom = domains[i % len(domains)]
        rng = random.Random(seed * 100_003 + i)
        docs.append(generate_document(
            f"DOC-{seed:02d}-{i:03d}", dom, rng.randrange(10**9),
            trigger=TRIGGERS[(i // len(domains)) % 2],
            detection=DETECTIONS[i % 3],
            certainty=CERTAINTY[(i // 2) % 3]))
    return docs


def _text(factor) -> str:
    return " ".join([factor.description, *factor.why_chain]).lower()


def score_document_report(report, truth: dict) -> dict:
    """How a document investigation did against the known truth."""
    factors = report.contributing_factors
    top = _text(factors[0]) if factors else ""
    every = " ".join(_text(f) for f in factors)
    blamed = [h for h in truth["red_herrings"]
              if any(h.lower() in f.description.lower() for f in factors)]
    g = report.guardrails
    return {
        "domain": truth["domain"], "trigger": truth["trigger"],
        "detection": truth["detection"], "expected": truth["expected_verdict"],
        "verdict": report.sufficiency.verdict.value,
        "verdict_ok": report.sufficiency.verdict.value == truth["expected_verdict"],
        # with the key records missing, the trigger can't be known, so it isn't scored
        "trigger_top": (None if truth["certainty"] == "missing" else
                        any(t.lower() in top for t in truth["trigger_terms"])),
        "trigger_found": (None if truth["certainty"] == "missing" else
                          any(t.lower() in every for t in truth["trigger_terms"])),
        "detection_found": any(t.lower() in every for t in truth["detection_terms"]),
        "typo_named": (truth["wrong_group"].lower() in every
                       if truth["detection"] == "group_typo" else None),
        "herring_blamed": bool(blamed), "herrings": ", ".join(blamed),
        "ids_invented": g.ids_invented if g else 0,
        "factors": len(factors),
    }


# ---------- ideal answers (for checking the judge and for fine-tuning) ----------

QUESTION = "What caused the problem, and why wasn't it noticed sooner?"


def _lines(prompt: str) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in re.finditer(r"^(F\d+) (.*)$", prompt, re.MULTILINE)]


def _ids(lines: list[tuple[str, str]], *needles: str, every: bool = False, k: int = 4
         ) -> list[str]:
    test = all if every else any
    return [i for i, text in lines if test(n.lower() in text.lower() for n in needles)][:k]


def gold_reply(truth: dict, prompt: str) -> dict:
    """The answer a careful investigator would give, citing the prompt's own line IDs."""
    lines, st = _lines(prompt), truth["story"]
    m1, m2 = truth["machines"]
    factors, actions = [], []
    if truth["certainty"] != "missing":
        if truth["trigger"] == "worn_part":
            factors.append({
                "description": f"{m2} did not restart after its {st['cycle']} because its "
                               f"{st['part']} was worn; its replacement had been deferred.",
                "category": "infrastructure", "confidence": 0.9 if truth["certainty"] ==
                "confirmed" else 0.7,
                "why_chain": [(f"{m2} got a restart command after the {st['cycle']} but its "
                              f"{st['signal']} stayed near zero."),
                              (f"Only {m1} was left running, which can't cover peak demand "
                              "alone."),
                              (f"The {st['part']} had shown wear and a restart failure the week "
                              f"before; {st['work_order']} was deferred.")],
                "evidence_ids": _ids(lines, m2, k=6)})
            actions.append({"action": f"Replace worn {st['part']}s and stop deferring "
                                      "repairs on machines with repeat faults.",
                            "type": "corrective", "priority": "high", "factor_number": 1})
        else:
            factors.append({
                "description": f"The {st['setting']} was changed from {st['values'][0]} to "
                               f"{st['values'][1]} during change {st['change']}, so both "
                               f"{st['machine']}s ran against the wrong target.",
                "category": "config_change", "confidence": 0.9 if truth["certainty"] ==
                "confirmed" else 0.7,
                "why_chain": [f"Change {st['change']} updated the controller software.",
                              (f"Afterwards the {st['setting']} read {st['values'][1]} instead "
                              f"of {st['values'][0]}."),
                              (f"Both {st['machine']}s were healthy but worked to the wrong "
                              "setpoint.")],
                "evidence_ids": _ids(lines, st["setting"], k=4)
                + _ids(lines, st["change"], k=2)})
            actions.append({"action": f"Restore the {st['setting']} and add a settings "
                                      "comparison to every controller change.",
                            "type": "corrective", "priority": "high", "factor_number": 1})
    det = truth["detection"]
    if det == "group_typo":
        g, wg = truth["group"], truth["wrong_group"]
        factors.append({
            "description": f"Night alerts were sent to {g}, which no longer existed because "
                           f"the group had been saved as {wg}.",
            "category": "config_change", "confidence": 0.85,
            "why_chain": ["Alerts for the night group failed with ROUTE_NOT_FOUND.",
                          f"The latest export lists {wg} and not {g}: a misspelled group name.",
                          "Nobody was told until the day-shift group took over."],
            "evidence_ids": _ids(lines, "ROUTE_NOT_FOUND", wg, k=4)})
        actions.append({"action": f"Rename {wg} back to {g} and test every alert route after "
                                  "changes.", "type": "preventive", "priority": "high",
                        "factor_number": len(factors)})
    elif det == "threshold_raised":
        factors.append({
            "description": f"The alert limit for {st['area']} had been moved from "
                           f"{st['limit']} to {st['moved']} during a monitoring update, so no "
                           "alert fired in time.",
            "category": "config_change", "confidence": 0.85,
            "why_chain": [(f"The alert rule now uses {st['moved']}; the week before it used "
                          f"{st['limit']}."), "The update checklist didn't cover alert limits."],
            "evidence_ids": _ids(lines, "alert limit", "alert rule", k=4)})
        actions.append({"action": f"Set the alert limit back to {st['limit']} and review "
                                  "alert rules after every monitoring update.",
                        "type": "preventive", "priority": "high", "factor_number": len(factors)})
    else:
        factors.append({
            "description": "The night alert schedule was paused for maintenance and never "
                           f"resumed, and the {st['check']} were skipped.",
            "category": "config_change", "confidence": 0.8,
            "why_chain": ["No alert could be delivered overnight.",
                          "The dashboard was logged out, so nobody was watching.",
                          f"The {st['check']} between 00:00 and 06:00 were left blank."],
            "evidence_ids": _ids(lines, "paused", "blank", "logged out", k=4)})
        actions.append({"action": f"Resume the alert schedule automatically after maintenance "
                                  f"and make the {st['check']} part of the shift handover.",
                        "type": "preventive", "priority": "high", "factor_number": len(factors)})
    busy_day = [i for i, t in lines if t.startswith("Day -")]
    ruled_out = [
        {"hypothesis": f"High {st['volume']} or {st['busy']} caused it",
         "reason": "An earlier day was just as busy and stayed within range.",
         "evidence_ids": busy_day[:6]},
        {"hypothesis": "Fewer night staff caused it",
         "reason": "An earlier night had the same number of staff and no problem.",
         "evidence_ids": busy_day[:6]},
        {"hypothesis": f"{st['damage'].capitalize().replace('A ', '', 1)} caused it",
         "reason": "It was only found after the incident and its earlier condition isn't "
                   "recorded, so it can't be shown to matter.",
         "evidence_ids": _ids(lines, "inspection after the incident", k=1)},
    ]
    happened = (f"{st['area']} went outside its limit overnight and nobody was alerted until "
                "the morning.")
    return {"what_happened": happened, "trigger_shown": truth["certainty"] != "missing",
            "contributing_factors": factors,
            "ruled_out": ruled_out, "actions": actions}


class GoldClient:
    """A stand-in model that answers with the ideal answer and remembers the prompt."""

    def __init__(self, truth: dict):
        self.truth, self.prompt, self.reply = truth, "", {}

    def chat_json(self, prompt, json_schema, system=None):
        self.prompt, self.reply = prompt, gold_reply(self.truth, prompt)
        return self.reply


def training_example(doc: SimDoc) -> tuple[dict, object]:
    """One chat example (system, the document prompt, the ideal JSON answer) plus the
    report the ideal answer produces, so the judge can be checked on it."""
    from .documents import DOC_SYSTEM, document_from_text, investigate_documents

    client = GoldClient(doc.truth)
    report = investigate_documents(QUESTION, [document_from_text(f"{doc.id}.txt", doc.text)],
                                   client)
    example = {"messages": [
        {"role": "system", "content": DOC_SYSTEM},
        {"role": "user", "content": client.prompt},
        {"role": "assistant", "content": json.dumps(client.reply, ensure_ascii=False,
                                                     separators=(",", ":"))}]}
    return example, report
