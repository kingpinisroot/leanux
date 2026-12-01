# leanux.bash – Bash-Readline-Integration für Leanux QuickCommand
#
# Bindet einen Hotkey (Standard: Ctrl-G), der den aktuellen Zeileninhalt an
# 'leanux-cli' übergibt und den generierten Befehl in die Eingabezeile schreibt.
# Der generierte Befehl wird NIE automatisch ausgeführt: Er erscheint editierbar
# in der Eingabezeile und wird erst durch explizites Enter des Nutzers gestartet.
#
# Installation (siehe README.md):
#   source /pfad/zu/leanux.bash        # direkt, oder via ~/.bashrc-Block
#
# Optionale Konfiguration VOR dem Sourcing bzw. zur Laufzeit:
#   LEANUX_HOTKEY  – Readline-Sequenz des Hotkeys (Standard: '\C-g')
#   LEANUX_CLI     – einzelner CLI-Pfad/Command (keine zusätzlichen Argumente) (Standard: 'leanux-cli')
#
# Laufzeit-Funktionen:
#   leanux-bind [SEQUENZ]   – Hotkey binden (emacs-standard, vi-insert, vi-command)
#   leanux-unbind [SEQUENZ] – Hotkey-Bindung entfernen
#   leanux-rebind SEQUENZ   – alten Hotkey entfernen, neuen binden
#
# Deinstallation:
#   leanux-unbind                       # Binding im laufenden Terminal entfernen
#   leanux-cli --uninstall-bashrc       # ~/.bashrc-Block + Kopie entfernen
#   oder den markierten Block in ~/.bashrc manuell löschen.

# Doppeltes Sourcing verhindern: keine doppelten Bindings, keine Nebeneffekte.
if [[ -n "${__LEANUX_BASH_LOADED:-}" ]]; then
    return 0 2>/dev/null || true
fi
__LEANUX_BASH_LOADED=1

if ((BASH_VERSINFO[0] < 4)); then
    printf '[leanux] Bash >= 4.0 erforderlich (READLINE_LINE nicht verfügbar). Integration deaktiviert.\n' >&2
    return 1 2>/dev/null || true
fi

# Konfiguration mit Defaults; Lesen zur Laufzeit im Invoke (runtime-konfigurierbar).
if [[ -z "${LEANUX_HOTKEY:-}" ]]; then
    LEANUX_HOTKEY='\C-g'
fi
if [[ -z "${LEANUX_CLI:-}" ]]; then
    LEANUX_CLI='leanux-cli'
fi

# __leanux_invoke: bind -x-Handler.
#
# Stream-Trennung ohne Temporärdateien:
#   - stdout des CLI → Kommandosubstitution → Variable $out
#   - stderr des CLI → unverändert an das Terminal (direkte Sichtbarkeit)
#   - Exit-Code      → $? der Kommandosubstitution
#
# Die Eingabezeile bleibt in allen Fehlerfällen unverändert
# (rc != 0, leere/mehrzeilige Ausgabe); nur rc == 0 mit einzeiligem
# nicht-leerem Ergebnis ersetzt READLINE_LINE.
__leanux_invoke() {
    local initial="$READLINE_LINE"
    local out rc

    # Leere oder rein aus Whitespace bestehende Eingabe: nichts tun.
    if [[ -z "${initial//[[:space:]]/}" ]]; then
        return 0
    fi

    # LEANUX_CLI ist genau ein ausführbarer Pfad/Command. Nicht mit read -a
    # splitten: dadurch gingen Pfade mit Leerzeichen kaputt.
    if out=$("$LEANUX_CLI" -- "$initial"); then
        rc=0
    else
        rc=$?
    fi

    if [[ $rc -eq 127 ]]; then
        printf '[leanux] Konfigurierter CLI-Pfad nicht gefunden: %s (LEANUX_CLI anpassen)\n' "$LEANUX_CLI" >&2
        return 0
    fi

    if [[ $rc -ne 0 ]]; then
        # Meldung des CLI (Rückfrage/Ablehnung/Fehler) ist bereits auf stderr
        # sichtbar. Eingabe des Nutzers bewusst unverändert lassen.
        return 0
    fi

    if [[ -z "$out" ]]; then
        printf '[leanux] CLI lieferte bei Erfolg keine Ausgabe – Eingabe beibehalten.\n' >&2
        return 0
    fi

    if [[ "$out" == *$'\n'* ]]; then
        printf '[leanux] CLI lieferte mehrere Zeilen – Eingabe beibehalten.\n' >&2
        return 0
    fi

    # Erfolg: generierten Befehl einfügen, Cursor ans Zeilenende.
    READLINE_LINE="$out"
    READLINE_POINT=${#READLINE_LINE}
    return 0
}

# leanux-bind [SEQUENZ]: bindet den Hotkey in den Eingabe-Keymaps.
# emacs-standard deckt den Default-Modus ab, vi-insert/vi-command Benutzer
# mit 'set -o vi'. Ohne Argument wird $LEANUX_HOTKEY verwendet.
leanux-bind() {
    local seq="${1:-$LEANUX_HOTKEY}"
    bind -m emacs-standard -x "\"$seq\":__leanux_invoke" || return 1
    bind -m vi-insert -x "\"$seq\":__leanux_invoke" || return 1
    bind -m vi-command -x "\"$seq\":__leanux_invoke" || return 1
    return 0
}

# leanux-unbind [SEQUENZ]: entfernt die Bindung(n) tolerant aus allen Keymaps.
leanux-unbind() {
    local seq="${1:-$LEANUX_HOTKEY}"
    bind -r "$seq" 2>/dev/null
    bind -m emacs-standard -r "$seq" 2>/dev/null
    bind -m vi-insert -r "$seq" 2>/dev/null
    bind -m vi-command -r "$seq" 2>/dev/null
    return 0
}

# leanux-rebind SEQUENZ: alten Hotkey entfernen, neuen setzen und binden.
leanux-rebind() {
    if [[ -z "${1:-}" ]]; then
        printf 'Verwendung: leanux-rebind <Readline-Sequenz, z. B. \\C-t>\n' >&2
        return 1
    fi
    leanux-unbind "$LEANUX_HOTKEY"
    LEANUX_HOTKEY="$1"
    leanux-bind "$LEANUX_HOTKEY"
}

# Automatische Initialbindung beim Sourcing. In nicht-interaktiven Kontexten
# (z. B. Tests ohne Readline) schlägt bind fehl – dann still fortfahren.
leanux-bind "$LEANUX_HOTKEY" 2>/dev/null || true
