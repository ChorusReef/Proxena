"""Offline form rehearsal. No model calls, persistence or automatic triggers.

Ratings are editorial heuristics, not measurements of the listener's reaction.
Each prompt selects a topic and register. Only the winning form is rendered.
"""
import re


# A fixed vocabulary keeps arbitrary prompts, private details and register
# reasons out of the returned packet. Custom projects use the open-scene set.
_ANCHORS = {
    "heart": "Heartpan · the ghost at the bus stop",
    "mint": "Mint tasting · the missing ballots",
    "light": "Bellwater · an answer from the lighthouse",
    "scene": "The scene · a choice still open",
    "room": "The room · an unresolved question",
}
_INTENTS = {
    "light": "Turn a tense question into something we can play with together.",
    "gentle": "Ease the pressure and leave space for a reply.",
    "challenge": "Turn uncertainty into a concrete way to check the idea.",
    "drama": "Let two voices make the tension audible.",
    "plain": "Make the central distinction easier to grasp.",
}
_TONES = {
    "light": r"light(?:er|en)?|playful|fun(?:ny)?|whimsical|cheerful|laugh|comic|witty|humou?r(?:ous)?",
    "gentle": r"quiet(?:er)?|soft(?:er|en)?|warm(?:er)?|gentle[r]?|tender|calm(?:er)?|reassuring|reflective",
    "challenge": r"skeptical|sceptical|critical|sharper|challenge|doubt|provocative|push back",
    "drama": r"dramatic|theatrical|tense|vivid|confrontation",
    "plain": r"plain(?:er)?|clear(?:er)?|direct|simple[r]?|concise|practical|serious",
}

# Form: request vocabulary, short production sketch, recognizability, ease,
# distinctiveness. The latter estimates distance from an ordinary prose reply.
_FORMS = {
    "Question": (r"ask|question|riddle", "Invite a reply with one pointed question", 5, 5, 2),
    "One line": (r"(?:one|single|one quiet|one short) (?:line|sentence)|caption", "Leave one precise detail hanging", 4, 5, 3),
    "Analogy": (r"analogy|metaphor|comparison", "Put the distinction into a familiar object", 4, 4, 4),
    "Dialogue": (r"dialogue|dialog|scene|two voices|exchange", "Let a second voice turn the first line around", 5, 4, 4),
    "Small test": (r"test|experiment|trial|demonstration", "Try one change and identify what to observe", 5, 3, 3),
    "Song": (r"song|sing|verse|lyrics?|poem|couplet", "Make the unresolved detail a short refrain", 5, 4, 5),
}
_PAIRINGS = {
    "light": ("Song", "Dialogue", "Question"),
    "gentle": ("One line", "Analogy", "Song"),
    "challenge": ("Small test", "Question", "Dialogue"),
    "drama": ("Dialogue", "Song", "One line"),
    "plain": ("Analogy", "Question", "Small test"),
}


def _match(text, choices):
    return next((key for key, terms in choices.items()
                 if re.search(r"\b(?:" + terms + r")\b", text)), None)


def _topic(request, purpose, mode):
    hints = {"heart": "heartpan|ghost|bus stop", "mint": "mint|toothpaste|ballots?",
             "light": "bellwater|lighthouse"}
    return (_match(request, hints) or _match(purpose.casefold(), hints)
            or ("scene" if mode == "roleplay" else "room"))


def _tone(request, mode, affects, preferred):
    explicit = _match(request, _TONES)
    if explicit:
        return explicit
    if preferred and preferred != "Question":
        return next(t for t, pair in _PAIRINGS.items() if pair[0] == preferred)
    active = [a for a in affects if a.get("strength", 0) > 0]
    lead = max(active, key=lambda a: a["strength"])["label"] if active else None
    return {"Play": "light", "Concern": "gentle", "Appreciation": "gentle",
            "Reverence": "gentle", "Friction": "challenge", "Skepticism": "challenge",
            "Harmony": "plain", "Curiosity": "drama"}.get(
        lead, {"roleplay": "drama", "panel": "challenge"}.get(mode, "plain"))


def _shortlist(preferred, brief, tone, topic, mode):
    forms = list(_PAIRINGS[tone])
    if preferred and preferred not in forms:
        forms[-1] = preferred
    native = {"roleplay": "Dialogue", "panel": "Small test", "roundtable": "Question"}.get(mode)
    options = []
    for i, form in enumerate(forms):
        _, idea, shape, ease, novelty = _FORMS[form]
        fit = (5 if form == preferred else 1) if preferred else (5 if form == native else 4)
        scores = dict(form=shape, movement=5 - i, burden=max(0, ease - (5 - ease if brief else 0)),
                      novelty=novelty, fit=fit)
        options.append(dict(form=form, sketch=f"{idea}. Motif: {_ANCHORS[topic].split(' · ')[1]}.",
                            scores=scores))
    def value(index):
        s = options[index]["scores"]
        return s["form"] + 3*s["movement"] + 2*s["burden"] + s["novelty"] + 4*s["fit"]
    return options, max(range(3), key=value)


def _render(form, topic, tone):
    if form == "Question":
        if tone == "light":
            return {
                "heart": "If we unplug the Heartpan, does the ghost still catch the bus, or do we owe him a taxi?",
                "mint": "Did we count the twenty missing ballots as votes for mint, or were they out brushing?",
                "light": "If we blink twice, will the lighthouse take that as an invitation to tea?",
                "scene": "Who here could spoil the whole plan with one perfectly innocent question?",
                "room": "If this idea had to earn its keep by Friday, what job would we give it?",
            }[topic]
        return {
            "heart": "With the very same memory, would the ghost catch a different bus?",
            "mint": "What can eighteen votes tell us about the twenty people who never voted?",
            "light": "Who would know to leave a pause between the second light and the third?",
            "scene": "Whose choice would change the meaning of what we just saw?",
            "room": "Which observation would make us change our minds?",
        }[topic]
    if form == "One line":
        return {
            "heart": "The driver kept a seat for someone nobody else could see.",
            "mint": "Twenty people tasted the mint and left us their silence.",
            "light": "For a moment, the little flame on the quay had company.",
            "scene": "Someone stayed long enough to hear the answer.",
            "room": "We can leave one question open and still call it a good evening.",
        }[topic]
    if form == "Analogy":
        return {
            "heart": "Memory is the timetable. The Heartpan is the driver checking the mirror once more before pulling away.",
            "mint": "It’s like polling half a train and printing the result on every ticket. Twenty of forty riders never answered.",
            "light": "The two lanterns are hands on opposite sides of a door, learning the same knock.",
            "scene": "The scene is a letter left unsealed. One more word could change who receives it.",
            "room": "Think of a hinge. The smallest assumption can carry the weight of the whole door.",
        }[topic]
    if form == "Dialogue":
        return {
            "heart": "Driver — Nobody at this stop.\nConductor — Then who steamed up the window?",
            "mint": "Copywriter — Nine in ten!\nAuditor — Of the twenty who voted. Shall I save a line for the other twenty?",
            "light": "Mara — Put out the lamp.\nOrin — What if it goes dark over there, too?",
            "scene": "One voice — I thought you’d gone.\nAnother — I wanted to hear what you’d say when I did.",
            "room": "Builder — We’ve got a plan.\nReviewer — Good. Which part would you bet your own morning on?",
        }[topic]
    if form == "Small test":
        return {
            "heart": "Give both runs the same ghost story. Add a Heartpan cue to just one. Check who leaves the ghost alone during taxes and remembers him when the story resumes.",
            "mint": "Keep the 18 mint votes. Suppose all 20 nonrespondents preferred the rival. The ballots still read 18 of 20. Would the headline hold for all 40?",
            "light": "Cover the lamp for two beats, then three. Watch for the same uneven pause across the water.",
            "scene": "Play the same entrance twice. Change only who knows the secret. Watch who speaks first.",
            "room": "Take away the most expensive step. Compare the two results without labels. Can anyone tell which step went missing?",
        }[topic]
    return {
        "heart": "Last bus, last bus, give the bell a ring,\nOne empty seat for the ghost of spring.\nWait for the story, wait for the sign,\nLast bus, last bus, the ghost is mine.",
        "mint": "Forty came to taste the mint,\nTwenty left without a hint.\nEighteen votes, a lovely score,\nWho can speak for twenty more?",
        "light": "One for the harbor, two for the foam,\nThree little windows calling us home.",
        "scene": "Leave the last line till the morning light,\nLeave the door on the latch tonight.",
        "room": "Pass the tune from chair to chair,\nLeave one rest for the question there.",
    }[topic]


def _listen(form, artifact, brief):
    """One mechanical pass checking observable shape. No rescoring or recursion."""
    lines = [line.strip() for line in artifact.splitlines() if line.strip()]
    if form == "Question":
        if not lines[-1].endswith("?"):
            lines[-1] = lines[-1].rstrip(".!") + "?"
        return lines[-1], "Kept one direct question and left the answer open."
    if brief and form == "Song" and len(lines) > 2:
        return "\n".join(lines[:2]), "Kept one couplet for the requested short version."
    if form == "Dialogue" and len(lines) == 2 and all(" — " in line for line in lines):
        return "\n".join(lines), "Two attributed voices, one turn each. No closing explanation."
    result = "\n".join(lines)
    shape = "one line" if len(lines) == 1 else f"{len(lines)} lines"
    return result, f"One pass · {form} · {shape}, {len(result.split())} words."


def audition(request: str, purpose: str, mode: str, affects: list) -> dict:
    text = request.casefold()
    topic = _topic(text, purpose, mode)
    # "A song about the Heartpan question" requests a song. Specific media
    # outrank generic uses of "question" in a topic or "ask" in the command.
    preferred = _match(text, {k: _FORMS[k][0] for k in reversed(_FORMS)})
    brief = bool(re.search(r"\b(quick|short|brief|tiny|concise)\b", text))
    tone = _tone(text, mode, affects, preferred)
    sketches, winner = _shortlist(preferred, brief, tone, topic, mode)
    form = sketches[winner]["form"]
    artifact, listening = _listen(form, _render(form, topic, tone), brief)
    return dict(intent=_INTENTS[tone], anchor=_ANCHORS[topic], sketches=sketches,
                winner=winner, artifact=artifact, listening=listening)
