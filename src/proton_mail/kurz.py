"""Kurzmodus: aus einem Mailtext nur das Neue behalten (für Modelle mit knappem Kontext).

In einer Antwortkette trägt jede Mail alle Vorgänger als Zitat mit. Wer die Unterhaltung über
get_thread ohnehin Mail für Mail bekommt, liest denselben Text sonst mehrfach. ``ohne_zitate``
schneidet zwei Dinge weg:

1. alles ab der ersten Zitat-Einleitung („Am … schrieb …:“, „On … wrote:“, „-----Ursprüngliche
   Nachricht-----“, Outlook-Kopf „Von: … Gesendet: …“),
2. übrig gebliebene Zitatzeilen, die mit „>“ beginnen.

Bewusst vorsichtig: Weiterleitungen bleiben ganz (dort IST das Zitat der Inhalt), und wenn nach
dem Schneiden nichts Lesbares übrig wäre, kommt der Text unverändert zurück. Signaturen bleiben
stehen — dort stehen oft Telefonnummern und Ansprechpartner, nach denen gefragt wird.

Kein Sicherheitsmerkmal: der Rest ist weiter fremder Text und wird vom Aufrufer gerahmt.
"""

from __future__ import annotations

import re

# Einleitungen einer zitierten Vorgängermail. Jede steht am Zeilenanfang.
_EINLEITUNGEN = (
    # Apple Mail, Thunderbird, Gmail, Proton — deutsch und englisch; darf über zwei Zeilen laufen.
    (
        r"^(?:Am|On)\b[^\n]{5,200}(?:\n[^\n]{0,200})?\b(?:schrieb|wrote)\b[^\n]{0,200}"
        r"(?:\n[^\n]{0,200})?:\s*$"
    ),
    r"^[^\n]{0,120}\b(?:schrieb am|wrote on)\b[^\n]{0,200}:\s*$",
    r"^-{2,}\s*(?:Ursprüngliche Nachricht|Original Message|Originalnachricht)\s*-{2,}\s*$",
    # Outlook-Kopf: Von/From, in den nächsten Zeilen Gesendet/Sent.
    r"^(?:Von|From):[^\n]{1,300}\n(?:[^\n]{0,300}\n){0,3}?(?:Gesendet|Sent|Datum|Date):",
    r"^_{10,}\s*$",
)
_EINLEITUNG_RE = re.compile("|".join(f"(?:{m})" for m in _EINLEITUNGEN), re.MULTILINE)
_WEITERLEITUNG_RE = re.compile(
    r"^-{2,}\s*(?:Weitergeleitete Nachricht|Forwarded message|Weitergeleitete E-Mail)\b"
    r"|^(?:Anfang der weitergeleiteten|Begin forwarded message)",
    re.MULTILINE | re.IGNORECASE,
)
_ZITATZEILE_RE = re.compile(r"^[ \t]*>.*(?:\n|$)", re.MULTILINE)
_LEERZEILEN_RE = re.compile(r"\n{3,}")


def ohne_zitate(text: str) -> tuple[str, int]:
    """Zitierte Vorgängermails entfernen. Liefert (Text, Anzahl weggelassener Zeichen)."""
    if not text:
        return text or "", 0
    if _WEITERLEITUNG_RE.search(text):
        return text, 0
    neu = text
    m = _EINLEITUNG_RE.search(neu)
    if m:
        neu = neu[: m.start()]
    neu = _ZITATZEILE_RE.sub("", neu)
    neu = _LEERZEILEN_RE.sub("\n\n", neu).strip()
    if not neu or neu == text.strip():
        return text, 0
    return neu, len(text) - len(neu)


def ausschnitt(text: str, ab: int, laenge: int) -> tuple[str, int | None]:
    """Seitenweise lesen: ``laenge`` Zeichen ab Position ``ab``.

    Liefert (Ausschnitt, weiter_ab) — ``weiter_ab`` ist die Position für den nächsten Aufruf
    oder None, wenn der Text damit zu Ende ist.
    """
    ab = max(0, ab)
    stueck = text[ab : ab + laenge]
    ende = ab + len(stueck)
    return stueck, (ende if ende < len(text) else None)
