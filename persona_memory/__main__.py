import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="成长型 AI 人设记忆服务")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("health")
    server = commands.add_parser("serve", help="UTF-8 JSON 行标准输入输出")
    server.add_argument("--db", required=True)
    server.add_argument("--workspace", required=True)
    demo = commands.add_parser("demo", help="用新的业务目录完成综合演示")
    demo.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.command == "demo":
        from .app.demo import run
        result = run(args.output)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    from .app import Service
    if args.command == "health":
        import tempfile
        with tempfile.TemporaryDirectory() as folder, Service(":memory:", folder) as service:
            result = service.handle({"type":"request","contract":"1.0","request_id":"health",
                                     "method":"health","context":{},"payload":{}})
            print(json.dumps(result, ensure_ascii=False))
        return
    sys.stdout.reconfigure(encoding="utf-8", newline="\n", line_buffering=True)
    with Service(args.db, args.workspace) as service:
        for line in sys.stdin.buffer:
            try:
                request = json.loads(line.decode("utf-8-sig"))
            except (ValueError,RecursionError):
                request = None
            print(json.dumps(service.handle(request), ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    main()
