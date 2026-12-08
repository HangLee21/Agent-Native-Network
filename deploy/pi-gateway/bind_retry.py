"""Bounded loopback bind retry for TIME_WAIT, never take over a live listener."""
import errno,socket,time

def listener_active(address):
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
        probe.settimeout(.3)
        return probe.connect_ex(address)==0

def bind_with_retry(bind,address,*,timeout=70,clock=time.monotonic,sleep=time.sleep,active=listener_active):
    deadline=clock()+timeout
    while True:
        try:return bind()
        except OSError as exc:
            if exc.errno!=errno.EADDRINUSE or active(address) or clock()>=deadline:raise
            sleep(min(.5,max(0,deadline-clock())))
