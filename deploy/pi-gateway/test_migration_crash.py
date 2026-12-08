"""Synthetic interruption points; no real controller or field state."""
import contextlib,os,sys,types,unittest
from unittest.mock import patch
from pathlib import Path
from legacy_journal_migration import apply,inventory
from startup_preflight import check,NAMES
from test_legacy_journal_migration import OldSingleWorkerShape

fake=types.SimpleNamespace(LOCK_EX=1,LOCK_NB=2,flock=lambda *_:None)
class Tests(unittest.TestCase):
 def test_interruption_points_block_and_resume_without_replacing_original_rows(self):
  points=['prepared','before_'+NAMES[2],'after_'+NAMES[2],'before_'+NAMES[3],
          'after_'+NAMES[3],'before_final_sync','before_complete']
  for point in points:
   with self.subTest(point=point):
    fixture=OldSingleWorkerShape('test_old_shape_preview_preserves_644_and_both_missing');fixture.setUp()
    try:
     state=fixture.state;info=inventory(state)
     def fail(p):
      if p==point:raise OSError('synthetic interruption')
     with patch.dict(sys.modules,{'fcntl':fake}):
      with self.assertRaises(OSError):apply(state,info['inventory_sha256'],'fake-review',fault_hook=fail)
      with self.assertRaises((ValueError,KeyError)):check(state)
      self.assertFalse(apply(state,info['inventory_sha256'],'fake-review')['already_completed'])
      self.assertTrue(check(state)['hold'])
      self.assertTrue(apply(state,info['inventory_sha256'],'fake-review')['already_completed'])
     import sqlite3
     db=sqlite3.connect(str(state/NAMES[0]))
     try:self.assertEqual(db.execute('SELECT request_id,result,report FROM work ORDER BY request_id').fetchall(),fixture.original)
     finally:db.close()
    finally:fixture.doCleanups()
 def test_fsync_failure_blocks_until_explicit_resume(self):
  fixture=OldSingleWorkerShape('test_old_shape_preview_preserves_644_and_both_missing');fixture.setUp()
  try:
   state=fixture.state;info=inventory(state)
   with patch.dict(sys.modules,{'fcntl':fake}):
    with patch('migration_guard.sync_state',side_effect=OSError('fake fsync failure')):
     with self.assertRaises(OSError):apply(state,info['inventory_sha256'],'fake-review')
    with self.assertRaises((ValueError,KeyError)):check(state)
    self.assertFalse(apply(state,info['inventory_sha256'],'fake-review')['already_completed'])
    self.assertTrue(check(state)['hold'])
  finally:fixture.doCleanups()
 def test_legacy_intent_marker_does_not_unlock_complete_files(self):
  from tempfile import TemporaryDirectory
  from test_startup_preflight import journals
  with TemporaryDirectory() as tmp:
   state=Path(tmp);journals(state);(state/'legacy-journal-migration.json').write_text('{}')
   with self.assertRaises(ValueError):check(state)
 def test_completion_write_failure_stays_pending_and_resume(self):
  import sqlite3
  fixture=OldSingleWorkerShape('test_old_shape_preview_preserves_644_and_both_missing');fixture.setUp()
  try:
   state=fixture.state;info=inventory(state)
   def fail(point):
    if point=='before_complete':
     db=sqlite3.connect(str(state/NAMES[0]));db.execute("CREATE TRIGGER fail_completion BEFORE UPDATE ON legacy_migration_guard BEGIN SELECT RAISE(ABORT,'synthetic'); END");db.commit();db.close()
   with patch.dict(sys.modules,{'fcntl':fake}):
    with self.assertRaises(sqlite3.IntegrityError):apply(state,info['inventory_sha256'],'fake-review',fault_hook=fail)
    with self.assertRaises(ValueError):check(state)
    db=sqlite3.connect(str(state/NAMES[0]));db.execute('DROP TRIGGER fail_completion');db.commit();db.close()
    self.assertFalse(apply(state,info['inventory_sha256'],'fake-review')['already_completed'])
    self.assertTrue(check(state)['hold'])
  finally:fixture.doCleanups()
 def test_completed_guard_detects_journal_replacement(self):
  fixture=OldSingleWorkerShape('test_old_shape_preview_preserves_644_and_both_missing');fixture.setUp()
  try:
   state=fixture.state;info=inventory(state)
   with patch.dict(sys.modules,{'fcntl':fake}):apply(state,info['inventory_sha256'],'fake-review')
   import shutil
   replacement=state/'synthetic-replacement';shutil.copy2(state/NAMES[3],replacement);os.replace(replacement,state/NAMES[3])
   with self.assertRaises(ValueError):check(state)
  finally:fixture.doCleanups()
 def test_missing_or_damaged_guard_is_blocked(self):
  import sqlite3
  for damage in ('drop','invalid'):
   with self.subTest(damage=damage):
    fixture=OldSingleWorkerShape('test_old_shape_preview_preserves_644_and_both_missing');fixture.setUp()
    try:
     state=fixture.state;info=inventory(state)
     with patch.dict(sys.modules,{'fcntl':fake}):apply(state,info['inventory_sha256'],'fake-review')
     db=sqlite3.connect(str(state/NAMES[0]))
     try:
      db.execute('DROP TABLE legacy_migration_guard' if damage=='drop' else "UPDATE legacy_migration_guard SET completion='broken'");db.commit()
     finally:db.close()
     with self.assertRaises(ValueError):check(state)
    finally:fixture.doCleanups()
