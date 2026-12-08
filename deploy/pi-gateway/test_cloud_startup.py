import unittest
from cloud_startup import probe
class Tests(unittest.TestCase):
 def test_probe_has_no_capabilities_or_nodes_and_rejects_claim(self):
  class Cloud:
   def __init__(self,reply):self.reply=reply;self.calls=[]
   def post(self,path,body,timeout):self.calls.append((path,body,timeout));return self.reply
  ident={'site_id':'lab_01','gateway_id':'gateway_1'};cloud=Cloud({'command':None})
  self.assertTrue(probe(cloud,ident))
  self.assertEqual(cloud.calls[0][1],{'site_id':'lab_01','capabilities':[],'nodes':[]})
  for reply in ({},{'command':{'request_id':'unexpected'}},None):
   with self.assertRaises(ValueError):probe(Cloud(reply),ident)
