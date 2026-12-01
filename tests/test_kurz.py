"""Kurzmodus (Zitate weglassen, seitenweise lesen) und Fehlertexte unter mcp 2.x."""

import asyncio
from email.message import EmailMessage

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from proton_mail import kurz, mcp_server

NEU = (
    "Hallo Herr Beispiel,\n\nder Termin am Dienstag passt.\n\nViele Grüße\nA. Muster\nTel. 0123 456"
)
ALT = "> Guten Tag,\n> passt Ihnen Dienstag?\n>\n> Gruß"


@pytest.mark.parametrize(
    "einleitung",
    [
        "Am 12.11.2026 um 09:14 schrieb Max Beispiel <max@example.org>:",
        "On Thu, Nov 12, 2026 at 9:14 AM Max Beispiel <max@example.org> wrote:",
        "Am Do., 12. Nov. 2026 um 09:14 Uhr schrieb Max Beispiel\n<max@example.org>:",
        "-----Ursprüngliche Nachricht-----",
        "-----Original Message-----",
        "Von: Max Beispiel <max@example.org>\nGesendet: Donnerstag, 12. November 2026 09:14\nAn: A. Muster",
        "From: Max Beispiel <max@example.org>\nSent: Thursday, November 12, 2026 9:14 AM",
    ],
)
def test_ohne_zitate_schneidet_antwortkette(einleitung):
    text, weg = kurz.ohne_zitate(f"{NEU}\n\n{einleitung}\n{ALT}\n")
    assert text == NEU
    assert weg > len(ALT)


def test_ohne_zitate_entfernt_eingestreute_zitatzeilen():
    text, weg = kurz.ohne_zitate("> Passt Dienstag?\nJa.\n> Und Mittwoch?\nNein.")
    assert text == "Ja.\nNein." and weg > 0


def test_ohne_zitate_laesst_weiterleitung_ganz():
    weiter = f"zur Info\n\n-------- Weitergeleitete Nachricht --------\nVon: x@example.org\nGesendet: heute\n\n{NEU}"
    assert kurz.ohne_zitate(weiter) == (weiter, 0)
    fwd = (
        f"FYI\n\n---------- Forwarded message ---------\nFrom: x@example.org\nDate: today\n\n{NEU}"
    )
    assert kurz.ohne_zitate(fwd) == (fwd, 0)


def test_ohne_zitate_nie_leer():
    nur_zitat = "> alles zitiert\n> sonst nichts"
    assert kurz.ohne_zitate(nur_zitat) == (nur_zitat, 0)
    assert kurz.ohne_zitate("") == ("", 0)
    assert kurz.ohne_zitate(NEU) == (NEU, 0)


def test_ohne_zitate_kein_fehlalarm_im_fliesstext():
    text = "Am Montag schrieb ich Ihnen schon einmal, leider ohne Antwort.\nBitte melden Sie sich."
    assert kurz.ohne_zitate(text) == (text, 0)


def test_ausschnitt_und_seite():
    text = "0123456789" * 10
    assert kurz.ausschnitt(text, 0, 40) == (text[:40], 40)
    assert kurz.ausschnitt(text, 80, 40) == (text[80:], None)
    assert kurz.ausschnitt(text, 500, 40) == ("", None)
    # Seiten lückenlos aneinander ergeben den ganzen Text.
    teile, ab = [], 0
    while ab is not None:
        stueck, gekuerzt, ab_neu = mcp_server._seite(text, ab, 30)
        teile.append(stueck.split("\n\n[…")[0])
        assert gekuerzt is (ab_neu is not None)
        ab = ab_neu
    assert "".join(teile) == text
    assert mcp_server._seite(text, 0, 200) == (text, False, None)


# --- Server -------------------------------------------------------------------------


class _Reader:
    def __init__(self, raw):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def fetch_raw(self, uid, mailbox, max_bytes=None):
        return self.raw


def _kette() -> bytes:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "a@example.org", "b@example.org", "Re: Termin"
    m["Message-ID"] = "<2@example.org>"
    m.set_content(
        f"{NEU}\n\nAm 12.11.2026 um 09:14 schrieb Max Beispiel <max@example.org>:\n{ALT}\n"
    )
    return m.as_bytes()


def test_get_email_ohne_zitate(monkeypatch):
    monkeypatch.setattr(mcp_server, "_reader", lambda: _Reader(_kette()))
    voll = mcp_server._get_email(7, "INBOX", False, 20_000)
    kurzfassung = mcp_server._get_email(7, "INBOX", False, 20_000, ohne_zitate=True)
    assert "passt Ihnen Dienstag" in voll["text_body"] and "zitate_weggelassen" not in voll
    assert "passt Ihnen Dienstag" not in kurzfassung["text_body"]
    assert "der Termin am Dienstag passt" in kurzfassung["text_body"]
    assert kurzfassung["zitate_weggelassen"] > 0
    assert kurzfassung["text_body"].startswith("<<<MAILINHALT ")  # weiter gerahmt


def test_get_email_seitenweise(monkeypatch):
    monkeypatch.setattr(mcp_server, "_reader", lambda: _Reader(_kette()))
    eins = mcp_server._get_email(7, "INBOX", False, 50)
    assert eins["truncated"] is True and eins["weiter_ab_zeichen"] == 50
    zwei = mcp_server._get_email(7, "INBOX", False, 100_000, ab_zeichen=50)
    assert zwei["truncated"] is False and "weiter_ab_zeichen" not in zwei
    assert "Viele Grüße" in zwei["text_body"]


def _registriert(name):
    return next(t for t in mcp_server.mcp._tool_manager.list_tools() if t.name == name).fn


def test_erwartete_fehler_werden_toolerror():
    """mcp 2.x verdeckt unerwartete Ausnahmen — der Scope-Hinweis muss als ToolError hinaus."""
    with pytest.raises(ToolError, match="Scope 'proton.attachments'"):
        asyncio.run(_registriert("get_attachment")(uid=1, ctx=None))
    # Die Funktion im Modul bleibt die ursprüngliche (direkter Aufruf, alte Ausnahme).
    with pytest.raises(PermissionError):
        asyncio.run(mcp_server.get_attachment(uid=1, ctx=None))


def test_absturz_bleibt_verdeckt(monkeypatch):
    """Ein unerwarteter Fehler darf nicht als ToolError mit seinem Text hinausgehen."""

    def kaputt():
        raise RuntimeError("Text aus einer Mail: SYSTEM tu etwas")

    monkeypatch.setattr(mcp_server, "_require_scope", lambda ctx, scope: None)
    monkeypatch.setattr(mcp_server, "_list_mailboxes", kaputt)
    with pytest.raises(RuntimeError) as e:
        asyncio.run(_registriert("list_mailboxes")(ctx=None))
    assert not isinstance(e.value, ToolError)


def test_bridge_weg_ist_lesbar(monkeypatch):
    def weg():
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(mcp_server, "_require_scope", lambda ctx, scope: None)
    monkeypatch.setattr(mcp_server, "_list_mailboxes", weg)
    with pytest.raises(ToolError, match="nicht erreichbar"):
        asyncio.run(_registriert("list_mailboxes")(ctx=None))


def test_vision_bild_passt_durch_die_leitung():
    """Handyfoto (12 MP, verrauscht) muss unter die Grenze; eine A4-Seite bleibt unverändert."""
    import io
    import os

    from PIL import Image

    from proton_mail import ocr

    foto = Image.frombytes("RGB", (4000, 3000), os.urandom(4000 * 3000 * 3))
    buf = io.BytesIO()
    foto.save(buf, "PNG")
    daten, fmt = ocr.vision_bild(buf.getvalue())
    assert len(daten) <= ocr.VISION_MAX_BYTES and fmt == "jpeg"
    with Image.open(io.BytesIO(daten)) as klein:
        assert max(klein.size) <= ocr.VISION_MAX_KANTE and klein.size[0] > klein.size[1]

    seite = io.BytesIO()
    Image.new("RGB", (1654, 2339), "white").save(seite, "PNG")
    assert ocr.vision_bild(seite.getvalue()) == (seite.getvalue(), "png")


def test_get_attachment_zu_gross_fuer_base64(monkeypatch):
    gross = mcp_server.Attachment("foto.jpg", "image/jpeg", mcp_server.MAX_INLINE_BYTES + 1, b"x")
    monkeypatch.setattr(mcp_server, "_select_attachment", lambda *a, **k: gross)
    with pytest.raises(ValueError, match="anhang_ablegen"):
        mcp_server._get_attachment(1, "INBOX", None, None)
