"""Local-only sanitized receipt journal. Reject the first warning once."""
import json
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

JOURNAL = Path("/tmp/receipts")
KST = timezone(timedelta(hours=9))


def kst(value):
    return datetime.fromisoformat(value).astimezone(KST).isoformat(timespec="seconds")


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(min(int(self.headers["Content-Length"]), 262144)))
        assert self.path == "/"+data["receiver"] and data["truncatedAlerts"] == 0
        retry = data["groupLabels"]["alertname"] == "Lag" and not Path("/tmp/rejected").exists()
        if retry:
            Path("/tmp/rejected").touch()
        with JOURNAL.open("a", encoding="utf8") as out:
            for alert in data["alerts"]:
                labels, note, status = alert["labels"], alert["annotations"], alert["status"]
                assert data["receiver"] == labels["team"]+"-"+labels["severity"]
                event = {k: labels.get(k, "") for k in ("environment", "namespace", "service", "consumer_group",
                                                       "topic", "severity", "team", "alertname")}
                event.update(status=status, result=503 if retry else 200, start=kst(alert["startsAt"]),
                             end=kst(alert["endsAt"]) if status == "resolved" else "",
                             summary=note["summary"], value=note["value"], duration=note["duration"],
                             action=note["action"], received=datetime.now(KST).isoformat(timespec="seconds"))
                print(json.dumps(event, ensure_ascii=False), file=out)
        self.send_response(503 if retry else 200)
        self.end_headers()


if __name__ == "__main__":
    JOURNAL.touch()
    HTTPServer(("", 8081), Receiver).serve_forever()
