import unittest
from one_owner import OneOwner
from workbench_stage_cloud import WorkbenchStageCloud
from test_one_owner import FakeRunner

ID={'site_id':'lab_01','gateway_id':'gateway_1'}
PLAN={**ID,'run_id':'stage_01','kind':'workbench_stage_v1','task':{'request_id':'stage_01'}}
CLAIM='a'*64

class Cloud:
    def __init__(self):self.calls=[]
    def post(self,path,body):
        self.calls.append((path,body))
        if path.endswith('/poll'):return {'stage':{'plan':PLAN,'claim_id':CLAIM}}
        if path.endswith('/control'):return {'run_id':'stage_01','stop_requested':False,'state':'running'}
        if path.endswith('/reserve'):return {'run_id':'stage_01','packet_id':body['packet_id'],'reserved':True,'fresh':True}
        if path.endswith('/events'):return {'run_id':'stage_01','cursor':body['cursor'],'accepted':True}
        if path.endswith('/resolution'):return {'run_id':'stage_01','resolved':False}
        raise AssertionError(path)

class ChannelTests(unittest.TestCase):
    def test_contract_and_shared_owner_required(self):
        cloud=Cloud()
        with self.assertRaises(ValueError):WorkbenchStageCloud(cloud,object())
        owner=OneOwner(FakeRunner(object())); channel=WorkbenchStageCloud(cloud,owner)
        self.assertEqual(channel.poll(ID)['plan'],PLAN)
        self.assertEqual(cloud.calls[0][1]['owner_contract'],'workbench_shared_owner_v1')
        self.assertFalse(channel.control(ID,PLAN,CLAIM)['stop_requested'])
        self.assertTrue(channel.reserve(ID,PLAN,CLAIM,'packet_01')['fresh'])
        self.assertTrue(channel.event(ID,PLAN,CLAIM,1,'restoration_started',{})['accepted'])
        self.assertFalse(channel.resolution(ID,PLAN,CLAIM)['resolved'])
        enabled=WorkbenchStageCloud(cloud,owner,task_modes=['four_flow_v1'])
        enabled.poll(ID)
        self.assertEqual(cloud.calls[-1][1]['task_modes'],['four_flow_v1'])
