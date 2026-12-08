"""Select the original mobility or four-flow runner under one injector guard."""
class MultiplexRunner:
    def __init__(self,mobility,four):
        if mobility.injector is not four.injector:raise ValueError('shared injector required')
        self.mobility,self.four,self.injector=mobility,four,mobility.injector
        self.active=mobility;self.event=lambda kind,**fields:None
        original=mobility.event
        def mobility_event(kind,**fields):
            self.event(kind,**fields);return original(kind,**fields)
        mobility.event=mobility_event
        four.event=lambda kind,**fields:self.event(kind,**fields)
    @property
    def lock(self):return self.active.lock
    @property
    def data(self):return self.active.data
    @property
    def stop_event(self):return self.active.stop_event
    def start_request(self,task):
        self.active=self.four if task.get('mode')=='four_flow_v1' else self.mobility
        return self.active.start_request(task)
    def status(self):return self.active.status()
    def stop(self):return self.active.stop()
