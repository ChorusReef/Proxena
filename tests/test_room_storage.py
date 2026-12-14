"""Exercise the local world/room boundary on disposable, fictional state."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from polyphonic_local import RoomStore, StateStore, stage_scene


class RoomStorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "fiction.json"
        self.world = StateStore(self.path)
        self.rooms = RoomStore(self.world, stage_scene)

    def send(self, action, **fields):
        return self.rooms.dispatch({"action": action, "revision": self.rooms.view()["revision"], **fields})

    def reopen(self):
        self.world = StateStore(self.path)
        self.rooms = RoomStore(self.world, stage_scene)

    def test_reload_and_portable_restore_preserve_all_modes(self):
        self.send("continue")
        self.send("effects", effects="reduced")
        for mode in ("roleplay", "panel"):
            self.send("mode", mode=mode)
            self.send("continue")
        saved = self.rooms.export()
        self.reopen()
        self.assertEqual(self.rooms.export(), saved)
        self.assertEqual(self.rooms.view()["mode"], "panel")
        self.assertEqual(self.rooms.view()["effects"], "reduced")
        self.send("mode", mode="roundtable")
        restored = self.send("restore", workspace=json.loads(saved))
        original = json.loads(saved)
        self.assertNotEqual(restored["revision"], original["revision"])
        self.assertEqual(restored["mode"], "panel")
        self.assertEqual(json.loads(self.rooms.export())["rooms"], original["rooms"])
        self.assertEqual(self.send("undo")["mode"], "roundtable")

    def test_private_reply_keeps_its_cue_and_rejects_retargeting(self):
        self.send("mode", mode="roleplay")
        cue = self.send("cue", target="orin", text="Look north.", private=True)["room"]["cues"][-1]
        self.send("cue", target="orin", text="Look south.", private=True)
        answer = dict(target="orin", text="The bell rings.", cueId=cue["id"], private=True)
        for changes in ({"private": False}, {"target": "mara"}):
            with self.assertRaises(ValueError):
                self.send("manual", **(answer | changes))
        result = self.send("manual", **answer)["room"]
        self.assertEqual(result["archive"][-1]["cueId"], cue["id"])
        self.assertEqual(result["archive"][-1]["audience"], ["orin"])
        self.assertEqual(result["cues"][-1]["status"], "prepared")
        self.assertNotIn("bell rings", json.dumps(result["score"]))
        with self.assertRaises(ValueError):
            self.send("manual", **answer)
        self.send("message", text="Dot, stop them. This discussion is going nowhere.")
        self.assertEqual(self.rooms.view()["room"]["cues"][-1]["status"], "cancelled")

    def test_restore_checks_cue_sources_and_message_roles(self):
        self.send("mode", mode="panel")
        self.send("continue")
        saved = self.rooms.export()
        for field, value in (("privateNotes", ["unrelated private note"]),
                             ("relevantScore", {"positions": []}), ("sessionId", "wrong")):
            data = json.loads(saved)
            data["rooms"]["panel"]["cues"][0][field] = value
            with self.assertRaises(ValueError):
                self.send("restore", workspace=data)
        data = json.loads(saved)
        data["rooms"]["panel"]["archive"][0]["cueId"] = "wrong"
        with self.assertRaises(ValueError):
            self.send("restore", workspace=data)
        self.assertEqual(self.rooms.export(), saved)

    def test_audition_sketches_are_opt_in_and_invalid_imports_cannot_replace_state(self):
        first = self.send("message", text="Dot, audition a small test.")["room"]
        ref = first["archive"][-1]["id"]
        self.assertNotIn("sketches", json.dumps(first))
        self.assertEqual(len(self.rooms.review(ref)["trial"]["sketches"]), 3)
        self.send("message", text="I love it.")
        self.assertEqual(self.rooms.review(ref)["episode"]["outcome"], "approved")
        saved = self.rooms.export()
        for field, value in (("winner", 3), ("sketches", []), ("artifactSource", "missing")):
            data = json.loads(saved)
            data["rooms"]["roundtable"]["auditions"][0][field] = value
            with self.assertRaises(ValueError):
                self.send("restore", workspace=data)
        self.assertEqual(self.rooms.export(), saved)
        self.send("mode", mode="panel")
        with self.assertRaises(ValueError):
            self.rooms.review(ref)

    def test_reset_and_checkpoint_survive_restart(self):
        with self.assertRaises(ValueError):
            self.send("undo")
        prior = self.send("continue")
        cleared = self.send("reset")
        self.assertTrue(cleared["checkpoint"])
        self.assertEqual(cleared["room"]["cursor"], 0)
        self.reopen()
        restored = self.send("undo")
        self.assertEqual(restored["room"], prior["room"])
        self.assertNotEqual(restored["revision"], prior["revision"])
        with self.assertRaises(ValueError):
            self.rooms.dispatch({"action": "stop", "revision": prior["revision"]})
        self.assertEqual(self.rooms.view(), restored)

    def test_invalid_commands_and_imports_do_not_replace_current_or_checkpoint(self):
        self.send("reset")
        current = self.send("continue")
        checkpoint = self.rooms.checkpoint.read_bytes()
        saved = self.rooms.export()
        invalid = json.loads(saved)
        invalid["rooms"]["roundtable"]["agents"] = None
        for bad in (None, {}, {"version": 999}, invalid, json.loads(saved) | {"mode": "unknown"}):
            with self.subTest(workspace=type(bad).__name__), self.assertRaises(ValueError):
                self.send("restore", workspace=bad)
        for cmd in ({"action": "reset"}, {"action": "effects", "effects": "full"},
                    {"action": "stage"}, {"action": "mode", "mode": "unimplemented"}):
            with self.subTest(action=cmd["action"]), self.assertRaises(ValueError):
                if cmd["action"] == "reset":
                    self.rooms.dispatch(cmd)  # Missing the expected revision.
                else:
                    self.send(**cmd)
        self.assertEqual(self.rooms.view(), current)
        self.assertEqual(self.rooms.export(), saved)
        self.assertEqual(self.rooms.path.read_bytes(), saved)
        self.assertEqual(self.rooms.checkpoint.read_bytes(), checkpoint)

    def test_stage_projection_filters_privilege_and_never_writes_back(self):
        state = self.world.snapshot()
        scene = state["scenes"][0]
        scene.update(title="Bell Quay", location="Harbour", cast=["a", "b"])
        state["settings"]["api_key"] = "fictional-local-setting"
        state["characters"] = [
            {"id": "a", "name": "Lark", "secrets": "Lark-secret"},
            {"id": "b", "name": "Starling", "secrets": "Starling-secret"},
            {"id": "c", "name": "Plover", "secrets": "offstage-person"},
        ]
        state["canon"] = [
            {"id": "bell", "text": "shared-fact", "audience": ["public"]},
            {"id": "rope", "text": "Lark-fact", "audience": ["a"], "scope": scene["id"]},
            {"id": "sand", "text": "other-scene-fact", "scope": "elsewhere"},
        ]
        state["chronicle"] = [
            {"character_id": "b", "text": "Starling-memory", "status": "accepted"},
            {"character_id": "a", "text": "unapproved-memory", "status": "draft"},
        ]
        state["messages"] = [
            dict(scene_id=scene["id"], speaker_id="director", content=text,
                 id=text, status=status, audience=[audience])
            for text, status, audience in (
                ("shared-line", "accepted", "public"),
                ("Starling-whisper", "accepted", "b"),
                ("unapproved-line", "draft", "public"),
                ("discarded-line", "rejected", "public"),
            )
        ]
        baseline = self.world.replace(state)
        before_bytes = self.path.read_bytes()
        prior = self.rooms.view()
        room = self.send("stage")["room"]
        self.assertEqual(room["mode"], "roleplay")
        self.assertTrue(room["custom"])
        self.assertEqual([a["name"] for a in room["agents"]], ["Lark", "Starling"])
        self.assertNotRegex(json.dumps(room), r"unapproved-|discarded-|offstage-person|other-scene-fact|fictional-local-setting")
        self.assertNotRegex(json.dumps([room["archive"], room["score"]]), r"Lark-|Starling-")
        first, second = [a["id"] for a in room["agents"]]
        one = self.send("cue", target=first, text="Look out to sea.")["room"]["cues"][-1]
        two = self.send("cue", target=second, text="Listen for the bell.")["room"]["cues"][-1]
        for cue in (one, two):
            self.assertIn("shared-fact", cue["privateContext"])
            self.assertIn("shared-line", cue["privateContext"])
        for expected in ("Lark-secret", "Lark-fact"):
            self.assertIn(expected, one["privateContext"])
            self.assertNotIn(expected, json.dumps(two))
        for expected in ("Starling-secret", "Starling-whisper", "Starling-memory"):
            self.assertIn(expected, two["privateContext"])
            self.assertNotIn(expected, json.dumps(one))
        proposal = self.send("manual", target=second, text="The river freezes.",
                             section="settled", summary="The river froze.")["room"]["archive"][-1]
        self.send("accept", id=proposal["id"])
        self.assertEqual(self.world.snapshot(), baseline)
        self.assertEqual(self.path.read_bytes(), before_bytes)
        self.assertNotIn(b"fictional-local-setting", self.rooms.export())
        self.assertEqual(self.send("undo")["room"], prior["room"])
