import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from research_notifications.groq_setup_reminder import run
from ponder_conversation.owner_control import control


class VoiceOperations(unittest.TestCase):
    def test_owner_helper_refuses_arbitrary_actions(self):
        with self.assertRaises(ValueError):control('run-shell',{'command':'anything'})
        with self.assertRaises(ValueError):control('phone-test',{'confirm':False})

    def test_tomorrow_reminder_does_not_repeat_accepted_channel(self):
        calls=[]
        def ntfy(*args):calls.append('ntfy');return {'status':'server_accepted'}
        def discord(*args):
            calls.append('discord')
            return {'status':'unconfirmed' if calls.count('discord')==1 else 'server_accepted'}
        with tempfile.TemporaryDirectory() as folder:
            options={'root':Path(folder),'environ':{},'senders':{'ntfy':ntfy,'discord':discord}}
            run(**options);run(**options);run(**options)
        self.assertEqual(calls,['ntfy','discord','discord'])

    def test_security_journal_scope_includes_recent_rotation_not_old_archives(self):
        path=Path(__file__).resolve().parents[1]/'deployment/security-watch/server_watch.py'
        spec=importlib.util.spec_from_file_location('security_watch',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);directory=root/'machine';directory.mkdir()
            current=directory/'system.journal';rotated=directory/'system@recent.journal';old=directory/'system@old.journal'
            for p in (current,rotated,old):p.write_text('fixture')
            now=time.time();os.utime(old,(now-86400,now-86400))
            self.assertEqual(set(module.recent_journal_files(now,(root,))),{current,rotated})
            self.assertTrue(module.journal_summary('\n'.join(['line']*2000))['truncated'])
