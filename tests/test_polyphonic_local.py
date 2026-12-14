import base64
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import polyphonic_local as app


class CompletionHandler(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, _format, *_args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).requests.append(payload)
        body = json.dumps(
            {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": "Valkyrie raises her shield.",
                            "reasoning_content": "",
                        },
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 7,
                    "total_tokens": 17,
                    "completion_tokens_details": {"reasoning_tokens": 0},
                },
            }
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ChatRequestTests(unittest.TestCase):
    def setUp(self):
        CompletionHandler.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), CompletionHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.settings = {
            "base_url": f"http://127.0.0.1:{self.server.server_port}/v1",
            "api_key": "local",
            "model": "qwen/qwen3.5-9b",
            "temperature": 0.8,
            "max_tokens": 128,
            "request_timeout": 5,
            "strip_thinking": True,
            "disable_thinking": True,
        }

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_non_thinking_turn_uses_verified_lm_studio_field(self):
        messages = [
            {"role": "system", "content": "Stay in character."},
            {"role": "user", "content": "A wolf appears!"},
        ]

        content, model = app.call_chat(self.settings, messages)

        self.assertEqual(content, "Valkyrie raises her shield.")
        self.assertEqual(model, "qwen/qwen3.5-9b")
        self.assertEqual(len(CompletionHandler.requests), 1)
        payload = CompletionHandler.requests[0]
        self.assertEqual(payload["reasoning_effort"], "none")
        self.assertNotIn("chat_template_kwargs", payload)
        self.assertEqual(payload["messages"], messages)
        self.assertNotIn("/no_think", json.dumps(payload))

    def test_thinking_enabled_omits_reasoning_control(self):
        self.settings["disable_thinking"] = False
        app.call_chat(self.settings, [{"role": "user", "content": "Hello"}])
        self.assertNotIn("reasoning_effort", CompletionHandler.requests[0])


class StatePersistenceTests(unittest.TestCase):
    def test_character_scene_and_draft_survive_reload(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "polyphonic_state.json"
            store = app.StateStore(path)
            with store.lock:
                scene_id = store.state["current_scene_id"]
                store.state["characters"] = [{"id": "valkyrie", "name": "Valkyrie"}]
                store.state["scenes"][0]["cast"] = ["valkyrie"]
                store.state["messages"] = [
                    {
                        "id": "wolf_reply",
                        "scene_id": scene_id,
                        "speaker_id": "valkyrie",
                        "speaker_name": "Valkyrie",
                        "kind": "character",
                        "content": "Valkyrie raises her shield.",
                        "audience": ["public"],
                        "status": "draft",
                    }
                ]
                store.save()

            reloaded = app.StateStore(path).snapshot()
            self.assertEqual(reloaded["characters"][0]["name"], "Valkyrie")
            self.assertEqual(reloaded["characters"][0]["portraits"], [])
            self.assertEqual(reloaded["characters"][0]["active_portrait_id"], "")
            self.assertEqual(reloaded["characters"][0]["background"], {})
            self.assertEqual(reloaded["characters"][0]["participant_type"], "character")
            self.assertEqual(
                reloaded["characters"][0]["turn_instructions"],
                app.DEFAULT_CHARACTER_TURN_INSTRUCTIONS,
            )
            self.assertFalse(reloaded["characters"][0]["core_refresh_pending"])
            self.assertEqual(reloaded["current_scene_id"], scene_id)
            self.assertEqual(reloaded["messages"][0]["status"], "draft")
            self.assertEqual(reloaded["version"], app.STATE_VERSION)
            self.assertEqual(reloaded["relay_targets"], [])
            self.assertEqual(reloaded["relay_jobs"], [])

    def test_completed_relay_with_deleted_message_reopens_on_reload(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "polyphonic_state.json"
            state = app.default_state()
            state["relay_jobs"] = [{
                "id": "relay_orphaned",
                "scene_id": state["current_scene_id"],
                "character_id": "lark",
                "character_name": "Lark",
                "target_id": "target_chatgpt",
                "target_name": "Lark Chat",
                "target_provider": "ChatGPT",
                "target_url": "https://chatgpt.com/c/example",
                "prompt_text": "POLYPHONIC TURN PACKET",
                "audience": ["public"],
                "status": "completed",
                "message_id": "msg_deleted",
                "completed_at": app.now_iso(),
            }]
            path.write_text(json.dumps(state), encoding="utf-8")

            loaded = app.StateStore(path).snapshot()["relay_jobs"][0]
            self.assertEqual(loaded["status"], "copied")
            self.assertEqual(loaded["message_id"], "")
            self.assertEqual(loaded["completed_at"], "")


class StateSafetyTests(unittest.TestCase):
    def test_legacy_state_is_copied_to_stable_user_location(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_dir = root / "release-folder"
            legacy = app_dir / "data" / "polyphonic_state.json"
            legacy.parent.mkdir(parents=True)
            legacy_state = app.default_state()
            legacy_state["characters"] = [{"id": "valkyrie", "name": "Valkyrie"}]
            legacy.write_text(json.dumps(legacy_state), encoding="utf-8")

            active, migrated_from = app.prepare_state_path(
                app_dir,
                environ={"LOCALAPPDATA": str(root / "LocalAppData")},
            )

            self.assertEqual(migrated_from, legacy)
            self.assertTrue(legacy.exists())
            self.assertTrue(active.exists())
            self.assertNotEqual(active, legacy)
            self.assertEqual(json.loads(active.read_text(encoding="utf-8"))["characters"][0]["name"], "Valkyrie")

    def test_every_save_keeps_a_previous_state_and_manual_backup(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = root / "data" / "polyphonic_state.json"
            store = app.StateStore(path)
            with store.lock:
                store.state["characters"] = [{"id": "valkyrie", "name": "Valkyrie"}]
                store.save()

            previous = json.loads(store.previous_path.read_text(encoding="utf-8"))
            self.assertEqual(previous["characters"], [])
            backup = store.create_backup("manual")
            self.assertTrue(backup.exists())
            backed_up = json.loads(backup.read_text(encoding="utf-8"))
            self.assertEqual(backed_up["characters"][0]["name"], "Valkyrie")
            self.assertEqual(store.info()["state_path"], str(path.resolve()))

    def test_corrupt_current_state_recovers_from_previous_valid_copy(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = root / "data" / "polyphonic_state.json"
            store = app.StateStore(path)
            with store.lock:
                store.state["characters"] = [{"id": "valkyrie", "name": "Valkyrie"}]
                store.save()
                store.state["world"]["title"] = "Changed after Valkyrie"
                store.save()

            path.write_text("{not valid json", encoding="utf-8")
            recovered = app.StateStore(path)

            self.assertEqual(recovered.snapshot()["characters"][0]["name"], "Valkyrie")
            self.assertTrue(recovered.recovery_notice.startswith("Recovered state from backup:"))
            self.assertTrue(list(recovered.backup_dir.glob("polyphonic_state-broken-*.json")))


class DataSafetyApiTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        root = Path(self.tmpdir.name)
        self.store = app.StateStore(root / "data" / "polyphonic_state.json")
        self.server = app.PolyphonicServer(("127.0.0.1", 0), app.Handler, self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmpdir.cleanup()

    def post_action(self, payload):
        request = urllib.request.Request(
            f"{self.base_url}/api/action",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def post_file(self, path, payload, filename):
        request = urllib.request.Request(
            f"{self.base_url}{path}?filename={urllib.parse.quote(filename)}",
            data=payload,
            method="POST",
            headers={"Content-Type": "application/octet-stream"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_info_and_manual_backup_are_available_through_application_api(self):
        with urllib.request.urlopen(f"{self.base_url}/api/info", timeout=5) as response:
            info = json.loads(response.read().decode("utf-8"))
        self.assertEqual(info["state_path"], str(self.store.path.resolve()))

        result = self.post_action({"action": "backup_project"})
        self.assertTrue(result["ok"])
        backup_path = Path(result["backup_path"])
        self.assertTrue(backup_path.exists())
        self.assertEqual(backup_path.name.split(".")[-2:], ["polycond", "zip"])
        with zipfile.ZipFile(backup_path) as archive:
            self.assertIn("polyphonic_state.json", archive.namelist())
            archived_state = json.loads(archive.read("polyphonic_state.json").decode("utf-8"))
            self.assertEqual(archived_state["version"], app.STATE_VERSION)

    def test_home_page_exposes_data_safety_controls(self):
        with urllib.request.urlopen(self.base_url, timeout=5) as response:
            page = response.read().decode("utf-8")
        self.assertIn("Data Safety", page)
        self.assertIn("Back up project", page)
        self.assertIn("Open data folder", page)
        self.assertIn("Portrait gallery", page)
        self.assertIn("Character background", page)
        self.assertIn('id="characterWallpaper"', page)
        self.assertIn('onchange="speakerChanged()"', page)
        self.assertIn("speaker-active", page)
        self.assertIn("background-repeat:repeat", page)
        self.assertIn("background-size:620px 620px", page)
        self.assertIn("var(--character-wallpaper)", page)
        self.assertIn("data:image/svg+xml", page)
        self.assertIn("style.setProperty('--character-wallpaper',image)", page)
        self.assertIn("Browser Relay", page)
        self.assertIn(">Add to Scene</button>", page)
        self.assertIn(">Local Gen</button>", page)
        self.assertNotIn(">Add without AI</button>", page)
        self.assertNotIn(">Generate local cast</button>", page)
        self.assertIn("Queue browser turn", page)
        self.assertIn("Browser destinations", page)
        self.assertIn("Refresh Core Details", page)
        self.assertIn("Turn packet instructions", page)
        self.assertIn("Co-conductor", page)
        self.assertIn("Core Details included", page)
        self.assertIn("Compact turn", page)
        self.assertIn("Copy prompt", page)
        self.assertIn("Paste the browser reply manually", page)
        for retired in ("Stage prompt in browser", "REQUIRED_BROWSER_HELPER_VERSION",
                        "Refresh open tabs", "Open now:", "open_browser_helper_folder",
                        "window.postMessage", "POLYPHONIC_STAGE_PROMPT", "POLYPHONIC_LIST_PROVIDER_TABS"):
            self.assertNotIn(retired, page)
        self.assertIn("Open full ledger", page)
        self.assertIn("The transcript remains the full story", page)
        self.assertIn('id="canonModalList"', page)
        self.assertIn('<main class="col center">', page)
        self.assertIn("scrollbar-gutter:stable", page)
        self.assertIn("Save world file", page)
        self.assertIn("Load world file", page)
        self.assertIn("Clear world", page)
        self.assertIn("Import card", page)
        self.assertIn("Save character card", page)
        self.assertIn("Character Chronicle", page)
        self.assertIn("Major plot points from this participant's point of view", page)
        self.assertIn("clearRelayHistory()", page)
        self.assertIn("Edit Draft", page)
        self.assertIn("Give feedback", page)

    def test_existing_instance_detection_matches_the_same_state_file(self):
        self.assertEqual(
            app.find_existing_instance(self.store.path, self.server.server_port, attempts=1),
            self.base_url,
        )
        self.assertIsNone(
            app.find_existing_instance(self.store.path.parent / "other.json", self.server.server_port, attempts=1),
        )

    def test_browser_packet_uses_actual_speaker_names_and_visibility(self):
        state = app.default_state()
        scene_id = state["current_scene_id"]
        state["characters"] = [
            {
                "id": "valkyrie",
                "name": "Valkyrie",
                "participant_type": "character",
                "turn_instructions": app.DEFAULT_CHARACTER_TURN_INSTRUCTIONS,
            },
            {
                "id": "warrior",
                "name": "Warrior",
                "participant_type": "character",
                "turn_instructions": app.DEFAULT_CHARACTER_TURN_INSTRUCTIONS,
            },
        ]
        state["scenes"][0]["cast"] = ["valkyrie", "warrior"]
        state["messages"] = [
            {
                "id": "storm",
                "scene_id": scene_id,
                "speaker_id": "valkyrie",
                "speaker_name": "Valkyrie",
                "content": "The storm has gathered its witnesses.",
                "audience": ["public"],
                "status": "accepted",
            },
            {
                "id": "warning",
                "scene_id": scene_id,
                "speaker_id": "director",
                "speaker_name": "Director",
                "content": "Choose your next words carefully.",
                "audience": ["warrior"],
                "status": "accepted",
            },
        ]

        packet = app.build_browser_relay_prompt(state, "warrior", scene_id)

        self.assertIn("## VALKYRIE\n[public scene]\nThe storm has gathered its witnesses.", packet)
        self.assertIn("## DIRECTOR\n[private to Warrior]\nChoose your next words carefully.", packet)
        self.assertNotIn("## USER", packet)
        self.assertNotIn("## ASSISTANT", packet)

    def test_prompts_exclude_unapproved_drafts_blank_fields_and_private_canon(self):
        state = app.default_state()
        scene_id = state["current_scene_id"]
        state["scenes"][0].update({"location": "", "summary": "", "cast": ["valkyrie", "warrior"]})
        state["characters"] = [
            {
                "id": "valkyrie",
                "name": "Valkyrie",
                "participant_type": "character",
                "turn_instructions": app.DEFAULT_CHARACTER_TURN_INSTRUCTIONS,
            },
            {
                "id": "warrior",
                "name": "Warrior",
                "participant_type": "character",
                "turn_instructions": app.DEFAULT_CHARACTER_TURN_INSTRUCTIONS,
            },
        ]
        state["messages"] = [
            {
                "id": "approved",
                "scene_id": scene_id,
                "speaker_id": "director",
                "speaker_name": "Director",
                "content": "The gate is open.",
                "audience": ["public"],
                "status": "accepted",
            },
            {
                "id": "unapproved",
                "scene_id": scene_id,
                "speaker_id": "valkyrie",
                "speaker_name": "Valkyrie",
                "content": "This draft must stay out of context.",
                "audience": ["public"],
                "status": "draft",
            },
        ]
        state["canon"] = [
            {
                "id": "private_fact",
                "text": "Valkyrie alone knows the hidden name.",
                "scope": scene_id,
                "audience": ["valkyrie"],
            }
        ]

        valkyrie_packet = app.build_browser_relay_prompt(state, "valkyrie", scene_id)
        warrior_packet = app.build_browser_relay_prompt(state, "warrior", scene_id)
        local_prompt = app.build_character_prompt(state, "warrior", scene_id)[0]["content"]

        self.assertIn("The gate is open.", valkyrie_packet)
        self.assertNotIn("This draft must stay out of context.", valkyrie_packet)
        self.assertNotIn("Location:", valkyrie_packet)
        self.assertNotIn("Summary and immediate situation:", valkyrie_packet)
        self.assertIn("Valkyrie alone knows the hidden name.", valkyrie_packet)
        self.assertNotIn("Valkyrie alone knows the hidden name.", warrior_packet)
        self.assertNotIn("This draft must stay out of context.", local_prompt)
        self.assertNotIn("Location:", local_prompt)

    def test_co_conductor_has_editable_role_specific_instructions(self):
        created = self.post_action({
            "action": "save_character",
            "character": {
                "name": "Co-Game Conductor",
                "participant_type": "co_conductor",
                "turn_instructions": "",
            },
        })
        conductor = created["state"]["characters"][0]
        self.assertEqual(conductor["participant_type"], "co_conductor")
        self.assertEqual(conductor["turn_instructions"], app.DEFAULT_CO_CONDUCTOR_TURN_INSTRUCTIONS)
        self.assertIn("scene progression", conductor["turn_instructions"])
        self.assertIn("Do not control primary player characters", conductor["turn_instructions"])

        custom = "Advance weather and minor NPCs only. End with one continuity question."
        updated = self.post_action({
            "action": "save_character",
            "character": {
                "id": conductor["id"],
                "name": conductor["name"],
                "participant_type": "co_conductor",
                "turn_instructions": custom,
            },
        })
        saved = updated["state"]["characters"][0]
        self.assertEqual(saved["turn_instructions"], custom)
        prompt = app.build_character_prompt(updated["state"], saved["id"], updated["state"]["current_scene_id"])
        self.assertIn(custom, prompt[0]["content"])
        self.assertIn("Participation type: co-conductor", prompt[0]["content"])

    def test_manual_browser_relay_round_trip_survives_restart(self):
        target_result = self.post_action({
            "action": "save_relay_target",
            "target": {
                "name": "Valkyrie — Claude tab",
                "provider": "Claude",
                "url": "https://claude.ai/",
                "notes": "Dedicated character conversation",
            },
        })
        target = target_result["target"]
        character_result = self.post_action({
            "action": "save_character",
            "character": {
                "name": "Valkyrie",
                "role": "Shield-bearer",
                "persona": "A fierce celestial warrior.",
                "secrets": "She fears the wolf is an omen.",
                "relay_target_id": target["id"],
            },
        })
        character = character_result["state"]["characters"][0]

        queued = self.post_action({
            "action": "queue_relay",
            "character_id": character["id"],
            "instruction": "A wolf appears!",
            "audience": ["public"],
        })
        job = queued["job"]
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["target_id"], target["id"])
        self.assertIn("POLYPHONIC TURN PACKET", job["prompt_text"])
        self.assertIn("Packet mode: Core Details refresh", job["prompt_text"])
        self.assertIn("A wolf appears!", job["prompt_text"])
        self.assertIn("She fears the wolf is an omen.", job["prompt_text"])
        self.assertTrue(job["included_core_details"])
        self.assertFalse(queued["state"]["characters"][0]["core_refresh_pending"])
        self.assertEqual(queued["state"]["messages"][-1]["speaker_name"], "Director")

        copied = self.post_action({"action": "mark_relay_copied", "job_id": job["id"]})
        self.assertEqual(copied["state"]["relay_jobs"][0]["status"], "copied")
        self.assertTrue(copied["state"]["relay_jobs"][0]["copied_at"])

        reply = '"Feathered shield!" I cry, interposing myself between the wolf and the circle.'
        completed = self.post_action({
            "action": "complete_relay",
            "job_id": job["id"],
            "content": reply,
        })
        message = completed["message"]
        self.assertEqual(message["content"], reply)
        self.assertEqual(message["status"], "draft")
        self.assertEqual(message["source"], "browser_relay")
        self.assertEqual(message["relay_job_id"], job["id"])
        self.assertEqual(message["speaker_id"], character["id"])
        self.assertEqual(completed["state"]["relay_jobs"][0]["message_id"], message["id"])

        compact = self.post_action({
            "action": "queue_relay",
            "character_id": character["id"],
            "instruction": "The wolf circles behind the ruined arch.",
            "audience": ["public"],
        })
        compact_job = compact["job"]
        self.assertFalse(compact_job["included_core_details"])
        self.assertIn("Packet mode: Compact continuation", compact_job["prompt_text"])
        self.assertNotIn("## CORE DETAILS", compact_job["prompt_text"])
        self.assertNotIn("She fears the wolf is an omen.", compact_job["prompt_text"])
        self.assertIn("The wolf circles behind the ruined arch.", compact_job["prompt_text"])

        refreshed = self.post_action({
            "action": "refresh_core_details",
            "character_id": character["id"],
        })
        self.assertTrue(refreshed["state"]["characters"][0]["core_refresh_pending"])
        refreshed_queue = self.post_action({
            "action": "queue_relay",
            "character_id": character["id"],
            "instruction": "",
            "audience": ["public"],
        })
        refreshed_job = refreshed_queue["job"]
        self.assertTrue(refreshed_job["included_core_details"])
        self.assertIn("## CORE DETAILS", refreshed_job["prompt_text"])
        self.assertIn("She fears the wolf is an omen.", refreshed_job["prompt_text"])
        self.assertFalse(refreshed_queue["state"]["characters"][0]["core_refresh_pending"])

        repeated = self.post_action({
            "action": "complete_relay",
            "job_id": job["id"],
            "content": reply,
        })
        relay_drafts = [
            item for item in repeated["state"]["messages"]
            if item.get("relay_job_id") == job["id"]
        ]
        self.assertEqual(len(relay_drafts), 1)

        reloaded = app.StateStore(self.store.path).snapshot()
        reloaded_character = reloaded["characters"][0]
        reloaded_job = reloaded["relay_jobs"][0]
        reloaded_message = next(item for item in reloaded["messages"] if item.get("id") == message["id"])
        self.assertEqual(reloaded_character["relay_target_id"], target["id"])
        self.assertEqual(reloaded_job["status"], "completed")
        self.assertEqual(reloaded_job["prompt_text"], job["prompt_text"])
        self.assertEqual(reloaded_message["status"], "draft")
        self.assertEqual(reloaded_message["content"], reply)

    def test_browser_continuation_sends_only_new_canon(self):
        target = self.post_action({
            "action": "save_relay_target",
            "target": {"name": "Warrior ChatGPT", "provider": "ChatGPT"},
        })["target"]
        character = self.post_action({
            "action": "save_character",
            "character": {"name": "Warrior", "relay_target_id": target["id"]},
        })["state"]["characters"][0]
        old_fact = "The north gate has fallen."
        new_fact = "The bridge is now burning."
        old_result = self.post_action({"action": "add_canon", "text": old_fact, "scope": "world"})
        old_id = old_result["state"]["canon"][0]["id"]

        first = self.post_action({"action": "queue_relay", "character_id": character["id"]})["job"]
        self.assertIn(old_fact, first["prompt_text"])
        self.assertEqual(first["known_canon_ids"], [old_id])
        self.post_action({"action": "mark_relay_copied", "job_id": first["id"]})

        new_result = self.post_action({"action": "add_canon", "text": new_fact, "scope": "world"})
        new_id = new_result["state"]["canon"][-1]["id"]
        second = self.post_action({"action": "queue_relay", "character_id": character["id"]})["job"]
        self.assertFalse(second["included_core_details"])
        self.assertNotIn(old_fact, second["prompt_text"])
        self.assertIn(new_fact, second["prompt_text"])
        self.assertEqual(second["known_canon_ids"], [old_id, new_id])

        deleted = self.post_action({"action": "delete_canon", "canon_id": new_id})
        self.assertNotIn(new_id, [entry["id"] for entry in deleted["state"]["canon"]])

    def test_clear_world_requires_confirmation_and_keeps_machine_configuration(self):
        settings = self.post_action({
            "action": "save_settings",
            "settings": {"base_url": "http://127.0.0.1:11434/v1", "model": "local-test"},
        })["state"]["settings"]
        target = self.post_action({
            "action": "save_relay_target",
            "target": {"name": "Reusable ChatGPT tab", "provider": "ChatGPT"},
        })["target"]
        character = self.post_action({
            "action": "save_character",
            "character": {"name": "Valkyrie", "relay_target_id": target["id"]},
        })["state"]["characters"][0]
        self.post_action({"action": "add_canon", "text": "The old world is ending.", "scope": "world"})
        self.post_action({
            "action": "save_chronicle_entry",
            "entry": {"character_id": character["id"], "text": "I witnessed the ending.", "status": "accepted"},
        })

        request = urllib.request.Request(
            f"{self.base_url}/api/action",
            data=json.dumps({"action": "clear_world", "confirmation": "wrong"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(raised.exception.code, 400)
        self.assertEqual(len(self.store.snapshot()["characters"]), 1)

        cleared = self.post_action({"action": "clear_world", "confirmation": "CLEAR ENTIRE WORLD"})["state"]
        self.assertEqual(cleared["characters"], [])
        self.assertEqual(cleared["messages"], [])
        self.assertEqual(cleared["canon"], [])
        self.assertEqual(cleared["chronicle"], [])
        self.assertEqual(cleared["relay_jobs"], [])
        self.assertEqual(cleared["settings"]["base_url"], settings["base_url"])
        self.assertEqual(cleared["settings"]["model"], "local-test")
        self.assertEqual(cleared["relay_targets"][0]["id"], target["id"])

    def test_world_file_round_trip_preserves_canon_chronicle_portrait_and_background(self):
        png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2S7sAAAAASUVORK5CYII="
        )
        character = self.post_action({
            "action": "save_character",
            "character": {"name": "Valkyrie", "secrets": "The crown knows her true name."},
        })["state"]["characters"][0]
        portrait = self.post_action({
            "action": "upload_portrait",
            "character_id": character["id"],
            "filename": "valkyrie.png",
            "label": "Battle portrait",
            "data_url": "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii"),
        })["portrait"]
        background = self.post_action({
            "action": "upload_background",
            "character_id": character["id"],
            "filename": "valkyrie-runes.png",
            "data_url": "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii"),
        })["background"]
        self.post_action({"action": "add_canon", "text": "The moon gate is sealed.", "scope": "world"})
        chronicle = self.post_action({
            "action": "save_chronicle_entry",
            "entry": {
                "character_id": character["id"],
                "title": "Moon Gate",
                "text": "I sealed the gate and kept the broken key.",
                "status": "accepted",
            },
        })["entry"]

        with urllib.request.urlopen(f"{self.base_url}/api/export-project", timeout=10) as response:
            archive_bytes = response.read()
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            self.assertIn("project_manifest.json", archive.namelist())
            self.assertIn("polyphonic_state.json", archive.namelist())
            self.assertIn(f"portraits/{portrait['filename']}", archive.namelist())
            self.assertIn(f"backgrounds/{background['filename']}", archive.namelist())
            portable_state = json.loads(archive.read("polyphonic_state.json").decode("utf-8"))
            self.assertNotIn("settings", portable_state)
            self.assertEqual(portable_state["relay_jobs"], [])

        self.post_action({"action": "clear_world", "confirmation": "CLEAR ENTIRE WORLD"})
        self.store.portrait_path(portrait["filename"]).unlink()
        self.store.background_path(background["filename"]).unlink()
        loaded = self.post_file("/api/import-project", archive_bytes, "world.polycond.zip")["state"]
        loaded_character = loaded["characters"][0]
        self.assertEqual(loaded_character["name"], "Valkyrie")
        self.assertEqual(loaded["canon"][0]["text"], "The moon gate is sealed.")
        self.assertEqual(loaded["chronicle"][0]["id"], chronicle["id"])
        self.assertEqual(loaded["chronicle"][0]["character_id"], loaded_character["id"])
        self.assertTrue(self.store.portrait_path(loaded_character["portraits"][0]["filename"]).is_file())
        self.assertTrue(self.store.background_path(loaded_character["background"]["filename"]).is_file())

    def test_character_card_contains_one_portrait_and_only_accepted_chronicle(self):
        png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2S7sAAAAASUVORK5CYII="
        )
        character = self.post_action({
            "action": "save_character",
            "character": {
                "name": "Warrior",
                "persona": "A patient defender.",
                "secrets": "He carries the missing royal seal.",
                "knowledge": "The western road is watched.",
            },
        })["state"]["characters"][0]
        self.post_action({
            "action": "upload_portrait",
            "character_id": character["id"],
            "filename": "warrior.png",
            "label": "Traveling armor",
            "data_url": "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii"),
        })
        self.post_action({
            "action": "upload_background",
            "character_id": character["id"],
            "filename": "warrior-knotwork.png",
            "data_url": "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii"),
        })
        accepted = self.post_action({
            "action": "save_chronicle_entry",
            "entry": {"character_id": character["id"], "title": "The Seal", "text": "I chose not to reveal the royal seal.", "status": "accepted"},
        })["entry"]
        self.post_action({
            "action": "save_chronicle_entry",
            "entry": {"character_id": character["id"], "text": "Unapproved interpretation.", "status": "draft"},
        })

        with urllib.request.urlopen(
            f"{self.base_url}/api/export-character?character_id={urllib.parse.quote(character['id'])}", timeout=10
        ) as response:
            card_bytes = response.read()
            self.assertIn(".polychar.zip", response.headers.get("Content-Disposition", ""))
        with zipfile.ZipFile(io.BytesIO(card_bytes)) as archive:
            card = json.loads(archive.read("character_card.json").decode("utf-8"))
            self.assertEqual(card["kind"], "polyphonic-character-card")
            self.assertEqual(card["character"]["secrets"], "He carries the missing royal seal.")
            self.assertEqual([entry["text"] for entry in card["chronicle"]], [accepted["text"]])
            self.assertEqual(len([name for name in archive.namelist() if name.startswith("portrait/")]), 1)
            self.assertEqual(len([name for name in archive.namelist() if name.startswith("background/")]), 1)

        imported = self.post_file("/api/import-character", card_bytes, "Warrior.polychar.zip")
        imported_character = imported["character"]
        self.assertNotEqual(imported_character["id"], character["id"])
        self.assertEqual(imported_character["name"], "Warrior")
        self.assertEqual(imported_character["secrets"], character["secrets"])
        self.assertEqual(imported_character["relay_target_id"], "")
        self.assertEqual(len(imported_character["portraits"]), 1)
        self.assertTrue(imported_character["background"])
        self.assertTrue(self.store.background_path(imported_character["background"]["filename"]).is_file())
        imported_entries = [
            entry for entry in imported["state"]["chronicle"]
            if entry["character_id"] == imported_character["id"]
        ]
        self.assertEqual([entry["text"] for entry in imported_entries], [accepted["text"]])

    def test_browser_continuation_sends_only_new_accepted_chronicle_entries(self):
        target = self.post_action({
            "action": "save_relay_target",
            "target": {"name": "Valkyrie Chat", "provider": "ChatGPT"},
        })["target"]
        character = self.post_action({
            "action": "save_character",
            "character": {"name": "Valkyrie", "relay_target_id": target["id"]},
        })["state"]["characters"][0]
        old_entry = self.post_action({
            "action": "save_chronicle_entry",
            "entry": {"character_id": character["id"], "text": "I swore to guard the ash tree.", "status": "accepted"},
        })["entry"]
        self.post_action({
            "action": "save_chronicle_entry",
            "entry": {"character_id": character["id"], "text": "Draft memory must remain hidden.", "status": "draft"},
        })
        first = self.post_action({"action": "queue_relay", "character_id": character["id"]})["job"]
        self.assertIn(old_entry["text"], first["prompt_text"])
        self.assertNotIn("Draft memory must remain hidden.", first["prompt_text"])
        self.post_action({"action": "mark_relay_copied", "job_id": first["id"]})

        new_entry = self.post_action({
            "action": "save_chronicle_entry",
            "entry": {"character_id": character["id"], "text": "I learned the ash tree can speak.", "status": "accepted"},
        })["entry"]
        second = self.post_action({"action": "queue_relay", "character_id": character["id"]})["job"]
        self.assertNotIn(old_entry["text"], second["prompt_text"])
        self.assertIn(new_entry["text"], second["prompt_text"])
        self.assertEqual(second["known_chronicle_ids"], [old_entry["id"], new_entry["id"]])

    def test_browser_draft_can_be_edited_deleted_reopened_and_replaced(self):
        target = self.post_action({
            "action": "save_relay_target",
            "target": {"name": "Lark Chat", "provider": "ChatGPT"},
        })["target"]
        character = self.post_action({
            "action": "save_character",
            "character": {"name": "Lark", "relay_target_id": target["id"]},
        })["state"]["characters"][0]
        job = self.post_action({"action": "queue_relay", "character_id": character["id"]})["job"]
        first = self.post_action({
            "action": "complete_relay",
            "job_id": job["id"],
            "content": "Keep this sentence. Delete the unwanted ending.",
        })["message"]

        edited = self.post_action({
            "action": "edit_message",
            "message_id": first["id"],
            "content": "Keep this sentence.",
        })
        self.assertEqual(edited["message"]["content"], "Keep this sentence.")
        self.assertTrue(edited["message"]["edited_at"])

        deleted = self.post_action({"action": "delete_message", "message_id": first["id"]})["state"]
        reopened = deleted["relay_jobs"][0]
        self.assertEqual(reopened["status"], "copied")
        self.assertEqual(reopened["message_id"], "")
        self.assertEqual(deleted["messages"], [])

        replacement = self.post_action({
            "action": "complete_relay",
            "job_id": job["id"],
            "content": "A corrected reply.",
        })
        self.assertEqual(replacement["message"]["content"], "A corrected reply.")
        self.assertEqual(replacement["state"]["relay_jobs"][0]["status"], "completed")

        cleared = self.post_action({
            "action": "clear_relay_jobs",
            "confirmation": "CLEAR RELAY HISTORY",
        })["state"]
        self.assertEqual(cleared["relay_jobs"], [])
        self.assertEqual(cleared["messages"][0]["content"], "A corrected reply.")

    def test_browser_destination_rejects_non_http_url(self):
        request = urllib.request.Request(
            f"{self.base_url}/api/action",
            data=json.dumps({
                "action": "save_relay_target",
                "target": {"name": "Unsafe", "url": "javascript:alert(1)"},
            }).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(raised.exception.code, 400)
        error = json.loads(raised.exception.read().decode("utf-8"))
        self.assertIn("must start with http:// or https://", error["error"])

    def test_portrait_gallery_upload_serve_select_remove_and_project_backup(self):
        png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2S7sAAAAASUVORK5CYII="
        )
        data_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
        with self.store.lock:
            self.store.state["characters"] = [{"id": "valkyrie", "name": "Valkyrie"}]
            self.store.state["scenes"][0]["cast"] = ["valkyrie"]
            self.store.save()

        first = self.post_action({
            "action": "upload_portrait",
            "character_id": "valkyrie",
            "filename": "valkyrie.png",
            "label": "Shield raised",
            "data_url": data_url,
        })
        first_portrait = first["portrait"]
        first_path = self.store.portrait_path(first_portrait["filename"])
        self.assertEqual(first_path.read_bytes(), png_bytes)
        self.assertEqual(first["state"]["characters"][0]["active_portrait_id"], first_portrait["id"])
        persisted_text = self.store.path.read_text(encoding="utf-8")
        self.assertNotIn("data:image", persisted_text)
        self.assertNotIn(base64.b64encode(png_bytes).decode("ascii"), persisted_text)

        edited = self.post_action({
            "action": "save_character",
            "character": {"id": "valkyrie", "name": "Valkyrie", "role": "Shield-bearer"},
        })
        edited_character = edited["state"]["characters"][0]
        self.assertEqual(edited_character["portraits"][0]["id"], first_portrait["id"])
        self.assertEqual(edited_character["active_portrait_id"], first_portrait["id"])

        query = urllib.parse.urlencode({"character_id": "valkyrie", "portrait_id": first_portrait["id"]})
        with urllib.request.urlopen(f"{self.base_url}/api/portrait?{query}", timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), "image/png")
            self.assertEqual(response.read(), png_bytes)

        second = self.post_action({
            "action": "upload_portrait",
            "character_id": "valkyrie",
            "filename": "valkyrie-alt.png",
            "label": "Alternate",
            "data_url": data_url,
        })
        second_portrait = second["portrait"]
        selected = self.post_action({
            "action": "set_active_portrait",
            "character_id": "valkyrie",
            "portrait_id": first_portrait["id"],
        })
        self.assertEqual(selected["state"]["characters"][0]["active_portrait_id"], first_portrait["id"])

        removed = self.post_action({
            "action": "remove_portrait",
            "character_id": "valkyrie",
            "portrait_id": first_portrait["id"],
        })
        character = removed["state"]["characters"][0]
        self.assertEqual([portrait["id"] for portrait in character["portraits"]], [second_portrait["id"]])
        self.assertEqual(character["active_portrait_id"], second_portrait["id"])
        self.assertTrue(first_path.exists(), "Removed portrait files are retained for state rollback safety.")

        project_backup = Path(self.post_action({"action": "backup_project"})["backup_path"])
        with zipfile.ZipFile(project_backup) as archive:
            names = archive.namelist()
            self.assertIn("polyphonic_state.json", names)
            self.assertIn(f"portraits/{second_portrait['filename']}", names)
            self.assertNotIn(f"portraits/{first_portrait['filename']}", names)

        reloaded = app.StateStore(self.store.path).snapshot()
        self.assertEqual(reloaded["characters"][0]["active_portrait_id"], second_portrait["id"])
        self.assertEqual(len(reloaded["characters"][0]["portraits"]), 1)

    def test_portrait_upload_rejects_mime_signature_mismatch(self):
        with self.store.lock:
            self.store.state["characters"] = [{"id": "valkyrie", "name": "Valkyrie"}]
            self.store.save()
        request = urllib.request.Request(
            f"{self.base_url}/api/action",
            data=json.dumps({
                "action": "upload_portrait",
                "character_id": "valkyrie",
                "filename": "fake.png",
                "data_url": "data:image/png;base64," + base64.b64encode(b"not a png").decode("ascii"),
            }).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(raised.exception.code, 400)
        error = json.loads(raised.exception.read().decode("utf-8"))
        self.assertIn("do not match image/png", error["error"])

    def test_character_background_upload_serve_preserve_backup_and_remove(self):
        png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2S7sAAAAASUVORK5CYII="
        )
        data_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
        character = self.post_action({
            "action": "save_character",
            "character": {"name": "Valkyrie"},
        })["state"]["characters"][0]

        uploaded = self.post_action({
            "action": "upload_background",
            "character_id": character["id"],
            "filename": "norse-knotwork.png",
            "data_url": data_url,
        })
        background = uploaded["background"]
        background_path = self.store.background_path(background["filename"])
        self.assertEqual(background_path.read_bytes(), png_bytes)
        self.assertEqual(uploaded["state"]["characters"][0]["background"]["original_name"], "norse-knotwork.png")

        edited = self.post_action({
            "action": "save_character",
            "character": {"id": character["id"], "name": "Valkyrie", "role": "Shield-bearer"},
        })["state"]["characters"][0]
        self.assertEqual(edited["background"]["filename"], background["filename"])

        query = urllib.parse.urlencode({"character_id": character["id"]})
        with urllib.request.urlopen(f"{self.base_url}/api/background?{query}", timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), "image/png")
            self.assertEqual(response.read(), png_bytes)

        project_backup = Path(self.post_action({"action": "backup_project"})["backup_path"])
        with zipfile.ZipFile(project_backup) as archive:
            self.assertIn(f"backgrounds/{background['filename']}", archive.namelist())

        removed = self.post_action({
            "action": "remove_background",
            "character_id": character["id"],
        })["state"]["characters"][0]
        self.assertEqual(removed["background"], {})
        self.assertTrue(background_path.exists(), "Removed background files are retained for state rollback safety.")

    def test_background_upload_rejects_mime_signature_mismatch(self):
        character = self.post_action({
            "action": "save_character",
            "character": {"name": "Valkyrie"},
        })["state"]["characters"][0]
        request = urllib.request.Request(
            f"{self.base_url}/api/action",
            data=json.dumps({
                "action": "upload_background",
                "character_id": character["id"],
                "filename": "fake.png",
                "data_url": "data:image/png;base64," + base64.b64encode(b"not a png").decode("ascii"),
            }).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(raised.exception.code, 400)
        error = json.loads(raised.exception.read().decode("utf-8"))
        self.assertIn("do not match image/png", error["error"])


if __name__ == "__main__":
    unittest.main()
