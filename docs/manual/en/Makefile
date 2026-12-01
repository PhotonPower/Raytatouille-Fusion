# User manual (English): make  ->  manual.pdf  (LuaLaTeX, latexmk)
manual.pdf: manual.tex ../preamble.tex kapitel/*.tex anhang/*.tex
	latexmk -lualatex -interaction=nonstopmode -halt-on-error manual.tex
	cp build/manual.pdf manual.pdf

clean:
	latexmk -C -outdir=build manual.tex
	rm -rf build

.PHONY: clean
