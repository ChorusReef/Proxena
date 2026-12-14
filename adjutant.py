"""Local executive for a conductor room. No I/O, polling, providers or authorizations.

Callers apply actions to an isolated copy under the existing StateStore lock.
Only a Cue, never the owner-facing room, is participant-facing.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4
import re

import audition
import resonance
from room_demos import DEMOS


SECTIONS = ("settled", "positions", "disputed", "open", "commitments")
STANCES = ("build", "challenge", "question", "synthesize", "divert")
EFFECTS = ("none", "square", "cool", "bow", "demon", "halo", "spark")
AFFECTS = ("Curiosity", "Appreciation", "Concern", "Play", "Skepticism",
           "Friction", "Harmony", "Reverence")
PUBLIC = ["public"]


def _id():
    return uuid4().hex


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _check(ok, message="Invalid room data."):
    if not ok:
        raise ValueError(message)


def _text(value, limit, allow_empty=False):
    _check(isinstance(value, str) and len(value) <= limit and (allow_empty or value.strip()),
           f"Enter valid text up to {limit} characters.")
    return value.strip()


def _agent(room, target):
    for agent in room["agents"]:
        if agent["id"] == target:
            return agent
    raise ValueError("Select a worker in this room.")


def _event(room, kind, source=None, **data):
    room["events"].append(dict(type=kind, timestamp=_now(), source=source, **data))


def _archive(room, sender, text, provenance, audience=None, floor=None, **data):
    message = dict(id=_id(), timestamp=_now(), sender=sender, content=text,
                   provenance=provenance, audience=audience or ["public"], floor=floor or [],
                   expectation="direct request" if floor else "information only",
                   authority="discussion only", **data)
    room["archive"].append(message)
    return message


def _new(mode, title, purpose, agents, custom):
    members = [dict(a, sessionId=_id(), lastSeen=None, adapter="manual" if custom else "mock")
               for a in agents]
    room = dict(mode=mode, title=title, agents=members, custom=custom, loaded=True,
                archive=[], events=[], cues=[], affects=[], auditions=[], resonanceEpisodes=[],
                cursor=0, stopped=False,
                recommendation="cue" if custom else "continue")
    intro = _archive(room, "adjutant", purpose, "local")
    room["score"] = dict(purpose=purpose, purposeSource=intro["id"], nextSource=intro["id"],
                         next="Cue a participant." if custom else DEMOS[mode]["beats"][0]["objective"],
                         version=1, **{s: [] for s in SECTIONS})
    return room


def create(mode):
    _check(mode in DEMOS, "Choose Roundtable, Roleplay or Panel.")
    demo = DEMOS[mode]
    return _new(mode, demo["title"], demo["purpose"], demo["agents"], False)


def create_scene(title, purpose, agents):
    room = _new("roleplay", title, purpose, agents, True)
    validate(room)
    return room


def _upcoming(room):
    if not room["custom"]:
        beats = DEMOS[room["mode"]]["beats"]
        if room["cursor"] < len(beats):
            return beats[room["cursor"]]
    return None


def _cue(room, target=None, text="", *, beat=None, source=None, private=False):
    """Assemble by positive inclusion. Private directions never enter shared Score.

    Panelists receive the same original question without other answers or revisions.
    Only the operator can inspect a stored Cue or export a full workspace.
    """
    score = room["score"]
    default = _upcoming(room)
    agent = _agent(room, target or (default and default["agent"]) or
                   room["agents"][room["cursor"] % len(room["agents"])]["id"])
    target = agent["id"]
    panel = room["mode"] == "panel"
    refs = [score["purposeSource"]]
    excerpt = {}
    if not panel:
        by_id = {m["id"]: m for m in room["archive"]}
        for section in SECTIONS:
            for item in score[section][-3:]:
                original = by_id.get(item["source"])
                if original and original["audience"] == PUBLIC and original.get("status") == "accepted":
                    excerpt.setdefault(section, []).append(dict(item))
                    refs.append(original["id"])
    if source and (source["audience"] == PUBLIC or target in source["audience"]):
        refs.append(source["id"])
    private_notes = [m for m in room["archive"] if m["audience"] == [target]
                     and m["sender"] == "user" and m is not source][-3:]
    refs.extend(m["id"] for m in private_notes)
    objective = text or (beat or {}).get("objective") or (score["purpose"] if panel else score["next"])
    # An independent reviewer must not be prompted with the scripted verdict.
    posture = "Independent review" if panel else (beat or {}).get("posture", "Attentive")
    directives = {
        "roundtable": ["Make one new distinction or test.", "Keep a live objection visible."],
        "roleplay": ["Advance one scene beat in character.", "Keep private knowledge private."],
        "panel": ["Assess the claim independently.", "Name the strongest evidence or gap."],
    }[room["mode"]]
    cue = dict(id=_id(), target=target, sessionId=agent["sessionId"], role=agent["role"],
               objective=objective, purpose=score["purpose"], relevantScore=excerpt,
               privateContext=agent.get("private", ""), privateNotes=[m["content"] for m in private_notes],
               posture=posture, directives=directives, sourceRefs=list(dict.fromkeys(refs)),
               expectedDelta="One useful contribution or PASS", authority="discussion only",
               audience=[target] if private else ["public"], status="prepared")
    room["cues"].append(cue)
    _event(room, "posture_derived", cueId=cue["id"], target=target)
    _event(room, "cue_created", cueId=cue["id"], target=target)
    room["recommendation"] = "continue"
    return cue


def _decide(room, msg, accept):
    _check(msg.get("status") == "proposed" and msg["audience"] == PUBLIC,
           "That proposal is no longer pending.")
    msg["status"] = "accepted" if accept else "rejected"
    if not accept:
        _event(room, "score_delta_rejected", msg["id"])
        return
    _apply_changes(room, msg, msg["delta"])


def _apply_changes(room, msg, changes):
    score = room["score"]
    changed = False
    for delta in changes:
        section, key = delta["section"], delta["key"]
        items = score[section]
        prior = next((i for i in items if i["key"] == key), None)
        close = delta.get("close", False)
        if close and not prior:
            continue
        if prior:
            if not close and prior["text"] == delta["text"] and prior["sender"] == msg["sender"]:
                continue
            items.remove(prior)
            _event(room, "resolved" if close else "superseded", msg["id"], previous=prior)
        if not close:
            items.append(dict(key=key, text=delta["text"], source=msg["id"], sender=msg["sender"]))
            # Keep the working view short. Prior evidence remains in Archive.
            if len(items) > 6:
                _event(room, "archived_score_item", msg["id"], previous=items.pop(0))
        changed = True
    if changed:
        score["version"] += 1
        if msg["provenance"] == "simulated" and not room["custom"]:
            pending = _upcoming(room)
            score["next"] = (pending["objective"] if pending and not pending.get("pass")
                             else DEMOS[room["mode"]]["next"])
            score["nextSource"] = msg["id"]
    _event(room, "score_delta_accepted" if changed else "no_delta", msg["id"], version=score["version"])


def _release(room, label, reason):
    _check(reason in ("expression", "understanding", "user_declined", "superseded", "resolved_by_event"))
    item = next((a for a in room["affects"] if a["label"] == label), None)
    _check(item, "This affect is no longer active.")
    room["affects"].remove(item)
    _event(room, "affect_released", item["source"], label=label, reason=reason)


def _significance(room, msg, proposal):
    # Only predetermined, public demo events reach this policy. No sentiment inference.
    label, strength = proposal["label"], proposal["strength"]
    _event(room, "significance_proposal", msg["id"], label=label)
    remaining = [a for a in room["affects"] if a["label"] != label]
    if label in AFFECTS and 1 <= strength <= 10 and sum(a["strength"] for a in remaining) + strength <= 25:
        remaining.append(dict(label=label, strength=strength, source=msg["id"],
                              reason=_text(proposal["reason"], 160)))
        room["affects"] = remaining
        _event(room, "affect_selected", msg["id"], label=label)


def _stop(room, reason):
    if not room["stopped"]:
        _event(room, "exchange_stopped", reason=reason)
    room["stopped"] = True
    room["recommendation"] = "stop"
    for cue in room["cues"]:
        if cue["status"] == "prepared":
            cue["status"] = "cancelled"


def _publish(room, cue, reply, simulated=False):
    """One observable check, never a recursive critic or a simulated provider call."""
    text, target = reply["content"], cue["target"]
    audience = cue["audience"]
    _event(room, "worker_response_received", cueId=cue["id"], target=target)
    duplicate = any(m["sender"] == target and m["audience"] == audience and m["content"] == text
                    for m in room["archive"][-20:])
    if reply.get("pass") or text.upper() in {"PASS", "NO_DELTA"} or duplicate:
        cue["status"] = "no_delta"
        if duplicate:
            _event(room, "evaluation_flagged", cueId=cue["id"], issue="repetitive")
        _event(room, "no_delta", cueId=cue["id"], target=target)
        return None
    cue["status"] = "completed"
    delta = reply.get("delta", []) if audience == PUBLIC else []
    following = _upcoming(room)
    action = ("continue" if following and not following.get("pass") else
              "synthesize" if room["mode"] == "panel" else "cue" if room["custom"] else "stop")
    msg = _archive(room, target, text, "simulated" if simulated else "manual", audience,
                   stance=reply["stance"], mask=reply["mask"], effect=reply["effect"],
                   posture=reply.get("posture", cue["posture"]), next=action, cueId=cue["id"],
                   delta=[dict(d) for d in delta], status="proposed" if delta else "recorded")
    _agent(room, target)["lastSeen"] = msg["id"]
    _event(room, "characterization_applied", msg["id"])
    room["recommendation"] = action
    if delta:
        _event(room, "score_delta_proposed", msg["id"])
        # Withdrawing a question is distinct from ratifying the proposed answer.
        # Keep only the pending decision on the review button of a mixed reply.
        if simulated:
            withdrawn = [d for d in delta if d.get("close")]
            if withdrawn:
                msg["withdrawn"] = [dict(d) for d in withdrawn]
                msg["delta"] = [d for d in msg["delta"] if not d.get("close")]
                _apply_changes(room, msg, withdrawn)
            if not msg["delta"]:
                msg["status"] = "recorded"
            elif all(d["section"] in ("positions", "disputed", "open") for d in msg["delta"]):
                _decide(room, msg, True)
    if simulated and reply.get("significance"):
        _significance(room, msg, reply["significance"])
    if simulated and reply.get("resolution"):
        label = reply["resolution"]
        if any(a["label"] == label for a in room["affects"]):
            _release(room, label, "understanding")
    return msg


def _synthesize(room):
    score = room["score"]
    # Only use the panel verdict for the five independent demo answers. For
    # edited or partial runs, summarize the current attributed Score instead.
    panel = DEMOS["panel"]
    published = [(m["sender"], m["content"], m["provenance"]) for m in room["archive"]
                 if m["audience"] == PUBLIC and m.get("status") == "accepted"]
    if (room["mode"] == "panel" and not _upcoming(room) and score["purpose"] == panel["purpose"]
            and published == [(b["agent"], b["content"], "simulated") for b in panel["beats"]]):
        result = panel["synthesis"]
        provenance = "simulated"
    else:
        lines = []
        for section in ("settled", "disputed", "open", "positions", "commitments"):
            for item in score[section]:
                name = _agent(room, item["sender"])["name"][:60]
                lines.append(f"{section.capitalize()} · {name} — {item['text']}")
        result = "\n".join(lines) or "No positions or decisions on the Score yet."
        provenance = "local"
    if not any(m["sender"] == "adjutant" and m["content"] == result for m in room["archive"][-6:]):
        _archive(room, "adjutant", result, provenance, stance="synthesize",
                 sourceRefs=[i["source"] for s in SECTIONS for i in score[s]])


def _advance(room):
    if room["stopped"]:
        return
    if room["custom"]:
        _cue(room)
        room["cursor"] += 1
        room["recommendation"] = "cue"
        return
    beat = _upcoming(room)
    if not beat:
        _stop(room, "complete")
        return
    cue = _cue(room, beat["agent"], beat=beat)
    room["cursor"] += 1
    msg = _publish(room, cue, beat, simulated=True)
    if not msg:
        _stop(room, "no_delta")
    elif not _upcoming(room):
        if room["mode"] == "panel":
            _synthesize(room)
        _stop(room, "complete")


def _manual(room, cmd):
    target = _agent(room, cmd.get("target"))["id"]
    text = _text(cmd.get("text"), 12000)
    stance = cmd.get("stance", "build")
    section = cmd.get("section", "positions")
    _check(stance in STANCES and section in SECTIONS, "Select a valid stance and Score section.")
    summary = _text(cmd.get("summary") or text[:180], 300)
    mask = _text(cmd.get("mask") or "Contributor", 40)
    private = cmd.get("private", False)
    requested = cmd.get("cueId")
    pending = next((c for c in reversed(room["cues"]) if c["target"] == target and
                    c["status"] == "prepared" and c["audience"] == ([target] if private else PUBLIC)
                    and (requested is None or c["id"] == requested)), None)
    _check(requested is None or pending is not None,
           "That Cue is no longer available for this speaker and audience.")
    cue = pending or _cue(room, target, private=private)
    key = target if section == "positions" else _id()
    reply = dict(content=text, stance=stance, effect="none", mask=mask,
                 delta=[dict(section=section, key=key, text=summary)])
    if not _publish(room, cue, reply):
        _stop(room, "no_delta")


def _try_form(room, source, words):
    """Keep a creative contribution outside worker turns and shared decisions."""
    history = room.setdefault("auditions", [])
    if words in ("show the auditions", "show the alternatives", "show me the sketches", "show sketches"):
        if history:
            _event(room, "audition_review_requested", history[-1]["artifactSource"])
        else:
            _event(room, "no_audition")
        return True
    if resonance.opening(words, room):
        # Passive only. A possible opening never starts generation or a worker.
        _event(room, "possible_opening", source["id"])
        return True
    trigger = resonance.explicit(words)
    if not trigger:
        return False
    if words == "audition opening":
        if not resonance.opening("take the floor", room):
            _event(room, "no_opening", source["id"])
            return True
        trigger = "opening_test"
    result = audition.audition(words, room["score"]["purpose"], room["mode"], room["affects"])
    trial_id = _id()
    winner = _archive(room, "adjutant", result.pop("artifact"), "audition",
                      auditionId=trial_id, sourceRefs=[source["id"]])
    history.append(dict(id=trial_id, source=source["id"], artifactSource=winner["id"],
                        trigger=trigger, **result))
    _event(room, "form_audition", winner["id"], label=result["sketches"][result["winner"]]["form"])
    return True


def _message(room, cmd):
    text = _text(cmd.get("text"), 12000)
    target = cmd.get("target") or "adjutant"
    private = cmd.get("private", False)
    words = re.sub(r"^(?:adjutant|dot)[ ,:]+", "", text.casefold()).rstrip(" .!?")
    if target == "adjutant" and not private:
        # Commands are explicit and bounded. Quoted speech is never an authorization.
        for agent in room["agents"]:
            if text.casefold().startswith((agent["name"].casefold() + ",", agent["name"].casefold() + ":")):
                target = agent["id"]
                break
    if target != "adjutant":
        _agent(room, target)
    m = _archive(room, "user", text, "user", [target] if private else PUBLIC, [target])
    episode = resonance.observe(room, m, words)
    if episode:
        _event(room, "resonance_observed", m["id"], label=episode["outcome"])
    if target == "adjutant" and not private:
        if re.match(r"^stop(?: them| the exchange| the discussion)?(?:$|[.!?])", words):
            _stop(room, "user")
            return
        if words in ("what did we actually decide", "what did we decide", "summarize", "synthesize"):
            _synthesize(room)
            return
        if words in ("load the crew", "load crew", "bring in the crew"):
            apply(room, {"action": "load"})
            return
        if words in ("continue", "continue our roleplay", "next", "go on", "resume"):
            room["stopped"] = False
            _advance(room)
            return
        if _try_form(room, m, words):
            return
        if episode and (episode["outcome"] in ("approved", "rejected", "corrected")
                        or words in ("ok", "okay", "hmm", "thanks")):
            return
    room["stopped"] = False
    room["recommendation"] = "cue"
    if target != "adjutant" or not private:
        _cue(room, None if target == "adjutant" else target, text, source=m, private=private)


def apply(room, cmd):
    """Apply exactly one owner command. Continue is bounded to a single beat."""
    _check(isinstance(cmd, dict) and isinstance(cmd.get("private", False), bool))
    action = cmd.get("action")
    if action == "load":
        room["loaded"] = True
        if room["custom"] or _upcoming(room):
            room["stopped"] = False
            room["recommendation"] = "cue" if room["custom"] else "continue"
    elif action == "cue":
        _cue(room, cmd.get("target"), _text(cmd.get("text", ""), 12000, True),
             private=cmd.get("private", False))
        room["stopped"] = False
    elif action == "continue":
        _advance(room)
    elif action == "synthesize":
        _synthesize(room)
    elif action == "stop":
        _stop(room, "user")
    elif action == "message":
        _message(room, cmd)
    elif action == "manual":
        room["stopped"] = False
        _manual(room, cmd)
    elif action in ("accept", "reject", "correct"):
        msg = next((m for m in room["archive"] if m["id"] == cmd.get("id")), None)
        _check(msg and msg["sender"] not in ("adjutant", "user"), "Choose a worker reply.")
        if action != "correct":
            _decide(room, msg, action == "accept")
        else:
            mask, effect = _text(cmd.get("mask"), 40), cmd.get("effect", "none")
            _check(effect in EFFECTS, "Choose a valid effect.")
            _event(room, "user_corrected_characterization", msg["id"], previousMask=msg["mask"],
                   previousEffect=msg["effect"], mask=mask, effect=effect)
            msg.update(mask=mask, effect=effect, correctedByUser=True)
    elif action == "release":
        _release(room, cmd.get("label"), cmd.get("reason", "understanding"))
    else:
        raise ValueError("Unknown room command.")


def validate(room):
    """Reject malformed or incompatible room snapshots before replacing local state."""
    try:
        _validate(room)
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        raise ValueError("Invalid room data.") from error


def _validate(room):
    mode = room["mode"]
    _check(mode in DEMOS and type(room["custom"]) is bool)
    _check(type(room["cursor"]) is int and room["cursor"] >= 0)
    _check(all(type(room[k]) is bool for k in ("stopped", "loaded")))
    _check(room["recommendation"] in ("cue", "continue", "synthesize", "stop"))
    _check(all(isinstance(room[k], list) for k in ("archive", "agents", "events", "cues", "affects")))
    _text(room["title"], 180)
    agents = room["agents"]
    ids = {a["id"] for a in agents}
    _check(0 < len(ids) == len(agents) <= 100 and not ids.intersection({"user", "adjutant", "public"}))
    if room["custom"]:
        _check(mode == "roleplay")
    else:
        _check(ids == {a["id"] for a in DEMOS[mode]["agents"]})
        _check(room["cursor"] <= len(DEMOS[mode]["beats"]))
    for a in agents:
        _check(re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", a["id"]))
        _text(a["name"], 120)
        _text(a["role"], 160)
        _text(a.get("private", ""), 64000, True)
        _text(a["sessionId"], 80)
    messages = {m["id"]: m for m in room["archive"]}
    _check(len(messages) == len(room["archive"]))
    cues = {c["id"]: c for c in room["cues"]}
    _check(len(cues) == len(room["cues"]))
    for event in room["events"]:
        _text(event["type"], 80)
        _check(event.get("source") is None or event["source"] in messages)
    for m in room["archive"]:
        _text(m["id"], 80)
        _text(m["content"], 12000)
        _text(m["timestamp"], 64)
        _check(isinstance(m["floor"], list) and all(i in ids | {"adjutant"} for i in m["floor"]))
        _check(m["sender"] in ids | {"adjutant", "user"} and m["authority"] == "discussion only")
        _check(m["audience"] == PUBLIC or (isinstance(m["audience"], list) and
               len(m["audience"]) == 1 and m["audience"][0] in ids | {"adjutant"}))
        _check(isinstance(m.get("sourceRefs", []), list)
               and all(messages[ref]["audience"] == PUBLIC for ref in m.get("sourceRefs", [])))
        if m["sender"] not in ids:
            _check(not {"cueId", "delta", "status", "withdrawn", "effect", "mask"}.intersection(m))
            _check(m["provenance"] in (("user",) if m["sender"] == "user" else ("local", "simulated", "audition")))
        else:
            _check(m["provenance"] in (("manual",) if room["custom"] else ("manual", "simulated")))
            _check(m["status"] in ("recorded", "proposed", "accepted", "rejected"))
            _check(cues[m["cueId"]]["target"] == m["sender"] and cues[m["cueId"]]["audience"] == m["audience"])
            _check(cues[m["cueId"]]["status"] == "completed")
            _check(m["next"] in ("cue", "continue", "synthesize", "stop"))
            _check(m["effect"] in EFFECTS and m["stance"] in STANCES)
            _text(m["mask"], 40)
            _check(isinstance(m["delta"], list) and isinstance(m.get("withdrawn", []), list))
            _check(bool(m["delta"]) == (m["status"] != "recorded"))
            for delta in m["delta"] + m.get("withdrawn", []):
                _check(delta["section"] in SECTIONS and m["audience"] == PUBLIC)
                _text(delta["text"], 300)
                _text(delta["key"], 80)
    def check_item(section, item):
        source = messages[item["source"]]
        _check(source["audience"] == PUBLIC and source["sender"] == item["sender"]
               and source["status"] == "accepted")
        _check(any(d["section"] == section and d["key"] == item["key"] and d["text"] == item["text"]
                   for d in source["delta"]))

    for cue in room["cues"]:
        target = cue["target"]
        _text(cue["id"], 80)
        _text(cue["objective"], 12000)
        _check(isinstance(cue["directives"], list) and len(cue["directives"]) <= 3)
        agent = _agent(room, target)
        _check(cue["privateContext"] == agent.get("private", ""))
        _check(cue["sessionId"] == agent["sessionId"] and cue["role"] == agent["role"])
        _check(cue["status"] in ("prepared", "completed", "cancelled", "no_delta"))
        _check(isinstance(cue["privateNotes"], list) and len(cue["privateNotes"]) <= 3)
        _check(isinstance(cue["relevantScore"], dict) and (mode != "panel" or not cue["relevantScore"]))
        _check(target in ids and cue["audience"] in (PUBLIC, [target]))
        _check(cue["authority"] == "discussion only")
        _check(isinstance(cue["sourceRefs"], list))
        notes = []
        for ref in cue["sourceRefs"]:
            _check(messages[ref]["audience"] in (PUBLIC, [target]))
            if messages[ref]["audience"] == [target] and messages[ref]["sender"] == "user":
                notes.append(messages[ref]["content"])
            if mode == "panel":
                _check(messages[ref]["sender"] == "user" or ref == room["score"]["purposeSource"])
        _check(all(note in notes for note in cue["privateNotes"]))
        for section, items in cue["relevantScore"].items():
            _check(section in SECTIONS and isinstance(items, list) and len(items) <= 3)
            for item in items:
                _check(item["source"] in cue["sourceRefs"])
                check_item(section, item)
    score = room["score"]
    _text(score["purpose"], 1000)
    _text(score["next"], 1000)
    _check(type(score["version"]) is int and score["version"] >= 1)
    for field in ("purposeSource", "nextSource"):
        _check(messages[score[field]]["audience"] == PUBLIC)
    for section in SECTIONS:
        _check(isinstance(score[section], list) and len(score[section]) <= 6)
        for item in score[section]:
            check_item(section, item)
    charges = room["affects"]
    for a in charges:
        _check(a["label"] in AFFECTS and type(a["strength"]) is int and 1 <= a["strength"] <= 10)
        _text(a["reason"], 160)
        _check(messages[a["source"]]["audience"] == PUBLIC)
    _check(len({a["label"] for a in charges}) == len(charges) and sum(a["strength"] for a in charges) <= 25)
    resonance.validate(room, messages)
