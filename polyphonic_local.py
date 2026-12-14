#!/usr/bin/env python3
"""
Polyphonic Local
A dependency-free local multi-character conductor for OpenAI-compatible local LLM servers.

Works with:
- LM Studio: http://127.0.0.1:1234/v1
- Ollama OpenAI compatibility: http://127.0.0.1:11434/v1

Python 3.10+; no pip install required.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import copy
import html
import io
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import adjutant
from room_store import RoomStore, LIMIT as ROOM_LIMIT

APP_NAME = "Proxena Pulse"
APP_VERSION = "0.2.0"
STATE_VERSION = 7
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_REQUEST_BYTES = 12 * 1024 * 1024
MAX_PORTRAIT_BYTES = 8 * 1024 * 1024
MAX_BACKGROUND_BYTES = 8 * 1024 * 1024
MAX_PORTABLE_FILE_BYTES = 128 * 1024 * 1024
MAX_PORTABLE_UNPACKED_BYTES = 256 * 1024 * 1024
MAX_TIMESTAMPED_BACKUPS = 30
PROJECT_FILE_VERSION = 1
CHARACTER_CARD_VERSION = 1
PORTRAIT_TYPES = {
    "image/png": (".png", b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": (".jpg", b"\xff\xd8\xff"),
    "image/webp": (".webp", b"RIFF"),
}
RELAY_JOB_STATUSES = {"queued", "copied", "completed", "cancelled"}
PARTICIPANT_TYPES = {"character", "co_conductor"}
DEFAULT_CHARACTER_TURN_INSTRUCTIONS = """This is a character-turn packet from the user's local fiction project.
Treat the section labelled SYSTEM as the role, privacy, and scene instructions for this turn.
Return only the character's final in-scene contribution. Do not discuss the packet, expose reasoning, or add headings."""
DEFAULT_CO_CONDUCTOR_TURN_INSTRUCTIONS = """This is a co-conductor turn packet from the user's local fiction project.
Help manage scene progression, pacing, consequences, environmental events, minor non-player characters, story suggestions, and continuity.
Do not control primary player characters unless the Core Details explicitly permit it.
Return only the co-conductor's contribution or recommendation. Do not discuss the packet, expose reasoning, or add headings."""
DEBUG_ENABLED = os.environ.get("POLYPHONIC_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def timestamp_slug() -> str:
    return datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f")


def default_user_data_dir(environ: Optional[Dict[str, str]] = None, home: Optional[Path] = None) -> Path:
    values = os.environ if environ is None else environ
    override = str(values.get("POLYPHONIC_DATA_DIR", "")).strip()
    if override:
        return Path(override).expanduser()
    local_app_data = str(values.get("LOCALAPPDATA", "")).strip()
    if local_app_data:
        return Path(local_app_data) / APP_NAME
    return (home or Path.home()) / ".local" / "share" / APP_NAME


def prepare_state_path(
    app_dir: Path,
    explicit_path: Optional[Path] = None,
    environ: Optional[Dict[str, str]] = None,
    home: Optional[Path] = None,
) -> Tuple[Path, Optional[Path]]:
    """Choose the durable state path and copy legacy state there once.

    Returns (active path, migrated legacy source). The legacy file is never
    moved or deleted.
    """
    if explicit_path is not None:
        return explicit_path.expanduser().resolve(), None
    target = default_user_data_dir(environ=environ, home=home) / "data" / "polyphonic_state.json"
    legacy = app_dir / "data" / "polyphonic_state.json"
    if not target.exists() and legacy.exists() and target.resolve() != legacy.resolve():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy, target)
        return target, legacy
    return target, None


def clean_browser_url(value: Any) -> str:
    url = str(value or "").strip()
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Browser destination URL must start with http:// or https://.")
    return url


def default_turn_instructions(participant_type: str) -> str:
    if participant_type == "co_conductor":
        return DEFAULT_CO_CONDUCTOR_TURN_INSTRUCTIONS
    return DEFAULT_CHARACTER_TURN_INSTRUCTIONS


def default_state() -> Dict[str, Any]:
    scene_id = new_id("scene")
    return {
        "version": STATE_VERSION,
        "app_version": APP_VERSION,
        "settings": {
            "base_url": "http://127.0.0.1:1234/v1",
            "api_key": "local",
            "model": "",
            "temperature": 0.8,
            "max_tokens": 700,
            "context_messages": 40,
            "request_timeout": 180,
            "strip_thinking": True,
            "disable_thinking": True,
        },
        "world": {
            "title": "Untitled Polyphonic World",
            "premise": "Describe the world, its tone, and the present dramatic situation.",
        },
        "relay_targets": [],
        "relay_jobs": [],
        "characters": [],
        "scenes": [
            {
                "id": scene_id,
                "title": "Opening Scene",
                "location": "",
                "summary": "",
                "cast": [],
                "created_at": now_iso(),
            }
        ],
        "current_scene_id": scene_id,
        "messages": [],
        "canon": [],
        "chronicle": [],
    }


class StateStore:
    def __init__(self, path: Path, backup_dir: Optional[Path] = None):
        self.path = path
        if backup_dir is not None:
            self.backup_dir = backup_dir
        elif path.parent.name.lower() == "data":
            self.backup_dir = path.parent.parent / "backups"
        else:
            self.backup_dir = path.parent / "backups"
        self.portrait_dir = path.parent / "portraits"
        self.background_dir = path.parent / "backgrounds"
        self.previous_path = self.backup_dir / "polyphonic_state.previous.json"
        self.recovery_notice = ""
        self.migration_notice = ""
        self.backup_notice = ""
        self.lock = threading.RLock()
        self.state = self._load()

    def _load(self) -> Dict[str, Any]:
        if not self.path.exists():
            state = default_state()
            self._write_atomic(state, preserve_previous=False)
            return state
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("State root is not an object.")
            state = self._normalize(raw)
        except Exception:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            broken = self.backup_dir / f"polyphonic_state-broken-{timestamp_slug()}.json"
            try:
                shutil.copy2(self.path, broken)
            except OSError:
                pass
            recovered = self._load_recovery_candidate()
            if recovered is not None:
                state, source = recovered
                normalized = self._normalize(state)
                self._write_atomic(normalized, preserve_previous=False)
                self.recovery_notice = f"Recovered state from backup: {source}"
                return normalized
            state = default_state()
            self._write_atomic(state, preserve_previous=False)
            self.recovery_notice = f"No valid recovery backup was found. Broken state preserved at: {broken}"
            return state
        try:
            self.create_backup("startup")
        except OSError as exc:
            self.backup_notice = f"Automatic startup backup failed: {exc}"
        return state

    def _read_valid_state(self, path: Path) -> Optional[Dict[str, Any]]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else None
        except (OSError, json.JSONDecodeError, UnicodeError):
            return None

    def _load_recovery_candidate(self) -> Optional[Tuple[Dict[str, Any], Path]]:
        candidates: List[Path] = []
        if self.previous_path.exists():
            candidates.append(self.previous_path)
        if self.backup_dir.exists():
            candidates.extend(
                sorted(
                    self.backup_dir.glob("polyphonic_state-*.json"),
                    key=lambda item: item.stat().st_mtime,
                    reverse=True,
                )
            )
        for candidate in candidates:
            if "-broken-" in candidate.name:
                continue
            state = self._read_valid_state(candidate)
            if state is not None:
                return state, candidate
        return None

    def _normalize(self, state: Any) -> Dict[str, Any]:
        base = default_state()
        if not isinstance(state, dict):
            return base
        for key in ("settings", "world"):
            if isinstance(state.get(key), dict):
                base[key].update(state[key])
        for key in ("relay_targets", "relay_jobs", "characters", "scenes", "messages", "canon", "chronicle"):
            if isinstance(state.get(key), list):
                base[key] = state[key]
        normalized_canon: List[Dict[str, Any]] = []
        seen_canon_ids = set()
        for raw_entry in base["canon"]:
            if not isinstance(raw_entry, dict):
                continue
            text = str(raw_entry.get("text", "")).strip()
            if not text:
                continue
            entry_id = str(raw_entry.get("id", "")).strip() or new_id("canon")
            if entry_id in seen_canon_ids:
                continue
            audience = raw_entry.get("audience", ["public"])
            if not isinstance(audience, list) or not audience:
                audience = ["public"]
            seen_canon_ids.add(entry_id)
            normalized_canon.append({
                "id": entry_id,
                "text": text,
                "scope": str(raw_entry.get("scope", "world")).strip() or "world",
                "audience": [str(item) for item in audience],
                "source_message_id": str(raw_entry.get("source_message_id", "")).strip(),
                "created_at": str(raw_entry.get("created_at", "")).strip() or now_iso(),
            })
        base["canon"] = normalized_canon
        normalized_chronicle: List[Dict[str, Any]] = []
        seen_chronicle_ids = set()
        for raw_entry in base["chronicle"]:
            if not isinstance(raw_entry, dict):
                continue
            text = str(raw_entry.get("text", "")).strip()
            character_id = str(raw_entry.get("character_id", "")).strip()
            if not text or not character_id:
                continue
            entry_id = str(raw_entry.get("id", "")).strip() or new_id("chronicle")
            if entry_id in seen_chronicle_ids:
                continue
            status = str(raw_entry.get("status", "accepted")).strip().lower()
            if status not in {"draft", "accepted", "rejected"}:
                status = "accepted"
            source_message_ids = raw_entry.get("source_message_ids", [])
            if not isinstance(source_message_ids, list):
                source_message_ids = []
            seen_chronicle_ids.add(entry_id)
            normalized_chronicle.append({
                "id": entry_id,
                "character_id": character_id,
                "scene_id": str(raw_entry.get("scene_id", "")).strip(),
                "title": str(raw_entry.get("title", "")).strip(),
                "text": text,
                "status": status,
                "source_message_ids": [str(item) for item in source_message_ids if str(item)],
                "created_at": str(raw_entry.get("created_at", "")).strip() or now_iso(),
            })
        base["chronicle"] = normalized_chronicle
        normalized_targets: List[Dict[str, Any]] = []
        seen_target_ids = set()
        for raw_target in base["relay_targets"]:
            if not isinstance(raw_target, dict):
                continue
            target_id = str(raw_target.get("id", "")).strip()
            name = str(raw_target.get("name", "")).strip()
            if not target_id or target_id in seen_target_ids or not name:
                continue
            try:
                url = clean_browser_url(raw_target.get("url", ""))
            except ValueError:
                url = ""
            seen_target_ids.add(target_id)
            normalized_targets.append({
                "id": target_id,
                "name": name,
                "provider": str(raw_target.get("provider", "")).strip(),
                "url": url,
                "notes": str(raw_target.get("notes", "")).strip(),
                "created_at": str(raw_target.get("created_at", "")).strip() or now_iso(),
            })
        base["relay_targets"] = normalized_targets
        valid_target_ids = {target["id"] for target in normalized_targets}
        normalized_characters: List[Dict[str, Any]] = []
        for raw_character in base["characters"]:
            if not isinstance(raw_character, dict):
                continue
            character = copy.deepcopy(raw_character)
            portraits: List[Dict[str, Any]] = []
            seen_portrait_ids = set()
            if isinstance(character.get("portraits"), list):
                for raw_portrait in character["portraits"]:
                    if not isinstance(raw_portrait, dict):
                        continue
                    portrait_id = str(raw_portrait.get("id", "")).strip()
                    filename = str(raw_portrait.get("filename", "")).strip()
                    mime_type = str(raw_portrait.get("mime_type", "")).lower().strip()
                    if not portrait_id or portrait_id in seen_portrait_ids or not filename or mime_type not in PORTRAIT_TYPES:
                        continue
                    seen_portrait_ids.add(portrait_id)
                    portraits.append({
                        "id": portrait_id,
                        "filename": filename,
                        "original_name": str(raw_portrait.get("original_name", "")).strip(),
                        "label": str(raw_portrait.get("label", "")).strip(),
                        "mime_type": mime_type,
                        "created_at": str(raw_portrait.get("created_at", "")).strip() or now_iso(),
                    })
            character["portraits"] = portraits
            active_portrait_id = str(character.get("active_portrait_id", "")).strip()
            character["active_portrait_id"] = active_portrait_id if active_portrait_id in seen_portrait_ids else (portraits[0]["id"] if portraits else "")
            raw_background = character.get("background", {})
            background: Dict[str, Any] = {}
            if isinstance(raw_background, dict):
                filename = str(raw_background.get("filename", "")).strip()
                mime_type = str(raw_background.get("mime_type", "")).lower().strip()
                if filename and Path(filename).name == filename and mime_type in PORTRAIT_TYPES:
                    background = {
                        "filename": filename,
                        "original_name": str(raw_background.get("original_name", "")).strip(),
                        "mime_type": mime_type,
                        "created_at": str(raw_background.get("created_at", "")).strip() or now_iso(),
                    }
            character["background"] = background
            relay_target_id = str(character.get("relay_target_id", "")).strip()
            character["relay_target_id"] = relay_target_id if relay_target_id in valid_target_ids else ""
            participant_type = str(character.get("participant_type", "character")).strip().lower()
            if participant_type not in PARTICIPANT_TYPES:
                participant_type = "character"
            character["participant_type"] = participant_type
            character["turn_instructions"] = str(character.get("turn_instructions", "")).strip() or default_turn_instructions(participant_type)
            character["core_refresh_pending"] = bool(character.get("core_refresh_pending", False))
            normalized_characters.append(character)
        base["characters"] = normalized_characters
        valid_character_ids = {str(character.get("id", "")) for character in normalized_characters}
        base["chronicle"] = [
            entry for entry in base["chronicle"]
            if entry.get("character_id") in valid_character_ids
        ]
        normalized_jobs: List[Dict[str, Any]] = []
        seen_job_ids = set()
        for raw_job in base["relay_jobs"]:
            if not isinstance(raw_job, dict):
                continue
            job_id = str(raw_job.get("id", "")).strip()
            character_id = str(raw_job.get("character_id", "")).strip()
            scene_id = str(raw_job.get("scene_id", "")).strip()
            prompt_text = str(raw_job.get("prompt_text", "")).strip()
            if not job_id or job_id in seen_job_ids or not character_id or not scene_id or not prompt_text:
                continue
            seen_job_ids.add(job_id)
            status = str(raw_job.get("status", "queued")).strip().lower()
            audience = raw_job.get("audience", ["public"])
            if not isinstance(audience, list) or not audience:
                audience = ["public"]
            try:
                target_url = clean_browser_url(raw_job.get("target_url", ""))
            except ValueError:
                target_url = ""
            raw_known_canon_ids = raw_job.get("known_canon_ids")
            if isinstance(raw_known_canon_ids, list):
                known_canon_ids = [
                    str(item) for item in raw_known_canon_ids
                    if str(item) in seen_canon_ids
                ]
            else:
                known_canon_ids = [
                    entry["id"] for entry in base["canon"]
                    if entry["text"] and entry["text"] in prompt_text
                ]
            raw_known_chronicle_ids = raw_job.get("known_chronicle_ids")
            valid_chronicle_ids = {str(entry.get("id", "")) for entry in base["chronicle"]}
            if isinstance(raw_known_chronicle_ids, list):
                known_chronicle_ids = [
                    str(item) for item in raw_known_chronicle_ids
                    if str(item) in valid_chronicle_ids
                ]
            else:
                known_chronicle_ids = [
                    entry["id"] for entry in base["chronicle"]
                    if entry["character_id"] == character_id
                    and entry["status"] == "accepted"
                    and entry["text"] in prompt_text
                ]
            normalized_jobs.append({
                "id": job_id,
                "scene_id": scene_id,
                "character_id": character_id,
                "character_name": str(raw_job.get("character_name", "")).strip(),
                "target_id": str(raw_job.get("target_id", "")).strip(),
                "target_name": str(raw_job.get("target_name", "")).strip(),
                "target_provider": str(raw_job.get("target_provider", "")).strip(),
                "target_url": target_url,
                "prompt_text": prompt_text,
                "audience": [str(item) for item in audience],
                "status": status if status in RELAY_JOB_STATUSES else "queued",
                "created_at": str(raw_job.get("created_at", "")).strip() or now_iso(),
                "copied_at": str(raw_job.get("copied_at", "")).strip(),
                "completed_at": str(raw_job.get("completed_at", "")).strip(),
                "cancelled_at": str(raw_job.get("cancelled_at", "")).strip(),
                "message_id": str(raw_job.get("message_id", "")).strip(),
                "included_core_details": bool(raw_job.get("included_core_details", True)),
                "since_message_id": str(raw_job.get("since_message_id", "")).strip(),
                "through_message_id": str(raw_job.get("through_message_id", "")).strip(),
                "known_canon_ids": known_canon_ids,
                "known_chronicle_ids": known_chronicle_ids,
            })
        base["relay_jobs"] = normalized_jobs
        existing_message_ids = {
            str(message.get("id", ""))
            for message in base.get("messages", [])
            if isinstance(message, dict)
        }
        for job in base["relay_jobs"]:
            if job.get("status") == "completed" and str(job.get("message_id", "")) not in existing_message_ids:
                job["status"] = "copied"
                job["message_id"] = ""
                job["completed_at"] = ""
        if isinstance(state.get("current_scene_id"), str):
            base["current_scene_id"] = state["current_scene_id"]
        if not base["scenes"]:
            scene = default_state()["scenes"][0]
            base["scenes"] = [scene]
            base["current_scene_id"] = scene["id"]
        scene_ids = {s.get("id") for s in base["scenes"]}
        if base["current_scene_id"] not in scene_ids:
            base["current_scene_id"] = base["scenes"][0]["id"]
        base["version"] = STATE_VERSION
        base["app_version"] = APP_VERSION
        return base

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return copy.deepcopy(self.state)

    def replace(self, state: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            if self.path.exists():
                self.create_backup("before-import")
            self.state = self._normalize(state)
            self.save()
            return self.snapshot()

    def save(self) -> None:
        with self.lock:
            self._write_atomic(self.state)

    def _write_atomic(self, state: Dict[str, Any], preserve_previous: bool = True) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        if preserve_previous and self.path.exists():
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            previous_tmp = self.previous_path.with_suffix(self.previous_path.suffix + ".tmp")
            shutil.copy2(self.path, previous_tmp)
            os.replace(previous_tmp, self.previous_path)
        os.replace(tmp, self.path)

    def create_backup(self, reason: str = "manual") -> Path:
        with self.lock:
            if not self.path.exists():
                raise OSError("The active state file does not exist yet.")
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            safe_reason = re.sub(r"[^a-z0-9-]+", "-", reason.lower()).strip("-") or "backup"
            destination = self.backup_dir / f"polyphonic_state-{timestamp_slug()}-{safe_reason}.json"
            shutil.copy2(self.path, destination)
            self._prune_backups()
            return destination

    def portrait_path(self, filename: str) -> Path:
        root = self.portrait_dir.resolve()
        candidate = (self.portrait_dir / filename).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ValueError("Portrait path is outside the portrait folder.") from exc
        return candidate

    def background_path(self, filename: str) -> Path:
        root = self.background_dir.resolve()
        candidate = (self.background_dir / filename).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ValueError("Background path is outside the background folder.") from exc
        return candidate

    def create_project_backup(self) -> Path:
        with self.lock:
            if not self.path.exists():
                raise OSError("The active state file does not exist yet.")
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            destination = self.backup_dir / f"polyphonic-project-{timestamp_slug()}.polycond.zip"
            temporary = destination.with_suffix(destination.suffix + ".tmp")
            archived_names = set()
            try:
                with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr(
                        "polyphonic_state.json",
                        json.dumps(self.state, ensure_ascii=False, indent=2).encode("utf-8"),
                    )
                    for character in self.state.get("characters", []):
                        for portrait in character.get("portraits", []):
                            filename = str(portrait.get("filename", ""))
                            try:
                                source = self.portrait_path(filename)
                            except ValueError:
                                continue
                            archive_name = Path("portraits") / Path(filename)
                            archive_key = archive_name.as_posix()
                            if source.is_file() and archive_key not in archived_names:
                                archive.write(source, archive_key)
                                archived_names.add(archive_key)
                        background = character.get("background", {})
                        filename = str(background.get("filename", "")) if isinstance(background, dict) else ""
                        try:
                            source = self.background_path(filename)
                        except ValueError:
                            continue
                        archive_name = Path("backgrounds") / Path(filename)
                        archive_key = archive_name.as_posix()
                        if source.is_file() and archive_key not in archived_names:
                            archive.write(source, archive_key)
                            archived_names.add(archive_key)
                os.replace(temporary, destination)
            except Exception:
                try:
                    temporary.unlink()
                except OSError:
                    pass
                raise
            return destination

    def portable_project_bytes(self) -> bytes:
        with self.lock:
            portable = copy.deepcopy(self.state)
            portable.pop("settings", None)
            portable["relay_targets"] = []
            portable["relay_jobs"] = []
            for character in portable.get("characters", []):
                character["model"] = ""
                character["relay_target_id"] = ""
                character["core_refresh_pending"] = True
            manifest = {
                "kind": "polyphonic-world",
                "file_version": PROJECT_FILE_VERSION,
                "app_version": APP_VERSION,
                "saved_at": now_iso(),
            }
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("project_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                archive.writestr("polyphonic_state.json", json.dumps(portable, ensure_ascii=False, indent=2))
                archived_names = set()
                for character in self.state.get("characters", []):
                    for portrait in character.get("portraits", []):
                        filename = str(portrait.get("filename", ""))
                        try:
                            source = self.portrait_path(filename)
                        except ValueError:
                            continue
                        archive_name = (Path("portraits") / Path(filename)).as_posix()
                        if source.is_file() and archive_name not in archived_names:
                            archive.write(source, archive_name)
                            archived_names.add(archive_name)
                    background = character.get("background", {})
                    filename = str(background.get("filename", "")) if isinstance(background, dict) else ""
                    try:
                        source = self.background_path(filename)
                    except ValueError:
                        continue
                    archive_name = (Path("backgrounds") / Path(filename)).as_posix()
                    if source.is_file() and archive_name not in archived_names:
                        archive.write(source, archive_name)
                        archived_names.add(archive_name)
            return output.getvalue()

    def _read_zip_json(self, data: bytes, json_name: str) -> Tuple[Dict[str, Any], Dict[str, bytes]]:
        if len(data) > MAX_PORTABLE_FILE_BYTES:
            raise ValueError("That portable file is larger than 128 MB.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = archive.infolist()
                if sum(info.file_size for info in infos) > MAX_PORTABLE_UNPACKED_BYTES:
                    raise ValueError("That portable file expands beyond the 256 MB safety limit.")
                if json_name not in archive.namelist():
                    raise ValueError(f"The archive is missing {json_name}.")
                payload = json.loads(archive.read(json_name).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("The portable file does not contain an object.")
                files = {
                    info.filename: archive.read(info)
                    for info in infos
                    if not info.is_dir() and info.filename != json_name
                }
                return payload, files
        except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, UnicodeError) as exc:
            raise ValueError("That portable file is not a valid Polyphonic archive.") from exc

    def _restore_project_portraits(self, state: Dict[str, Any], files: Dict[str, bytes]) -> None:
        self.portrait_dir.mkdir(parents=True, exist_ok=True)
        for character in state.get("characters", []):
            restored = []
            for portrait in character.get("portraits", []):
                filename = str(portrait.get("filename", ""))
                mime_type = str(portrait.get("mime_type", "")).lower()
                if not filename or Path(filename).name != filename:
                    continue
                image_bytes = files.get((Path("portraits") / filename).as_posix())
                if image_bytes is None or len(image_bytes) > MAX_PORTRAIT_BYTES or not portrait_bytes_are_valid(image_bytes, mime_type):
                    continue
                destination = self.portrait_path(filename)
                if destination.exists() and destination.read_bytes() != image_bytes:
                    extension = PORTRAIT_TYPES[mime_type][0]
                    filename = f"{new_id('portrait')}{extension}"
                    portrait["filename"] = filename
                    destination = self.portrait_path(filename)
                if not destination.exists():
                    temporary = destination.with_suffix(destination.suffix + ".tmp")
                    temporary.write_bytes(image_bytes)
                    os.replace(temporary, destination)
                restored.append(portrait)
            character["portraits"] = restored
            active_id = str(character.get("active_portrait_id", ""))
            valid_ids = {item.get("id") for item in restored}
            character["active_portrait_id"] = active_id if active_id in valid_ids else (restored[0]["id"] if restored else "")

    def _restore_project_backgrounds(self, state: Dict[str, Any], files: Dict[str, bytes]) -> None:
        self.background_dir.mkdir(parents=True, exist_ok=True)
        for character in state.get("characters", []):
            background = character.get("background", {})
            if not isinstance(background, dict) or not background:
                character["background"] = {}
                continue
            filename = str(background.get("filename", ""))
            mime_type = str(background.get("mime_type", "")).lower()
            image_bytes = files.get((Path("backgrounds") / filename).as_posix())
            if (
                not filename
                or Path(filename).name != filename
                or image_bytes is None
                or len(image_bytes) > MAX_BACKGROUND_BYTES
                or not portrait_bytes_are_valid(image_bytes, mime_type)
            ):
                character["background"] = {}
                continue
            destination = self.background_path(filename)
            if destination.exists() and destination.read_bytes() != image_bytes:
                filename = f"{new_id('background')}{PORTRAIT_TYPES[mime_type][0]}"
                background["filename"] = filename
                destination = self.background_path(filename)
            if not destination.exists():
                temporary = destination.with_suffix(destination.suffix + ".tmp")
                temporary.write_bytes(image_bytes)
                os.replace(temporary, destination)

    def import_project_bytes(self, data: bytes, filename: str = "") -> Dict[str, Any]:
        if len(data) > MAX_PORTABLE_FILE_BYTES:
            raise ValueError("That world file is larger than 128 MB.")
        files: Dict[str, bytes] = {}
        if data.startswith(b"PK") or filename.lower().endswith(".zip"):
            incoming, files = self._read_zip_json(data, "polyphonic_state.json")
        else:
            try:
                incoming = json.loads(data.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeError) as exc:
                raise ValueError("That file is not a valid Polyphonic world.") from exc
            if not isinstance(incoming, dict):
                raise ValueError("That world file does not contain a state object.")
        with self.lock:
            current_settings = copy.deepcopy(self.state.get("settings", {}))
            current_targets = copy.deepcopy(self.state.get("relay_targets", []))
            normalized = self._normalize(incoming)
            normalized["settings"] = current_settings
            normalized["relay_targets"] = current_targets
            normalized["relay_jobs"] = []
            for character in normalized.get("characters", []):
                character["model"] = ""
                character["relay_target_id"] = ""
                character["core_refresh_pending"] = True
            if files:
                self._restore_project_portraits(normalized, files)
                self._restore_project_backgrounds(normalized, files)
            return self.replace(normalized)

    def character_card_bytes(self, character_id: str) -> Tuple[bytes, str]:
        with self.lock:
            character = find_by_id(self.state.get("characters", []), character_id)
            if not character:
                raise ValueError("Character not found.")
            allowed_fields = (
                "name", "role", "persona", "goals", "secrets", "voice", "knowledge",
                "participant_type", "turn_instructions",
            )
            profile = {key: copy.deepcopy(character.get(key, "")) for key in allowed_fields}
            chronicle = [
                {
                    "title": str(entry.get("title", "")),
                    "text": str(entry.get("text", "")),
                    "scene_title": str((find_by_id(self.state.get("scenes", []), str(entry.get("scene_id", ""))) or {}).get("title", "")),
                    "created_at": str(entry.get("created_at", "")),
                }
                for entry in self.state.get("chronicle", [])
                if entry.get("character_id") == character_id and entry.get("status") == "accepted"
            ]
            active = find_by_id(character.get("portraits", []), str(character.get("active_portrait_id", "")))
            portrait_meta: Dict[str, Any] = {}
            portrait_bytes = b""
            if active:
                try:
                    source = self.portrait_path(str(active.get("filename", "")))
                except ValueError:
                    source = Path()
                if source.is_file():
                    extension = PORTRAIT_TYPES[str(active.get("mime_type", ""))][0]
                    archive_name = f"portrait/active{extension}"
                    portrait_bytes = source.read_bytes()
                    portrait_meta = {
                        "file": archive_name,
                        "label": str(active.get("label", "")),
                        "original_name": str(active.get("original_name", "")),
                        "mime_type": str(active.get("mime_type", "")),
                    }
            background_meta: Dict[str, Any] = {}
            background_bytes = b""
            background = character.get("background", {})
            if isinstance(background, dict) and background:
                try:
                    source = self.background_path(str(background.get("filename", "")))
                except ValueError:
                    source = Path()
                mime_type = str(background.get("mime_type", ""))
                if source.is_file() and mime_type in PORTRAIT_TYPES:
                    extension = PORTRAIT_TYPES[mime_type][0]
                    archive_name = f"background/tile{extension}"
                    background_bytes = source.read_bytes()
                    background_meta = {
                        "file": archive_name,
                        "original_name": str(background.get("original_name", "")),
                        "mime_type": mime_type,
                    }
            card = {
                "kind": "polyphonic-character-card",
                "file_version": CHARACTER_CARD_VERSION,
                "app_version": APP_VERSION,
                "exported_at": now_iso(),
                "character": profile,
                "chronicle": chronicle,
                "portrait": portrait_meta,
                "background": background_meta,
            }
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("character_card.json", json.dumps(card, ensure_ascii=False, indent=2))
                if portrait_meta and portrait_bytes:
                    archive.writestr(str(portrait_meta["file"]), portrait_bytes)
                if background_meta and background_bytes:
                    archive.writestr(str(background_meta["file"]), background_bytes)
            safe_name = re.sub(r"[^A-Za-z0-9_-]+", "-", str(character.get("name", "character"))).strip("-") or "character"
            return output.getvalue(), f"{safe_name}.polychar.zip"

    def import_character_card_bytes(self, data: bytes) -> Dict[str, Any]:
        card, files = self._read_zip_json(data, "character_card.json")
        if card.get("kind") != "polyphonic-character-card":
            raise ValueError("That archive is not a Polyphonic character card.")
        profile = card.get("character", {})
        if not isinstance(profile, dict):
            raise ValueError("The character card is missing its character sheet.")
        name = str(profile.get("name", "")).strip()
        if not name:
            raise ValueError("The character card has no character name.")
        participant_type = str(profile.get("participant_type", "character")).strip().lower()
        if participant_type not in PARTICIPANT_TYPES:
            participant_type = "character"
        character_id = new_id("char")
        character = {
            "id": character_id,
            "name": name,
            "role": str(profile.get("role", "")).strip(),
            "persona": str(profile.get("persona", "")).strip(),
            "goals": str(profile.get("goals", "")).strip(),
            "secrets": str(profile.get("secrets", "")).strip(),
            "voice": str(profile.get("voice", "")).strip(),
            "knowledge": str(profile.get("knowledge", "")).strip(),
            "model": "",
            "relay_target_id": "",
            "participant_type": participant_type,
            "turn_instructions": str(profile.get("turn_instructions", "")).strip() or default_turn_instructions(participant_type),
            "core_refresh_pending": True,
            "portraits": [],
            "active_portrait_id": "",
            "background": {},
            "created_at": now_iso(),
        }
        portrait_meta = card.get("portrait", {})
        if isinstance(portrait_meta, dict) and portrait_meta:
            archive_name = str(portrait_meta.get("file", ""))
            mime_type = str(portrait_meta.get("mime_type", "")).lower()
            image_bytes = files.get(archive_name)
            valid_archive_name = archive_name.startswith("portrait/") and ".." not in archive_name.split("/")
            if valid_archive_name and image_bytes and len(image_bytes) <= MAX_PORTRAIT_BYTES and portrait_bytes_are_valid(image_bytes, mime_type):
                portrait_id = new_id("portrait")
                filename = f"{portrait_id}{PORTRAIT_TYPES[mime_type][0]}"
                destination = self.portrait_path(filename)
                self.portrait_dir.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_suffix(destination.suffix + ".tmp")
                temporary.write_bytes(image_bytes)
                os.replace(temporary, destination)
                character["portraits"] = [{
                    "id": portrait_id,
                    "filename": filename,
                    "original_name": Path(str(portrait_meta.get("original_name", "Portrait"))).name,
                    "label": str(portrait_meta.get("label", "")).strip()[:80] or "Card portrait",
                    "mime_type": mime_type,
                    "created_at": now_iso(),
                }]
                character["active_portrait_id"] = portrait_id
        background_meta = card.get("background", {})
        if isinstance(background_meta, dict) and background_meta:
            archive_name = str(background_meta.get("file", ""))
            mime_type = str(background_meta.get("mime_type", "")).lower()
            image_bytes = files.get(archive_name)
            valid_archive_name = archive_name.startswith("background/") and ".." not in archive_name.split("/")
            if valid_archive_name and image_bytes and len(image_bytes) <= MAX_BACKGROUND_BYTES and portrait_bytes_are_valid(image_bytes, mime_type):
                filename = f"{new_id('background')}{PORTRAIT_TYPES[mime_type][0]}"
                destination = self.background_path(filename)
                self.background_dir.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_suffix(destination.suffix + ".tmp")
                temporary.write_bytes(image_bytes)
                os.replace(temporary, destination)
                character["background"] = {
                    "filename": filename,
                    "original_name": Path(str(background_meta.get("original_name", "Background"))).name,
                    "mime_type": mime_type,
                    "created_at": now_iso(),
                }
        chronicle_entries = []
        raw_chronicle = card.get("chronicle", [])
        if isinstance(raw_chronicle, list):
            for raw_entry in raw_chronicle:
                if not isinstance(raw_entry, dict):
                    continue
                text = str(raw_entry.get("text", "")).strip()
                if not text:
                    continue
                chronicle_entries.append({
                    "id": new_id("chronicle"),
                    "character_id": character_id,
                    "scene_id": "",
                    "title": str(raw_entry.get("title", "")).strip(),
                    "text": text,
                    "status": "accepted",
                    "source_message_ids": [],
                    "created_at": str(raw_entry.get("created_at", "")).strip() or now_iso(),
                })
        with self.lock:
            self.state["characters"].append(character)
            self.state.setdefault("chronicle", []).extend(chronicle_entries)
            scene = find_by_id(self.state.get("scenes", []), str(self.state.get("current_scene_id", "")))
            if scene and character_id not in scene.setdefault("cast", []):
                scene["cast"].append(character_id)
            self.save()
        return {"state": self.snapshot(), "character": copy.deepcopy(character)}

    def _prune_backups(self) -> None:
        backups = sorted(
            (
                item
                for item in self.backup_dir.glob("polyphonic_state-*.json")
                if "-broken-" not in item.name
            ),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        for old in backups[MAX_TIMESTAMPED_BACKUPS:]:
            try:
                old.unlink()
            except OSError:
                pass

    def info(self) -> Dict[str, Any]:
        return {
            "state_path": str(self.path.resolve()),
            "data_dir": str(self.path.parent.resolve()),
            "backup_dir": str(self.backup_dir.resolve()),
            "portrait_dir": str(self.portrait_dir.resolve()),
            "background_dir": str(self.background_dir.resolve()),
            "recovery_notice": self.recovery_notice,
            "migration_notice": self.migration_notice,
            "backup_notice": self.backup_notice,
        }


class ModelError(RuntimeError):
    pass


def debug_event(event: str, **fields: Any) -> None:
    """Write an opt-in diagnostic event without prompt or response text."""
    if not DEBUG_ENABLED:
        return
    record = {"time": now_iso(), "event": event, **fields}
    sys.stderr.write("[polyphonic-debug] " + json.dumps(record, ensure_ascii=True, sort_keys=True) + "\n")
    sys.stderr.flush()


def summarize_request_payload(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if payload is None:
        return {}
    summary: Dict[str, Any] = {"fields": sorted(payload.keys())}
    for key in (
        "model",
        "temperature",
        "max_tokens",
        "max_output_tokens",
        "stream",
        "reasoning_effort",
        "reasoning",
    ):
        if key in payload:
            summary[key] = payload[key]
    if isinstance(payload.get("chat_template_kwargs"), dict):
        summary["chat_template_kwargs"] = payload["chat_template_kwargs"]
    messages = payload.get("messages")
    if isinstance(messages, list):
        summary["message_count"] = len(messages)
        summary["message_roles"] = [
            item.get("role", "") if isinstance(item, dict) else "" for item in messages
        ]
        summary["message_content_lengths"] = [
            len(str(item.get("content", ""))) if isinstance(item, dict) else 0 for item in messages
        ]
    if "input" in payload:
        value = payload["input"]
        summary["input_type"] = type(value).__name__
        summary["input_length"] = len(value) if isinstance(value, (str, list)) else 0
    return summary


def summarize_response(result: Dict[str, Any]) -> Dict[str, Any]:
    summary: Dict[str, Any] = {"response_keys": sorted(result.keys())}
    choices = result.get("choices")
    if isinstance(choices, list):
        summary["choice_count"] = len(choices)
        if choices and isinstance(choices[0], dict):
            first = choices[0]
            summary["finish_reason"] = first.get("finish_reason")
            message = first.get("message")
            if isinstance(message, dict):
                content = message.get("content")
                reasoning = message.get("reasoning_content") or message.get("reasoning")
                summary["message_keys"] = sorted(message.keys())
                summary["has_content"] = isinstance(content, str) and bool(content.strip())
                summary["content_length"] = len(content) if isinstance(content, str) else 0
                summary["has_reasoning"] = isinstance(reasoning, str) and bool(reasoning.strip())
                summary["reasoning_length"] = len(reasoning) if isinstance(reasoning, str) else 0
    usage = result.get("usage")
    if isinstance(usage, dict):
        summary["usage"] = usage
    output = result.get("output")
    if isinstance(output, list):
        summary["output_types"] = [
            item.get("type", "") if isinstance(item, dict) else "" for item in output
        ]
        summary["has_content"] = any(
            isinstance(item, dict)
            and item.get("type") == "message"
            and isinstance(item.get("content"), str)
            and bool(item["content"].strip())
            for item in output
        )
        summary["has_reasoning"] = any(
            isinstance(item, dict)
            and item.get("type") == "reasoning"
            and isinstance(item.get("content"), str)
            and bool(item["content"].strip())
            for item in output
        )
    stats = result.get("stats")
    if isinstance(stats, dict):
        summary["stats"] = stats
    return summary


def normalize_base_url(base_url: str) -> str:
    value = (base_url or "").strip().rstrip("/")
    if not value:
        raise ModelError("The model server URL is empty.")
    if not (value.startswith("http://") or value.startswith("https://")):
        value = "http://" + value
    if value.endswith("/chat/completions"):
        value = value[: -len("/chat/completions")]
    return value


def request_json(
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    api_key: str = "",
    timeout: int = 30,
) -> Dict[str, Any]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    debug_event("http_request", method=method, url=url, request=summarize_request_payload(payload))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            if not body.strip():
                debug_event("http_response", url=url, status=response.status, response_keys=[])
                return {}
            result = json.loads(body)
            if not isinstance(result, dict):
                raise ModelError("The model server returned an unexpected response.")
            debug_event("http_response", url=url, status=response.status, **summarize_response(result))
            return result
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        debug_event("http_error", url=url, status=exc.code, reason=str(exc.reason))
        raise ModelError(f"Model server HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        debug_event("transport_error", url=url, error_type=type(exc.reason).__name__)
        raise ModelError(f"Cannot reach the model server at {url}: {exc.reason}") from exc
    except TimeoutError as exc:
        debug_event("transport_error", url=url, error_type="TimeoutError", timeout=timeout)
        raise ModelError(f"The model server did not answer within {timeout} seconds.") from exc
    except json.JSONDecodeError as exc:
        debug_event("response_error", url=url, error_type="JSONDecodeError")
        raise ModelError("The model server returned invalid JSON.") from exc


def discover_models(settings: Dict[str, Any]) -> List[str]:
    base_url = normalize_base_url(str(settings.get("base_url", "")))
    result = request_json(
        f"{base_url}/models",
        api_key=str(settings.get("api_key", "")),
        timeout=min(int(settings.get("request_timeout", 30)), 30),
    )
    data = result.get("data", [])
    models: List[str] = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                models.append(item["id"])
    return sorted(set(models), key=str.lower)


def strip_thinking_blocks(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<analysis>.*?</analysis>", "", text, flags=re.IGNORECASE | re.DOTALL)
    return text.strip()


def _extract_completion(result: Dict[str, Any]) -> Tuple[str, str]:
    choices = result.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelError(f"The model server returned no completion: {json.dumps(result)[:800]}")
    first = choices[0]
    content = ""
    reasoning = ""
    if isinstance(first, dict):
        message = first.get("message")
        if isinstance(message, dict):
            content = message.get("content") or ""
            reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
        if not content:
            content = first.get("text") or ""
    return (content if isinstance(content, str) else "", reasoning if isinstance(reasoning, str) else "")


def call_chat(settings: Dict[str, Any], messages: List[Dict[str, str]], model_override: str = "") -> Tuple[str, str]:
    base_url = normalize_base_url(str(settings.get("base_url", "")))
    model = (model_override or str(settings.get("model", ""))).strip()
    if not model:
        models = discover_models(settings)
        if not models:
            raise ModelError("No loaded model was found. Load a model in LM Studio, then start its local server.")
        model = models[0]

    disable_thinking = bool(settings.get("disable_thinking", True))
    payload = {
        "model": model,
        "messages": copy.deepcopy(messages),
        "temperature": float(settings.get("temperature", 0.8)),
        "max_tokens": int(settings.get("max_tokens", 700)),
        "stream": False,
    }
    if disable_thinking:
        # LM Studio 0.4.8+ maps this documented OpenAI-compatible field to the
        # loaded model's supported non-reasoning mode.
        payload["reasoning_effort"] = "none"

    result = request_json(
        f"{base_url}/chat/completions",
        method="POST",
        payload=payload,
        api_key=str(settings.get("api_key", "")),
        timeout=int(settings.get("request_timeout", 180)),
    )
    content, reasoning = _extract_completion(result)

    if not content.strip():
        if reasoning.strip():
            raise ModelError("The model server returned reasoning but no final reply.")
        raise ModelError("The model returned an empty message.")
    if bool(settings.get("strip_thinking", True)):
        content = strip_thinking_blocks(content)
    return content.strip(), model


def find_by_id(items: List[Dict[str, Any]], item_id: str) -> Optional[Dict[str, Any]]:
    for item in items:
        if item.get("id") == item_id:
            return item
    return None


def portrait_bytes_are_valid(image_bytes: bytes, mime_type: str) -> bool:
    if mime_type not in PORTRAIT_TYPES:
        return False
    valid_signature = image_bytes.startswith(PORTRAIT_TYPES[mime_type][1])
    if mime_type == "image/webp":
        valid_signature = len(image_bytes) >= 12 and image_bytes.startswith(b"RIFF") and image_bytes[8:12] == b"WEBP"
    return valid_signature


def decode_portrait_data_url(data_url: Any) -> Tuple[bytes, str, str]:
    if not isinstance(data_url, str) or "," not in data_url:
        raise ValueError("Portrait upload is not a valid image data URL.")
    header, encoded = data_url.split(",", 1)
    match = re.fullmatch(r"data:(image/(?:png|jpeg|webp));base64", header, flags=re.IGNORECASE)
    if not match:
        raise ValueError("Portraits must be PNG, JPEG, or WebP images.")
    mime_type = match.group(1).lower()
    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Portrait upload contains invalid base64 data.") from exc
    if not image_bytes:
        raise ValueError("Portrait image is empty.")
    if len(image_bytes) > MAX_PORTRAIT_BYTES:
        raise ValueError("Portrait image is larger than 8 MB.")
    extension = PORTRAIT_TYPES[mime_type][0]
    if not portrait_bytes_are_valid(image_bytes, mime_type):
        raise ValueError(f"Uploaded bytes do not match {mime_type}.")
    return image_bytes, mime_type, extension


def decode_background_data_url(data_url: Any) -> Tuple[bytes, str, str]:
    if not isinstance(data_url, str) or "," not in data_url:
        raise ValueError("Background upload is not a valid image data URL.")
    header, encoded = data_url.split(",", 1)
    match = re.fullmatch(r"data:(image/(?:png|jpeg|webp));base64", header, flags=re.IGNORECASE)
    if not match:
        raise ValueError("Backgrounds must be PNG, JPEG, or WebP images.")
    mime_type = match.group(1).lower()
    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Background upload contains invalid base64 data.") from exc
    if not image_bytes:
        raise ValueError("Background image is empty.")
    if len(image_bytes) > MAX_BACKGROUND_BYTES:
        raise ValueError("Background image is larger than 8 MB.")
    extension = PORTRAIT_TYPES[mime_type][0]
    if not portrait_bytes_are_valid(image_bytes, mime_type):
        raise ValueError(f"Uploaded bytes do not match {mime_type}.")
    return image_bytes, mime_type, extension


def character_visible_messages(state: Dict[str, Any], character_id: str, scene_id: str) -> List[Dict[str, Any]]:
    visible: List[Dict[str, Any]] = []
    for msg in state.get("messages", []):
        status = str(msg.get("status", "accepted")).strip().lower()
        if msg.get("scene_id") != scene_id or status not in {"accepted", "canon"}:
            continue
        audience = msg.get("audience", ["public"])
        if not isinstance(audience, list):
            audience = ["public"]
        is_public = "public" in audience
        addressed = character_id in audience
        own_message = msg.get("speaker_id") == character_id
        if is_public or addressed or own_message:
            visible.append(msg)
    limit = max(4, int(state.get("settings", {}).get("context_messages", 40)))
    return visible[-limit:]


def audience_label(state: Dict[str, Any], audience: List[str]) -> str:
    if "public" in audience:
        return "public scene"
    names = []
    for char_id in audience:
        char = find_by_id(state.get("characters", []), char_id)
        names.append(char.get("name", "Unknown") if char else "Unknown")
    return "private to " + ", ".join(names)


def visible_canon_entries(state: Dict[str, Any], character_id: str, scene_id: str) -> List[Dict[str, Any]]:
    visible: List[Dict[str, Any]] = []
    for entry in state.get("canon", []):
        if entry.get("scope", "world") not in {"world", scene_id}:
            continue
        audience = entry.get("audience", ["public"])
        if not isinstance(audience, list) or not audience:
            audience = ["public"]
        source_message = find_by_id(state.get("messages", []), str(entry.get("source_message_id", "")))
        own_source = bool(source_message and source_message.get("speaker_id") == character_id)
        if "public" in audience or character_id in audience or own_source:
            visible.append(entry)
    return visible


def character_chronicle_entries(state: Dict[str, Any], character_id: str) -> List[Dict[str, Any]]:
    return [
        entry for entry in state.get("chronicle", [])
        if entry.get("character_id") == character_id and entry.get("status") == "accepted"
    ]


def labeled_lines(items: List[Tuple[str, Any]]) -> str:
    return "\n".join(
        f"{label}: {value}"
        for label, raw_value in items
        if (value := str(raw_value or "").strip())
    )


def build_character_prompt(state: Dict[str, Any], character_id: str, scene_id: str) -> List[Dict[str, str]]:
    character = find_by_id(state.get("characters", []), character_id)
    scene = find_by_id(state.get("scenes", []), scene_id)
    if not character:
        raise ValueError("Character not found.")
    if not scene:
        raise ValueError("Scene not found.")

    world = state.get("world", {})
    canon_lines = []
    for entry in visible_canon_entries(state, character_id, scene_id):
        canon_lines.append(f"- {entry.get('text', '').strip()}")
    canon_text = "\n".join(line for line in canon_lines if line != "- ") or "- No canon entries yet."
    chronicle_lines = []
    for entry in character_chronicle_entries(state, character_id):
        title = str(entry.get("title", "")).strip()
        text = str(entry.get("text", "")).strip()
        if text:
            chronicle_lines.append(f"- {title + ': ' if title else ''}{text}")
    chronicle_section = f"\n\nYOUR CHRONICLE\n{chr(10).join(chronicle_lines)}" if chronicle_lines else ""

    cast_names = []
    for cid in scene.get("cast", []):
        char = find_by_id(state.get("characters", []), cid)
        if char:
            cast_names.append(char.get("name", "Unnamed"))

    participant_type = str(character.get("participant_type", "character"))
    turn_instructions = str(character.get("turn_instructions", "")).strip() or default_turn_instructions(participant_type)
    world_details = labeled_lines([
        ("Title", world.get("title", "")),
        ("Premise and tone", world.get("premise", "")),
    ])
    scene_details = labeled_lines([
        ("Title", scene.get("title", "")),
        ("Location", scene.get("location", "")),
        ("Scene summary/objective", scene.get("summary", "")),
        ("Cast present", ", ".join(cast_names) if cast_names else character.get("name", "Unnamed")),
    ])
    participant_details = labeled_lines([
        ("Name", character.get("name", "")),
        ("Participation type", participant_type.replace("_", "-")),
        ("Role", character.get("role", "")),
        ("Core identity/personality", character.get("persona", "")),
        ("Current goals", character.get("goals", "")),
        ("Private secrets and motives", character.get("secrets", "")),
        ("Voice and manner", character.get("voice", "")),
        ("Known facts and personal memory", character.get("knowledge", "")),
    ])
    system = f"""You are the persistent participant {character.get('name', 'Unnamed')} inside Polyphonic Local.

WORLD
{world_details}

CURRENT SCENE
{scene_details}

YOUR PARTICIPANT
{participant_details}

CANON LEDGER
{canon_text}{chronicle_section}

TURN INSTRUCTIONS
{turn_instructions}

PRIVACY AND KNOWLEDGE
- Visibility labels are authoritative. Use only canon, participant details, and transcript items visible to you.
- Treat private information as private unless the participant's instructions explicitly permit revealing it.
""".strip()

    messages: List[Dict[str, str]] = [{"role": "system", "content": system}]
    for msg in character_visible_messages(state, character_id, scene_id):
        speaker_id = msg.get("speaker_id", "director")
        speaker_name = msg.get("speaker_name", "Director")
        content = str(msg.get("content", "")).strip()
        audience = msg.get("audience", ["public"])
        if not content:
            continue
        visibility = audience_label(state, audience if isinstance(audience, list) else ["public"])
        if speaker_id == character_id:
            role = "assistant"
            rendered = content
        else:
            role = "user"
            rendered = f"[{speaker_name}; {visibility}]\n{content}"
        messages.append({"role": role, "content": rendered})

    if len(messages) == 1:
        messages.append({
            "role": "user",
            "content": "[Director; private instruction]\nEnter the current scene in character and make the first meaningful contribution.",
        })
    return messages


def _messages_after(items: List[Dict[str, Any]], message_id: str) -> List[Dict[str, Any]]:
    if not message_id:
        return items
    for index, item in enumerate(items):
        if item.get("id") == message_id:
            return items[index + 1:]
    return items


def _packet_heading(value: Any) -> str:
    cleaned = re.sub(r"\s+", " ", str(value or "Unknown")).strip()
    return cleaned.upper() or "UNKNOWN"


def build_browser_relay_prompt(
    state: Dict[str, Any],
    character_id: str,
    scene_id: str,
    include_core: bool = False,
    since_message_id: str = "",
    known_canon_ids: Optional[List[str]] = None,
    known_chronicle_ids: Optional[List[str]] = None,
) -> str:
    character = find_by_id(state.get("characters", []), character_id)
    scene = find_by_id(state.get("scenes", []), scene_id)
    if not character:
        raise ValueError("Character not found.")
    if not scene:
        raise ValueError("Scene not found.")

    participant_type = str(character.get("participant_type", "character"))
    turn_instructions = str(character.get("turn_instructions", "")).strip() or default_turn_instructions(participant_type)
    cast_names = []
    for cast_id in scene.get("cast", []):
        cast_member = find_by_id(state.get("characters", []), cast_id)
        if cast_member:
            cast_names.append(str(cast_member.get("name", "Unnamed")))

    chunks = [
        "POLYPHONIC TURN PACKET",
        f"Recipient: {character.get('name', 'Unnamed')}",
        f"Packet mode: {'Core Details refresh' if include_core else 'Compact continuation'}",
        f"## SYSTEM\n{turn_instructions}\n\nVisibility labels are authoritative. Respect private scene knowledge and do not use information hidden from this participant.",
    ]

    if include_core:
        world = state.get("world", {})
        core_details = labeled_lines([
            ("World", world.get("title", "")),
            ("Premise and tone", world.get("premise", "")),
            ("Name", character.get("name", "")),
            ("Participation type", participant_type.replace("_", "-")),
            ("Role", character.get("role", "")),
            ("Core identity and personality", character.get("persona", "")),
            ("Current goals", character.get("goals", "")),
            ("Private secrets and motives", character.get("secrets", "")),
            ("Voice and manner", character.get("voice", "")),
            ("Known facts and personal memory", character.get("knowledge", "")),
        ])
        chunks.append(f"## CORE DETAILS\n{core_details}")

    scene_details = labeled_lines([
        ("Title", scene.get("title", "")),
        ("Location", scene.get("location", "")),
        ("Summary and immediate situation", scene.get("summary", "")),
        ("Cast present", ", ".join(cast_names) if cast_names else character.get("name", "Unnamed")),
    ])
    chunks.append(f"## CURRENT SCENE\n{scene_details}")

    canon_lines = []
    known = {str(item) for item in (known_canon_ids or [])}
    for entry in visible_canon_entries(state, character_id, scene_id):
        text = str(entry.get("text", "")).strip()
        if text and (include_core or str(entry.get("id", "")) not in known):
            canon_lines.append(f"- {text}")
    if canon_lines:
        chunks.append("## RELEVANT CANON\n" + "\n".join(canon_lines))

    known_chronicle = {str(item) for item in (known_chronicle_ids or [])}
    chronicle_lines = []
    for entry in character_chronicle_entries(state, character_id):
        if not include_core and str(entry.get("id", "")) in known_chronicle:
            continue
        title = str(entry.get("title", "")).strip()
        text = str(entry.get("text", "")).strip()
        if text:
            chronicle_lines.append(f"- {title + ': ' if title else ''}{text}")
    if chronicle_lines:
        chunks.append("## CHARACTER CHRONICLE\nMajor plot points remembered from this participant's point of view:\n" + "\n".join(chronicle_lines))

    visible = _messages_after(character_visible_messages(state, character_id, scene_id), since_message_id)
    for message in visible:
        content = str(message.get("content", "")).strip()
        if not content:
            continue
        speaker_name = str(message.get("speaker_name", "")).strip()
        if not speaker_name:
            speaker = find_by_id(state.get("characters", []), str(message.get("speaker_id", "")))
            speaker_name = str(speaker.get("name", "Unknown")) if speaker else "Director"
        audience = message.get("audience", ["public"])
        if not isinstance(audience, list):
            audience = ["public"]
        chunks.append(f"## {_packet_heading(speaker_name)}\n[{audience_label(state, audience)}]\n{content}")

    if not visible:
        chunks.append("## SCENE UPDATE\nNo new visible scene messages since the previous packet.")
    return "\n\n".join(chunks).strip()


def build_packet_text(state: Dict[str, Any], character_id: str, scene_id: str) -> str:
    return build_browser_relay_prompt(state, character_id, scene_id, include_core=True)


INDEX_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Polyphonic Local</title>
<style>
:root{color-scheme:dark;--bg:#111319;--panel:#191d26;--panel2:#202632;--line:#343c4b;--text:#eef2f7;--muted:#9da8b8;--accent:#8ab4f8;--good:#83d7a0;--bad:#f39a9a;--warn:#e8c978;--character-wallpaper:none}
*{box-sizing:border-box}html,body{height:100%;overflow:hidden}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}button,input,textarea,select{font:inherit}button{cursor:pointer}
.character-wallpaper{position:fixed;inset:0;z-index:0;pointer-events:none;background-position:top left;background-repeat:repeat;background-size:620px 620px;filter:brightness(.72) saturate(.9) contrast(1.05);opacity:.68}
header{height:58px;padding:10px 16px;border-bottom:1px solid #b8934d99;display:flex;align-items:center;gap:12px;background-color:#141821;background-image:linear-gradient(#0d1119a8,#0d1119d4),var(--character-wallpaper);background-position:center,top left;background-repeat:no-repeat,repeat;background-size:auto,620px 620px;box-shadow:0 2px 10px #0008;position:sticky;top:0;z-index:5}.brand{font-size:20px;font-weight:750;text-shadow:0 1px 4px #000}.sub{color:#c0c7d2;font-size:12px;text-shadow:0 1px 3px #000}.spacer{flex:1}.status{font-size:13px;color:var(--muted)}
.layout{position:relative;z-index:1;display:grid;grid-template-columns:280px minmax(420px,1fr) 340px;gap:10px;height:calc(100vh - 58px);min-height:0;padding:10px;overflow:hidden}.col{height:100%;min-height:0;border:1px solid #4b5362;border-radius:10px;padding:12px;overflow-y:auto;scrollbar-gutter:stable;overscroll-behavior:contain;background:rgba(12,15,21,.9);box-shadow:0 5px 18px #0008}.col:last-child{border-right:1px solid #4b5362}.center{display:flex;flex-direction:column;overflow:hidden}.center>.panel{flex:0 0 auto}.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;margin-bottom:12px;padding:12px}.panel h2,.panel h3{margin:0 0 9px;font-size:14px}.row{display:flex;gap:8px;align-items:center}.row>*{min-width:0}.grow{flex:1}
input,textarea,select{width:100%;background:#0f1218;color:var(--text);border:1px solid var(--line);border-radius:7px;padding:8px}textarea{resize:vertical;min-height:68px}label{display:block;color:var(--muted);font-size:12px;margin:8px 0 4px}button{border:1px solid var(--line);background:var(--panel2);color:var(--text);border-radius:7px;padding:7px 10px}button:hover{border-color:#66758e}button.primary{background:#284a74;border-color:#3f6d9f}button.good{color:var(--good)}button.bad{color:var(--bad)}button.small{font-size:12px;padding:4px 7px}.danger{color:var(--bad)}
.scene,.char{padding:9px;border:1px solid var(--line);border-radius:8px;margin:7px 0;background:#151923}.scene.active{border-color:var(--accent)}.scene-title,.char-name{font-weight:700}.tiny{font-size:12px;color:var(--muted)}
.avatar{position:relative;display:inline-grid;place-items:center;flex:0 0 auto;width:48px;height:48px;border-radius:9px;overflow:hidden;border:1px solid var(--line);background:linear-gradient(145deg,#283143,#171c27);color:#b9c7dc;font-weight:800;letter-spacing:.04em}.avatar img{position:absolute;inset:0;z-index:1;width:100%;height:100%;object-fit:cover;border-radius:inherit}.avatar.speaker-choice{cursor:pointer}.avatar.speaker-choice:hover{border-color:#778aa8}.avatar.speaker-choice:focus-visible{outline:2px solid var(--accent);outline-offset:3px}.avatar.speaker-active{overflow:visible;border-color:#f1d17a;box-shadow:0 0 0 2px #f1d17a55,0 0 18px #f1d17a77}.avatar.speaker-active::before{content:"";position:absolute;z-index:3;left:50%;top:50%;width:78px;height:78px;transform:translate(-50%,-50%);pointer-events:none;background:center/contain no-repeat url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Ccircle cx='50' cy='50' r='37' fill='none' stroke='%23f1d17a' stroke-width='1.8' opacity='.85'/%3E%3Ccircle cx='50' cy='50' r='33' fill='none' stroke='%23f1d17a' stroke-width='.8' opacity='.55'/%3E%3Cpath fill='%23ffe59a' d='M50 0 57 36 50 31 43 36ZM50 100 43 64 50 69 57 64ZM0 50 36 43 31 50 36 57ZM100 50 64 57 69 50 64 43Z'/%3E%3Cpath fill='%23b58b3d' d='M50 0 50 31 43 36ZM50 100 50 69 57 64ZM0 50 31 50 36 57ZM100 50 69 50 64 43Z'/%3E%3C/svg%3E");filter:drop-shadow(0 0 5px #f7ca55)}.avatar.large{width:150px;height:190px;border-radius:12px;font-size:28px}.portrait-section{border-top:1px solid var(--line);margin-top:14px;padding-top:12px}.portrait-layout{display:grid;grid-template-columns:170px 1fr;gap:14px}.portrait-active{display:flex;flex-direction:column;align-items:center;gap:6px}.portrait-gallery{display:flex;gap:8px;overflow-x:auto;padding:4px 0 8px}.portrait-tile{flex:0 0 126px;border:1px solid var(--line);border-radius:9px;padding:7px;background:#151923}.portrait-tile .avatar{width:110px;height:110px}.portrait-label{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin:5px 0}.portrait-upload{padding:9px;border:1px dashed var(--line);border-radius:9px;background:#141821}.background-manager{display:grid;grid-template-columns:170px 1fr;gap:14px;align-items:start}.background-preview{width:160px;height:160px;border:1px solid var(--line);border-radius:10px;background-color:#11151d;background-position:top left;background-repeat:repeat;background-size:160px 160px;box-shadow:inset 0 0 0 999px #090b0f55}
.relay-job,.target-card{border:1px solid var(--line);border-radius:9px;padding:9px;margin:8px 0;background:#151923}.relay-job.queued{border-left:3px solid var(--warn)}.relay-job.copied{border-left:3px solid var(--accent)}.relay-job.completed{border-left:3px solid var(--good)}.relay-job.cancelled{opacity:.55;border-left:3px solid var(--bad)}.relay-packet{margin:7px 0}.relay-packet summary{cursor:pointer;color:var(--muted);font-size:12px}.relay-packet pre{max-height:220px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;background:#0f1218;border:1px solid var(--line);border-radius:7px;padding:8px;font:11px/1.4 ui-monospace,SFMono-Regular,Consolas,monospace}.relay-reply{min-height:92px}.target-card a,.relay-job a{color:var(--accent)}
.transcript{flex:1;min-height:0;overflow-y:auto;scrollbar-gutter:stable;padding-right:4px}.msg{border:1px solid var(--line);border-radius:10px;margin:9px 0;padding:10px;background:#151923}.msg.draft{border-left:3px solid var(--warn)}.msg.accepted{border-left:3px solid var(--good)}.msg.rejected{opacity:.45;border-left:3px solid var(--bad)}.msg.canon{border-left:3px solid var(--accent)}.msg-head{display:flex;gap:8px;align-items:center;margin-bottom:6px}.speaker{font-weight:750}.badge{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:1px 6px}.msg-body{white-space:pre-wrap}.actions{display:flex;gap:5px;flex-wrap:wrap;margin-top:8px}
.compose{flex:0 0 auto;background:rgba(17,19,25,.97);padding-top:9px}.grid2{display:grid;grid-template-columns:1fr 1fr;gap:8px}.canon-entry{font-size:13px;padding:9px;border-bottom:1px solid var(--line)}.canon-entry:last-child{border-bottom:0}.canon-preview{padding:7px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}.canon-preview:last-child{border-bottom:0}.canon-ledger-list,.chronicle-list{max-height:48vh;overflow-y:auto;scrollbar-gutter:stable;border:1px solid var(--line);border-radius:8px;background:#141821}.chronicle-entry{padding:9px;border-bottom:1px solid var(--line)}.chronicle-entry:last-child{border-bottom:0}.file-menu{position:relative}.file-menu summary{list-style:none;cursor:pointer;border:1px solid var(--line);background:var(--panel2);border-radius:7px;padding:7px 12px}.file-menu summary::-webkit-details-marker{display:none}.file-menu[open] summary{border-color:var(--accent)}.file-menu-items{position:absolute;right:0;top:calc(100% + 6px);width:190px;padding:6px;background:var(--panel);border:1px solid var(--line);border-radius:9px;box-shadow:0 12px 32px #0009;z-index:30}.file-menu-items button{display:block;width:100%;text-align:left;border:0;background:transparent}.file-menu-items button:hover{background:var(--panel2)}.empty{color:var(--muted);padding:16px;text-align:center}.modal{position:fixed;inset:0;background:#000a;display:none;align-items:center;justify-content:center;z-index:20}.modal.open{display:flex}.dialog{width:min(680px,94vw);max-height:90vh;overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px}.dialog.wide{width:min(920px,96vw)}.dialog h2{margin-top:0}.notice{padding:8px;border-radius:7px;background:#131c28;color:var(--muted);font-size:13px;margin:8px 0}.path-value{overflow-wrap:anywhere;user-select:text}.hidden{display:none!important}
@media(max-width:1100px){html,body{height:auto;overflow:auto}.layout{grid-template-columns:240px 1fr;height:auto;min-height:calc(100vh - 58px);overflow:visible}.col{height:auto;overflow:visible}.center{display:block;overflow:visible}.transcript{min-height:50vh;overflow:visible}.compose{position:sticky;bottom:0}.right{grid-column:1/-1;border-top:1px solid var(--line);display:grid;grid-template-columns:1fr 1fr;gap:12px}.right .panel{margin:0}}@media(max-width:720px){.layout{display:block}.col{border-right:0;border-bottom:1px solid var(--line)}.right{display:block}.right .panel{margin-bottom:12px}.portrait-layout{grid-template-columns:1fr}.portrait-active{align-items:flex-start}}
</style>
</head>
<body>
<div id="characterWallpaper" class="character-wallpaper" aria-hidden="true"></div>
<header><div><div class="brand">Polyphonic Local</div><div class="sub">Local conductor. Separate minds. Browser relays.</div></div><div class="spacer"></div><span id="status" class="status">Starting…</span><details id="fileMenu" class="file-menu"><summary>File</summary><div class="file-menu-items"><button onclick="saveWorldFile()">Save world file</button><button onclick="chooseWorldFile()">Load world file</button><button class="bad" onclick="clearWorld()">Clear world</button></div></details><button onclick="openSettings()">Model settings</button><input id="worldFileInput" class="hidden" type="file" accept=".zip,.polycond.zip,.json,.polycond.json" onchange="loadWorldFile(this)"><input id="characterCardInput" class="hidden" type="file" accept=".zip,.polychar.zip" onchange="importCharacterCard(this)"></header>
<div class="layout">
<aside class="col">
 <section class="panel"><h2>World</h2><label>Title</label><input id="worldTitle"><label>Premise and tone</label><textarea id="worldPremise"></textarea><button class="primary" onclick="saveWorld()">Save world</button></section>
 <section class="panel"><div class="row"><h2 class="grow">Scenes</h2><button class="small" onclick="newScene()">+ Scene</button></div><div id="scenes"></div></section>
 <section class="panel"><div class="row"><h2 class="grow">Cast</h2><button class="small" onclick="chooseCharacterCard()">Import card</button><button class="small" onclick="editCharacter()">+ Character</button></div><div id="characters"></div></section>
</aside>
<main class="col center">
 <section class="panel"><div class="row"><div class="grow"><h2 id="sceneHeading">Scene</h2><div id="sceneMeta" class="tiny"></div></div><button class="small" onclick="editCurrentScene()">Edit scene</button></div></section>
 <section id="transcript" class="transcript"></section>
 <section class="compose">
  <div class="panel"><div class="grid2"><div><label>Speaker</label><select id="speaker" onchange="speakerChanged()"></select></div><div><label>Audience</label><select id="audience"></select></div></div>
  <label>Contribution or direction</label><textarea id="composer" placeholder="Write dialogue, an action, a private instruction, or a director prompt."></textarea>
  <div class="actions"><button onclick="addMessage()" title="Store this exact text in the scene transcript">Add to Scene</button><button onclick="generateSpeaker()">Generate locally</button><button onclick="generateCast()" title="Generate a separate local Draft for every participant in this scene">Local Gen</button><button class="primary" onclick="queueBrowserTurn()">Queue browser turn</button><button onclick="copyPacket()">Copy packet only</button></div></div>
 </section>
</main>
<aside class="col right">
 <section class="panel"><div class="row"><h2 class="grow">Browser Relay</h2><button class="small" onclick="clearRelayHistory()">Clear</button><button class="small" onclick="openRelayTargets()">Destinations</button></div><div class="notice">Review the packet before copying it. You choose where to paste it and which reply to bring back.</div><div id="relayQueue"></div></section>
 <section class="panel"><h2>Data Safety</h2><div class="tiny">Active state file</div><div id="dataPath" class="notice path-value">Loading…</div><div class="tiny">Project backups include the state, portrait galleries, and character backgrounds.</div><div class="row" style="margin-top:8px"><button onclick="backupProject()">Back up project</button><button onclick="openDataFolder()">Open data folder</button></div><div id="backupResult" class="tiny"></div></section>
 <section class="panel"><div class="row"><h2 class="grow">Canon Ledger</h2><button class="small" onclick="openCanonLedger()">Open full ledger</button></div><div class="notice">Canon is the short list of facts that must stay true. The transcript remains the full story.</div><div id="canonSummary"></div></section>
 <section class="panel"><h2>How this is polyphonic</h2><div class="notice">Every character gets a separate prompt, private card, and visibility-filtered history. A turn can go to the local model or through a manually assigned browser destination. Rejected material disappears from future context.</div></section>
</aside>
</div>

<div id="settingsModal" class="modal"><div class="dialog"><h2>Local model server</h2><div class="notice">LM Studio: start the Local Server in Developer mode. Ollama: its local OpenAI-compatible server normally runs automatically.</div><label>Base URL</label><input id="baseUrl"><label>API key (local servers usually ignore this)</label><input id="apiKey"><div class="row"><div class="grow"><label>Model</label><select id="modelSelect"></select></div><button style="margin-top:22px" onclick="discoverModels()">Find models</button></div><div class="grid2"><div><label>Temperature</label><input id="temperature" type="number" min="0" max="2" step="0.1"></div><div><label>Maximum output tokens</label><input id="maxTokens" type="number" min="64" max="8192"></div><div><label>Visible history messages</label><input id="contextMessages" type="number" min="4" max="300"></div><div><label>Timeout seconds</label><input id="requestTimeout" type="number" min="30" max="1800"></div></div><label><input id="disableThinking" type="checkbox" style="width:auto"> Force non-thinking character turns (LM Studio)</label><label><input id="stripThinking" type="checkbox" style="width:auto"> Hide legacy &lt;think&gt; blocks</label><div class="row"><button class="primary" onclick="saveSettings()">Save and test</button><button onclick="closeModal('settingsModal')">Close</button></div><div id="settingsResult" class="notice"></div></div></div>

<div id="characterModal" class="modal"><div class="dialog"><h2 id="characterDialogTitle">Participant</h2><input id="charId" type="hidden"><label>Name</label><input id="charName"><div class="grid2"><div><label>Participation type</label><select id="charParticipantType" onchange="participantTypeChanged()"><option value="character">Character</option><option value="co_conductor">Co-conductor</option></select></div><div><label>Role</label><input id="charRole" placeholder="Fighter, world building, antagonist…"></div></div><label>Core identity and personality</label><textarea id="charPersona"></textarea><div class="row"><button id="refreshCoreButton" type="button" onclick="refreshCoreDetails()">Refresh Core Details</button><span id="coreRefreshStatus" class="tiny grow"></span></div><div class="tiny">This queues the full participant profile for the next browser packet only. It never sends anything.</div><label>Current goals</label><textarea id="charGoals"></textarea><label>Private secrets and motives</label><textarea id="charSecrets"></textarea><label>Voice and manner</label><textarea id="charVoice"></textarea><label>Known facts and personal memory</label><textarea id="charKnowledge"></textarea><label>Turn packet instructions</label><textarea id="charTurnInstructions" style="min-height:120px"></textarea><div class="tiny">These response instructions are included on every local or browser turn and may be edited freely.</div><label>Optional local model override</label><input id="charModel" placeholder="Leave blank to use the default local model"><label>Browser relay destination</label><div class="row"><select id="charRelayTarget" class="grow"></select></div><section class="portrait-section"><div class="row"><h3 class="grow">Character Chronicle</h3><span class="tiny">Major plot points from this participant's point of view</span></div><div class="notice">The Chronicle is private character memory, not the complete transcript. Accepted entries travel with a saved character card.</div><input id="chronicleEntryId" type="hidden"><label>Short title (optional)</label><input id="chronicleTitle" placeholder="The oath at Blackwater"><label>What changed for this character?</label><textarea id="chronicleText" placeholder="Write the event as this character understands or remembers it."></textarea><div class="row"><select id="chronicleStatus"><option value="accepted">Accepted memory</option><option value="draft">Draft proposal</option><option value="rejected">Rejected</option></select><button class="primary" onclick="saveChronicleEntry()">Save plot point</button><button onclick="clearChronicleForm()">New</button></div><div id="chronicleList" class="chronicle-list" style="margin-top:10px"></div></section><section class="portrait-section"><div class="row"><h3 class="grow">Portrait gallery</h3><span class="tiny">PNG, JPEG, or WebP · 8 MB maximum</span></div><div id="portraitManager"></div></section><section class="portrait-section"><div class="row"><h3 class="grow">Character background</h3><span class="tiny">One seamless tile · PNG, JPEG, or WebP · 8 MB maximum</span></div><div class="notice">Shown dimly around the application when this participant is the active speaker.</div><div id="backgroundManager"></div></section><div class="row" style="margin-top:14px"><button class="primary" onclick="saveCharacter()">Save participant</button><button id="saveCharacterCardButton" onclick="saveCharacterCard()">Save character card</button><button onclick="closeModal('characterModal')">Cancel</button><button id="deleteCharButton" class="danger" onclick="deleteCharacter()">Delete</button></div></div></div>

<div id="relayTargetsModal" class="modal"><div class="dialog"><h2>Browser destinations</h2><div class="notice">A destination is a named browser tab or online-LLM workspace. Polyphonic stores only its label and optional URL; it does not call the provider's API.</div><div id="relayTargetsList"></div><section class="portrait-section"><h3 id="relayTargetFormTitle">New destination</h3><input id="relayTargetId" type="hidden"><div class="grid2"><div><label>Name</label><input id="relayTargetName" placeholder="Valkyrie — Claude tab"></div><div><label>Provider</label><input id="relayTargetProvider" placeholder="Claude, ChatGPT, Gemini…"></div></div><label>Browser URL (optional)</label><input id="relayTargetUrl" type="url" placeholder="https://claude.ai/"><label>Notes (optional)</label><textarea id="relayTargetNotes" placeholder="Which account, project, or conversation to use."></textarea><div class="actions"><button class="primary" onclick="saveRelayTarget()">Save destination</button><button onclick="clearRelayTargetForm()">New</button><button onclick="closeModal('relayTargetsModal')">Close</button></div></section></div></div>

<div id="canonModal" class="modal"><div class="dialog wide"><h2>Canon Ledger</h2><div class="notice">Keep durable facts here: promises, injuries, discoveries, relationships, and world rules. The transcript—not this ledger—is the complete story.</div><label>Add a canon fact</label><textarea id="canonText" placeholder="A fact that is now true."></textarea><div class="row"><select id="canonScope"><option value="world">Whole world</option><option value="scene">Current scene</option></select><button class="primary" onclick="addCanon()">Add fact</button></div><label>Search canon</label><input id="canonSearch" type="search" placeholder="Search facts, scenes, or participants" oninput="renderCanonManager()"><div id="canonModalList" class="canon-ledger-list"></div><div class="row" style="margin-top:12px"><div class="grow"></div><button onclick="closeModal('canonModal')">Close</button></div></div></div>

<div id="messageEditModal" class="modal"><div class="dialog"><h2>Edit Draft</h2><div class="notice">This changes only the stored Draft. Select, rewrite, or remove any part of the response before accepting it.</div><input id="editMessageId" type="hidden"><label>Draft text</label><textarea id="editMessageContent" style="min-height:280px"></textarea><div class="row"><button class="primary" onclick="saveDraftEdit()">Save changes</button><button onclick="closeModal('messageEditModal')">Cancel</button></div></div></div>

<div id="sceneModal" class="modal"><div class="dialog"><h2>Scene</h2><input id="sceneId" type="hidden"><label>Title</label><input id="sceneTitle"><label>Location</label><input id="sceneLocation"><label>Summary, objective, and immediate situation</label><textarea id="sceneSummary"></textarea><label>Cast present</label><div id="sceneCast"></div><div class="row"><button class="primary" onclick="saveScene()">Save scene</button><button onclick="closeModal('sceneModal')">Cancel</button><button id="deleteSceneButton" class="danger" onclick="deleteScene()">Delete</button></div></div></div>

<script>
let state=null; let appInfo=null; let busy=false;

const roomButton=document.createElement('button');
roomButton.textContent='Adjutant room';
roomButton.onclick=()=>location.assign('/room');
document.getElementById('fileMenu').before(roomButton);


const $=id=>document.getElementById(id);
const DEFAULT_CHARACTER_TURN_INSTRUCTIONS=`This is a character-turn packet from the user's local fiction project.
Treat the section labelled SYSTEM as the role, privacy, and scene instructions for this turn.
Return only the character's final in-scene contribution. Do not discuss the packet, expose reasoning, or add headings.`;
const DEFAULT_CO_CONDUCTOR_TURN_INSTRUCTIONS=`This is a co-conductor turn packet from the user's local fiction project.
Help manage scene progression, pacing, consequences, environmental events, minor non-player characters, story suggestions, and continuity.
Do not control primary player characters unless the Core Details explicitly permit it.
Return only the co-conductor's contribution or recommendation. Do not discuss the packet, expose reasoning, or add headings.`;
function esc(s){return String(s??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));}
async function api(action,payload={}){const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...payload})});const data=await r.json();if(!r.ok||data.ok===false)throw new Error(data.error||`HTTP ${r.status}`);return data;}
function setStatus(text,bad=false){$('status').textContent=text;$('status').style.color=bad?'var(--bad)':'var(--muted)';}





async function load(){try{const [stateResponse,infoResponse]=await Promise.all([fetch('/api/state'),fetch('/api/info')]);state=await stateResponse.json();appInfo=await infoResponse.json();render();const notice=appInfo.recovery_notice||appInfo.migration_notice;setStatus(notice||'Local state ready',!!appInfo.recovery_notice);}catch(e){setStatus(e.message,true)}}
function currentScene(){return state.scenes.find(s=>s.id===state.current_scene_id)||state.scenes[0];}
function charName(id){return state.characters.find(c=>c.id===id)?.name||'Unknown';}
function relayTarget(id){return (state.relay_targets||[]).find(target=>target.id===id)||null;}
function sceneName(id){return state.scenes.find(scene=>scene.id===id)?.title||'Deleted scene';}
function initials(name){return String(name||'?').trim().split(/\s+/).slice(0,2).map(x=>x[0]||'').join('').toUpperCase()||'?';}
function activePortrait(c){const portraits=Array.isArray(c?.portraits)?c.portraits:[];return portraits.find(p=>p.id===c.active_portrait_id)||portraits[0]||null;}
function portraitUrl(c,p){return `/api/portrait?character_id=${encodeURIComponent(c.id)}&portrait_id=${encodeURIComponent(p.id)}`;}
function backgroundUrl(c){return `/api/background?character_id=${encodeURIComponent(c.id)}&v=${encodeURIComponent(c.background?.filename||'')}`;}
function portraitVisual(c,p,extra='',selectable=false){const interaction=selectable?` role="button" tabindex="0" data-character-id="${esc(c.id)}" title="Make ${esc(c.name)} the active speaker" onclick="event.stopPropagation();selectSpeakerFromPortrait(this.dataset.characterId)" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();selectSpeakerFromPortrait(this.dataset.characterId)}"`:'';return `<span class="avatar ${extra}"${interaction}><span>${esc(initials(c.name))}</span>${p?`<img src="${esc(portraitUrl(c,p))}" alt="Portrait of ${esc(c.name)}" onerror="this.remove()">`:''}</span>`;}
function applyCharacterWallpaper(){const character=state.characters.find(c=>c.id===$('speaker').value);const wallpaper=$('characterWallpaper');const image=character?.background?.filename?`url("${backgroundUrl(character)}")`:'none';wallpaper.style.backgroundImage=image;document.documentElement.style.setProperty('--character-wallpaper',image);}
function speakerChanged(){render();}
function selectSpeakerFromPortrait(characterId){const speaker=$('speaker');if(![...speaker.options].some(option=>option.value===characterId)){setStatus(`${charName(characterId)} is offstage. Add them to this scene before selecting them.`,true);return;}speaker.value=characterId;render();setStatus(`${charName(characterId)} is the active speaker`);}
function renderRelayQueue(){const root=$('relayQueue');const remembered=new Map([...root.querySelectorAll('.relay-reply')].map(area=>[area.dataset.jobId,area.value]));const all=(state.relay_jobs||[]).slice().reverse();const jobs=[...all.filter(job=>job.status==='queued'||job.status==='copied'),...all.filter(job=>job.status==='completed'||job.status==='cancelled').slice(0,10)];if(!jobs.length){root.innerHTML='<div class="empty">No browser turns queued.</div>';return;}root.innerHTML=jobs.map(job=>{const open=job.status==='queued'||job.status==='copied';const provider=job.target_provider||job.target_name||'browser';const targetLink=job.target_url?`<a href="${esc(job.target_url)}" target="_blank" rel="noopener noreferrer">Open ${esc(provider)}</a>`:'';return `<article class="relay-job ${esc(job.status)}"><div class="row"><strong class="grow">${esc(job.character_name)}</strong><span class="badge">${esc(job.status)}</span><span class="badge">${job.included_core_details?'Core Details included':'Compact turn'}</span></div><div class="tiny">${esc(sceneName(job.scene_id))} → ${esc(job.target_name)} ${targetLink}</div><details class="relay-packet"><summary>Preview packet</summary><pre>${esc(job.prompt_text)}</pre></details>${open?`<div class="actions"><button class="small" data-job-id="${esc(job.id)}" onclick="copyRelayPrompt(this)">Copy prompt</button><button class="small bad" data-job-id="${esc(job.id)}" onclick="cancelRelay(this)">Cancel</button></div><div class="tiny">Copy only what you intend to share. The packet may contain private character details.</div><label>Paste the browser reply manually</label><textarea class="relay-reply" data-job-id="${esc(job.id)}" placeholder="Paste only the online model's final character reply here."></textarea><button class="good" data-job-id="${esc(job.id)}" onclick="storeRelayDraft(this)">Store as Draft</button>`:job.status==='completed'?`<div class="tiny">Draft stored in the transcript.</div>`:'<div class="tiny">This relay was cancelled.</div>'}</article>`}).join('');for(const area of root.querySelectorAll('.relay-reply')){if(remembered.has(area.dataset.jobId))area.value=remembered.get(area.dataset.jobId);}}
function canonScopeLabel(entry){return entry.scope==='world'?'whole world':sceneName(entry.scope)}
function canonAudienceLabel(entry){const audience=Array.isArray(entry.audience)&&entry.audience.length?entry.audience:['public'];return audience.includes('public')?'public':'private to '+audience.map(charName).join(', ')}
function renderCanonSummary(){const root=$('canonSummary');const entries=(state.canon||[]).slice().reverse();if(!entries.length){root.innerHTML='<div class="empty">No canon facts yet.</div>';return;}root.innerHTML=`<div class="tiny">${entries.length} fact${entries.length===1?'':'s'} saved</div>`+entries.slice(0,3).map(entry=>`<div class="canon-preview">${esc(entry.text)}<div class="tiny">${esc(canonScopeLabel(entry))} · ${esc(canonAudienceLabel(entry))}</div></div>`).join('')+(entries.length>3?`<div class="tiny" style="margin-top:7px">Open the ledger to browse all ${entries.length} facts.</div>`:'')}
function renderCanonManager(){const root=$('canonModalList');if(!root)return;const query=($('canonSearch')?.value||'').trim().toLowerCase();const entries=(state.canon||[]).slice().reverse().filter(entry=>[entry.text,canonScopeLabel(entry),canonAudienceLabel(entry)].join(' ').toLowerCase().includes(query));root.innerHTML=entries.length?entries.map(entry=>`<div class="canon-entry"><div class="row"><div class="grow"><div>${esc(entry.text)}</div><div class="tiny">${esc(canonScopeLabel(entry))} · ${esc(canonAudienceLabel(entry))}</div></div><button class="small bad" data-canon-id="${esc(entry.id)}" onclick="deleteCanon(this)">Remove</button></div></div>`).join(''):`<div class="empty">${query?'No matching canon facts.':'No canon facts yet.'}</div>`}
function openCanonLedger(){$('canonSearch').value='';renderCanonManager();openModal('canonModal')}
function render(){
 const transcript=$('transcript');const keepTranscriptAtBottom=transcript.scrollHeight-transcript.scrollTop-transcript.clientHeight<80;const previousTranscriptTop=transcript.scrollTop;
 $('worldTitle').value=state.world.title||'';$('worldPremise').value=state.world.premise||'';
 $('dataPath').textContent=appInfo?.state_path||'State path unavailable';$('dataPath').title=appInfo?.state_path||'';$('backupResult').textContent=appInfo?.backup_notice||'';
 const cs=currentScene();$('sceneHeading').textContent=cs?.title||'Scene';$('sceneMeta').textContent=[cs?.location,cs?.summary].filter(Boolean).join(' — ');
 const speakerValue=$('speaker').value;$('speaker').innerHTML='<option value="director">Director / You</option>'+state.characters.filter(c=>cs?.cast?.includes(c.id)).map(c=>`<option value="${c.id}">${esc(c.name)}</option>`).join('');if([...$('speaker').options].some(o=>o.value===speakerValue))$('speaker').value=speakerValue;const activeSpeakerId=$('speaker').value;
 $('scenes').innerHTML=state.scenes.map(s=>`<div class="scene ${s.id===state.current_scene_id?'active':''}" onclick="selectScene('${s.id}')"><div class="scene-title">${esc(s.title)}</div><div class="tiny">${esc(s.location||'No location')}</div></div>`).join('');
 $('characters').innerHTML=state.characters.length?state.characters.map(c=>{const present=cs?.cast?.includes(c.id);const selected=c.id===activeSpeakerId;const target=relayTarget(c.relay_target_id);return `<div class="char"><div class="row">${portraitVisual(c,activePortrait(c),`speaker-choice${selected?' speaker-active':''}`,true)}<div class="grow"><div class="char-name">${esc(c.name)}</div><div class="tiny">${esc(c.role||'No role')} · ${c.participant_type==='co_conductor'?'Co-conductor':'Character'}</div><div class="tiny">${target?'Browser: '+esc(target.name):'No browser destination'}</div>${c.core_refresh_pending?'<div class="tiny" style="color:var(--warn)">Core Details refresh queued</div>':''}</div><span class="badge">${present?'in scene':'offstage'}</span><button class="small" data-character-id="${esc(c.id)}" onclick="event.stopPropagation();editCharacter(this.dataset.characterId)">Edit</button></div></div>`}).join(''):'<div class="empty">Add the first character.</div>';
 const msgs=state.messages.filter(m=>m.scene_id===state.current_scene_id);
 transcript.innerHTML=msgs.length?msgs.map(m=>`<article class="msg ${esc(m.status||'draft')}"><div class="msg-head"><span class="speaker">${esc(m.speaker_name)}</span><span class="badge">${esc(m.status)}</span><span class="badge">${esc((m.audience||['public']).includes('public')?'public':'private')}</span>${m.source==='browser_relay'?'<span class="badge">browser relay</span>':''}${m.edited_at?'<span class="badge">edited</span>':''}<span class="tiny grow">${esc(m.created_at||'')}</span></div><div class="msg-body">${esc(m.content)}</div><div class="actions">${m.status==='draft'?`<button class="small primary" onclick="openDraftEditor('${m.id}')">Edit Draft</button>${m.source==='browser_relay'?`<button class="small" onclick="requestRevision('${m.id}')">Give feedback</button>`:''}`:''}<button class="small good" onclick="setMessageStatus('${m.id}','accepted')">Accept</button><button class="small bad" onclick="setMessageStatus('${m.id}','rejected')">Reject</button><button class="small" onclick="setMessageStatus('${m.id}','canon')">Canon</button><button class="small" onclick="deleteMessage('${m.id}')">Delete</button></div></article>`).join(''):'<div class="empty">The scene is quiet. Add a direction or generate a character.</div>';requestAnimationFrame(()=>{transcript.scrollTop=keepTranscriptAtBottom?transcript.scrollHeight:previousTranscriptTop});
 const audienceValue=$('audience').value;$('audience').innerHTML='<option value="public">Public scene</option>'+state.characters.map(c=>`<option value="${c.id}">Private to ${esc(c.name)}</option>`).join('');if([...$('audience').options].some(o=>o.value===audienceValue))$('audience').value=audienceValue;
 applyCharacterWallpaper();
 renderCanonSummary();if($('canonModal').classList.contains('open'))renderCanonManager();
 renderRelayQueue();
}
async function refreshFrom(data){if(data.state)state=data.state;else await load();render();}
async function saveWorld(){try{await refreshFrom(await api('save_world',{world:{title:$('worldTitle').value,premise:$('worldPremise').value}}));setStatus('World saved')}catch(e){alert(e.message)}}
async function selectScene(id){await refreshFrom(await api('select_scene',{scene_id:id}));}
function newScene(){openScene({id:'',title:'New Scene',location:'',summary:'',cast:[]});}
function editCurrentScene(){openScene(currentScene());}
function openScene(s){$('sceneId').value=s.id||'';$('sceneTitle').value=s.title||'';$('sceneLocation').value=s.location||'';$('sceneSummary').value=s.summary||'';$('sceneCast').innerHTML=state.characters.map(c=>`<label><input style="width:auto" type="checkbox" value="${c.id}" ${s.cast?.includes(c.id)?'checked':''}> ${esc(c.name)}</label>`).join('')||'<div class="empty">Create characters first.</div>';$('deleteSceneButton').style.display=s.id?'inline-block':'none';openModal('sceneModal');}
async function saveScene(){const cast=[...$('sceneCast').querySelectorAll('input:checked')].map(x=>x.value);try{await refreshFrom(await api('save_scene',{scene:{id:$('sceneId').value,title:$('sceneTitle').value,location:$('sceneLocation').value,summary:$('sceneSummary').value,cast}}));closeModal('sceneModal')}catch(e){alert(e.message)}}
async function deleteScene(){if(!confirm('Delete this scene and its transcript?'))return;try{await refreshFrom(await api('delete_scene',{scene_id:$('sceneId').value}));closeModal('sceneModal')}catch(e){alert(e.message)}}

function renderCharacterRelayOptions(selectedValue=''){const select=$('charRelayTarget');if(!select)return;const saved=(state.relay_targets||[]).map(target=>`<option value="${esc(target.id)}">Saved: ${esc(target.name)}${target.provider?' — '+esc(target.provider):''}</option>`).join('');select.innerHTML='<option value="">No browser destination</option>'+saved;if([...select.options].some(option=>option.value===selectedValue))select.value=selectedValue;}

function editCharacter(id=''){const c=state.characters.find(x=>x.id===id)||{id:'',name:'',role:'',persona:'',goals:'',secrets:'',voice:'',knowledge:'',model:'',relay_target_id:'',participant_type:'character',turn_instructions:DEFAULT_CHARACTER_TURN_INSTRUCTIONS,core_refresh_pending:true,portraits:[],active_portrait_id:'',background:{}};$('characterDialogTitle').textContent=id?'Edit participant':'New participant';for(const [el,key] of [['charId','id'],['charName','name'],['charRole','role'],['charPersona','persona'],['charGoals','goals'],['charSecrets','secrets'],['charVoice','voice'],['charKnowledge','knowledge'],['charModel','model'],['charTurnInstructions','turn_instructions']])$(el).value=c[key]||'';$('charParticipantType').value=c.participant_type||'character';renderCharacterRelayOptions(c.relay_target_id||'');$('deleteCharButton').style.display=id?'inline-block':'none';$('saveCharacterCardButton').disabled=!id;clearChronicleForm();renderChronicleManager(c);renderCoreRefreshState(c);renderPortraitManager(c);renderBackgroundManager(c);openModal('characterModal');}
function participantTypeChanged(){const current=$('charTurnInstructions').value.trim();if(!current||current===DEFAULT_CHARACTER_TURN_INSTRUCTIONS||current===DEFAULT_CO_CONDUCTOR_TURN_INSTRUCTIONS){$('charTurnInstructions').value=$('charParticipantType').value==='co_conductor'?DEFAULT_CO_CONDUCTOR_TURN_INSTRUCTIONS:DEFAULT_CHARACTER_TURN_INSTRUCTIONS;}}
function renderCoreRefreshState(c){$('refreshCoreButton').disabled=!c?.id;$('coreRefreshStatus').textContent=!c?.id?'Save first; the first browser turn will include Core Details.':c.core_refresh_pending?'Core Details will be included in the next browser packet.':'Normal continuation packets omit Core Details.';}
function chronicleSceneLabel(entry){if(!entry.scene_id)return'Imported memory';return state.scenes.find(scene=>scene.id===entry.scene_id)?.title||'Earlier scene'}
function clearChronicleForm(){$('chronicleEntryId').value='';$('chronicleTitle').value='';$('chronicleText').value='';$('chronicleStatus').value='accepted'}
function renderChronicleManager(c){const root=$('chronicleList');if(!c?.id){root.innerHTML='<div class="empty">Save this participant before adding plot points.</div>';return;}const entries=(state.chronicle||[]).filter(entry=>entry.character_id===c.id).slice().reverse();root.innerHTML=entries.length?entries.map(entry=>`<div class="chronicle-entry"><div class="row"><div class="grow"><strong>${esc(entry.title||'Untitled plot point')}</strong><div class="tiny">${esc(chronicleSceneLabel(entry))} · ${esc(entry.status)}</div></div><button class="small" data-entry-id="${esc(entry.id)}" onclick="editChronicleEntry(this)">Edit</button><button class="small bad" data-entry-id="${esc(entry.id)}" onclick="deleteChronicleEntry(this)">Remove</button></div><div style="margin-top:5px;white-space:pre-wrap">${esc(entry.text)}</div></div>`).join(''):'<div class="empty">No plot points recorded yet.</div>'}
function editChronicleEntry(button){const entry=(state.chronicle||[]).find(item=>item.id===button.dataset.entryId);if(!entry)return;$('chronicleEntryId').value=entry.id;$('chronicleTitle').value=entry.title||'';$('chronicleText').value=entry.text||'';$('chronicleStatus').value=entry.status||'accepted'}
async function saveChronicleEntry(){const characterId=$('charId').value;if(!characterId){alert('Save this participant first.');return;}const text=$('chronicleText').value.trim();if(!text){alert('Write the plot point first.');return;}const entry={id:$('chronicleEntryId').value,character_id:characterId,scene_id:state.current_scene_id,title:$('chronicleTitle').value,text,status:$('chronicleStatus').value};try{await refreshFrom(await api('save_chronicle_entry',{entry}));clearChronicleForm();renderChronicleManager(state.characters.find(c=>c.id===characterId));setStatus('Chronicle plot point saved')}catch(e){alert(e.message)}}
async function deleteChronicleEntry(button){if(!confirm('Remove this plot point from the character Chronicle?'))return;const characterId=$('charId').value;try{await refreshFrom(await api('delete_chronicle_entry',{entry_id:button.dataset.entryId}));clearChronicleForm();renderChronicleManager(state.characters.find(c=>c.id===characterId));setStatus('Chronicle plot point removed')}catch(e){alert(e.message)}}
async function refreshCoreDetails(){const characterId=$('charId').value;if(!characterId){alert('Save this participant first.');return;}try{const data=await api('refresh_core_details',{character_id:characterId});await refreshFrom(data);renderCoreRefreshState(state.characters.find(c=>c.id===characterId));setStatus('Core Details queued for the next browser packet')}catch(e){alert(e.message)}}
function renderPortraitManager(c){const root=$('portraitManager');if(!c?.id){root.innerHTML='<div class="notice">Save this character once, then reopen the profile to add portraits.</div>';return;}const portraits=Array.isArray(c.portraits)?c.portraits:[];const active=activePortrait(c);const tiles=portraits.map(p=>`<div class="portrait-tile">${portraitVisual(c,p)}<div class="portrait-label tiny" title="${esc(p.label||p.original_name||'Portrait')}">${esc(p.label||p.original_name||'Portrait')}</div><div class="actions">${p.id===active?.id?'<span class="badge">Active</span>':`<button class="small" data-character-id="${esc(c.id)}" data-portrait-id="${esc(p.id)}" onclick="setActivePortrait(this)">Use</button>`}<button class="small bad" data-character-id="${esc(c.id)}" data-portrait-id="${esc(p.id)}" onclick="removePortrait(this)">Remove</button></div></div>`).join('');root.innerHTML=`<div class="portrait-layout"><div class="portrait-active">${portraitVisual(c,active,'large')}<div class="tiny">${active?'Active portrait':'Initials placeholder'}</div></div><div><div class="portrait-upload"><input id="portraitFile" type="file" accept="image/png,image/jpeg,image/webp"><label>Optional label</label><input id="portraitLabel" maxlength="80" placeholder="e.g. Battle armor"><button class="primary" style="margin-top:8px" onclick="uploadPortrait()">Upload and use</button></div><div class="portrait-gallery">${tiles||'<div class="empty">No portraits yet.</div>'}</div><div class="tiny">Removing a portrait takes it out of this gallery. Its file is retained locally so older state backups remain recoverable.</div></div></div>`;}
function readAsDataURL(file){return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(new Error('Could not read that image.'));reader.readAsDataURL(file);});}
async function uploadPortrait(){const charId=$('charId').value;const input=$('portraitFile');const file=input?.files?.[0];if(!file){alert('Choose a PNG, JPEG, or WebP image first.');return;}if(!['image/png','image/jpeg','image/webp'].includes(file.type)){alert('Portraits must be PNG, JPEG, or WebP images.');return;}if(file.size>8*1024*1024){alert('Portrait image is larger than 8 MB.');return;}try{setStatus('Uploading portrait…');const dataUrl=await readAsDataURL(file);const data=await api('upload_portrait',{character_id:charId,filename:file.name,label:$('portraitLabel').value,data_url:dataUrl});await refreshFrom(data);renderPortraitManager(state.characters.find(c=>c.id===charId));setStatus('Portrait uploaded')}catch(e){setStatus(e.message,true);alert(e.message)}}
async function setActivePortrait(button){const charId=button.dataset.characterId;try{const data=await api('set_active_portrait',{character_id:charId,portrait_id:button.dataset.portraitId});await refreshFrom(data);renderPortraitManager(state.characters.find(c=>c.id===charId));setStatus('Active portrait changed')}catch(e){alert(e.message)}}
async function removePortrait(button){if(!confirm('Remove this portrait from the character gallery?'))return;const charId=button.dataset.characterId;try{const data=await api('remove_portrait',{character_id:charId,portrait_id:button.dataset.portraitId});await refreshFrom(data);renderPortraitManager(state.characters.find(c=>c.id===charId));setStatus('Portrait removed from gallery')}catch(e){alert(e.message)}}
function renderBackgroundManager(c){const root=$('backgroundManager');if(!c?.id){root.innerHTML='<div class="notice">Save this character once, then reopen the profile to add a background.</div>';return;}const background=c.background?.filename?c.background:null;root.innerHTML=`<div class="background-manager"><div>${background?'<div id="backgroundPreview" class="background-preview" role="img" aria-label="Character background preview"></div>':'<div class="background-preview empty">No background</div>'}${background?`<div class="tiny" style="margin-top:5px">${esc(background.original_name||'Uploaded background')}</div>`:''}</div><div class="portrait-upload"><input id="backgroundFile" type="file" accept="image/png,image/jpeg,image/webp"><button class="primary" style="margin-top:8px" onclick="uploadBackground()">${background?'Replace background':'Upload background'}</button>${background?'<button class="bad" style="margin:8px 0 0 6px" onclick="removeBackground()">Remove</button>':''}<div class="tiny" style="margin-top:8px">The image repeats at its natural size; a seamless 512 × 512 square works well.</div></div></div>`;if(background)$('backgroundPreview').style.backgroundImage=`url("${backgroundUrl(c)}")`;}
async function uploadBackground(){const charId=$('charId').value;const input=$('backgroundFile');const file=input?.files?.[0];if(!file){alert('Choose a PNG, JPEG, or WebP image first.');return;}if(!['image/png','image/jpeg','image/webp'].includes(file.type)){alert('Backgrounds must be PNG, JPEG, or WebP images.');return;}if(file.size>8*1024*1024){alert('Background image is larger than 8 MB.');return;}try{setStatus('Uploading character background…');const dataUrl=await readAsDataURL(file);const data=await api('upload_background',{character_id:charId,filename:file.name,data_url:dataUrl});await refreshFrom(data);renderBackgroundManager(state.characters.find(c=>c.id===charId));setStatus('Character background uploaded')}catch(e){setStatus(e.message,true);alert(e.message)}}
async function removeBackground(){const charId=$('charId').value;if(!confirm('Remove this character background?'))return;try{const data=await api('remove_background',{character_id:charId});await refreshFrom(data);renderBackgroundManager(state.characters.find(c=>c.id===charId));setStatus('Character background removed')}catch(e){setStatus(e.message,true);alert(e.message)}}

async function saveCharacter(){try{const relayTargetId=$('charRelayTarget').value;const character={id:$('charId').value,name:$('charName').value,role:$('charRole').value,persona:$('charPersona').value,goals:$('charGoals').value,secrets:$('charSecrets').value,voice:$('charVoice').value,knowledge:$('charKnowledge').value,model:$('charModel').value,relay_target_id:relayTargetId,participant_type:$('charParticipantType').value,turn_instructions:$('charTurnInstructions').value};await refreshFrom(await api('save_character',{character}));closeModal('characterModal')}catch(e){alert(e.message)}}
async function deleteCharacter(){if(!confirm('Delete this character? Existing transcript remains.'))return;try{await refreshFrom(await api('delete_character',{character_id:$('charId').value}));closeModal('characterModal')}catch(e){alert(e.message)}}
function openRelayTargets(){clearRelayTargetForm();renderRelayTargets();openModal('relayTargetsModal');}
function renderRelayTargets(){const root=$('relayTargetsList');const targets=state.relay_targets||[];root.innerHTML=targets.length?targets.map(target=>`<div class="target-card"><div class="row"><div class="grow"><strong>${esc(target.name)}</strong><div class="tiny">${esc(target.provider||'Provider not specified')}</div></div>${target.url?`<a href="${esc(target.url)}" target="_blank" rel="noopener noreferrer">Open</a>`:''}<button class="small" data-target-id="${esc(target.id)}" onclick="editRelayTarget(this)">Edit</button><button class="small bad" data-target-id="${esc(target.id)}" onclick="deleteRelayTarget(this)">Delete</button></div>${target.notes?`<div class="tiny">${esc(target.notes)}</div>`:''}</div>`).join(''):'<div class="empty">No browser destinations yet.</div>';}
function clearRelayTargetForm(){$('relayTargetId').value='';$('relayTargetName').value='';$('relayTargetProvider').value='';$('relayTargetUrl').value='';$('relayTargetNotes').value='';$('relayTargetFormTitle').textContent='New destination';}
function editRelayTarget(button){const target=relayTarget(button.dataset.targetId);if(!target)return;$('relayTargetId').value=target.id;$('relayTargetName').value=target.name||'';$('relayTargetProvider').value=target.provider||'';$('relayTargetUrl').value=target.url||'';$('relayTargetNotes').value=target.notes||'';$('relayTargetFormTitle').textContent='Edit destination';}
async function saveRelayTarget(){const target={id:$('relayTargetId').value,name:$('relayTargetName').value,provider:$('relayTargetProvider').value,url:$('relayTargetUrl').value,notes:$('relayTargetNotes').value};try{const data=await api('save_relay_target',{target});await refreshFrom(data);renderRelayTargets();clearRelayTargetForm();setStatus('Browser destination saved')}catch(e){alert(e.message)}}
async function deleteRelayTarget(button){if(!confirm('Delete this browser destination? Character assignments to it will be cleared.'))return;try{const data=await api('delete_relay_target',{target_id:button.dataset.targetId});await refreshFrom(data);renderRelayTargets();clearRelayTargetForm();setStatus('Browser destination deleted')}catch(e){alert(e.message)}}
async function copyText(text){if(navigator.clipboard?.writeText){try{await navigator.clipboard.writeText(text);return}catch(_error){}}const area=document.createElement('textarea');area.value=text;area.setAttribute('readonly','');area.style.position='fixed';area.style.opacity='0';document.body.appendChild(area);area.select();const copied=document.execCommand('copy');area.remove();if(!copied)throw new Error('Clipboard access was denied. Select the packet preview and copy it manually.');}
async function queueBrowserTurn(){const characterId=$('speaker').value;if(characterId==='director'){alert('Select a character as speaker first.');return;}const character=state.characters.find(item=>item.id===characterId);if(!character?.relay_target_id){alert('Assign a browser destination in this character’s profile first.');return;}const instruction=$('composer').value.trim();const audience=$('audience').value==='public'?['public']:[$('audience').value];try{const data=await api('queue_relay',{character_id:characterId,instruction,audience});await refreshFrom(data);$('composer').value='';setStatus(`Browser turn queued for ${charName(characterId)}`)}catch(e){setStatus(e.message,true);alert(e.message)}}

async function copyRelayPrompt(button){const job=(state.relay_jobs||[]).find(item=>item.id===button.dataset.jobId);if(!job)return;try{await copyText(job.prompt_text);await refreshFrom(await api('mark_relay_copied',{job_id:job.id}));setStatus(`Prompt copied for ${job.character_name}`)}catch(e){setStatus(e.message,true);alert(e.message)}}
async function storeRelayDraft(button){const card=button.closest('.relay-job');const content=card.querySelector('.relay-reply')?.value.trim()||'';if(!content){alert('Paste the browser reply first.');return;}try{const data=await api('complete_relay',{job_id:button.dataset.jobId,content});await refreshFrom(data);setStatus(`Browser reply stored as Draft for ${data.message?.speaker_name||'character'}`)}catch(e){setStatus(e.message,true);alert(e.message)}}
async function cancelRelay(button){if(!confirm('Cancel this queued browser turn?'))return;try{await refreshFrom(await api('cancel_relay',{job_id:button.dataset.jobId}));setStatus('Browser turn cancelled')}catch(e){alert(e.message)}}
async function clearRelayHistory(){if(!(state.relay_jobs||[]).length){setStatus('Browser Relay is already clear');return;}if(!confirm('Clear all Browser Relay jobs?\n\nTranscript messages and character profiles will remain.'))return;try{await refreshFrom(await api('clear_relay_jobs',{confirmation:'CLEAR RELAY HISTORY'}));setStatus('Browser Relay history cleared')}catch(e){alert(e.message)}}
async function addMessage(){const text=$('composer').value.trim();if(!text)return;const sid=$('speaker').value;const audience=$('audience').value==='public'?['public']:[$('audience').value];try{await refreshFrom(await api('add_message',{speaker_id:sid,content:text,audience}));$('composer').value='';setStatus('Contribution added')}catch(e){alert(e.message)}}
async function generateSpeaker(){const sid=$('speaker').value;if(sid==='director'){alert('Select a character as speaker.');return;}const instruction=$('composer').value.trim();const audience=$('audience').value==='public'?['public']:[$('audience').value];await generate({character_ids:[sid],instruction,audience});}
async function generateCast(){const cs=currentScene();if(!cs.cast?.length){alert('Add characters to the scene cast first.');return;}const instruction=$('composer').value.trim();await generate({character_ids:cs.cast,instruction,audience:['public']});}
async function generate(payload){if(busy)return;busy=true;setStatus('Generating…');try{const data=await api('generate',payload);await refreshFrom(data);$('composer').value='';setStatus(`Generated ${data.generated?.length||0} contribution(s)`)}catch(e){setStatus(e.message,true);alert(e.message)}finally{busy=false}}
async function setMessageStatus(id,status){try{await refreshFrom(await api('set_message_status',{message_id:id,status}))}catch(e){alert(e.message)}}
function openDraftEditor(id){const message=state.messages.find(item=>item.id===id);if(!message||message.status!=='draft')return;$('editMessageId').value=id;$('editMessageContent').value=message.content||'';openModal('messageEditModal');setTimeout(()=>$('editMessageContent').focus(),0)}
async function saveDraftEdit(){const id=$('editMessageId').value;try{await refreshFrom(await api('edit_message',{message_id:id,content:$('editMessageContent').value}));closeModal('messageEditModal');setStatus('Draft changes saved')}catch(e){alert(e.message)}}
function requestRevision(id){const message=state.messages.find(item=>item.id===id);if(!message)return;const speaker=$('speaker');if(![...speaker.options].some(option=>option.value===message.speaker_id)){alert(`${message.speaker_name} is not currently available in this scene.`);return;}speaker.value=message.speaker_id;const audience=Array.isArray(message.audience)?message.audience:['public'];const audienceValue=audience.includes('public')?'public':audience[0];if([...$('audience').options].some(option=>option.value===audienceValue))$('audience').value=audienceValue;$('composer').value=`Revision feedback for ${message.speaker_name}:\n`;$('composer').focus();setStatus('Write your feedback, then choose Queue browser turn. The existing Draft remains unapproved.')}
async function deleteMessage(id){const message=state.messages.find(item=>item.id===id);const relayDraft=message?.source==='browser_relay'&&message?.status==='draft';const warning=relayDraft?'Delete this Draft? Its Browser Relay reply box will reopen so you can paste a replacement.':'Delete this transcript message?';if(!confirm(warning))return;try{await refreshFrom(await api('delete_message',{message_id:id}));setStatus(relayDraft?'Draft deleted; its Browser Relay reply box was reopened.':'Message deleted')}catch(e){alert(e.message)}}
async function addCanon(){const text=$('canonText').value.trim();if(!text)return;const scope=$('canonScope').value==='scene'?state.current_scene_id:'world';try{await refreshFrom(await api('add_canon',{text,scope}));$('canonText').value='';renderCanonManager()}catch(e){alert(e.message)}}
async function deleteCanon(button){if(!confirm('Remove this fact from Canon? The transcript will not be deleted.'))return;try{await refreshFrom(await api('delete_canon',{canon_id:button.dataset.canonId}));renderCanonManager();setStatus('Canon fact removed')}catch(e){alert(e.message)}}
async function copyPacket(){const sid=$('speaker').value;if(sid==='director'){alert('Select a character first.');return;}try{const data=await api('packet',{character_id:sid});await copyText(data.packet);setStatus(`Packet copied for ${charName(sid)}`)}catch(e){alert(e.message)}}
function openSettings(){const s=state.settings;$('baseUrl').value=s.base_url||'';$('apiKey').value=s.api_key||'local';$('temperature').value=s.temperature;$('maxTokens').value=s.max_tokens;$('contextMessages').value=s.context_messages;$('requestTimeout').value=s.request_timeout;$('disableThinking').checked=s.disable_thinking!==false;$('stripThinking').checked=!!s.strip_thinking;$('modelSelect').innerHTML=`<option value="${esc(s.model||'')}">${esc(s.model||'Find a loaded model')}</option>`;$('settingsResult').textContent='';openModal('settingsModal');}
async function discoverModels(){try{$('settingsResult').textContent='Looking for loaded models…';const data=await api('discover_models',{settings:{base_url:$('baseUrl').value,api_key:$('apiKey').value,request_timeout:Number($('requestTimeout').value||30)}});$('modelSelect').innerHTML=data.models.length?data.models.map(m=>`<option value="${esc(m)}">${esc(m)}</option>`).join(''):'<option value="">No loaded models found</option>';$('settingsResult').textContent=data.models.length?`Found ${data.models.length} model(s).`:'Server answered, but no model is loaded.';}catch(e){$('settingsResult').textContent=e.message}}
async function saveSettings(){const settings={base_url:$('baseUrl').value,api_key:$('apiKey').value,model:$('modelSelect').value,temperature:Number($('temperature').value),max_tokens:Number($('maxTokens').value),context_messages:Number($('contextMessages').value),request_timeout:Number($('requestTimeout').value),disable_thinking:$('disableThinking').checked,strip_thinking:$('stripThinking').checked};try{const data=await api('save_settings',{settings,test:true});await refreshFrom(data);$('settingsResult').textContent=`Connected. Models visible: ${data.models.join(', ')||'none loaded'}`;setStatus('Model server connected')}catch(e){$('settingsResult').textContent=e.message;setStatus('Model connection failed',true)}}
function closeFileMenu(){$('fileMenu').open=false}
async function downloadFrom(url,fallbackName){const response=await fetch(url);if(!response.ok){let message=`HTTP ${response.status}`;try{message=(await response.json()).error||message}catch(_error){}throw new Error(message)}const blob=await response.blob();const disposition=response.headers.get('Content-Disposition')||'';const match=disposition.match(/filename="([^"]+)"/);const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=match?.[1]||fallbackName;document.body.appendChild(link);link.click();link.remove();URL.revokeObjectURL(link.href)}
async function postPortableFile(url,file){const response=await fetch(`${url}?filename=${encodeURIComponent(file.name)}`,{method:'POST',headers:{'Content-Type':file.type||'application/octet-stream'},body:file});const data=await response.json();if(!response.ok||data.ok===false)throw new Error(data.error||`HTTP ${response.status}`);return data}
async function saveWorldFile(){closeFileMenu();try{setStatus('Preparing portable world file…');await downloadFrom('/api/export-project','polyphonic-world.polycond.zip');setStatus('World file saved')}catch(e){setStatus(e.message,true);alert(e.message)}}
function chooseWorldFile(){closeFileMenu();$('worldFileInput').click()}
async function loadWorldFile(input){const file=input.files?.[0];if(!file)return;if(!confirm('Load this world file and replace the current world, cast, transcript, Canon, and Chronicle? Your model settings and browser destination list will be kept.')){input.value='';return;}try{setStatus('Loading world file…');await refreshFrom(await postPortableFile('/api/import-project',file));setStatus('World file loaded')}catch(e){setStatus(e.message,true);alert(`Load failed: ${e.message}`)}finally{input.value=''}}
async function clearWorld(){closeFileMenu();if(!confirm('Clear the current world, cast, scenes, transcript, Canon, Chronicle, and relay queue?\n\nModel settings and your reusable browser destination list will be kept.'))return;try{await refreshFrom(await api('clear_world',{confirmation:'CLEAR ENTIRE WORLD'}));setStatus('World cleared. A new blank world is ready.')}catch(e){setStatus(e.message,true);alert(e.message)}}
function chooseCharacterCard(){$('characterCardInput').click()}
async function saveCharacterCard(){const characterId=$('charId').value;if(!characterId){alert('Save this participant first.');return;}if(!confirm('Save a portable character card?\n\nIt includes the character sheet, private secrets, accepted Chronicle entries, active portrait, and character background. Share it only with someone you trust.'))return;try{await downloadFrom(`/api/export-character?character_id=${encodeURIComponent(characterId)}`,'character.polychar.zip');setStatus('Character card saved')}catch(e){setStatus(e.message,true);alert(e.message)}}
async function importCharacterCard(input){const file=input.files?.[0];if(!file)return;try{setStatus('Importing character card…');const data=await postPortableFile('/api/import-character',file);await refreshFrom(data);setStatus(`${data.character?.name||'Character'} imported into the current scene`)}catch(e){setStatus(e.message,true);alert(`Character card import failed: ${e.message}`)}finally{input.value=''}}
async function backupProject(){try{const data=await api('backup_project');$('backupResult').textContent=`Backup created: ${data.backup_path}`;setStatus('Project backed up')}catch(e){$('backupResult').textContent=e.message;setStatus('Backup failed',true)}}
async function openDataFolder(){try{await api('open_data_folder');setStatus('Opened data folder')}catch(e){setStatus(e.message,true);alert(e.message)}}

function openModal(id){$(id).classList.add('open')}function closeModal(id){$(id).classList.remove('open')}
document.addEventListener('click',event=>{const menu=$('fileMenu');if(menu.open&&!menu.contains(event.target))menu.open=false});
window.addEventListener('keydown',e=>{if(e.key==='Escape'){document.querySelectorAll('.modal.open').forEach(x=>x.classList.remove('open'));closeFileMenu()}if((e.ctrlKey||e.metaKey)&&e.key==='Enter')generateSpeaker();});
load();
</script>
</body></html>'''


def stage_scene(state):
    """Use classic visibility rules, retaining only short accepted excerpts in each private packet."""
    scene_id = state.get("current_scene_id")
    scene = find_by_id(state["scenes"], scene_id)
    if not scene or not scene.get("cast"):
        raise ValueError("Add participants to the current scene in the classic editor first.")
    agents = []
    for i, cid in enumerate(dict.fromkeys(scene["cast"])):
        char = find_by_id(state["characters"], cid)
        if not char:
            continue
        details = labeled_lines([(field.title(), char.get(field, ""))
                                 for field in ("persona", "voice", "goals", "knowledge", "secrets")])
        notes = [details]
        for fact in visible_canon_entries(state, cid, scene_id)[-4:]:
            notes.append(f"Canon ({fact['id']}): {fact.get('text', '')[:500]}")
        for item in character_chronicle_entries(state, cid)[-2:]:
            notes.append(f"Chronicle: {item.get('text', '')[:300]}")
        for msg in character_visible_messages(state, cid, scene_id)[-3:]:
            notes.append(f"{msg.get('speaker_name', 'Director')} ({msg.get('id', '')}): {msg.get('content', '')[:500]}")
        agents.append({"id": f"cast{i+1}", "name": str(char.get("name") or "Actor")[:120],
                       "role": str(char.get("role") or "Character")[:160],
                       "private": "\n".join(notes)[:64000]})
    if not agents:
        raise ValueError("No active cast members in this scene.")
    title = str(scene.get("title") or "Current scene")[:180]
    purpose = " · ".join(filter(None, [title, scene.get("location"), scene.get("summary")]))
    return adjutant.create_scene(title, purpose[:1000], agents)


class PolyphonicServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address: Tuple[str, int], handler_class, store: StateStore):
        super().__init__(server_address, handler_class)
        self.store = store
        self.rooms = RoomStore(store, stage_scene)


class Handler(BaseHTTPRequestHandler):
    server: PolyphonicServer

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stdout.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def send_bytes(self, body: bytes, content_type: str, status: int = 200, extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, payload: Any, status: int = 200) -> None:
        self.send_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def read_json(self) -> Dict[str, Any]:
        raw = self.read_body(MAX_REQUEST_BYTES)
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("JSON body must be an object.")
        return payload

    def read_body(self, maximum: int) -> bytes:
        length_raw = self.headers.get("Content-Length", "0")
        try:
            length = int(length_raw)
        except ValueError:
            raise ValueError("Invalid Content-Length.")
        if length <= 0 or length > maximum:
            raise ValueError("Request body is empty or too large.")
        return self.rfile.read(length)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path in ("/room", "/room.css", "/room.js", "/portraits.js"):
            asset = "room.html" if path == "/room" else path[1:]
            mime = {"html": "text/html", "css": "text/css", "js": "text/javascript"}
            self.send_bytes(Path(__file__).with_name(asset).read_bytes(), mime[asset.split(".")[-1]] + "; charset=utf-8")
        elif path in ("/api/room", "/api/room/export", "/api/room/audition"):
            try:
                if path.endswith("/audition"):
                    source = urllib.parse.parse_qs(parsed.query).get("source", [""])[0]
                    self.send_json(self.server.rooms.review(source))
                elif path.endswith("/export"):
                    self.send_bytes(self.server.rooms.export(), "application/json; charset=utf-8",
                                    extra_headers={"Content-Disposition": 'attachment; filename="adjutant.polycond.json"'})
                else:
                    self.send_json(self.server.rooms.view())
            except (ValueError, OSError) as exc:
                self.send_json({"error": str(exc)}, 400)
        elif path == "/":
            self.send_bytes(INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/state":
            self.send_json(self.server.store.snapshot())
        elif path == "/api/info":
            self.send_json(self.server.store.info())
        elif path == "/api/export":
            body = json.dumps(self.server.store.snapshot(), ensure_ascii=False, indent=2).encode("utf-8")
            self.send_bytes(body, "application/json; charset=utf-8", extra_headers={"Content-Disposition": 'attachment; filename="polyphonic-world.polycond.json"'})
        elif path == "/api/export-project":
            body = self.server.store.portable_project_bytes()
            self.send_bytes(body, "application/zip", extra_headers={"Content-Disposition": 'attachment; filename="polyphonic-world.polycond.zip"'})
        elif path == "/api/export-character":
            query = urllib.parse.parse_qs(parsed.query)
            try:
                body, filename = self.server.store.character_card_bytes(str(query.get("character_id", [""])[0]))
            except ValueError as exc:
                self.send_json({"ok": False, "error": str(exc)}, 404)
                return
            self.send_bytes(body, "application/zip", extra_headers={"Content-Disposition": f'attachment; filename="{filename}"'})
        elif path == "/api/portrait":
            query = urllib.parse.parse_qs(parsed.query)
            character_id = str(query.get("character_id", [""])[0])
            portrait_id = str(query.get("portrait_id", [""])[0])
            character = find_by_id(self.server.store.snapshot().get("characters", []), character_id)
            portrait = find_by_id(character.get("portraits", []), portrait_id) if character else None
            if not portrait:
                self.send_json({"ok": False, "error": "Portrait not found."}, 404)
                return
            try:
                source = self.server.store.portrait_path(str(portrait.get("filename", "")))
            except ValueError as exc:
                self.send_json({"ok": False, "error": str(exc)}, 400)
                return
            mime_type = str(portrait.get("mime_type", ""))
            if mime_type not in PORTRAIT_TYPES or not source.is_file():
                self.send_json({"ok": False, "error": "Portrait file is unavailable."}, 404)
                return
            self.send_bytes(source.read_bytes(), mime_type)
        elif path == "/api/background":
            query = urllib.parse.parse_qs(parsed.query)
            character_id = str(query.get("character_id", [""])[0])
            character = find_by_id(self.server.store.snapshot().get("characters", []), character_id)
            background = character.get("background", {}) if character else {}
            if not isinstance(background, dict) or not background:
                self.send_json({"ok": False, "error": "Character background not found."}, 404)
                return
            try:
                source = self.server.store.background_path(str(background.get("filename", "")))
            except ValueError as exc:
                self.send_json({"ok": False, "error": str(exc)}, 400)
                return
            mime_type = str(background.get("mime_type", ""))
            if mime_type not in PORTRAIT_TYPES or not source.is_file():
                self.send_json({"ok": False, "error": "Character background file is unavailable."}, 404)
                return
            self.send_bytes(source.read_bytes(), mime_type)
        elif path == "/api/health":
            self.send_json({"ok": True, "app": APP_NAME, "version": APP_VERSION, "adjutant": True})
        else:
            self.send_json({"ok": False, "error": "Not found."}, 404)

    def do_POST(self) -> None:
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path == "/api/room":
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("Room actions require JSON.")
                cmd = json.loads(self.read_body(ROOM_LIMIT + 4096).decode("utf-8"))
                if not isinstance(cmd, dict):
                    raise ValueError("Invalid action.")
                response = self.server.rooms.dispatch(cmd)
            elif path == "/api/action":
                request = self.read_json()
                response = self.handle_action(request)
            elif path == "/api/import-project":
                filename = str(urllib.parse.parse_qs(parsed.query).get("filename", [""])[0])
                response = {"state": self.server.store.import_project_bytes(self.read_body(MAX_PORTABLE_FILE_BYTES), filename)}
            elif path == "/api/import-character":
                response = self.server.store.import_character_card_bytes(self.read_body(MAX_PORTABLE_FILE_BYTES))
            else:
                self.send_json({"ok": False, "error": "Not found."}, 404)
                return
            self.send_json({"ok": True, **response})
        except (ValueError, KeyError) as exc:
            self.send_json({"ok": False, "error": str(exc)}, 400)
        except ModelError as exc:
            self.send_json({"ok": False, "error": str(exc)}, 502)
        except Exception as exc:
            self.send_json({"ok": False, "error": f"Unexpected error: {exc}"}, 500)

    def handle_action(self, req: Dict[str, Any]) -> Dict[str, Any]:
        action = req.get("action")
        store = self.server.store

        if action == "save_world":
            world = req.get("world", {})
            with store.lock:
                store.state["world"] = {
                    "title": str(world.get("title", "")).strip() or "Untitled Polyphonic World",
                    "premise": str(world.get("premise", "")).strip(),
                }
                store.save()
            return {"state": store.snapshot()}

        if action == "clear_world":
            if str(req.get("confirmation", "")) != "CLEAR ENTIRE WORLD":
                raise ValueError("Clear confirmation was not supplied.")
            with store.lock:
                fresh = default_state()
                fresh["settings"] = copy.deepcopy(store.state.get("settings", fresh["settings"]))
                fresh["relay_targets"] = copy.deepcopy(store.state.get("relay_targets", []))
                store.state = fresh
                store.save()
            return {"state": store.snapshot()}

        if action == "save_settings":
            incoming = req.get("settings", {})
            allowed = {"base_url", "api_key", "model", "temperature", "max_tokens", "context_messages", "request_timeout", "strip_thinking", "disable_thinking"}
            with store.lock:
                for key in allowed:
                    if key in incoming:
                        store.state["settings"][key] = incoming[key]
                store.state["settings"]["base_url"] = normalize_base_url(str(store.state["settings"].get("base_url", "")))
                store.save()
                settings = copy.deepcopy(store.state["settings"])
            models: List[str] = []
            if req.get("test"):
                models = discover_models(settings)
            return {"state": store.snapshot(), "models": models}

        if action == "discover_models":
            settings = copy.deepcopy(store.snapshot().get("settings", {}))
            settings.update(req.get("settings", {}))
            return {"models": discover_models(settings)}

        if action == "backup_project":
            backup_path = store.create_project_backup()
            return {"backup_path": str(backup_path.resolve()), "info": store.info()}

        if action == "open_data_folder":
            data_dir = store.path.parent.resolve()
            data_dir.mkdir(parents=True, exist_ok=True)
            startfile = getattr(os, "startfile", None)
            if callable(startfile):
                startfile(str(data_dir))
            else:
                webbrowser.open(data_dir.as_uri())
            return {"data_dir": str(data_dir)}












        if action == "save_relay_target":
            incoming = req.get("target", {})
            name = str(incoming.get("name", "")).strip()
            if not name:
                raise ValueError("Browser destination name is required.")
            target_id = str(incoming.get("id", "")).strip() or new_id("target")
            target = {
                "id": target_id,
                "name": name,
                "provider": str(incoming.get("provider", "")).strip(),
                "url": clean_browser_url(incoming.get("url", "")),
                "notes": str(incoming.get("notes", "")).strip(),
                "created_at": now_iso(),
            }
            with store.lock:
                existing = find_by_id(store.state["relay_targets"], target_id)
                if existing:
                    target["created_at"] = existing.get("created_at", target["created_at"])
                    existing.clear(); existing.update(target)
                else:
                    store.state["relay_targets"].append(target)
                store.save()
            return {"state": store.snapshot(), "target": target}

        if action == "delete_relay_target":
            target_id = str(req.get("target_id", "")).strip()
            with store.lock:
                if not find_by_id(store.state["relay_targets"], target_id):
                    raise ValueError("Browser destination not found.")
                store.state["relay_targets"] = [target for target in store.state["relay_targets"] if target.get("id") != target_id]
                for character in store.state["characters"]:
                    if character.get("relay_target_id") == target_id:
                        character["relay_target_id"] = ""
                store.save()
            return {"state": store.snapshot()}

        if action == "refresh_core_details":
            character_id = str(req.get("character_id", "")).strip()
            with store.lock:
                character = find_by_id(store.state["characters"], character_id)
                if not character:
                    raise ValueError("Character not found. Save the participant before refreshing Core Details.")
                character["core_refresh_pending"] = True
                store.save()
            return {"state": store.snapshot()}

        if action == "queue_relay":
            character_id = str(req.get("character_id", "")).strip()
            instruction = str(req.get("instruction", "")).strip()
            requested_audience = req.get("audience", ["public"])
            if not isinstance(requested_audience, list) or not requested_audience:
                requested_audience = ["public"]
            with store.lock:
                character = find_by_id(store.state["characters"], character_id)
                scene_id = store.state["current_scene_id"]
                scene = find_by_id(store.state["scenes"], scene_id)
                if not character:
                    raise ValueError("Character not found.")
                if not scene or character_id not in scene.get("cast", []):
                    raise ValueError("The character must be present in the current scene.")
                target = find_by_id(store.state["relay_targets"], str(character.get("relay_target_id", "")))
                if not target:
                    raise ValueError("Assign a browser destination to this character first.")
                if instruction:
                    store.state["messages"].append({
                        "id": new_id("msg"),
                        "scene_id": scene_id,
                        "speaker_id": "director",
                        "speaker_name": "Director",
                        "kind": "director",
                        "content": instruction,
                        "audience": [str(item) for item in requested_audience],
                        "status": "accepted",
                        "created_at": now_iso(),
                    })
                previous_packets = [
                    item for item in store.state["relay_jobs"]
                    if item.get("character_id") == character_id
                    and item.get("target_id") == target["id"]
                    and item.get("status") in {"queued", "copied", "completed"}
                ]
                include_core = bool(character.get("core_refresh_pending", False)) or not previous_packets
                previous_delivered = next(
                    (
                        item for item in reversed(store.state["relay_jobs"])
                        if item.get("character_id") == character_id
                        and item.get("target_id") == target["id"]
                        and item.get("status") in {"copied", "completed"}
                    ),
                    None,
                )
                since_message_id = str(previous_delivered.get("through_message_id", "")) if previous_delivered else ""
                previous_known_canon_ids = list(previous_delivered.get("known_canon_ids", [])) if previous_delivered else []
                visible_canon_ids = [
                    str(entry.get("id", ""))
                    for entry in visible_canon_entries(store.state, character_id, scene_id)
                    if str(entry.get("id", ""))
                ]
                known_canon_ids = list(dict.fromkeys(previous_known_canon_ids + visible_canon_ids))
                previous_known_chronicle_ids = list(previous_delivered.get("known_chronicle_ids", [])) if previous_delivered else []
                visible_chronicle_ids = [
                    str(entry.get("id", ""))
                    for entry in character_chronicle_entries(store.state, character_id)
                    if str(entry.get("id", ""))
                ]
                known_chronicle_ids = list(dict.fromkeys(previous_known_chronicle_ids + visible_chronicle_ids))
                visible_messages = character_visible_messages(store.state, character_id, scene_id)
                through_message_id = str(visible_messages[-1].get("id", "")) if visible_messages else ""
                job = {
                    "id": new_id("relay"),
                    "scene_id": scene_id,
                    "character_id": character_id,
                    "character_name": character.get("name", "Unnamed"),
                    "target_id": target["id"],
                    "target_name": target["name"],
                    "target_provider": target.get("provider", ""),
                    "target_url": target.get("url", ""),
                    "prompt_text": build_browser_relay_prompt(
                        store.state,
                        character_id,
                        scene_id,
                        include_core=include_core,
                        since_message_id=since_message_id,
                        known_canon_ids=previous_known_canon_ids,
                        known_chronicle_ids=previous_known_chronicle_ids,
                    ),
                    "audience": [str(item) for item in requested_audience],
                    "status": "queued",
                    "created_at": now_iso(),
                    "copied_at": "",
                    "completed_at": "",
                    "cancelled_at": "",
                    "message_id": "",
                    "included_core_details": include_core,
                    "since_message_id": since_message_id,
                    "through_message_id": through_message_id,
                    "known_canon_ids": known_canon_ids,
                    "known_chronicle_ids": known_chronicle_ids,
                }
                store.state["relay_jobs"].append(job)
                character["core_refresh_pending"] = False
                store.save()
            return {"state": store.snapshot(), "job": copy.deepcopy(job)}

        if action == "mark_relay_copied":
            job_id = str(req.get("job_id", "")).strip()
            with store.lock:
                job = find_by_id(store.state["relay_jobs"], job_id)
                if not job:
                    raise ValueError("Browser relay job not found.")
                if job.get("status") in {"completed", "cancelled"}:
                    raise ValueError("That browser relay job is already closed.")
                job["status"] = "copied"
                job["copied_at"] = job.get("copied_at") or now_iso()
                store.save()
            return {"state": store.snapshot()}

        if action == "complete_relay":
            job_id = str(req.get("job_id", "")).strip()
            content = str(req.get("content", "")).strip()
            if not content:
                raise ValueError("Paste the browser's reply before storing the Draft.")
            with store.lock:
                job = find_by_id(store.state["relay_jobs"], job_id)
                if not job:
                    raise ValueError("Browser relay job not found.")
                if job.get("status") == "cancelled":
                    raise ValueError("That browser relay job was cancelled.")
                if job.get("status") == "completed":
                    existing_message = find_by_id(store.state["messages"], str(job.get("message_id", "")))
                    if existing_message:
                        return {"state": store.snapshot(), "message": copy.deepcopy(existing_message)}
                    raise ValueError("That browser relay job is already completed.")
                character = find_by_id(store.state["characters"], str(job.get("character_id", "")))
                scene = find_by_id(store.state["scenes"], str(job.get("scene_id", "")))
                if not character or not scene:
                    raise ValueError("The relay job's character or scene no longer exists.")
                message = {
                    "id": new_id("msg"),
                    "scene_id": job["scene_id"],
                    "speaker_id": character["id"],
                    "speaker_name": character.get("name", job.get("character_name", "Unnamed")),
                    "kind": "character",
                    "content": content,
                    "audience": copy.deepcopy(job.get("audience", ["public"])),
                    "status": "draft",
                    "model": f"browser:{job.get('target_provider') or job.get('target_name') or 'manual'}",
                    "source": "browser_relay",
                    "relay_job_id": job_id,
                    "created_at": now_iso(),
                }
                store.state["messages"].append(message)
                job["status"] = "completed"
                job["completed_at"] = now_iso()
                job["message_id"] = message["id"]
                store.save()
            return {"state": store.snapshot(), "message": copy.deepcopy(message)}

        if action == "cancel_relay":
            job_id = str(req.get("job_id", "")).strip()
            with store.lock:
                job = find_by_id(store.state["relay_jobs"], job_id)
                if not job:
                    raise ValueError("Browser relay job not found.")
                if job.get("status") == "completed":
                    raise ValueError("A completed browser relay job cannot be cancelled.")
                previous_status = job.get("status")
                job["status"] = "cancelled"
                job["cancelled_at"] = job.get("cancelled_at") or now_iso()
                if previous_status == "queued" and job.get("included_core_details"):
                    character = find_by_id(store.state["characters"], str(job.get("character_id", "")))
                    if character:
                        character["core_refresh_pending"] = True
                store.save()
            return {"state": store.snapshot()}

        if action == "clear_relay_jobs":
            if str(req.get("confirmation", "")) != "CLEAR RELAY HISTORY":
                raise ValueError("Relay-clear confirmation was not supplied.")
            with store.lock:
                for job in store.state.get("relay_jobs", []):
                    if job.get("status") in {"queued", "copied"} and job.get("included_core_details"):
                        character = find_by_id(store.state.get("characters", []), str(job.get("character_id", "")))
                        if character:
                            character["core_refresh_pending"] = True
                store.state["relay_jobs"] = []
                store.save()
            return {"state": store.snapshot()}

        if action == "save_character":
            incoming = req.get("character", {})
            name = str(incoming.get("name", "")).strip()
            if not name:
                raise ValueError("Character name is required.")
            char_id = str(incoming.get("id", "")).strip() or new_id("char")
            relay_target_id = str(incoming.get("relay_target_id", "")).strip()
            participant_type = str(incoming.get("participant_type", "character")).strip().lower()
            if participant_type not in PARTICIPANT_TYPES:
                raise ValueError("Participant type must be character or co-conductor.")
            turn_instructions = str(incoming.get("turn_instructions", "")).strip() or default_turn_instructions(participant_type)
            character = {
                "id": char_id,
                "name": name,
                "role": str(incoming.get("role", "")).strip(),
                "persona": str(incoming.get("persona", "")).strip(),
                "goals": str(incoming.get("goals", "")).strip(),
                "secrets": str(incoming.get("secrets", "")).strip(),
                "voice": str(incoming.get("voice", "")).strip(),
                "knowledge": str(incoming.get("knowledge", "")).strip(),
                "model": str(incoming.get("model", "")).strip(),
                "relay_target_id": relay_target_id,
                "participant_type": participant_type,
                "turn_instructions": turn_instructions,
                "core_refresh_pending": True,
                "portraits": [],
                "active_portrait_id": "",
                "background": {},
                "created_at": now_iso(),
            }
            with store.lock:
                if relay_target_id and not find_by_id(store.state["relay_targets"], relay_target_id):
                    raise ValueError("Browser relay destination not found.")
                existing = find_by_id(store.state["characters"], char_id)
                if existing:
                    previous_target_id = str(existing.get("relay_target_id", ""))
                    character["created_at"] = existing.get("created_at", character["created_at"])
                    character["portraits"] = copy.deepcopy(existing.get("portraits", []))
                    character["active_portrait_id"] = str(existing.get("active_portrait_id", ""))
                    character["background"] = copy.deepcopy(existing.get("background", {}))
                    character["core_refresh_pending"] = bool(existing.get("core_refresh_pending", False)) or relay_target_id != previous_target_id
                    existing.clear(); existing.update(character)
                else:
                    store.state["characters"].append(character)
                    scene = find_by_id(store.state["scenes"], store.state["current_scene_id"])
                    if scene and char_id not in scene.get("cast", []):
                        scene.setdefault("cast", []).append(char_id)
                store.save()
            return {"state": store.snapshot()}

        if action == "upload_portrait":
            char_id = str(req.get("character_id", "")).strip()
            image_bytes, mime_type, extension = decode_portrait_data_url(req.get("data_url"))
            original_name = Path(str(req.get("filename", "Portrait"))).name.strip()[:200] or "Portrait"
            label = str(req.get("label", "")).strip()[:80] or Path(original_name).stem[:80] or "Portrait"
            portrait_id = new_id("portrait")
            filename = f"{portrait_id}{extension}"
            destination = store.portrait_path(filename)
            with store.lock:
                character = find_by_id(store.state["characters"], char_id)
                if not character:
                    raise ValueError("Character not found. Save the character before adding a portrait.")
                store.portrait_dir.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_suffix(destination.suffix + ".tmp")
                temporary.write_bytes(image_bytes)
                os.replace(temporary, destination)
                portrait = {
                    "id": portrait_id,
                    "filename": filename,
                    "original_name": original_name,
                    "label": label,
                    "mime_type": mime_type,
                    "created_at": now_iso(),
                }
                character.setdefault("portraits", []).append(portrait)
                character["active_portrait_id"] = portrait_id
                store.save()
            return {"state": store.snapshot(), "portrait": portrait}

        if action == "set_active_portrait":
            char_id = str(req.get("character_id", "")).strip()
            portrait_id = str(req.get("portrait_id", "")).strip()
            with store.lock:
                character = find_by_id(store.state["characters"], char_id)
                if not character:
                    raise ValueError("Character not found.")
                if not find_by_id(character.get("portraits", []), portrait_id):
                    raise ValueError("Portrait not found.")
                character["active_portrait_id"] = portrait_id
                store.save()
            return {"state": store.snapshot()}

        if action == "remove_portrait":
            char_id = str(req.get("character_id", "")).strip()
            portrait_id = str(req.get("portrait_id", "")).strip()
            with store.lock:
                character = find_by_id(store.state["characters"], char_id)
                if not character:
                    raise ValueError("Character not found.")
                portraits = character.get("portraits", [])
                if not find_by_id(portraits, portrait_id):
                    raise ValueError("Portrait not found.")
                character["portraits"] = [portrait for portrait in portraits if portrait.get("id") != portrait_id]
                if character.get("active_portrait_id") == portrait_id:
                    character["active_portrait_id"] = character["portraits"][0]["id"] if character["portraits"] else ""
                store.save()
            return {"state": store.snapshot()}

        if action == "upload_background":
            char_id = str(req.get("character_id", "")).strip()
            image_bytes, mime_type, extension = decode_background_data_url(req.get("data_url"))
            original_name = Path(str(req.get("filename", "Background"))).name.strip()[:200] or "Background"
            filename = f"{new_id('background')}{extension}"
            destination = store.background_path(filename)
            with store.lock:
                character = find_by_id(store.state["characters"], char_id)
                if not character:
                    raise ValueError("Character not found. Save the character before adding a background.")
                store.background_dir.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_suffix(destination.suffix + ".tmp")
                temporary.write_bytes(image_bytes)
                os.replace(temporary, destination)
                background = {
                    "filename": filename,
                    "original_name": original_name,
                    "mime_type": mime_type,
                    "created_at": now_iso(),
                }
                character["background"] = background
                store.save()
            return {"state": store.snapshot(), "background": background}

        if action == "remove_background":
            char_id = str(req.get("character_id", "")).strip()
            with store.lock:
                character = find_by_id(store.state["characters"], char_id)
                if not character:
                    raise ValueError("Character not found.")
                if not character.get("background"):
                    raise ValueError("Character background not found.")
                character["background"] = {}
                store.save()
            return {"state": store.snapshot()}

        if action == "delete_character":
            char_id = str(req.get("character_id", ""))
            with store.lock:
                store.state["characters"] = [c for c in store.state["characters"] if c.get("id") != char_id]
                store.state["chronicle"] = [entry for entry in store.state.get("chronicle", []) if entry.get("character_id") != char_id]
                for scene in store.state["scenes"]:
                    scene["cast"] = [cid for cid in scene.get("cast", []) if cid != char_id]
                for job in store.state["relay_jobs"]:
                    if job.get("character_id") == char_id and job.get("status") in {"queued", "copied"}:
                        job["status"] = "cancelled"
                        job["cancelled_at"] = now_iso()
                store.save()
            return {"state": store.snapshot()}

        if action == "save_chronicle_entry":
            incoming = req.get("entry", {})
            character_id = str(incoming.get("character_id", "")).strip()
            text = str(incoming.get("text", "")).strip()
            if not find_by_id(store.snapshot().get("characters", []), character_id):
                raise ValueError("Character not found.")
            if not text:
                raise ValueError("Chronicle entry is empty.")
            status = str(incoming.get("status", "accepted")).strip().lower()
            if status not in {"draft", "accepted", "rejected"}:
                raise ValueError("Invalid Chronicle status.")
            entry_id = str(incoming.get("id", "")).strip() or new_id("chronicle")
            entry = {
                "id": entry_id,
                "character_id": character_id,
                "scene_id": str(incoming.get("scene_id", store.snapshot().get("current_scene_id", ""))).strip(),
                "title": str(incoming.get("title", "")).strip(),
                "text": text,
                "status": status,
                "source_message_ids": [],
                "created_at": now_iso(),
            }
            with store.lock:
                existing = find_by_id(store.state.setdefault("chronicle", []), entry_id)
                if existing:
                    if existing.get("character_id") != character_id:
                        raise ValueError("Chronicle entry belongs to another character.")
                    entry["created_at"] = existing.get("created_at", entry["created_at"])
                    entry["source_message_ids"] = copy.deepcopy(existing.get("source_message_ids", []))
                    existing.clear(); existing.update(entry)
                else:
                    store.state["chronicle"].append(entry)
                store.save()
            return {"state": store.snapshot(), "entry": copy.deepcopy(entry)}

        if action == "delete_chronicle_entry":
            entry_id = str(req.get("entry_id", "")).strip()
            with store.lock:
                if not find_by_id(store.state.get("chronicle", []), entry_id):
                    raise ValueError("Chronicle entry not found.")
                store.state["chronicle"] = [entry for entry in store.state["chronicle"] if entry.get("id") != entry_id]
                store.save()
            return {"state": store.snapshot()}

        if action == "save_scene":
            incoming = req.get("scene", {})
            title = str(incoming.get("title", "")).strip() or "Untitled Scene"
            scene_id = str(incoming.get("id", "")).strip() or new_id("scene")
            cast_ids = [str(x) for x in incoming.get("cast", [])]
            valid_ids = {c.get("id") for c in store.snapshot().get("characters", [])}
            scene = {
                "id": scene_id,
                "title": title,
                "location": str(incoming.get("location", "")).strip(),
                "summary": str(incoming.get("summary", "")).strip(),
                "cast": [cid for cid in cast_ids if cid in valid_ids],
                "created_at": now_iso(),
            }
            with store.lock:
                existing = find_by_id(store.state["scenes"], scene_id)
                if existing:
                    scene["created_at"] = existing.get("created_at", scene["created_at"])
                    existing.clear(); existing.update(scene)
                else:
                    store.state["scenes"].append(scene)
                store.state["current_scene_id"] = scene_id
                store.save()
            return {"state": store.snapshot()}

        if action == "select_scene":
            scene_id = str(req.get("scene_id", ""))
            with store.lock:
                if not find_by_id(store.state["scenes"], scene_id):
                    raise ValueError("Scene not found.")
                store.state["current_scene_id"] = scene_id
                store.save()
            return {"state": store.snapshot()}

        if action == "delete_scene":
            scene_id = str(req.get("scene_id", ""))
            with store.lock:
                if len(store.state["scenes"]) <= 1:
                    raise ValueError("The final scene cannot be deleted.")
                store.state["scenes"] = [s for s in store.state["scenes"] if s.get("id") != scene_id]
                store.state["messages"] = [m for m in store.state["messages"] if m.get("scene_id") != scene_id]
                for job in store.state["relay_jobs"]:
                    if job.get("scene_id") == scene_id and job.get("status") in {"queued", "copied"}:
                        job["status"] = "cancelled"
                        job["cancelled_at"] = now_iso()
                if store.state["current_scene_id"] == scene_id:
                    store.state["current_scene_id"] = store.state["scenes"][0]["id"]
                store.save()
            return {"state": store.snapshot()}

        if action == "add_message":
            content = str(req.get("content", "")).strip()
            if not content:
                raise ValueError("Message is empty.")
            speaker_id = str(req.get("speaker_id", "director"))
            state = store.snapshot()
            speaker = find_by_id(state["characters"], speaker_id)
            audience = req.get("audience", ["public"])
            if not isinstance(audience, list) or not audience:
                audience = ["public"]
            message = {
                "id": new_id("msg"),
                "scene_id": state["current_scene_id"],
                "speaker_id": speaker_id,
                "speaker_name": speaker.get("name") if speaker else "Director",
                "kind": "character" if speaker else "director",
                "content": content,
                "audience": [str(x) for x in audience],
                "status": "accepted" if not speaker else "draft",
                "created_at": now_iso(),
            }
            with store.lock:
                store.state["messages"].append(message)
                store.save()
            return {"state": store.snapshot()}

        if action == "generate":
            character_ids = req.get("character_ids", [])
            if not isinstance(character_ids, list) or not character_ids:
                raise ValueError("No characters were selected.")
            instruction = str(req.get("instruction", "")).strip()
            requested_audience = req.get("audience", ["public"])
            if not isinstance(requested_audience, list) or not requested_audience:
                requested_audience = ["public"]
            generated = []
            if instruction:
                with store.lock:
                    store.state["messages"].append({
                        "id": new_id("msg"),
                        "scene_id": store.state["current_scene_id"],
                        "speaker_id": "director",
                        "speaker_name": "Director",
                        "kind": "director",
                        "content": instruction,
                        "audience": [str(x) for x in requested_audience],
                        "status": "accepted",
                        "created_at": now_iso(),
                    })
                    store.save()
            for char_id in character_ids:
                current = store.snapshot()
                scene_id = current["current_scene_id"]
                character = find_by_id(current["characters"], str(char_id))
                scene = find_by_id(current["scenes"], scene_id)
                if not character or not scene or str(char_id) not in scene.get("cast", []):
                    continue
                prompts = build_character_prompt(current, str(char_id), scene_id)
                content, used_model = call_chat(current["settings"], prompts, character.get("model", ""))
                message = {
                    "id": new_id("msg"),
                    "scene_id": scene_id,
                    "speaker_id": str(char_id),
                    "speaker_name": character.get("name", "Unnamed"),
                    "kind": "character",
                    "content": content,
                    "audience": [str(x) for x in requested_audience],
                    "status": "draft",
                    "model": used_model,
                    "created_at": now_iso(),
                }
                with store.lock:
                    store.state["messages"].append(message)
                    store.save()
                generated.append(message)
            return {"state": store.snapshot(), "generated": generated}

        if action == "set_message_status":
            message_id = str(req.get("message_id", ""))
            status = str(req.get("status", ""))
            if status not in {"draft", "accepted", "rejected", "canon"}:
                raise ValueError("Invalid message status.")
            with store.lock:
                message = find_by_id(store.state["messages"], message_id)
                if not message:
                    raise ValueError("Message not found.")
                message["status"] = status
                if status == "canon":
                    exists = any(c.get("source_message_id") == message_id for c in store.state["canon"])
                    if not exists:
                        store.state["canon"].append({
                            "id": new_id("canon"),
                            "text": message.get("content", ""),
                            "scope": message.get("scene_id", "world"),
                            "audience": copy.deepcopy(message.get("audience", ["public"])),
                            "source_message_id": message_id,
                            "created_at": now_iso(),
                        })
                store.save()
            return {"state": store.snapshot()}

        if action == "delete_message":
            message_id = str(req.get("message_id", ""))
            with store.lock:
                message = find_by_id(store.state["messages"], message_id)
                linked_job_id = str(message.get("relay_job_id", "")) if message else ""
                linked_job = find_by_id(store.state.get("relay_jobs", []), linked_job_id)
                if not linked_job:
                    linked_job = next(
                        (job for job in store.state.get("relay_jobs", []) if job.get("message_id") == message_id),
                        None,
                    )
                if linked_job and linked_job.get("status") == "completed":
                    linked_job["status"] = "copied"
                    linked_job["message_id"] = ""
                    linked_job["completed_at"] = ""
                store.state["messages"] = [m for m in store.state["messages"] if m.get("id") != message_id]
                store.state["canon"] = [c for c in store.state["canon"] if c.get("source_message_id") != message_id]
                store.save()
            return {"state": store.snapshot()}

        if action == "edit_message":
            message_id = str(req.get("message_id", "")).strip()
            content = str(req.get("content", "")).strip()
            if not content:
                raise ValueError("Draft message is empty. Use Delete if you want to remove it.")
            with store.lock:
                message = find_by_id(store.state["messages"], message_id)
                if not message:
                    raise ValueError("Message not found.")
                if message.get("status") != "draft":
                    raise ValueError("Only Draft messages can be edited. Change or duplicate accepted material deliberately instead.")
                message["content"] = content
                message["edited_at"] = now_iso()
                store.save()
            return {"state": store.snapshot(), "message": copy.deepcopy(message)}

        if action == "add_canon":
            text = str(req.get("text", "")).strip()
            if not text:
                raise ValueError("Canon entry is empty.")
            scope = str(req.get("scope", "world"))
            with store.lock:
                store.state["canon"].append({
                    "id": new_id("canon"),
                    "text": text,
                    "scope": scope,
                    "audience": ["public"],
                    "source_message_id": "",
                    "created_at": now_iso(),
                })
                store.save()
            return {"state": store.snapshot()}

        if action == "delete_canon":
            canon_id = str(req.get("canon_id", "")).strip()
            with store.lock:
                entry = find_by_id(store.state["canon"], canon_id)
                if not entry:
                    raise ValueError("Canon entry not found.")
                source_message_id = str(entry.get("source_message_id", ""))
                store.state["canon"] = [item for item in store.state["canon"] if item.get("id") != canon_id]
                source_message = find_by_id(store.state["messages"], source_message_id)
                if source_message and source_message.get("status") == "canon":
                    source_message["status"] = "accepted"
                store.save()
            return {"state": store.snapshot()}

        if action == "packet":
            char_id = str(req.get("character_id", ""))
            state = store.snapshot()
            return {"packet": build_packet_text(state, char_id, state["current_scene_id"])}

        if action == "import_state":
            incoming = req.get("state")
            if not isinstance(incoming, dict):
                raise ValueError("Imported file does not contain a valid state object.")
            return {"state": store.replace(incoming)}

        raise ValueError(f"Unknown action: {action}")


def find_free_port(start: int = DEFAULT_PORT, attempts: int = 20) -> int:
    for port in range(start, start + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((HOST, port))
                return port
            except OSError:
                continue
    raise RuntimeError("No free local port was found.")


def find_existing_instance(data_path: Path, start: int = DEFAULT_PORT, attempts: int = 20,
                           *, open_room: bool = False) -> Optional[str]:
    expected_path = os.path.normcase(str(data_path.expanduser().resolve()))
    for port in range(start, start + attempts):
        url = f"http://{HOST}:{port}"
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=0.2) as response:
                health = json.loads(response.read().decode("utf-8"))
            if health.get("app") != APP_NAME:
                continue
            with urllib.request.urlopen(f"{url}/api/info", timeout=0.2) as response:
                info = json.loads(response.read().decode("utf-8"))
            active_path = os.path.normcase(str(Path(str(info.get("state_path", ""))).expanduser().resolve()))
            if active_path == expected_path:
                if open_room:
                    if health.get("adjutant"):
                        return url + "/room"
                    print("An earlier Conductor is running. Restart it to use Adjutant.")
                return url
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return None


def run_self_test() -> int:
    print("Running Polyphonic Local self-test…")
    with tempfile.TemporaryDirectory() as tmpdir:
        store = StateStore(Path(tmpdir) / "state.json")
        with store.lock:
            scene_id = store.state["current_scene_id"]
            a = {"id": "char_a", "name": "A", "role": "", "persona": "", "goals": "", "secrets": "secret A", "voice": "", "knowledge": "", "model": ""}
            b = {"id": "char_b", "name": "B", "role": "", "persona": "", "goals": "", "secrets": "secret B", "voice": "", "knowledge": "", "model": ""}
            store.state["characters"] = [a, b]
            store.state["scenes"][0]["cast"] = ["char_a", "char_b"]
            store.state["messages"] = [
                {"id": "m1", "scene_id": scene_id, "speaker_id": "director", "speaker_name": "Director", "content": "public event", "audience": ["public"], "status": "accepted"},
                {"id": "m2", "scene_id": scene_id, "speaker_id": "director", "speaker_name": "Director", "content": "A only", "audience": ["char_a"], "status": "accepted"},
                {"id": "m3", "scene_id": scene_id, "speaker_id": "director", "speaker_name": "Director", "content": "rejected event", "audience": ["public"], "status": "rejected"},
            ]
            store.save()
        pa = json.dumps(build_character_prompt(store.snapshot(), "char_a", scene_id))
        pb = json.dumps(build_character_prompt(store.snapshot(), "char_b", scene_id))
        assert "public event" in pa and "public event" in pb
        assert "A only" in pa and "A only" not in pb
        assert "rejected event" not in pa and "rejected event" not in pb
        assert "secret A" in pa and "secret B" in pb
        reloaded = StateStore(Path(tmpdir) / "state.json").snapshot()
        assert len(reloaded["characters"]) == 2
        assert reloaded["settings"]["disable_thinking"] is True
        assert "disable_thinking" in {"base_url", "api_key", "model", "temperature", "max_tokens", "context_messages", "request_timeout", "strip_thinking", "disable_thinking"}
    safe_summary = summarize_request_payload({
        "model": "test-model",
        "messages": [{"role": "user", "content": "private text"}],
        "reasoning_effort": "none",
    })
    assert safe_summary["reasoning_effort"] == "none"
    assert safe_summary["message_content_lengths"] == [12]
    assert "private text" not in json.dumps(safe_summary)
    assert strip_thinking_blocks("<think>hidden</think>Hello") == "Hello"
    assert normalize_base_url("127.0.0.1:1234/v1/") == "http://127.0.0.1:1234/v1"
    print("Self-test passed.")
    return 0


def main() -> int:
    global DEBUG_ENABLED
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", default=os.environ.get("POLYPHONIC_NO_BROWSER") == "1")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--data", type=Path, default=None, help="Path to state JSON file")
    parser.add_argument("--debug", action="store_true", help="Log safe model-server diagnostics without prompt text")
    args = parser.parse_args()
    DEBUG_ENABLED = DEBUG_ENABLED or args.debug
    if args.self_test:
        return run_self_test()

    app_dir = Path(__file__).resolve().parent
    migration_error = ""
    try:
        data_path, migrated_from = prepare_state_path(app_dir, args.data)
    except OSError as exc:
        data_path = args.data or (app_dir / "data" / "polyphonic_state.json")
        migrated_from = None
        migration_error = f"Could not create the stable data location; using legacy state path: {exc}"
    existing_url = find_existing_instance(data_path, args.port, open_room=True)
    if existing_url:
        print(f"{APP_NAME} is already running: {existing_url}")
        if not args.no_browser:
            webbrowser.open(existing_url)
        return 0

    store = StateStore(data_path)
    if migrated_from:
        store.migration_notice = f"State copied to stable data location from: {migrated_from}"
    elif migration_error:
        store.migration_notice = migration_error
    port = find_free_port(args.port)
    server = PolyphonicServer((HOST, port), Handler, store)
    url = f"http://{HOST}:{port}/room"
    print(f"{APP_NAME} {APP_VERSION}")
    print(f"State: {data_path}")
    if store.migration_notice:
        print(store.migration_notice)
    if store.recovery_notice:
        print(store.recovery_notice)
    print(f"Open:  {url}")
    print("Press Ctrl+C to stop. Your data is saved automatically.")
    if not args.no_browser:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nStopping Polyphonic Local.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
