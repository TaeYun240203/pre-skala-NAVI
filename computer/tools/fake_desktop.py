import argparse
import json
import os
import subprocess
from contextlib import suppress
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="실행기의 로컬 승인 통로를 시험합니다.")
    parser.add_argument("executor", type=Path)
    parser.add_argument("--server", default=os.environ.get("SERVER_URL", "http://localhost:8020"))
    parser.add_argument("--token", default=os.environ.get("ACCESS_TOKEN"))
    parser.add_argument("--mode", required=True, choices=("allow", "deny", "ignore", "close"))
    args = parser.parse_args()
    if not args.token:
        parser.error("ACCESS_TOKEN 또는 --token을 지정해 주세요.")
    env = {**os.environ, "SERVER_URL": args.server, "ACCESS_TOKEN": args.token}
    process = subprocess.Popen(
        [str(args.executor.resolve())], env=env, process_group=0,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
    )
    try:
        for line in process.stdout:
            print(f"[fake-desktop] got {line.rstrip()}", flush=True)
            message = json.loads(line)
            if message["type"] != "approve_request":
                continue
            if args.mode == "close":
                process.stdin.close()
            elif args.mode != "ignore":
                reply = {"type": "approve_reply", "id": message["id"], "allow": args.mode == "allow"}
                payload = json.dumps(reply)
                process.stdin.write(payload + "\n")
                process.stdin.flush()
                print(f"[fake-desktop] reply {payload}", flush=True)
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    finally:
        with suppress(BrokenPipeError):
            process.stdin.close()
        process.stdout.close()
        code = process.wait()
        print(f"[fake-desktop] exit code={code}", flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
