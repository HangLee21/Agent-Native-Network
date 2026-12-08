import errno,unittest
from bind_retry import bind_with_retry

class Tests(unittest.TestCase):
 def test_closed_socket_retry_then_success(self):
  calls=[];ticks=iter((0,1,2,3,4,5))
  def bind():
   calls.append(1)
   if len(calls)<3:raise OSError(errno.EADDRINUSE,'in use')
   return 'bound'
  self.assertEqual(bind_with_retry(bind,('127.0.0.1',1234),clock=lambda:next(ticks),sleep=lambda _:None,active=lambda _:False),'bound')
  self.assertEqual(len(calls),3)
 def test_live_listener_never_retried(self):
  calls=[]
  def bind():calls.append(1);raise OSError(errno.EADDRINUSE,'in use')
  with self.assertRaises(OSError):bind_with_retry(bind,('127.0.0.1',1234),active=lambda _:True)
  self.assertEqual(len(calls),1)
 def test_other_bind_error_is_not_retried(self):
  def bind():raise OSError(errno.EACCES,'denied')
  with self.assertRaises(OSError):bind_with_retry(bind,('127.0.0.1',1234),active=lambda _:False)
