"""按脚本播放"指定链路"的演示。

    python -m simulation.mobility.play simulation/mobility/scripts/relay_arrival.json
    python -m simulation.mobility.play simulation/mobility/scripts/relay_arrival.json --emit
    python -m simulation.mobility.play <脚本> --emit --realtime --speed 2
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .link_script import Player, Script


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("script", type=Path, help="链路脚本 JSON")
    parser.add_argument("--emit", action="store_true", help="把 LRN1 推到 1680、报文记录推到 8794")
    parser.add_argument("--realtime", action="store_true", help="按真实时间播放，否则一次性算完")
    parser.add_argument("--speed", type=float, default=1.0, help="realtime 下的倍速")
    parser.add_argument("--out", type=Path, help="把结果写成 JSON")
    args = parser.parse_args(argv)

    script = Script.load(args.script)
    if args.realtime and args.speed > 0:
        script.tick_ms = max(50, int(script.tick_ms / args.speed))

    player = Player(script, emit=args.emit, realtime=args.realtime)
    result = player.run()

    print("=" * 68)
    print("脚本: %s" % result["name"])
    print("发包 %d / 送达 %d / 丢失 %d" % (result["sent"], result["delivered"], result["lost"]))
    first = result["first_delivery_ms"]
    print("首次送达: %s" % ("%.1fs" % (first / 1000.0) if first is not None else "未送达"))
    for flow in result["flows"]:
        after = flow.get("after")
        tail = ("  ->  " + " -> ".join(after)) if after else ""
        print("路径 %s->%s: %s%s" % (flow["from"], flow["to"], " -> ".join(flow["before"]), tail))
    print("-" * 68)
    for event in result["events"]:
        print("  %6.1fs  %s" % (event["at_ms"] / 1000.0, event["detail"]))

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n结果已写入 %s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
