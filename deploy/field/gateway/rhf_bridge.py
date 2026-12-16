#!/usr/bin/env python3
"""Loopback-only RHF topology and authenticated LRC3 command bridge."""
import json,os
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.error import HTTPError,URLError
from urllib.request import ProxyHandler,Request,build_opener
ROOT='http://127.0.0.1:18780'
TOKEN=os.path.expanduser('~/eora/rhf-topology-bridge/lora-control.token')
LIMIT=1024*1024
class Handler(BaseHTTPRequestHandler):
 def forward(self,method):
  path=self.path.split('?',1)[0]
  if (method=='GET' and path not in ('/api/v1/lora/topology','/api/v1/lora/commands')) or (method=='POST' and path!='/api/v1/lora/command'):
   self.send_error(404);return
  try:
   data=None
   if method=='POST':
    length=int(self.headers.get('Content-Length','0'))
    if length<=0 or length>4096:raise ValueError('invalid body length')
    data=self.rfile.read(length);json.loads(data)
   headers={}
   if path!='/api/v1/lora/topology':
    with open(TOKEN,'r',encoding='ascii') as f:token=f.read().strip()
    if len(token)!=64:raise ValueError('invalid control token')
    headers['Authorization']='Bearer '+token
   if data is not None:headers['Content-Type']='application/json'
   req=Request(ROOT+path,data=data,headers=headers,method=method)
   with build_opener(ProxyHandler({})).open(req,timeout=8) as response:
    raw=response.read(LIMIT+1);code=response.status
   if len(raw)>LIMIT or not isinstance(json.loads(raw),dict):raise ValueError('invalid gateway response')
  except HTTPError as exc:
   code=exc.code;raw=exc.read(4096)
  except (OSError,URLError,ValueError,UnicodeError):
   self.send_error(502,'Gateway unavailable');return
  self.send_response(code);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
 def do_GET(self):self.forward('GET')
 def do_POST(self):self.forward('POST')
 def log_message(self,*args):pass
class Server(ThreadingHTTPServer):
 daemon_threads=True
 allow_reuse_address=True
if __name__=='__main__':Server(('127.0.0.1',8780),Handler).serve_forever()
