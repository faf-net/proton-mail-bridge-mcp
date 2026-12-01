"""Anhangstest über den laufenden MCP: sucht in mehreren Ordnern die erste Mail mit
Anhang, holt Text und Anhangs-Text und prüft, dass die Scope-gebundenen Tools
(get_attachment, get_attachment_image) mit einem reinen proton.read-Token abgelehnt werden.

    MCP_URL, MCP_SMOKE_TOKEN wie bei smoke_mcp.py
    MCP_CHECK_MAILBOXES  Komma-Liste, Default "RECHNUNGEN,STEUER,FINANZEN,INBOX,Archive"
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

URL = os.getenv("MCP_URL", "http://proton-mcp:8080/mcp")
TOKEN = os.getenv("MCP_SMOKE_TOKEN", "")
MAILBOXES = [
    m.strip()
    for m in os.getenv("MCP_CHECK_MAILBOXES", "RECHNUNGEN,STEUER,FINANZEN,INBOX,Archive").split(",")
    if m.strip()
]


def un(r):
    if r.is_error:
        return {"_error": r.content[0].text if r.content else "?"}
    if r.content and getattr(r.content[0], "type", "") == "image":
        bild = r.content[0]
        return {"_bild": f"{bild.mime_type}, {len(bild.data) * 3 // 4 // 1024} kB"}
    sc = r.structured_content
    return sc.get("result", sc) if isinstance(sc, dict) else json.loads(r.content[0].text)


async def main() -> int:
    if not TOKEN:
        sys.exit("MCP_SMOKE_TOKEN fehlt.")
    ok = True
    http = httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {TOKEN}"}, timeout=httpx2.Timeout(30, read=300)
    )
    async with http, streamable_http_client(URL, http_client=http) as (r, w):  # noqa: SIM117
        async with ClientSession(r, w) as s:
            await s.initialize()
            hit = None
            for mb in MAILBOXES:
                rows = un(await s.call_tool("search_emails", {"mailbox": mb, "limit": 30}))
                if isinstance(rows, dict) and "_error" in rows:
                    print(f"{mb}: Fehler {rows['_error'][:100]}")
                    continue
                if isinstance(rows, dict):  # seit 06.10.2026: {treffer, anzahl, durchsucht, …}
                    rows = rows["treffer"]
                cand = [x for x in rows if x["attachment_count"]]
                print(f"{mb}: {len(rows)} Treffer, {len(cand)} mit Anhang")
                if cand and hit is None:
                    hit = (mb, cand[0]["uid"], cand[0]["subject"][:40])
            if not hit:
                print("Keine Mail mit Anhang gefunden — Sync läuft vermutlich noch.")
                return 2
            mb, uid, subj = hit
            print(f"Test-Mail: {mb} UID {uid} {subj!r}")
            e = un(await s.call_tool("get_email", {"uid": uid, "mailbox": mb}))
            print(
                f"get_email: quelle={e['text_source']} text={len(e['text_body'])} Zeichen "
                f"gekürzt={e['truncated']} Anhänge={[(a['filename'][:30], a['size']) for a in e['attachments']][:3]}"
            )
            t = un(await s.call_tool("get_attachment_text", {"uid": uid, "mailbox": mb}))
            if "_error" in t:
                print("get_attachment_text: FEHLER", t["_error"][:120])
                ok = False
            else:
                print(
                    f"get_attachment_text: {t['filename'][:30]} method={t['method']} "
                    f"{len(t['text'])} Zeichen, Anfang: {t['text'][:80]!r}"
                )
            for tool in ("get_attachment", "get_attachment_image"):
                res = un(await s.call_tool(tool, {"uid": uid, "mailbox": mb}))
                err = res.get("_error", "") if isinstance(res, dict) else ""
                if "Scope" in err or "scope" in err:
                    print(f"{tool}: abgelehnt (Scope) ✓")
                elif "zu groß für eine Antwort" in err:
                    print(f"{tool}: zu groß für base64, Hinweis auf anhang_ablegen ✓")
                elif err:
                    print(f"{tool}: unerwarteter Fehler: {err[:120]}")
                    ok = False
                else:
                    was = res.get("_bild") or f"{res.get('size', 0) // 1024} kB als base64"
                    print(f"{tool}: LIEFERT ({was}) — Token hat proton.attachments")
    print("\nAnhangstest OK ✓" if ok else "\nAnhangstest: FEHLER ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
