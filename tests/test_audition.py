"""Offline checks for Dot's explicit form audition and next-turn evidence."""

import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adjutant
import audition
from room_store import RoomStore


def say(room, text, **options):
    adjutant.apply(room, {"action": "message", "text": text, **options})


class AuditionTests(unittest.TestCase):
    def test_task_instructions_and_examples_are_not_creative_invitations(self):
        room = adjutant.create("roundtable")
        for text in ("Make this button lighter.", "Write a song parser.",
                     "Make the database query more direct.", "Please explain 'Dot, audition'.",
                     "Don't write a song.", "Make this work. Try a playful tone."):
            say(room, text)
        self.assertEqual(room["auditions"], [])
        say(room, "Could you make this a bit gentler?")
        self.assertEqual(len(room["auditions"]), 1)

    def test_one_local_artifact_three_sketches_no_worker_turn_or_score_change(self):
        room = adjutant.create("roundtable")
        before = copy.deepcopy(room)
        with patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection")):
            say(room, "Dot, audition a lighter way to ask the Heartpan question.")
        self.assertEqual(room["score"], before["score"])
        self.assertEqual(room["cues"], before["cues"])
        self.assertEqual(room["agents"], before["agents"])
        self.assertEqual(room["cursor"], before["cursor"])
        request, artifact = room["archive"][len(before["archive"]):]
        self.assertEqual(request["sender"], "user")
        self.assertEqual(artifact["sender"], "adjutant")
        self.assertEqual(artifact["provenance"], "audition")
        self.assertTrue(artifact["content"].strip())
        trial, = room["auditions"]
        self.assertEqual(trial["source"], request["id"])
        self.assertEqual(trial["artifactSource"], artifact["id"])
        self.assertEqual(trial["trigger"], "manual")
        for field in ("id", "intent", "anchor", "listening"):
            self.assertTrue(trial[field].strip())
        self.assertIn(trial["winner"], range(3))
        self.assertEqual(len(trial["sketches"]), 3)
        self.assertEqual(len({item["form"] for item in trial["sketches"]}), 3)
        for item in trial["sketches"]:
            self.assertTrue(item["sketch"].strip())
            self.assertFalse({"body", "artifact", "content"} & item.keys())
            self.assertEqual(set(item["scores"]), {"form", "movement", "burden", "novelty", "fit"})
            for value in item["scores"].values():
                self.assertGreaterEqual(value, 0)
                self.assertLessEqual(value, 5)
        self.assertEqual(room["resonanceEpisodes"], [])

    def test_explicit_form_request_and_bare_audition(self):
        for text, trigger in (("Dot, make this more playful.", "request"), ("Dot, audition", "manual")):
            with self.subTest(text=text):
                room = adjutant.create("panel")
                say(room, text)
                trial, = room["auditions"]
                self.assertEqual(trial["trigger"], trigger)
                self.assertEqual(trial["artifactSource"], room["archive"][-1]["id"])
                adjutant.validate(room)

    def test_only_the_winner_is_rendered_and_listened_to_once(self):
        room = adjutant.create("roundtable")
        with (
            patch.object(audition, "_render", wraps=audition._render) as render,
            patch.object(audition, "_listen", wraps=audition._listen) as listen,
        ):
            say(room, "Dot, audition a short playful song about the Heartpan.")
        render.assert_called_once()
        listen.assert_called_once()
        trial, = room["auditions"]
        self.assertEqual(trial["sketches"][trial["winner"]]["form"], "Song")
        self.assertEqual(render.call_args.args[0], "Song")
        draft = listen.call_args.args[1].splitlines()
        self.assertGreater(len(draft), 2)
        self.assertEqual(room["archive"][-1]["content"].splitlines(), draft[:2])
        self.assertNotIn(draft[-1], json.dumps(room, ensure_ascii=False))

    def test_opening_and_scripted_turns_do_not_start_an_audition(self):
        room = adjutant.create("roundtable")
        for _ in range(3):
            adjutant.apply(room, {"action": "continue"})
        self.assertTrue(room["affects"])
        for text in ("Let's pause for a moment.", "I love it.", "What happens next?", "Dot, surprise me."):
            say(room, text)
        self.assertEqual(room["auditions"], [])
        self.assertEqual(room["resonanceEpisodes"], [])
        self.assertIn("possible_opening", [event["type"] for event in room["events"]])

    def test_manual_opening_test_requires_an_active_motive_and_respects_stop(self):
        room = adjutant.create("roundtable")
        say(room, "Dot, audition opening.")
        self.assertEqual(room["auditions"], [])
        for _ in range(3):
            adjutant.apply(room, {"action": "continue"})
        say(room, "Dot, audition opening.")
        trial, = room["auditions"]
        self.assertEqual(trial["trigger"], "opening_test")
        adjutant.apply(room, {"action": "stop"})
        say(room, "Dot, audition opening.")
        self.assertEqual(room["auditions"], [trial])
        self.assertTrue(room["stopped"])
        adjutant.validate(room)

    def test_reviewing_sketches_does_not_rehearse_another_artifact(self):
        room = adjutant.create("roundtable")
        say(room, "Dot, audition")
        trial, = room["auditions"]
        say(room, "Dot, show the auditions.")
        self.assertEqual(room["auditions"], [trial])
        self.assertEqual(room["events"][-1]["type"], "audition_review_requested")
        self.assertEqual(room["resonanceEpisodes"][0]["outcome"], "engaged")
        self.assertEqual(len([m for m in room["archive"] if m["provenance"] == "audition"]), 1)

    def test_next_message_is_one_contextual_observation_not_a_global_preference(self):
        for text, outcome in (
            ("I love it.", "approved"),
            ("No thanks.", "rejected"),
            ("Actually, I meant the other way around.", "corrected"),
            ("Back to the code.", "redirected"),
            ("What happens next?", "engaged"),
            ("Okay.", "ambiguous"),
        ):
            with self.subTest(outcome=outcome):
                room = adjutant.create("roundtable")
                say(room, "Dot, audition")
                trial, = room["auditions"]
                say(room, text)
                response = next(m for m in reversed(room["archive"]) if m["sender"] == "user")
                evidence, = copy.deepcopy(room["resonanceEpisodes"])
                self.assertEqual(evidence["type"], "ResonanceEpisode")
                self.assertEqual(evidence["auditionId"], trial["id"])
                self.assertEqual(evidence["responseSource"], response["id"])
                self.assertEqual(evidence["outcome"], outcome)
                context = evidence["context"]
                self.assertEqual(context["mode"], room["mode"])
                self.assertEqual(context["purpose"], room["score"]["purpose"])
                self.assertEqual(context["intent"], trial["intent"])
                self.assertEqual(context["anchor"], trial["anchor"])
                self.assertEqual(context["form"], trial["sketches"][trial["winner"]]["form"])
                self.assertNotIn("preferences", room)
                say(room, "And one more thing.")
                self.assertEqual(room["resonanceEpisodes"], [evidence])
                adjutant.validate(room)

    def test_private_and_direct_inputs_stay_out_of_auditions_and_feedback(self):
        for options in ({"private": True}, {"target": "claude"}, {"target": "grok", "private": True}):
            with self.subTest(options=options):
                room = adjutant.create("roundtable")
                secret = "cobalt-7241"
                say(room, "Dot, audition a scene about " + secret, **options)
                self.assertEqual(room["auditions"], [])
                say(room, "Dot, audition")
                say(room, "No thanks. Keep " + secret + " aside.", **options)
                aside, = copy.deepcopy(room["resonanceEpisodes"])
                self.assertEqual(aside["outcome"], "ambiguous")
                self.assertNotIn(secret, json.dumps(aside))
                self.assertNotIn(secret, json.dumps(room["auditions"]))
                self.assertNotIn(secret, room["archive"][-2]["content"])
                say(room, "I love it.")
                self.assertEqual(room["resonanceEpisodes"], [aside])
                adjutant.validate(room)

    def test_two_auditions_in_sequence_each_get_one_immediate_observation(self):
        room = adjutant.create("panel")
        say(room, "Dot, audition")
        say(room, "Dot, make this more playful.")
        first, second = room["auditions"]
        early, = room["resonanceEpisodes"]
        self.assertEqual(early["auditionId"], first["id"])
        self.assertEqual(early["responseSource"], second["source"])
        say(room, "No thanks.")
        self.assertEqual(len(room["resonanceEpisodes"]), 2)
        self.assertEqual(room["resonanceEpisodes"][1]["auditionId"], second["id"])
        self.assertEqual(room["resonanceEpisodes"][1]["outcome"], "rejected")
        adjutant.validate(room)

    def test_non_message_actions_do_not_count_as_feedback(self):
        room = adjutant.create("roleplay")
        say(room, "Dot, audition")
        for action in ("cue", "continue", "synthesize", "stop"):
            adjutant.apply(room, {"action": action})
            self.assertEqual(room["resonanceEpisodes"], [])
        for agent in room["agents"]:
            if agent.get("private"):
                self.assertNotIn(agent["private"], json.dumps(room["auditions"], ensure_ascii=False))

    def test_pending_audition_survives_reopen_and_feedback_stays_in_its_room(self):
        with tempfile.TemporaryDirectory() as directory:
            classic = SimpleNamespace(path=Path(directory) / "world.json", lock=threading.RLock())
            store = RoomStore(classic, None)

            def send(action, **fields):
                return store.dispatch({"revision": store.view()["revision"], "action": action, **fields})["room"]

            original = send("message", text="Dot, audition")
            store = RoomStore(classic, None)
            self.assertEqual(store.view()["room"]["auditions"], original["auditions"])
            send("mode", mode="panel")
            other = send("message", text="No thanks.")
            self.assertEqual(other["resonanceEpisodes"], [])
            send("mode", mode="roundtable")
            answered = send("message", text="I love it.")
            episode, = answered["resonanceEpisodes"]
            self.assertEqual(episode["outcome"], "approved")
            self.assertEqual(episode["auditionId"], original["auditions"][0]["id"])
            self.assertEqual(RoomStore(classic, None).view()["room"]["resonanceEpisodes"], [episode])


if __name__ == "__main__":
    unittest.main()
