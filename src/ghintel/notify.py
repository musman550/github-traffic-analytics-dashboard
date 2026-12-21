"""Optional notifications. Telegram is used only when TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set;
GitHub issues are created with the same token that runs the workflow. Failures never break the run."""
import json, os, urllib.request


def telegram(text):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        return False
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", method="POST",
                                     data=json.dumps({"chat_id": chat, "text": text[:3900],
                                                      "disable_web_page_preview": True}).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception as e:
        print("telegram failed:", type(e).__name__)
        return False


def issue(repo, title, body, labels=("alert",)):
    tok = os.environ.get("GH_PAT")
    if not tok:
        return False
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/issues", method="POST",
                                     data=json.dumps({"title": title, "body": body, "labels": list(labels)}).encode(),
                                     headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                                              "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()
        return True
    except Exception as e:
        print("issue failed:", type(e).__name__)
        return False


def thread(repo, title, body, thread_title="Dashboard activity log", label="activity-log"):
    """Post an update as a comment on one long-lived issue instead of opening a new issue each time."""
    tok = os.environ.get("GH_PAT")
    if not tok:
        return False
    hdr = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "Content-Type": "application/json"}

    def call(method, path, data=None):
        req = urllib.request.Request("https://api.github.com" + path, method=method, headers=hdr,
                                     data=json.dumps(data).encode() if data is not None else None)
        return json.loads(urllib.request.urlopen(req, timeout=30).read() or b"null")
    try:
        found = [i for i in call("GET", f"/repos/{repo}/issues?labels={label}&state=open&per_page=5") if "pull_request" not in i]
        if not found:  # label queries can lag right after creation: also look for the exact title, so no duplicate thread is made
            found = [i for i in call("GET", f"/repos/{repo}/issues?state=open&per_page=100") if "pull_request" not in i and i["title"] == thread_title]
        if found:
            number = found[0]["number"]
        else:
            number = call("POST", f"/repos/{repo}/issues", {"title": thread_title, "labels": [label],
                          "body": "Automatic updates from the dashboard (weekly reports, optimizer runs, traffic spikes) are posted here as comments, "
                                  "so the issue list stays clean. Failures open their own issue."})["number"]
        call("POST", f"/repos/{repo}/issues/{number}/comments", {"body": f"**{title}**\n\n{body}"})
        return True
    except Exception as e:
        print("thread failed:", type(e).__name__)
        return False


def close_stale_alerts(repo, days):
    """Close open alert issues older than `days` days so notifications do not pile up."""
    tok = os.environ.get("GH_PAT")
    if not tok:
        return 0
    import datetime as dt
    hdr = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "Content-Type": "application/json"}
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/issues?labels=alert&state=open&per_page=100", headers=hdr)
        items = json.loads(urllib.request.urlopen(req, timeout=30).read())
        n = 0
        for i in items:
            if "pull_request" in i:
                continue
            age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(i["created_at"].replace("Z", "+00:00"))).days
            if age >= days:
                req = urllib.request.Request(f"https://api.github.com/repos/{repo}/issues/{i['number']}", method="PATCH",
                                             data=json.dumps({"state": "closed", "state_reason": "completed"}).encode(), headers=hdr)
                urllib.request.urlopen(req, timeout=30).read()
                n += 1
        return n
    except Exception as e:
        print("close_stale_alerts failed:", type(e).__name__)
        return 0


if __name__ == "__main__":  # python -m ghintel.notify "message"
    import sys
    print("sent" if telegram(" ".join(sys.argv[1:])) else "not configured")
