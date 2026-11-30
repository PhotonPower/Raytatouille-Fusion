# Confocal microscopy plugin

A point-scanning confocal microscope with a z-scan in Raytatouille Fusion's node workflow, built on
the objective's Raytatouille system – e.g. the Zeiss Plan-Apochromat 100×/0.95 of DE 103 16 415 A1
(`de10316415_objektiv.rtt.json`: pinhole in the intermediate image, ideal tube lens 164.5 mm,
sample in the object plane). Plugin id `confocal`; needs `numpy`, `scipy`, `raytatouille` and
RTT-Fusion with height maps.

## Models (`cf_optics`)

Both describe an ideal point pinhole in the scalar Debye approximation: rays start at the pinhole in
equal areas of the entrance pupil (equal power), and the amplitude that returns is the coherent sum
of the returning rays, each weighted with the square root of its transmission.

- **Pupil model** (`model` `local`): one forward trace gives direction, transmission and wavefront
  of every pupil cell; a plane mirror at defocus δ with slope g sends ray i back through the cell
  whose forward direction is the reflection's reverse. The table R(δ, g) is computed once, a
  topography is imaged from each pixel's height and slope – a field in seconds, lateral resolution
  and curvature left out. It assumes the way back sees the wavefront of the way there: a
  well-corrected objective (wavefront below λ/14 – the objective block warns above).
- **Ray model** (`rays`): the sample with its topography (a grid sag, moved under the focus for each
  scan point) is a mirror of the system, every ray is traced there and back to the pinhole –
  slopes, curvature, edges within the focal spot. About 0.07 s per scan point and z position with
  121 rays per pupil diameter (converged within a few nm at NA 0.95). Needs elements whose optical
  path is the same both ways (an ideal lens is exact only in its design direction).

## Blocks and action

| Type | In → out | |
|---|---|---|
| `confocal.objective` | – → objective | the system file, glass catalogues (default: the `.agf` next to it), wavelength, pupil grid; logs NA, axial FWHM and wavefront |
| `confocal.scan` | objective, topography (optional) → scan (`MetaResult` of signal images over z), topography (`height_map`) | model `local` (the field) or `rays` (a line); topography from the input or plane / tilt / bump_and_groove (as the white-light example) / step / grid (a grid sag) / file; z step FWHM/8 and margin 3 FWHM by default |
| `confocal.height_map` | scan → height (`height_map`), peak (image) | `parabola` (through the peak and its neighbours, log), `centroid` (I − threshold·peak over the main lobe), `peak`, `sinc2` (fit of the ideal response); pixels with a weak peak or a peak at an end of the scan get NaN |

*Set up confocal scan* adds the objective of the panel, an area scan (pupil model) and a line scan
(rays) of the workflow's sample (the first mirror with a grid sag, else bump and groove), their
height maps, the comparison (`kli.compare`) and displays.

## Checked

`tests/python/test_confocal.py` (ctest `confocal_plugin`): the pupil model of an ideal-lens
objective (NA 0.6) against the Debye integral (1 % of the peak, FWHM 2 %); the double pass of a
glass objective (NA 0.06) against the pupil model – peak 3 %, focus offset below 8 % of the FWHM,
main lobe within 10 % (a lens without the sine condition makes the double pass slightly skew);
tilted planes (loss and slope 1 %); the four evaluations on shifted responses (parabola 3 nm,
centroid 1 nm, sinc² 2 nm); blocks through the engine's remote evaluator; the set-up action.

On the Linnik's sample with the Zeiss objective (NA 0.9504, FWHM 377 nm, wavefront 0.017 λ): the
pupil model gives the topography to 0.49 nm rms (parabola) in 3 s; the rays along a line (61
points, 149 s) show the bump 6 nm lower and the groove 9 nm shallower – the curvature (radius about
14 µm) that the local model does not see.

## Not yet

A finite pinhole, polarisation, the lateral resolution in the pupil model, noise and uncertainty
(as `kli.uncertainty`), chromatic confocal sensors.
