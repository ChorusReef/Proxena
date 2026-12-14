"""A versioned companion to a Conductor world, on the same server and lock.

Classic exports and worker prompts must never pick up the director's room history.
Only an explicit stage operation projects classic information into private Cues.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import uuid

import adjutant

MODES = ('roundtable', 'roleplay', 'panel')
LIMIT = 32 * 1024 * 1024


def token():
    return uuid.uuid4().hex


def initial():
    preview = adjutant.create('roundtable')
    # The visible opening is a scripted example, never a background process.
    for _ in range(3):
        adjutant.apply(preview, {'action': 'continue'})
    return {'version': 1, 'workspaceId': token(), 'revision': token(),
            'mode': 'roundtable', 'rooms': {'roundtable': preview}, 'effects': 'system'}


def validate(data):
    try:
        if not isinstance(data, dict) or set(data) != {
            'version', 'workspaceId', 'revision', 'mode', 'rooms', 'effects'
        } or data['version'] != 1:
            raise ValueError('Choose an Adjutant workspace (.polycond.json).')
        if not all(isinstance(data[key], str) and data[key] for key in ('workspaceId', 'revision')):
            raise ValueError('Missing workspace identity.')
        rooms = data['rooms']
        if not isinstance(rooms, dict) or data['mode'] not in rooms or data['effects'] not in ('system', 'reduced', 'off'):
            raise ValueError('Invalid selection in workspace.')
        for mode, room in rooms.items():
            if mode not in MODES or room['mode'] != mode:
                raise ValueError('Invalid room mode.')
            adjutant.validate(room)
    except (TypeError, KeyError, IndexError, AttributeError, RecursionError) as exc:
        raise ValueError('Incomplete Adjutant workspace.') from exc
    return data


def to_bytes(data):
    body = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode('utf-8')
    if len(body) > LIMIT:
        raise ValueError('The 32 MB workspace limit was reached. Save an archive before starting over.')
    return body


class RoomStore:
    def __init__(self, classic, stage):
        self.classic = classic
        self.stage = stage
        self.path = classic.path.with_suffix('.adjutant.polycond.json')
        self.previous = self.path.with_suffix('.previous')
        self.checkpoint = self.path.with_suffix('.checkpoint')
        self.data = None

    def load(self):
        if self.data is None:
            if self.path.exists():
                self.data = validate(json.loads(self.path.read_text(encoding='utf-8')))
            else:
                self.data = initial()
        return self.data

    def view(self):
        with self.classic.lock:
            data = self.load()
            mode = data['mode']
            room = data['rooms'][mode]
            # Only an explicit review (or a full backup) receives all three sketches.
            trials = [dict(id=a['id'], artifactSource=a['artifactSource'],
                           form=a['sketches'][a['winner']]['form']) for a in room.get('auditions', [])]
            return {'mode': mode, 'effects': data['effects'], 'revision': data['revision'],
                    'room': dict(room, auditions=trials), 'checkpoint': self.checkpoint.exists(), 'saved': self.path.exists(),
                    'finished': not room['custom'] and room['cursor'] >= len(adjutant.DEMOS[mode]['beats'])}

    def review(self, source):
        with self.classic.lock:
            data = self.load()
            room = data['rooms'][data['mode']]
            for trial in room.get('auditions', []):
                if trial['artifactSource'] == source:
                    episode = next((e for e in room['resonanceEpisodes'] if e['auditionId'] == trial['id']), None)
                    return {'trial': trial, 'episode': episode}
            raise ValueError('This audition is unavailable in the current room.')

    def export(self):
        with self.classic.lock:
            return to_bytes(self.load())

    def _commit(self, data, checkpoint):
        body = to_bytes(data)
        temp = self.path.with_suffix('.tmp')
        temp.write_bytes(body)
        if self.path.exists():
            previous = self.path.with_suffix('.rollback.tmp')
            shutil.copyfile(self.path, previous)
            os.replace(previous, self.previous)
        if checkpoint:
            backup = self.path.with_suffix('.backup.tmp')
            backup.write_bytes(to_bytes(self.data))
            os.replace(backup, self.checkpoint)
        os.replace(temp, self.path)
        self.data = data

    def dispatch(self, cmd):
        with self.classic.lock:
            current = self.load()
            if cmd.get('revision') != current['revision']:
                raise ValueError('Another window changed the room. Reload before trying again.')
            action = cmd['action']
            data = copy.deepcopy(current)
            rooms, mode = data['rooms'], data['mode']
            if action == 'mode':
                mode = cmd.get('mode')
                if mode not in MODES:
                    raise ValueError('Unknown mode.')
                data['mode'] = mode
                if mode not in rooms:
                    rooms[mode] = adjutant.create(mode)
            elif action == 'effects':
                data['effects'] = cmd.get('effects')
            elif action == 'stage':
                rooms['roleplay'] = self.stage(self.classic.state)
                data['mode'] = 'roleplay'
            elif action == 'reset':
                rooms[mode] = adjutant.create(mode)
            elif action == 'restore':
                data = validate(cmd.get('workspace'))
            elif action == 'undo':
                if not self.checkpoint.is_file():
                    raise ValueError('No checkpoint available.')
                data = validate(json.loads(self.checkpoint.read_text(encoding='utf-8')))
            else:
                adjutant.apply(rooms[mode], cmd)
            validate(data)
            data['revision'] = token()
            self._commit(data, action in ('restore', 'undo', 'reset', 'stage'))
            return self.view()
