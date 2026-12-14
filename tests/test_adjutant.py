"""Offline room contracts. All exchanges here are scripted or entered manually."""

import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adjutant


def send(room, action, **fields):
    adjutant.apply(room, {"action": action, **fields})


def workers(room):
    crew = {agent["id"] for agent in room["agents"]}
    return [entry for entry in room["archive"] if entry["sender"] in crew]


def finish(room):
    # Bound the test itself even if the conductor forgets to stop.
    for _ in range(20):
        if room["stopped"]:
            adjutant.validate(json.loads(json.dumps(room)))
            return
        send(room, "continue")
    raise AssertionError("Demo did not stop within 20 cues")


class AdjutantTests(unittest.TestCase):
    def test_load_and_stop_do_not_trigger_a_round_of_workers(self):
        room = adjutant.create("roundtable")
        crew = [agent["id"] for agent in room["agents"]]
        send(room, "message", text="Adjutant, load the crew.")
        self.assertTrue(room["loaded"])
        self.assertEqual(crew, [agent["id"] for agent in room["agents"]])
        self.assertFalse(workers(room))
        send(room, "continue")
        self.assertEqual(len(workers(room)), 1)
        send(room, "stop")
        self.assertTrue(room["stopped"])
        send(room, "continue")
        self.assertEqual(len(workers(room)), 1)
        self.assertEqual(room["recommendation"], "stop")

    def test_manual_proposal_needs_a_decision_and_keeps_provenance(self):
        room = adjutant.create("roundtable")
        before = copy.deepcopy(room["score"])
        for decision in ("reject", "accept"):
            summary = "Review the draft." if decision == "reject" else "Review the revised draft."
            send(room, "manual", target="grok", text=summary, section="settled", summary=summary)
            proposal = workers(room)[-1]
            self.assertEqual(proposal["provenance"], "manual")
            self.assertEqual(proposal["status"], "proposed")
            self.assertEqual(room["score"], before)
            send(room, decision, id=proposal["id"])
            if decision == "reject":
                self.assertEqual(room["score"], before)
        accepted = room["score"]["settled"][-1]
        self.assertEqual(accepted["sender"], "grok")
        self.assertEqual(accepted["source"], proposal["id"])
        self.assertEqual(accepted["text"], summary)
        self.assertGreater(room["score"]["version"], before["version"])
        with self.assertRaises(ValueError):
            send(room, "reject", id=proposal["id"])

    def test_addressed_public_discussion_does_not_authorize_action(self):
        room = adjutant.create("roundtable")
        text = "We should deploy this build."
        send(room, "message", text=text, target="grok", private=False)
        request = next(m for m in room["archive"] if m["content"] == text)
        self.assertEqual(request["floor"], ["grok"])
        self.assertEqual(request["audience"], ["public"])
        self.assertEqual(request["authority"], "discussion only")
        cue = room["cues"][-1]
        self.assertEqual(cue["authority"], "discussion only")
        self.assertEqual(cue["target"], "grok")
        self.assertFalse(workers(room))

    def test_manual_pass_and_duplicate_do_not_publish_or_change_score(self):
        room = adjutant.create("roundtable")
        send(room, "manual", target="grok", text="Use the bus stop example.")
        original = copy.deepcopy(workers(room))
        before = copy.deepcopy(room["score"])
        for text in ("PASS", "NO_DELTA", "Use the bus stop example."):
            send(room, "manual", target="grok", text=text)
        self.assertEqual(workers(room), original)
        self.assertEqual(room["score"], before)
        self.assertEqual([e["type"] for e in room["events"]].count("no_delta"), 3)

    def test_score_keeps_a_short_view_without_erasing_original_evidence(self):
        room = adjutant.create("roundtable")
        for number in range(10):
            send(room, "manual", target="claude", text=f"Test case {number} still open?", section="open")
            send(room, "accept", id=workers(room)[-1]["id"])
        self.assertEqual(len(room["score"]["open"]), 6)
        self.assertEqual(len(workers(room)), 10)
        self.assertEqual(room["score"]["open"][-1]["source"], workers(room)[-1]["id"])
        self.assertEqual(workers(room)[0]["content"], "Test case 0 still open?")
        adjutant.validate(room)

    def test_private_floor_excludes_other_workers_and_public_score(self):
        room = adjutant.create("roundtable")
        send(room, "message", text="Consider cobalt-4786 in private.", target="claude", private=True)
        sent = next(m for m in room["archive"] if "cobalt-4786" in m["content"])
        self.assertEqual(sent["floor"], ["claude"])
        self.assertNotIn("public", sent["audience"])
        self.assertEqual(room["cues"][-1]["target"], "claude")
        send(room, "manual", target="claude", private=True, text="Private finding: amber-6702.")
        reply = workers(room)[-1]
        self.assertNotIn("public", reply["audience"])
        self.assertFalse(reply.get("delta"))
        send(room, "cue", target="grok", text="Compare the public proposals.")
        cue = room["cues"][-1]
        self.assertEqual(cue["target"], "grok")
        for entry in (sent, reply):
            self.assertNotIn(entry["id"], cue["sourceRefs"])
        send(room, "synthesize")
        public = [m for m in room["archive"] if "public" in m["audience"]]
        self.assertNotRegex(json.dumps([cue, public, room["score"]]), "cobalt-4786|amber-6702")

    def test_editorial_correction_is_local_to_a_reply(self):
        room = adjutant.create("roundtable")
        send(room, "continue")
        first = workers(room)[0]
        self.assertEqual(first["effect"], "square")
        before = copy.deepcopy(room["score"])
        send(room, "correct", id=first["id"], mask="Careful reviewer", effect="none")
        edited = workers(room)[0]
        self.assertEqual(edited["mask"], "Careful reviewer")
        self.assertEqual(edited["effect"], "none")
        self.assertEqual(room["score"], before)
        self.assertNotIn("Careful reviewer", json.dumps(room["agents"]))
        self.assertIn("user_corrected_characterization", [e["type"] for e in room["events"]])

    def test_roundtable_preserves_disagreement_and_stops_at_pass(self):
        room = adjutant.create("roundtable")
        finish(room)
        responses = workers(room)
        self.assertTrue(all(m["provenance"] == "simulated" for m in responses))
        self.assertFalse(any(m["content"].strip() in {"PASS", "NO_DELTA"} for m in responses))
        self.assertIn("no_delta", [e["type"] for e in room["events"]])
        effects = [m["effect"] for m in responses]
        for effect in ("square", "cool", "bow", "demon", "halo"):
            self.assertIn(effect, effects)
        demon, halo = effects.index("demon"), effects.index("halo")
        self.assertLess(demon, halo)
        self.assertEqual(responses[demon]["sender"], responses[halo]["sender"])
        self.assertEqual(responses[halo]["status"], "proposed")
        self.assertIn("fit", [item["key"] for item in responses[halo]["delta"]])
        self.assertEqual(room["score"]["settled"], [])
        self.assertEqual([item["key"] for item in room["score"]["disputed"]], ["effect"])
        sources = {m["id"]: m["sender"] for m in responses}
        self.assertTrue(room["score"]["disputed"])
        for item in room["score"]["disputed"] + room["score"]["positions"]:
            self.assertEqual(sources[item["source"]], item["sender"])
        self.assertEqual(len(room["score"]["positions"]), 4)
        self.assertEqual([p["sender"] for p in room["score"]["positions"]].count("gpt56"), 1)
        old = copy.deepcopy(room["score"])
        send(room, "continue")
        self.assertEqual(room["score"], old)
        self.assertEqual(workers(room), responses)
        send(room, "accept", id=responses[halo]["id"])
        self.assertEqual([item["key"] for item in room["score"]["disputed"]], ["effect"])
        self.assertEqual(room["score"]["settled"][-1]["source"], responses[halo]["id"])
        self.assertTrue(room["stopped"])

    def test_significance_is_executive_and_can_resolve_without_performance(self):
        room = adjutant.create("roundtable")
        for _ in range(3):
            send(room, "continue")
        events = [e["type"] for e in room["events"]]
        self.assertLess(events.index("significance_proposal"), events.index("affect_selected"))
        self.assertEqual([(a["label"], a["strength"]) for a in room["affects"]], [("Friction", 4)])
        self.assertTrue(all("affects" not in agent for agent in room["agents"]))
        responses = copy.deepcopy(workers(room))
        send(room, "release", label="Friction", reason="understanding")
        self.assertFalse(room["affects"])
        self.assertEqual(workers(room), responses)

    def test_private_session_data_stays_out_of_public_score_after_json_roundtrip(self):
        room = adjutant.create("roundtable")
        secret = "Private spoken note 4502."
        send(room, "manual", target="grok", private=True, text=secret)
        restored = json.loads(json.dumps(room))
        adjutant.validate(restored)
        self.assertEqual(restored, room)
        send(restored, "continue")
        self.assertNotIn(secret, json.dumps(restored["cues"][-1]))
        self.assertNotIn(secret, json.dumps(restored["score"]))

    def test_panel_packets_are_independent_and_minority_objection_survives(self):
        room = adjutant.create("panel")
        finish(room)
        answers = workers(room)
        self.assertEqual(len(answers), 5)
        self.assertEqual(len({m["sender"] for m in answers}), 5)
        packets = {cue["id"]: cue for cue in room["cues"]}
        for m in answers:
            cue = packets[m["cueId"]]
            self.assertEqual(cue["target"], m["sender"])
            for other in answers:
                self.assertNotIn(other["id"], cue["sourceRefs"])
                packet = json.dumps(cue, ensure_ascii=False)
                self.assertNotIn(other["content"], packet)
                for item in other["delta"]:
                    self.assertNotIn(item["text"], packet)
        self.assertTrue(room["score"]["disputed"])
        self.assertEqual(room["score"]["disputed"][0]["sender"], "deepseek")
        self.assertFalse(room["score"]["settled"])
        self.assertEqual(room["archive"][-1]["sender"], "adjutant")
        self.assertIn("DeepSeek", room["archive"][-1]["content"])
        self.assertIn("18 of 40", room["archive"][-1]["content"])

    def test_roleplay_private_knowledge_and_canon_gate(self):
        room = adjutant.create("roleplay")
        initial = copy.deepcopy(room["score"]["settled"])
        finish(room)
        private = {a["id"]: a["private"] for a in room["agents"] if a.get("private")}
        self.assertGreaterEqual(len(private), 2)
        for cue in room["cues"]:
            for target, secret in private.items():
                if cue["target"] == target:
                    self.assertIn(secret, cue["privateContext"])
                else:
                    self.assertNotIn(secret, json.dumps(cue, ensure_ascii=False))
        self.assertEqual(room["score"]["settled"], initial)
        self.assertEqual({p["sender"] for p in room["score"]["positions"]}, {"mara", "orin"})
        self.assertTrue(room["score"]["open"])
        beat = next(m for m in workers(room) if any(d["section"] == "settled" for d in m["delta"]))
        self.assertEqual(beat["status"], "proposed")
        send(room, "accept", id=beat["id"])
        self.assertIn(beat["id"], [item["source"] for item in room["score"]["settled"]])

    def test_custom_scene_cues_real_cast_without_simulating_a_reply(self):
        room = adjutant.create_scene("Harbor", "Locate the missing boat.", [
            {"id": "cast1", "name": "Ash", "role": "Pilot", "private": "Lost the chart"},
            {"id": "cast2", "name": "Jay", "role": "Diver", "private": "Found the key"},
        ])
        send(room, "continue")
        send(room, "continue")
        self.assertEqual([c["target"] for c in room["cues"]], ["cast1", "cast2"])
        self.assertFalse(workers(room))
        send(room, "manual", target="cast2", text="I can see silver under the pier.")
        reply = workers(room)[0]
        self.assertEqual(reply["cueId"], room["cues"][1]["id"])
        self.assertEqual(reply["provenance"], "manual")
        self.assertNotIn("Lost the chart", str(room["cues"][1]))
        adjutant.validate(room)

    def test_restore_rejects_private_references_forged_authority_and_false_attribution(self):
        room = adjutant.create("roundtable")
        send(room, "continue")
        send(room, "message", target="grok", private=True, text="Grok only.")
        adjutant.validate(room)
        bad = copy.deepcopy(room)
        bad["cues"][0]["sourceRefs"].append(room["archive"][-1]["id"])
        with self.assertRaises(ValueError):
            adjutant.validate(bad)
        bad = copy.deepcopy(room)
        bad["archive"][-1]["authority"] = "external"
        with self.assertRaises(ValueError):
            adjutant.validate(bad)
        bad = copy.deepcopy(room)
        bad["score"]["positions"][0]["sender"] = "grok"
        with self.assertRaises(ValueError):
            adjutant.validate(bad)

    def test_restore_enforces_executive_capacity_and_vocabulary(self):
        room = adjutant.create("roundtable")
        for _ in range(3):
            send(room, "continue")
        sample = room["affects"][0]
        room["affects"] = [
            dict(sample, label="Friction", strength=10),
            dict(sample, label="Harmony", strength=10),
            dict(sample, label="Curiosity", strength=5),
        ]
        adjutant.validate(room)
        room["affects"][-1]["strength"] = 6
        with self.assertRaises(ValueError):
            adjutant.validate(room)
        room["affects"][-1].update(label="Intrigue", strength=5)
        with self.assertRaises(ValueError):
            adjutant.validate(room)

    def test_unrecognized_actions_and_workers_cannot_get_cues(self):
        room = adjutant.create("roundtable")
        for action in ("deploy", "cue", "manual"):
            with self.subTest(action=action), self.assertRaises(ValueError):
                send(room, action, target="unlisted-provider", text="Launch this build.")
        self.assertEqual(room["cues"], [])


if __name__ == "__main__":
    unittest.main()
