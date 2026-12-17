"""One-owner Telegram inbox. One process per bot. Never log tokens or document contents."""
import datetime as dt
import json
import os
import re
import shutil
import threading
import time
import unicodedata
from pathlib import Path

import pymupdf as pdf
import requests

import editor

ROOT = Path(os.getenv("DATA_DIR", "data")).resolve()
TELEGRAM = Path("/var/lib/telegram-bot-api")
CODES = ("TH", "HT", "IE", "TOI", "DB")
LOCK = threading.RLock()
HELP = ("Set /date YYYY-MM-DD, then send 5 PDFs as files. Caption each TH, HT, IE, TOI or DB. "
        "Common filenames work too. The fifth paper starts Munchy. /status /retry /pdf")
BATCH = {"waiting", "failed"}


class Problem(Exception):
    pass


def day_for(message):
    india = dt.timezone(dt.timedelta(hours=5, minutes=30))
    return dt.datetime.fromtimestamp(message["date"], india).date().isoformat()


def paper(name, caption):
    if caption.strip().upper() in CODES:
        return caption.strip().upper()
    label = unicodedata.normalize("NFKC", name).upper().replace("_", " ")
    for code, pattern in (("TOI", r"\bTOI\b|TIMES OF INDIA"), ("HT", r"\bHT\b|HINDUSTAN TIMES"),
                          ("IE", r"\bIE\b|INDIAN EXPRESS"), ("DB", r"\bDB\b|DAINIK BHASKAR"),
                          ("TH", r"\bTH\b|THE HINDU\b")):
        if re.search(pattern, label):
            return code
    raise Problem("Please resend the PDF with TH, HT, IE, TOI or DB as caption.")


def api(method, **values):
    url = "http://telegram:8081/bot" + os.environ["BOT_TOKEN"] + "/" + method
    files = values.pop("files", None)
    response = requests.post(url, data=values, files=files, timeout=(10, 300 if files else 100))
    response.raise_for_status()
    return response.json()["result"]


def say(text):
    api("sendMessage", chat_id=os.environ["OWNER_ID"], text=text)


def send(home):
    out = next(home.glob("Munchy News*.pdf"), None)
    if not out:
        raise Problem("No PDF is ready yet.")
    with out.open("rb") as f:
        api("sendDocument", chat_id=os.environ["OWNER_ID"],
            caption="Munchy • " + home.name + " • AI-curated, please review before sharing",
            files={"document": (out.name, f, "application/pdf")})


def download(doc, dest):
    limit = int(os.getenv("MAX_FILE_MB", "150")) * 1_000_000
    if doc.get("file_size", 0) > limit or not doc.get("file_name", "").lower().endswith(".pdf"):
        raise Problem("Send a PDF within the configured size limit.")
    info = api("getFile", file_id=doc["file_id"])
    source = Path(info["file_path"]).resolve()
    if not source.is_relative_to(TELEGRAM.resolve()) or source.stat().st_size > limit:
        raise Problem("Check local Bot API mode, volume mount and file size.")
    temp = dest.with_suffix(".part")
    try:
        shutil.copyfile(source, temp)
        with pdf.open(temp, filetype="pdf") as d:
            if not d.is_pdf or d.needs_pass or not 1 <= len(d) <= 80:
                raise Problem("Use an unlocked newspaper PDF with 1–80 pages.")
            d[0].get_displaylist()
        if any(editor.digest(p) == editor.digest(temp) for p in dest.parent.glob("*.pdf") if p != dest):
            raise Problem("This paper was already uploaded under another code.")
        temp.replace(dest)
    except (pdf.FileDataError, pdf.EmptyFileError):
        raise Problem("The file is not a readable PDF.") from None
    finally:
        temp.unlink(missing_ok=True)


def status(home):
    return editor.read(home / "job.json", {"stage": "waiting"})["stage"]


def mark(home, stage):
    editor.save(home / "job.json", {"stage": stage})


def handle(m):
    owner = int(os.environ["OWNER_ID"])
    if m.get("chat", {}).get("type") != "private" or m["chat"].get("id") != owner or m.get("from", {}).get("id") != owner:
        return
    text = m.get("text", "").strip()
    selected = ROOT / "date.json"
    if text.startswith("/date "):
        day = text[6:].strip()
        try:
            if day != "today":
                day = dt.date.fromisoformat(day).isoformat()
        except ValueError:
            raise Problem("Use /date YYYY-MM-DD or /date today.") from None
        editor.save(selected, day)
    day = editor.read(selected, "today")
    if day == "today":
        day = day_for(m)
    home = ROOT / day
    inputs = home / "input"
    inputs.mkdir(parents=True, exist_ok=True)
    if text == "/pdf":
        if status(home) not in ("done", "delivery_failed", "ready"):
            raise Problem("No completed PDF for this date.")
        send(home)
        mark(home, "done")
        return
    if "document" not in m and text not in ("/status", "/retry") and not text.startswith("/date "):
        say(HELP)
        return
    with LOCK:
        stage = status(home)
        if "document" in m:
            doc = m["document"]
            code = paper(doc.get("file_name", ""), m.get("caption", ""))
            if stage not in BATCH:
                raise Problem("Edition locked. Check /status or use /pdf.")
            download(doc, inputs / (code + ".pdf"))
            mark(home, "waiting")
        missing = [c for c in CODES if not (inputs / (c + ".pdf")).exists()]
        if not missing and ("document" in m or text == "/retry") and stage in BATCH:
            mark(home, "queued")
        summary = day + " • " + status(home) + (" • missing " + ", ".join(missing) if missing else "")
    say(summary)


def work(home):
    try:
        mark(home, "processing")
        editor.produce(home)
        mark(home, "ready")
    except Exception as exc:
        mark(home, "failed")
        reason = str(exc) if isinstance(exc, editor.Review) else type(exc).__name__
        print(home.name, "failed", reason)
        say(home.name + " paused: " + reason + ". Check server setup or replace a wrong input, then /retry.")
        return
    try:
        send(home)
        mark(home, "done")
    except Exception:
        mark(home, "delivery_failed")
        print(home.name, "delivery_failed, use /pdf")


def worker():
    while True:
        try:
            for job in sorted(ROOT.glob("????-??-??/job.json")):
                if status(job.parent) in ("processing", "queued"):
                    work(job.parent)
        except Exception as exc:
            print("Worker", type(exc).__name__)
        time.sleep(2)


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    if int(os.environ["OWNER_ID"]) < 1:
        raise ValueError("Invalid owner")
    threading.Thread(target=worker, daemon=True).start()
    cursor = ROOT / "offset.json"
    while True:
        try:
            for update in api("getUpdates", offset=editor.read(cursor, 0), timeout=30,
                              allowed_updates=json.dumps(["message"])):
                try:
                    handle(update.get("message", {}))
                except Problem as exc:
                    say(str(exc))
                except Exception as exc:
                    print("Update", type(exc).__name__)
                    say("Could not process upload. Check /status and resend missing files.")
                editor.save(cursor, update["update_id"] + 1)
        except Exception as exc:
            print("Polling", type(exc).__name__)
            time.sleep(8)


if __name__ == "__main__":
    main()
