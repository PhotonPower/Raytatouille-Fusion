# Benutzerhandbuch (LaTeX)

`handbuch.pdf` ist das Benutzerhandbuch von Raytatouille Fusion (deutsch), `handbuch.tex` seine
Quelle mit den Kapiteln in `kapitel/` und den Anhängen in `anhang/`; gemeinsame Pakete und Makros
stehen in `preamble.tex`.

Übersetzen (TeX Live 2024 oder neuer, LuaLaTeX):

```sh
cd docs/manual
make            # latexmk -lualatex, Ergebnis: handbuch.pdf
```

Bilder kommen aus `docs/images/` und `docs/manual/bilder/`.

Versionsnummer: `\version` in `preamble.tex` (Titelseite, Einleitung) folgt der Programmversion
(Haupt- und Nebenversion, z. B. `1.5` für 1.5.x) und wird bei jedem Release zusammen mit
`CMakeLists.txt` hochgezählt; danach die PDF neu bauen.
