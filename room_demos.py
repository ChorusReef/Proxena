"""Fictional, scripted rehearsals for the local Adjutant room. No provider calls."""


def item(section, key, text, *, close=False):
    change = {"section": section, "key": key, "text": text}
    if close:
        change["close"] = True
    return change


def beat(agent, objective, content, stance, mask, posture, *delta, effect="none", **extra):
    return {
        "agent": agent, "objective": objective, "content": content,
        "stance": stance, "mask": mask, "effect": effect, "posture": posture,
        "delta": list(delta), **extra,
    }


ROUND = {
    "title": "The Heartpan question",
    "purpose": "Is the Heartpan a real architecture or only a metaphor?",
    "agents": [
        {"id": "claude", "name": "Claude", "role": "Peer reviewer"},
        {"id": "grok", "name": "Grok", "role": "First principles"},
        {"id": "deepseek", "name": "DeepSeek", "role": "Systems analyst"},
        {"id": "gpt56", "name": "ChatGPT 5.6", "role": "Architect"},
    ],
    "beats": [
        beat("claude", "Name the standard of proof.",
             "A beautiful diagram proves very little. Which part could we remove and thereby change the next reply?",
             "question", "Square", "Careful skepticism",
             item("positions", "claude", "A mechanism must make a testable difference."),
             effect="square"),
        beat("grok", "Turn the challenge into a scene we can test.",
             "Pull the memory plug. On Monday we leave a ghost waiting at a bus stop. On Friday we talk fiction again. Who remembers to send the bus?",
             "build", "Provocateur", "Playful curiosity",
             item("positions", "grok", "Test an unfinished story after a change of topic."),
             effect="cool"),
        beat("deepseek", "Identify a competing explanation.",
             "May I keep the ghost and change one detail? Give both versions the same memory. Otherwise the entire effect could come from having better notes.",
             "challenge", "Auditor", "Respectful dissent",
             item("positions", "deepseek", "Hold the story note constant."),
             item("disputed", "effect", "Does affect add anything beyond ordinary memory?"),
             effect="bow", significance={"label": "Friction", "strength": 4,
                                         "reason": "The ghost story needs a memory-only comparison before we can credit the Heartpan."}),
        beat("gpt56", "Propose a comparison with an ordinary memory control.",
             "Run the scene three ways. Use plain dialogue, then the saved note, then the same note with a Heartpan cue. Have a reader score the ghost’s return.",
             "build", "Builder", "Practical curiosity",
             item("positions", "gpt56", "Compare dialogue, saved note and note plus cue."),
             item("open", "timing", "What counts as a well-timed return?")),
        beat("claude", "Challenge a possible flaw in the scoring rule.",
             "So the ghost earns a point just for showing up? That rewards a haunting in the middle of a tax question.",
             "challenge", "Challenger", "Pointed doubt",
             item("disputed", "measure", "Would any mention of the ghost earn credit?"),
             effect="demon"),
        beat("gpt56", "Clarify what the reader should count.",
             "Only a fitting return earns credit. Give the reader both turns. The bus should stay offstage during taxes and pull up when the writer reopens the story.",
             "build", "Mediator", "Measured clarification",
             item("positions", "gpt56", "Compare three runs on both interruption and return.")),
        beat("claude", "Acknowledge the clarification and preserve the unresolved question.",
             "I withdraw my objection to the scoring rule. We can test the mechanism. Whether it improves on an ordinary note remains open.",
             "synthesize", "Reviewer", "Considered agreement",
             item("disputed", "measure", "An interruption earns no credit.", close=True),
             item("open", "timing", "Return only on a fitting opening.", close=True),
             item("settled", "fit", "Measure restraint during taxes and initiative on returning to fiction."),
             effect="halo"),
        beat("grok", "Add only a genuinely new test or pass.", "PASS",
             "divert", "Observer", "Restraint", **{"pass": True}),
    ],
    "synthesis": "The ghost gives us a test. Claude’s objection about timing is resolved. DeepSeek’s question stands. Would an ordinary note work just as well?",
    "next": "Run the three versions with the same ghost story.",
}


SCENE = {
    "title": "The second lighthouse",
    "purpose": "At dusk in Bellwater, the abandoned lighthouse answers the ferry’s bell. Who will answer back?",
    "agents": [
        {"id": "mara", "name": "Mara", "role": "Lighthouse keeper",
         "private": "Your sister left a brass key inside the tide clock. Keep that hiding place to yourself."},
        {"id": "orin", "name": "Orin", "role": "Ferry pilot",
         "private": "Your logbook records an unlisted passenger last Tuesday. Keep the logbook closed."},
    ],
    "beats": [
        beat("mara", "Place us on the quay and show what you noticed.",
             "Mara cups a hand over the lantern. “Twice for your bell, Orin. Once for mine. That tower was empty at noon.”",
             "build", "Witness", "Restrained wonder",
             item("positions", "mara", "Mara believes the tower was empty at noon."),
             item("open", "light", "Who is sending the flashes?")),
        beat("orin", "Propose one way to test the light without leaving the quay.",
             "“Your lantern first.” Orin takes the clapper out of the bell and tucks it into his coat. “Let’s see if it can keep a secret.”",
             "question", "Investigator", "Guarded curiosity",
             item("positions", "orin", "Orin wants a silent test from shore.")),
        beat("mara", "Try the silent test. Leave the identity of the sender open.",
             "She uncovers the lantern in three short beats. Across the water, three white windows bloom, one floor at a time.",
             "build", "Explorer", "Quiet astonishment",
             item("settled", "echo", "Three windows lit in sequence after Mara’s silent signal."),
             effect="spark"),
    ],
    "synthesis": "Mara’s signal seems to draw an answer. Orin still has the clapper in his pocket. Could someone in the tower see the quay?",
    "next": "Give Orin the choice of whether to cross.",
}


PANEL = {
    "title": "Nine in ten",
    "purpose": "Should this toothpaste claim be trusted? “Nine in ten testers preferred our mint.” In a fictional blind tasting, 40 tried both pastes. Of 20 returned ballots, 18 chose mint.",
    "agents": [
        {"id": "claude", "name": "Claude", "role": "Statistical reviewer"},
        {"id": "grok", "name": "Grok", "role": "Product critic"},
        {"id": "gpt56", "name": "ChatGPT 5.6", "role": "Copy reviewer"},
        {"id": "gemini", "name": "Gemini", "role": "Study reviewer"},
        {"id": "deepseek", "name": "DeepSeek", "role": "Evidence auditor"},
    ],
    "beats": [
        beat("claude", "Give an independent verdict on the advertising claim.",
             "I lean yes. Eighteen of twenty is exactly nine in ten. No rounding was needed.",
             "build", "Analyst", "Qualified support",
             item("positions", "claude", "Yes · the arithmetic is exact.")),
        beat("grok", "Judge the wording on its own merits.",
             "I’d buy it. People tasted both pastes side by side. That gives ‘preferred’ some teeth.",
             "build", "Jester", "Light skepticism",
             item("positions", "grok", "Yes · testers could compare both flavors.")),
        beat("gpt56", "Assess how far the wording reaches.",
             "I’d tentatively accept it as a taste preference. It makes no promise about dental benefits.",
             "build", "Editor", "Cautious approval",
             item("positions", "gpt56", "Yes · a narrow taste claim.")),
        beat("gemini", "Assess the tasting design independently.",
             "I lean yes. Concealing the brands makes it harder for a familiar label to sway the vote.",
             "build", "Reviewer", "Measured support",
             item("positions", "gemini", "Yes · a blind tasting limits brand bias.")),
        beat("deepseek", "Check the claim against the supplied counts.",
             "No. Forty tried both pastes. We know eighteen preferred mint. The twenty who never voted could all prefer the rival brand and the tally would look exactly the same.",
             "challenge", "Auditor", "Precise objection",
             item("positions", "deepseek", "No · half the testers never returned a ballot."),
             item("disputed", "denominator", "The claim counts all testers, but only respondents were measured."),
             item("open", "missing", "What did the twenty nonrespondents prefer?")),
    ],
    "synthesis": "Four lean yes, one says no. DeepSeek’s objection changes the verdict. Only 18 of 40 testers are known to prefer mint. The defensible wording is “18 of 20 respondents preferred mint.”",
    "next": "Ask the advertiser to disclose the response rate.",
}

DEMOS = {"roundtable": ROUND, "roleplay": SCENE, "panel": PANEL}
