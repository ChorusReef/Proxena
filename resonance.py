"""Bounded local rehearsal. Outcomes are observations about one turn, never user traits."""
from __future__ import annotations

import re

OUTCOMES = ("engaged", "corrected", "redirected", "approved", "rejected", "ambiguous")
CRITERIA = {"form", "movement", "burden", "novelty", "fit"}
FORM = r"(?:song|poem|analogy|metaphor|dialogue|verse|couplet|one line)"
SHIFT = (r"(?:lighter|lighthearted|warmer|playful|funnier|funny|gentler|gentle|softer|quieter|"
         r"calmer|calming|dramatic|creative|poetic|skeptical|hopeful|wistful|whimsical|lyrical|"
         r"more direct|less formal|less tense|less clinical)")
POLITE = r"^(?:(?:can|could|would|will) you )?(?:please )?"


def explicit(words):
    """Only commands addressed to Adjutant reach here. Quoted examples stay inert."""
    if re.match(r"^audition(?:$|[ ,:])", words):
        return "manual"
    prompt = re.sub(POLITE, "", words)
    # Prefer a miss over turning a programming or editing task into a performance.
    if re.search(r"\b(?:code|function|class|variable|button|screen|interface|ui|font|css|"
                 r"background|colou?r|file|api|server|test suite|parser|database|query|logo|image|"
                 r"commit|pull request|documentation|translate|debug|email|report|resume)\b", prompt):
        return None
    if re.match(r"^(?:make|render|rephrase|recast|rewrite|say|tell|frame|ask|try|give me|take|put)\b"
                r"[^.!?\n]{0,90}\b" + SHIFT + r"(?:$| (?:tone|version|way|take|question|line|style)\b)", prompt):
        return "request"
    if re.match(r"^(?:turn|write|sing|give me|try|compose|make|recast|tell|put|say)\b"
                r"[^.!?\n]{0,65}\b" + FORM + r"(?:$| (?:about|on|for|that|to|of|with|from)\b)", prompt):
        return "request"
    return None


def opening(words, room):
    """Shadow evaluation only. No numerical charge can trigger an interruption."""
    invitation = words in ("take the floor", "surprise me", "take it anywhere",
                           "the floor is yours", "anything on your mind", "your choice")
    return bool(invitation and room["affects"] and not room["stopped"])


def classify(words):
    words = words.replace("’", "'").strip()
    if re.search(r"^(?:actually\b|i meant\b|not quite\b|correction\b|what i meant\b|"
                 r"no[, ]+i meant\b|that's not what i meant\b)", words):
        return "corrected"
    if re.match(r"^(?:back to\b|let's (?:move on|go back|switch)\b|change (?:the )?subject\b|"
                r"new (?:topic|task)\b|anyway\b|instead\b|next task\b|continue our roleplay\b)", words):
        return "redirected"
    if re.search(r"^(?:no\b|stop\b|please stop\b|reject\b|drop it\b|skip it\b|not for me\b|"
                 r"i (?:hate|dislike|don't (?:want|like))\b|don't\b|that didn't work\b)", words):
        return "rejected"
    if re.match(r"^(?:approved?\b|perfect\b|great\b|i (?:really )?(?:love|like) (?:it|this|that)\b|"
                r"love it\b|that works\b|keep it\b|yes[, ]+please\b|well done\b)", words):
        return "approved"
    if re.search(r"\b(?:tell me more|what happens next|another (?:one|verse)|go on|"
                 r"more like that|show (?:the |me the )?(?:auditions|alternatives|sketches)|"
                 r"how does that|why did you|expand on|continue the)\b", words):
        return "engaged"
    return "ambiguous"


def context(room, record):
    return dict(mode=room["mode"], purpose=room["score"]["purpose"], intent=record["intent"],
                anchor=record["anchor"], form=record["sketches"][record["winner"]]["form"])


def observe(room, message, words):
    auditions = room.get("auditions", [])
    episodes = room.setdefault("resonanceEpisodes", [])
    if not auditions or len(episodes) == len(auditions):
        return None
    record = auditions[-1]
    # An aside to another speaker supplies no evidence about the artifact.
    direct = message["audience"] == ["public"] and message["floor"] == ["adjutant"]
    outcome = classify(words) if direct else "ambiguous"
    episode = dict(type="ResonanceEpisode", auditionId=record["id"], outcome=outcome,
                   context=context(room, record), responseSource=message["id"],
                   timestamp=message["timestamp"])
    episodes.append(episode)
    return episode


def validate(room, messages):
    def check(ok):
        if not ok:
            raise ValueError("Invalid audition or resonance history.")

    def short(value, limit):
        return isinstance(value, str) and value.strip() and len(value) <= limit

    auditions, episodes = room.get("auditions", []), room.get("resonanceEpisodes", [])
    check(isinstance(auditions, list) and isinstance(episodes, list))
    check(0 <= len(auditions) - len(episodes) <= 1)
    check(len({a["id"] for a in auditions}) == len(auditions))
    timeline = list(messages)
    indexes = {ref: index for index, ref in enumerate(timeline)}
    user_turns = [ref for ref in timeline if messages[ref]["sender"] == "user"]
    following = dict(zip(user_turns, user_turns[1:]))
    check([ref for ref in timeline if messages[ref]["provenance"] == "audition"] ==
          [a["artifactSource"] for a in auditions])
    for i, a in enumerate(auditions):
        check(short(a["id"], 80) and a["trigger"] in ("manual", "request", "opening_test"))
        source, artifact = messages[a["source"]], messages[a["artifactSource"]]
        check(source["sender"] == "user" and source["floor"] == ["adjutant"])
        check(source["audience"] == artifact["audience"] == ["public"])
        check(artifact["sender"] == "adjutant" and artifact["auditionId"] == a["id"])
        check(indexes[artifact["id"]] == indexes[source["id"]] + 1)
        check(short(a["intent"], 300) and short(a["anchor"], 1000) and short(a["listening"], 300))
        check(type(a["winner"]) is int and 0 <= a["winner"] < 3)
        check(isinstance(a["sketches"], list) and len(a["sketches"]) == 3)
        for s in a["sketches"]:
            check(set(s) == {"form", "sketch", "scores"} and short(s["form"], 80) and short(s["sketch"], 160))
            check(set(s["scores"]) == CRITERIA and all(type(n) is int and 0 <= n <= 5
                                                      for n in s["scores"].values()))
        if i >= len(episodes):
            check(source["id"] not in following)
            continue
        episode = episodes[i]
        check(episode["type"] == "ResonanceEpisode" and episode["auditionId"] == a["id"])
        check(episode["responseSource"] == following[source["id"]] and episode["outcome"] in OUTCOMES)
        check(episode["context"] == context(room, a))
