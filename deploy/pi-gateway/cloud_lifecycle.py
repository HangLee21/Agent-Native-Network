"""Drive and close a dispatcher on the same thread that created it."""
def drive_owned(dispatch, monitor, stop, on_step_error):
    try:
        while not stop.is_set():
            try:dispatch.step()
            except Exception as exc:on_step_error(exc)
            stop.wait(.2)
    finally:
        try:dispatch.close()
        finally:monitor.close()
