"""Messung: liest ein lokales Modell mit Bildeingang Belege besser als Tesseract?

Ohne dass jemand die Belege ansieht: genommen werden PDF-Anhänge MIT Textebene. Der
eingebettete Text der ersten Seite ist die Wahrheit; die Seite wird so gerendert, wie
get_attachment_image sie liefert, und einmal von Tesseract und einmal vom Modell gelesen.
Zusätzlich eine „Scan“-Fassung (leicht gedreht, unscharf, grau, JPEG), weil saubere Renderings
für OCR der leichteste Fall sind.

Gemessen wird je Beleg der Anteil der wahren Wörter, die in der Ausgabe vorkommen
(Wort-Trefferquote, als Mehrfachmenge), dasselbe nur für Zahlen (Beträge, Daten, Nummern),
umgekehrt der Anteil der gelesenen Zahlen, die es im Beleg wirklich gibt („Zahlen echt“ — fällt,
wenn etwas erfunden oder verlesen wird), und die Zeit. Ausgegeben werden NUR Zahlen — kein Text, kein Dateiname, kein Absender.

Läuft im Container des MCP-Images, mit Zugang zur Bridge (IMAP) und zum Modell:

    VISION_URL      OpenAI-kompatibler Endpunkt, z. B. http://<host>:8090/v1
    VISION_MODEL    Modellname
    VISION_BELEGE   Anzahl Belege (Standard 10)
    VISION_ORDNER   Komma-Liste der Ordner (Standard INBOX,Archive)
    dazu die IMAP-Variablen des Dienstes (BRIDGE_USER, BRIDGE_PASSWORD, IMAP_HOST …)
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import statistics
import sys
import time
import urllib.request
from collections import Counter

import pymupdf
from PIL import Image, ImageFilter

from proton_mail import ocr
from proton_mail.config import ImapConfig
from proton_mail.imap_client import ProtonMailReader
from proton_mail.message import parse_email

URL = os.environ["VISION_URL"].rstrip("/")
MODELL = os.environ["VISION_MODEL"]
ANZAHL = int(os.getenv("VISION_BELEGE", "10"))
ORDNER = [o.strip() for o in os.getenv("VISION_ORDNER", "INBOX,Archive").split(",") if o.strip()]
MAX_BYTES = 10 * 1024 * 1024
PROMPT = (
    "Gib den gesamten Text dieses Dokuments wörtlich wieder, Zeile für Zeile, "
    "mit allen Zahlen und Beträgen. Keine Erklärung, keine Zusammenfassung."
)
_WORT_RE = re.compile(r"[0-9A-Za-zÄÖÜäöüß]+(?:[.,][0-9]+)*")


def woerter(text: str) -> Counter:
    return Counter(w.lower() for w in _WORT_RE.findall(text or "") if len(w) > 1)


def zahlen(c: Counter) -> Counter:
    return Counter({w: n for w, n in c.items() if any(ch.isdigit() for ch in w)})


def quote(wahr: Counter, gelesen: Counter) -> float | None:
    gesamt = sum(wahr.values())
    if not gesamt:
        return None
    return sum(min(n, gelesen.get(w, 0)) for w, n in wahr.items()) / gesamt


def scan_fassung(png: bytes) -> bytes:
    """Aus dem sauberen Rendering etwas machen, das einem Scan ähnelt."""
    with Image.open(io.BytesIO(png)) as src:
        bild = src.convert("L")
    bild = bild.rotate(1.5, expand=True, fillcolor=255, resample=Image.BICUBIC)
    bild = bild.filter(ImageFilter.GaussianBlur(1.0))
    jpg = io.BytesIO()
    bild.save(jpg, "JPEG", quality=45)
    with Image.open(io.BytesIO(jpg.getvalue())) as wieder:
        aus = io.BytesIO()
        wieder.convert("RGB").save(aus, "PNG")
    return aus.getvalue()


def modell_liest(png: bytes) -> tuple[str, float]:
    koerper = {
        "model": MODELL,
        "temperature": 0,
        "max_tokens": 4000,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/png;base64," + base64.b64encode(png).decode()
                        },
                    },
                ],
            }
        ],
    }
    req = urllib.request.Request(
        URL + "/chat/completions",
        data=json.dumps(koerper).encode(),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=900) as r:
        antwort = json.loads(r.read())
    return antwort["choices"][0]["message"].get("content") or "", time.monotonic() - t0


def belege_sammeln() -> list[tuple[str, bytes]]:
    """(wahrer Text, PNG der ersten Seite) für PDF-Anhänge mit Textebene, neueste zuerst."""
    gefunden: list[tuple[str, bytes]] = []
    with ProtonMailReader(ImapConfig.from_env()) as reader:
        for ordner in ORDNER:
            try:
                uids = reader.search(ordner, limit=400)
            except Exception:  # noqa: BLE001, S112 — Ordner gibt es nicht
                continue
            infos = reader.fetch_summaries(uids, ordner)
            for uid in uids:
                if len(gefunden) >= ANZAHL:
                    return gefunden
                info = infos.get(uid)
                if not info or not info.has_attachment:
                    continue
                try:
                    mail = parse_email(uid, reader.fetch_raw(uid, ordner, 50 * 1024 * 1024))
                except Exception:  # noqa: BLE001, S112 — zu groß o. ä.: nächste Mail
                    continue
                for a in mail.attachments:
                    if a.size > MAX_BYTES or not ocr._is_pdf(a.content_type, a.filename):
                        continue
                    try:
                        with pymupdf.open(stream=a.content, filetype="pdf") as doc:
                            if doc.needs_pass or doc.page_count < 1:
                                continue
                            wahr = doc[0].get_text()
                    except Exception:  # noqa: BLE001, S112 — kaputtes PDF
                        continue
                    if sum(woerter(wahr).values()) < 60:
                        continue  # Scan oder fast leere Seite: keine brauchbare Wahrheit
                    png = ocr.render_png(a.content, a.content_type, a.filename)
                    if png:
                        gefunden.append((wahr, png))
                        break  # je Mail ein Beleg
    return gefunden


def main() -> int:
    belege = belege_sammeln()
    print(f"Belege mit Textebene: {len(belege)} (Ordner {', '.join(ORDNER)})")
    if not belege:
        return 2
    spalten = ("tess", "modell")
    werte: dict[str, list[float]] = {}
    print(
        "Nr  Wörter | sauber: Tess W/Z  Modell W/Z   s Tess  s Modell | Scan: Tess W/Z  Modell W/Z"
    )
    for nr, (wahr_text, png) in enumerate(belege, 1):
        wahr = woerter(wahr_text)
        zeile = [f"{nr:2d}  {sum(wahr.values()):6d} |"]
        for fassung, bild in (("sauber", png), ("scan", scan_fassung(png))):
            for wer in spalten:
                t0 = time.monotonic()
                try:
                    if wer == "tess":
                        text, dauer = ocr._ocr(bild), 0.0
                        dauer = time.monotonic() - t0
                    else:
                        text, dauer = modell_liest(bild)
                except Exception as exc:  # noqa: BLE001
                    print(f"    {fassung}/{wer}: Fehler {type(exc).__name__}", file=sys.stderr)
                    text, dauer = "", time.monotonic() - t0
                gelesen = woerter(text)
                w = quote(wahr, gelesen) or 0.0
                z = quote(zahlen(wahr), gelesen)
                werte.setdefault(f"{fassung}/{wer}/w", []).append(w)
                if z is not None:
                    werte.setdefault(f"{fassung}/{wer}/z", []).append(z)
                # Gegenprobe gegen Erfundenes: Anteil der gelesenen Zahlen, die es wirklich gibt.
                e = quote(zahlen(gelesen), wahr)
                if e is not None:
                    werte.setdefault(f"{fassung}/{wer}/e", []).append(e)
                werte.setdefault(f"{fassung}/{wer}/s", []).append(dauer)
                zeile.append(f"{w * 100:5.1f}/{(z or 0) * 100:5.1f}")
            if fassung == "sauber":
                zeile.append(
                    f"{werte['sauber/tess/s'][-1]:6.1f} {werte['sauber/modell/s'][-1]:8.1f} |"
                )
        print(" ".join(zeile), flush=True)
    print("\nMittel (Median) über alle Belege, Trefferquote in Prozent:")
    for fassung in ("sauber", "scan"):
        for wer in spalten:
            w, z, s, e = (werte.get(f"{fassung}/{wer}/{k}", [0.0]) for k in "wzse")
            print(
                f"  {fassung:6} {wer:6}  Wörter {statistics.mean(w) * 100:5.1f} "
                f"({statistics.median(w) * 100:5.1f})   Zahlen {statistics.mean(z) * 100:5.1f} "
                f"({statistics.median(z) * 100:5.1f})   Zahlen echt {statistics.mean(e) * 100:5.1f}"
                f"   Zeit {statistics.mean(s):6.1f} s"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
