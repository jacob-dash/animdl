Subtitle rendering: libass-wasm 4.1.0 (SubtitlesOctopus)
https://github.com/libass/JavascriptSubtitlesOctopus

Bundled from the libass-wasm@4.1.0 npm package. LICENSE covers the JavaScript
wrapper; COPYRIGHT contains licenses for the native libraries in the worker.
The player loads the worker only when an ASS/SSA track is selected.
The fallback font is Noto Sans Latin Regular, from @fontsource/noto-sans 5.3.0.
FONT-LICENSE contains its SIL Open Font License. It is used when a subtitle's
original custom font is unavailable.

Local fix: compare canvas CSS offsets using pixel units in resize(), preventing
an unchanged paused canvas from being cleared on every resize callback.
