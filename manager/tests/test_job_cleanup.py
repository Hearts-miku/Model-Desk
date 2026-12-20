import tempfile
import unittest
from pathlib import Path
from core import Store

class JobCleanupTests(unittest.TestCase):
    def test_clear_all_terminal_history_preserves_active_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'index.sqlite3')
            active = []
            for state in ('queued', 'waiting', 'running'):
                jid = store.create_job('load', {})
                store.update_job(jid, state)
                with store.connect() as db:
                    db.execute('INSERT INTO job_steps VALUES (?,?,?)', (jid, 'stage', 1))
                active.append(jid)
            for i in range(104):
                jid = store.create_job('load', {})
                with store.connect() as db:
                    db.execute('INSERT INTO job_steps VALUES (?,?,?)', (jid, 'stage', 1))
                store.update_job(jid, ('succeeded','failed','cancelled','interrupted')[i % 4])
            self.assertEqual(store.clear_finished_jobs(), 104)
            self.assertEqual({j['id'] for j in store.jobs()}, set(active))
            with store.connect() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM job_steps').fetchone()[0], 3)
            self.assertEqual(store.clear_finished_jobs(), 0)
