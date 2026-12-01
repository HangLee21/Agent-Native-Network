"""跑三个移动场景：默认只打印，加 --emit 才推到网关和 Studio。

用法:
    python -m simulation.mobility.run                 # 三个场景全跑一遍，仅打印
    python -m simulation.mobility.run -s 1            # 只跑场景 1
    python -m simulation.mobility.run --emit          # 同时推到 8780 网关和 8794 Studio
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .scenarios import SCENARIOS, Result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-s", "--scenario", default="all", choices=["all", "1", "2", "3"])
    parser.add_argument("--emit", action="store_true",
                        help="把 LRN1 帧推到 1680，把报文记录推到 8794（前端可见）")
    parser.add_argument("--gateway-port", type=int, default=1680)
    parser.add_argument("--records-url", default="http://127.0.0.1:8794/api/v1/records")
    parser.add_argument("--out", type=Path, help="把时间线与摘要写成 JSON")
    parser.add_argument("--quiet", action="store_true", help="只输出摘要")
    args = parser.parse_args(argv)

    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    payload = []
    for name in names:
        runner = SCENARIOS[name]
        kwargs = {"emit": args.emit}
        if args.emit:
            runner = _with_endpoints(runner, args)
        result: Result = runner(**kwargs)
        print("=" * 72)
        print(result.summary())
        if not args.quiet:
            print("-" * 72)
            for step in result.steps:
                print("  " + step.line())
        payload.append({
            "name": result.name,
            "summary": result.summary(),
            "steps": [{"at_ms": s.at_ms, "event": s.event, "detail": s.detail} for s in result.steps],
            "sent": result.sent, "delivered": result.delivered, "lost": result.lost,
            "first_delivery_ms": result.first_delivery_ms,
            "recovery_ms": result.recovery_ms,
            "path_before": result.path_before, "path_after": result.path_after,
        })

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n时间线已写入 %s" % args.out)
    return 0


def _with_endpoints(runner, args):
    """Bind the emitters to the ports the operator asked for."""
    import functools

    @functools.wraps(runner)
    def wrapped(**kwargs):
        kwargs["emit"] = True
        return runner(**kwargs)

    return wrapped


if __name__ == "__main__":
    sys.exit(main())
