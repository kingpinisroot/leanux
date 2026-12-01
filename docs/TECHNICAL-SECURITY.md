# Leanux QuickCommand: technische Sicherheitsdetails

## Sicherheitsgrenze der Befehlsprüfung

Der Validator unterstützt die **manuelle Prüfung** vorgeschlagener Befehle; er ist keine Sandbox und garantiert weder Sicherheit noch vollständiges Verständnis von Bash. Vorschläge vor der Ausführung selbst prüfen. Insbesondere können Programme selbst Dateien ändern oder weitere Programme starten, etwa `cp /dev/null /tmp/example` oder `git`-Hooks. Auch Umgebungsvariablen, Aliase, Funktionen, PATH, Symlinks und Änderungen nach der Prüfung können die Wirkung verändern.

Die Prüfung akzeptiert einzelne Befehle und einfache Pipelines mit Ein-/Ausgabeumleitungen. Schreibumleitungen und `tee`-Dateien müssen statische absolute Pfade außerhalb der geschützten Verzeichnisse sein; `/dev/null` ist erlaubt. Einige bekannte gefährliche Befehle und Optionen werden gesperrt. Verkettungen, Substitutionen, Hintergrundausführung, Here-Documents, erkannte Interpreter und bestimmte Wrapper werden abgelehnt. Die Prüfung ist konservativ, aber kein vollständiger Shell-Parser: Nicht ausdrücklich geprüfte Syntax und Programme dürfen nicht als sicher verstanden werden; auch zitierte Zeichen können zu vorsichtiger Ablehnung führen.

## Installation: Fehler und Grenzen

Die Bash-Integration verwaltet einen markierten Block, eine Loader-Kopie und eine Verwaltungsdatei. Vor Änderungen wird ein privates Journal neben der Bash-Konfiguration angelegt und synchronisiert. Die nächste Installation oder Deinstallation setzt eine unterbrochene Änderung anhand des Journals zurück; bereits abgeschlossene Änderungen bleiben erhalten. Vor einem Rollback oder dem Entfernen eines COMMIT-Journals werden sämtliche Einträge, Fortschrittsmeldungen sowie Inhalte und Metadaten der Zielzustände geprüft. Bei Abweichungen bricht die Wiederherstellung ab und lässt das Journal zur manuellen Prüfung bestehen. Alte Journale des Formats 1 enthalten keine vollständigen Zielmetadaten und werden deshalb nicht automatisch verarbeitet. Das Journal enthält auch den ursprünglichen Inhalt der Bash-Konfiguration und muss daher privat bleiben.

Gleichzeitige Leanux-Verwaltungsaufrufe für dieselbe Bash-Konfiguration werden durch eine dauerhaft verbleibende `.leanux-lock`-Datei serialisiert. Bei jedem Öffnen werden die Verzeichniskomponenten anhand gehaltener Dateideskriptoren geprüft: Sie müssen dem aktuellen Benutzer oder root gehören und dürfen nicht für Gruppe oder andere schreibbar sein; vertrauenswürdige Sticky-Verzeichnisse wie `/tmp` sind ausgenommen. Bestehende verwaltete Dateien dürfen ebenfalls nicht für Gruppe oder andere schreibbar sein. Damit werden auch schreibberechtigende POSIX-ACLs über die effektiven Modusbits abgelehnt.

Die Sicherheitsgrenze vertraut root und allen Prozessen derselben Benutzerkennung. Ein fremder Prozess, der bereits vor der Rechteprüfung einen schreibenden Dateideskriptor erhalten hat, kann Dateiinhalte weiterhin parallel verändern. Linux bietet für `rename` und `unlink` keinen atomaren Vergleich mit einem zuvor geprüften Inode und Inhalt. Deshalb kann ein gleichberechtigter Prozess eine Datei zwischen letzter Prüfung und Änderung austauschen; auch das Austauschen einer Sperrdatei oder eines Verzeichnisses ist mit gleichen Rechten möglich. Die Sperre ist kooperativ und gilt nicht für unterschiedliche Bash-Konfigurationen mit demselben Loader. Diese Fälle dürfen nicht als geschützt gelten.

Der Wiederanlauf setzt voraus, dass das Journal und die zugehörigen Verzeichnisse verfügbar und unverändert bleiben. Bei I/O-Fehlern, nicht unterstützter Dateisystem-Synchronisation oder einem erneuten Fehler während der Wiederherstellung kann manuelle Hilfe notwendig sein; die ursprüngliche Fehlermeldung und ein etwaiger Rollback-Fehler werden ausgegeben. Vor einer manuellen Bereinigung Journal und betroffene Dateien sichern. Temporäre Dateien oder neu angelegte leere Verzeichnisse können nach abruptem Abbruch zurückbleiben. Die Implementierung benötigt Linux mit `/proc` und `renameat2` mit `RENAME_NOREPLACE`.

Beim Ersetzen werden Eigentümer, Modus, Gruppe und erweiterte Attribute einschließlich ACL-Daten geprüft; die Wiederherstellung speichert alte und erwartete neue Werte im Journal und bereitet zurückzusetzende Dateien vor der atomaren Veröffentlichung mit ihren ursprünglichen Metadaten vor. Eigentümer müssen dem aktuellen Benutzer gehören und Dateien dürfen keine weiteren Hardlinks haben. Dateisysteme und Berechtigungen können die vollständige Übernahme von Metadaten einschränken. Gleichzeitige Änderungen an Dateiinhalten oder Metadaten bleiben ein Restrisiko.

## Review und Reproduktion

- `printf x | tee -`: wird abgelehnt, weil `-` für `tee` ein relativer Dateiname ist. `tee -- /tmp/output.txt` bleibt zulässig.
- `printf x > /etc/example`: wird abgelehnt; `cp /dev/null /tmp/example` wird akzeptiert und kann dennoch schreiben. Die Freigabe ist keine Sicherheitsgarantie.
- `pytest -q tests/test_command.py tests/test_bashrc.py tests/test_bashrc_recovery.py` prüft unter anderem künstliche Fehler bei Installation, Aktualisierung und Deinstallation sowie deren Wiederherstellung. Weitere Tests beenden Kindprozesse nach eingehängten Synchronisierungs-, Metadaten-, Umbenennungs- und Löschoperationen und prüfen Wiederanlauf, Konflikte und die Sperre. Nicht jeder interne Bibliotheks- oder Kernelvorgang wird abgefangen; reale Stromausfälle werden nicht simuliert.

## Voraussetzungen und Konfiguration

Für die GUI werden PyGObject, GTK 4 und libadwaita benötigt. Unter Ubuntu können beispielsweise die Systempakete `python3-gi`, `gir1.2-gtk-4.0` und `gir1.2-adw-1` benötigt werden; die verwendete Python-Umgebung muss das Systemmodul `gi` sehen können. Die CLI benötigt diese GUI-Pakete nicht.

Provider-URLs müssen HTTPS verwenden; unverschlüsseltes HTTP ist nur für `localhost` und Loopback-IP-Adressen zulässig. Bisherige entfernte HTTP-Konfigurationen müssen auf HTTPS umgestellt werden.

Antworten, die als Befehl mit `?` enden, können mit `COMMAND:` gekennzeichnet werden, zum Beispiel `COMMAND: ls datei?`. Ohne Präfix bleibt die bisherige Einordnung als Rückfrage aus Kompatibilitätsgründen bestehen. Die Kennzeichnung ändert nichts daran, dass ein Befehl manuell geprüft werden muss.

Benchmark-Läufe werden in getrennten Verzeichnissen unter `benchmark-results/` abgelegt. Der API-Schlüssel wird über die Standardeingabe an `curl` übergeben, nicht als Prozessargument.
