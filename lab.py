#!/usr/bin/env python3
"""Exercise an Azure RSS connector against a pair of real same-second posts."""
import argparse
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree

FEED = "https://www.nextrazen.com/blog/feed"
BASE = "https://www.nextrazen.com/blog/"
IDS = {BASE + "aws-context-explained", BASE + "azure-agent-grid-aks-workload-enrollment"}
STAMP = datetime(2026, 12, 17, 14, 10, 36, tzinfo=timezone.utc)
FORMAT = "%Y-%m-%d %H:%M:%SZ"
API = "2026-05-01-preview"
ARM = "https://management.azure.com"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_feed():
    with urllib.request.urlopen(FEED, timeout=15) as result:
        require(result.geturl() == FEED, "Unexpected feed redirect")
        content = result.read(5_000_001)
    require(len(content) <= 5_000_000, "Feed too big for this example")
    posts = ElementTree.fromstring(content).findall("channel/item")
    matches = [p for p in posts if p.findtext("guid") in IDS]
    require(len(matches) == 2 and {p.findtext("guid") for p in matches} == IDS,
            "The historical pair has left the feed. Stop before provisioning.")
    require(all(parsedate_to_datetime(p.findtext("pubDate")) == STAMP for p in matches),
            "The two publication dates have changed.")
    print("Source RSS     %d posts, 2 IDs at %s" % (len(posts), STAMP.strftime(FORMAT)))


def store(path, ids, stop_after_one=False):
    """Commit each accepted ID individually so a restart can reuse the ledger."""
    db = sqlite3.connect(path)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY NOT NULL)")
        accepted = 0
        for item in ids:
            with db:
                accepted += db.execute("INSERT OR IGNORE INTO seen VALUES (?)", (item,)).rowcount
            if stop_after_one:
                break
        return accepted, db.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
    finally:
        db.close()


class Lab:
    def __init__(self, sub, region, nonce):
        require(bool(re.fullmatch(r"[a-z0-9]+", region)), "Use an Azure region code")
        require(bool(re.fullmatch(r"[a-f0-9]{12}", nonce)), "Bad lab ID")
        require(bool(re.fullmatch(r"[0-9a-fA-F-]{36}", sub)), "Supply an Azure subscription ID")
        self.sub, self.region, self.nonce = sub, region, nonce
        self.group = "nx-rss-" + nonce
        self.name = "nxfeed" + nonce
        self.gateway = (ARM + "/subscriptions/" + sub + "/resourceGroups/" + self.group
                        + "/providers/Microsoft.Web/connectorGateways/" + self.name)
        self.connection = self.gateway + "/connections/feed"

    def az(self, *args, timeout=90):
        cmd = ["az", *args, "--subscription", self.sub, "--only-show-errors", "-o", "json"]
        result = subprocess.run(cmd, check=False, capture_output=True, timeout=timeout, text=True)
        if result.returncode:
            # CLI diagnostics may contain account identifiers. Show error codes only.
            match = re.search(r'"code"\s*:\s*"([\w.]+)"|\(([A-Za-z0-9.]+)\)', result.stderr)
            code = next((v for v in match.groups() if v), "CLI failure") if match else "CLI failure"
            raise RuntimeError("Azure %s %s failed (%s)" % (args[0], args[1], code))
        return json.loads(result.stdout) if result.stdout.strip() else None

    def request(self, method, url, body=None):
        args = ["rest", "--method", method, "--url", url + "?api-version=" + API]
        if body is not None:
            args += ["--body", json.dumps(body)]
        if method == "put":
            args += ["--headers", "If-None-Match=*"]
        return self.az(*args)

    def verify_owner(self):
        group = self.az("group", "show", "-n", self.group)
        require((group.get("tags") or {}).get("rssLab") == self.nonce,
                "Unexpected or absent group tag. Stop and inspect the group.")

    def provision(self):
        self.az("group", "create", "-l", self.region, "-n", self.group,
                "--tags", "rssLab=" + self.nonce)
        self.verify_owner()
        self.request("put", self.gateway, {"location": self.region, "properties": {}})
        for _ in range(24):
            obj = self.request("get", self.gateway)
            state = obj["properties"]["provisioningState"]
            if state == "Succeeded":
                break
            require(state not in ("Canceled", "Failed"), "Namespace provisioning failed")
            time.sleep(4)
        require(state == "Succeeded", "Namespace wait expired")
        self.request("put", self.connection,
                     {"location": self.region, "properties": {"connectorName": "rss"}})
        obj = self.request("get", self.connection)
        status = obj["properties"]["statuses"][0]["status"]
        print("Azure          %s / %s / RSS %s" % (self.region, state, status))
        require(status == "Connected", "The RSS connection is not ready")

    def read(self, offset):
        since = (STAMP + timedelta(seconds=offset)).strftime(FORMAT)
        payload = {"request": {"method": "GET", "path": "/ListFeedItems",
                               "queries": {"feedUrl": FEED, "since": since}}}
        reply = self.request("post", self.connection + "/dynamicInvoke", payload)["response"]
        require(reply["statusCode"] == "OK" and isinstance(reply.get("body"), list),
                "RSS operation failed or returned an unexpected response")
        pair = [p["id"] for p in reply["body"] if p.get("id") in IDS]
        print("since %s   %-3s   %d total   %d of 2 target IDs" %
              (since, reply["statusCode"], len(reply["body"]), len(pair)))
        return pair

    def exercise(self):
        earlier = self.read(-1)
        exact = self.read(0)
        later = self.read(1)
        require(len(earlier) == 2 and set(earlier) == IDS and not exact and not later,
                "Boundary changed. Inspect the returned IDs before relying on this result.")
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "seen.db"
            print("Local ledger   new   total")
            for label, rows, partial, expected in [
                ("First commit", earlier, True, (1, 1)),
                ("Exact resume", exact, False, (0, 1)),
                ("1s overlap", earlier, False, (1, 2)),
                ("Replay", earlier, False, (0, 2)),
            ]:
                result = store(db, rows, partial)
                print("%-15s %d     %d" % (label, *result))
                require(result == expected, "Unexpected ledger result")
        print("PASS  Both IDs stored once. No downstream delivery attempted.")

    def cleanup(self):
        if self.az("group", "exists", "-n", self.group) is False:
            print("Group absent")
            return
        self.verify_owner()
        resources = self.az("resource", "list", "-g", self.group)
        allowed = {u[len(ARM):].lower() for u in (self.gateway, self.connection)}
        require(all(r["id"].lower() in allowed for r in resources),
                "Unexpected resources. Refusing group deletion.")
        self.az("group", "delete", "-n", self.group, "--yes", timeout=600)
        gone = self.az("group", "exists", "-n", self.group) is False
        require(gone, "Delete still pending. Repeat the cleanup command.")
        print("Cleanup        az group exists = false")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subscription", required=True, help="Dedicated test subscription UUID")
    parser.add_argument("--region", default="northeurope")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--run", action="store_true", help="Create and delete a real namespace")
    choice.add_argument("--cleanup", metavar="LAB_ID", help="Recover an interrupted, tagged lab")
    args = parser.parse_args()
    os.environ["AZURE_CORE_COLLECT_TELEMETRY"] = "no"
    lab = Lab(args.subscription, args.region, args.cleanup or secrets.token_hex(6))
    if args.cleanup:
        lab.cleanup()
        return
    verify_feed()
    require(lab.az("provider", "show", "-n", "Microsoft.Web")["registrationState"] == "Registered",
            "Ask the sandbox administrator to register Microsoft.Web before running.")
    require(lab.az("group", "exists", "-n", lab.group) is False, "Group already exists")
    print("Lab ID         " + lab.nonce, flush=True)
    try:
        lab.provision()
        lab.exercise()
    finally:
        lab.cleanup()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        sys.exit("Azure CLI timeout. Check cleanup." if isinstance(exc, subprocess.TimeoutExpired)
                 else str(exc))
