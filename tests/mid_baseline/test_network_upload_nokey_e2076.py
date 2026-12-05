import json
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.mobile_gateway.upload import PacketUploader, _configuration, _dotenv_value, _load_dotenv
from tools.mobile_gateway.topology_upload import request_json
from tools.mobile_gateway.topology_upload import TopologyUploader
from test_topology_upload_e2074 import fixture


class Response:
    status = 200
    def __init__(self, value):
        self.data = json.dumps(value).encode()
    def read1(self, _):
        result, self.data = self.data, b''
        return result
    def read(self, _):
        return self.data


class Connection:
    calls = []
    def __init__(self, *args, **kwargs):
        pass
    def request(self, method, path, body=None, headers=None):
        self.calls.append((method, path, body, headers))
        self.path = path
    def getresponse(self):
        if self.path.endswith('/batches'):
            return Response({'schema':'network.packets.ack.v1','site_id':'lab_01','packet_ids':['packet1']})
        return Response({'ok': True})
    def close(self):
        pass


class NoKeyTests(unittest.TestCase):
    def setUp(self):
        Connection.calls = []
        self.env = {'NETWORK_SERVER_URL':'https://example.test','NETWORK_SITE_ID':'lab_01'}

    def test_blank_and_missing_token_enable_upload(self):
        for token in (None, ''):
            env = dict(self.env)
            if token is not None: env['NETWORK_TOKEN'] = token
            config, reason = _configuration(env)
            self.assertIsNone(reason)
            self.assertEqual(config[3], '')
        config, reason = _configuration({}, {**self.env, 'NETWORK_TOKEN': _dotenv_value('')})
        self.assertIsNone(reason)
        self.assertEqual(config[3], '')

    def test_invalid_dotenv_token_remains_invalid(self):
        config, reason = _configuration({}, {**self.env, 'NETWORK_TOKEN': 'bad\\value'})
        self.assertIsNone(config)
        self.assertIn('invalid .env NETWORK_TOKEN', reason)
        self.assertNotIn('bad', reason)
        self.assertIsNone(_configuration({**self.env, 'NETWORK_TOKEN':'   '})[0])
        with tempfile.TemporaryDirectory() as temp:
            config_path=Path(temp)/'.env'
            config_path.write_text('NETWORK_TOKEN=""\n',encoding='utf-8')
            self.assertIsNone(_configuration(self.env, _load_dotenv(config_path))[0])

    def test_missing_site_and_insecure_nonlocal_url_rejected(self):
        self.assertIsNone(_configuration({'NETWORK_SERVER_URL':'https://example.test'})[0])
        self.assertIsNone(_configuration({'NETWORK_SERVER_URL':'http://example.test','NETWORK_SITE_ID':'lab_01'})[0])

    def test_both_uplinks_omit_empty_header_and_keep_supplied_token(self):
        for token in ('', 'test-token'):
            config = ('https', 'example.test', None, token, 'lab_01')
            uploader = PacketUploader.__new__(PacketUploader); uploader.config = config
            with patch('http.client.HTTPSConnection', Connection):
                uploader._send([{'packet_id':'packet1'}])
                request_json('https', 'example.test', None, 'POST', '/api/v1/network/ingest/topology', {'x':1}, token)
            headers = [call[3] for call in Connection.calls[-2:]]
            for values in headers:
                if token: self.assertEqual(values.get('Authorization'), 'Bearer '+token)
                else: self.assertNotIn('Authorization', values)


class JavaHttpTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('M076_JAVA_PORT'), 'optional isolated Java HTTP integration')
    def test_python_to_java_topology_and_batch(self):
        port=int(os.environ['M076_JAVA_PORT'])
        token=os.environ.get('M076_TEST_TOKEN', '')
        site='e2076-http-test'
        config=('http','127.0.0.1',port,token,site)
        def source_or_http(scheme,host,port_value,method,path,body=None,token=None):
            if method=='GET' and path=='/api/v1/lora/topology': return fixture()
            return request_json(scheme,host,port_value,method,path,body,token)
        with tempfile.TemporaryDirectory() as temp, patch('tools.mobile_gateway.topology_upload.request_json',source_or_http):
            uploader=TopologyUploader(Path(temp)/'state.sqlite','http://127.0.0.1:9999/api/v1/lora/topology',config)
            try: self.assertEqual(uploader.run_once()['snapshot_seq'],1)
            finally: uploader.close()
        view=request_json('http','127.0.0.1',port,'GET','/api/v1/network/topology/latest?site_id='+site,token=token)
        self.assertEqual(view['site_id'],site)
        origin='02:00:00:00:00:01'; dst='02:00:00:00:00:02'; digest=hashlib.sha256(bytes.fromhex('abcd')).hexdigest()
        identity='\x1f'.join((origin,'3',origin,'7','source_submitted',dst,digest))
        packet={'packet_id':hashlib.sha256(identity.encode()).hexdigest(),'origin':origin,'origin_boot':3,'seq':7,
                'dst':dst,'kind':'source_submitted','payload_hex':'abcd','payload_sha256':digest,'payload_bytes':2,
                'segment':None,'record_at_ms':None,'observed_at':100,'observer_node':origin,'source':'board_RAM'}
        uploader=PacketUploader.__new__(PacketUploader); uploader.config=config
        uploader._send([packet])

if __name__ == '__main__':
    unittest.main()
