import json
import sys
import time

if sys.argv[1:] == ["user_credit"]:
    print(json.dumps({"data": {"credit": {"credit_total": 125, "used_credit": 7}}}))
elif sys.argv[1:] == [
    "--profile", "gateway-cn", "--region", "cn", "--format", "json",
    "--non-interactive", "auth", "account",
]:
    print(json.dumps({"data": {"availableCredits": "125", "userId": 1}}))
elif sys.argv[1] == "text2image" and sys.argv[2] == "--prompt=--flag ; echo {aspect_ratio}":
    assert sys.argv[3:] == ["--ratio=16:9", "--submit_poll=120"]
    print(json.dumps({"image_urls": ["https://p9-dreamina.byteimg.com/result.image?x=1"]}, indent=2))
    print("info: finished", file=sys.stderr)
elif sys.argv[1:4] == ["text2image", "--prompt=batch {n}", "--ratio=1:1"]:
    assert len(sys.argv) == 5 and sys.argv[4].startswith("--count=")
    count = int(sys.argv[4].partition("=")[2])
    print(json.dumps({"image_urls": [f"https://p9-dreamina.byteimg.com/{i}.png" for i in range(count)]}))
elif "--prompt=slow" in sys.argv:
    time.sleep(30)
elif "--prompt=oversize" in sys.argv:
    print("x" * (256 * 1024))
elif "--prompt=face" in sys.argv:
    print('{"face_detected":true}', file=sys.stderr)
    sys.exit(1)
else:
    sys.exit(2)
