"""Opt-in cloud scheduler embedded in an existing Studio process.

Construct Studio with StageReservingInjector wrapping its real SerialInjector,
then call compose with its actual Worker and Cloud. The caller owns lifecycle,
remote-control.lock and prior draining of independent old clients. This helper
does not open listeners or start a service.
"""
from one_owner import OneOwner, OwnedWorker
from stage_reserving_injector import StageReservingInjector
from stage_dispatcher import StageDispatcher
from workbench_stage_cloud import WorkbenchStageCloud
from unified_dispatcher import UnifiedDispatcher

def compose(studio, worker, cloud, state_dir, *, enable_four=False, enable_single_resolution=False, preheld=False):
    if not isinstance(studio.injector,StageReservingInjector) or studio.mobility.injector is not studio.injector:
        raise ValueError('Studio and MobilityRunner must share the reserving injector')
    if type(enable_four) is not bool:raise ValueError('invalid four-flow setting')
    if type(enable_single_resolution) is not bool:raise ValueError('invalid resolution setting')
    runner=studio.mobility
    if enable_four:
        from four_flow_runner import FourFlowRunner
        from multiplex_runner import MultiplexRunner
        injector=studio.injector
        def factory():
            return injector.tailnet_factory(injector.config()['tailnet_config'])
        runner=MultiplexRunner(studio.mobility,FourFlowRunner(injector,factory,state_dir/'four-flow'))
    owner=OneOwner(runner)
    stage=StageDispatcher(state_dir/'remote-workbench-stage.sqlite',worker.identity,
                          WorkbenchStageCloud(cloud,owner,task_modes=['four_flow_v1'] if enable_four else None),owner,studio.injector)
    owned=OwnedWorker(worker,owner,cloud if enable_single_resolution else None)
    if preheld:
        owner._cloud_owner=owned.identity
        owned.held=True
    elif owned.resolution.outstanding():
        owner.begin_cloud(owned.identity)
        owned.held=True
    return UnifiedDispatcher(owned,stage)
