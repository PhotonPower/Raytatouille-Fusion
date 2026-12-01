# Benutzerhandbuch (LaTeX)

`handbuch.pdf` ist das Benutzerhandbuch von Raytatouille Fusion (deutsch), `handbuch.tex` seine
Quelle mit den Kapiteln in `kapitel/` und den Anhängen in `anhang/`; gemeinsame Pakete und Makros
stehen in `preamble.tex`.

Übersetzen (TeX Live 2024 oder neuer, LuaLaTeX):

```sh
cd docs/manual
make            # latexmk -lualatex, Ergebnis: handbuch.pdf
```

Englische Ausgabe: `en/manual.pdf`, Quelle `en/manual.tex` mit den Kapiteln in `en/kapitel/`
und `en/anhang/` – dieselben Dateinamen und Labels wie die deutschen, damit sich beide Ausgaben
Datei für Datei abgleichen lassen. Sie nutzt dieselbe `preamble.tex` (Schalter `\englishmanual`:
Babel, Einheiten, Kastentitel, Bildpfade). Übersetzen: `cd en && make`. Ändert sich ein deutsches
Kapitel, wird die englische Datei gleichen Namens mitgezogen.

Bilder kommen aus `docs/images/` und `docs/manual/bilder/`.

Versionsnummer: `\version` in `preamble.tex` (Titelseite, Einleitung) folgt der Programmversion
(Haupt- und Nebenversion, z. B. `1.5` für 1.5.x) und wird bei jedem Release zusammen mit
`CMakeLists.txt` hochgezählt; danach die PDF neu bauen.
