import sqlite3,threading,unittest,tempfile
from pathlib import Path
from cloud_lifecycle import drive_owned

class Tests(unittest.TestCase):
 def test_sqlite_is_created_used_and_closed_on_owner_thread(self):
  stop=threading.Event();ready=threading.Event();fail=[];closed=[]
  def run():
   class Dispatch:
    def __init__(self):self.db=sqlite3.connect(':memory:');self.db.execute('CREATE TABLE test(x)')
    def step(self):self.db.execute('SELECT 1').fetchone();ready.set()
    def close(self):self.db.close();closed.append(threading.get_ident())
   class Monitor:
    def close(self):closed.append(threading.get_ident())
   try:drive_owned(Dispatch(),Monitor(),stop,lambda exc:fail.append(exc))
   except Exception as exc:fail.append(exc)
  thread=threading.Thread(target=run);thread.start()
  self.assertTrue(ready.wait(3));stop.set();thread.join(3)
  self.assertFalse(thread.is_alive());self.assertFalse(fail)
  self.assertEqual(closed,[thread.ident,thread.ident])
 def test_stop_and_restart_preserve_original_sqlite_state(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'original.sqlite';stop=threading.Event();ready=threading.Event();errors=[]
   def run():
    class Dispatch:
     def __init__(self):
      self.db=sqlite3.connect(path);self.db.execute('CREATE TABLE IF NOT EXISTS claims(id TEXT PRIMARY KEY,state TEXT)')
      self.db.execute("INSERT OR IGNORE INTO claims VALUES('packet_01','unknown')");self.db.commit()
     def step(self):ready.set()
     def close(self):self.db.close()
    class Monitor:
     def close(self):pass
    try:drive_owned(Dispatch(),Monitor(),stop,errors.append)
    except Exception as exc:errors.append(exc)
   for _ in range(2):
    ready.clear();stop.clear();thread=threading.Thread(target=run);thread.start()
    self.assertTrue(ready.wait(3));stop.set();thread.join(3);self.assertFalse(thread.is_alive())
   self.assertFalse(errors)
   db=sqlite3.connect(path)
   try:self.assertEqual(db.execute('SELECT * FROM claims').fetchall(),[('packet_01','unknown')])
   finally:db.close()
