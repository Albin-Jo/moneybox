# Bundled fonts

These fonts are served locally so Money Box makes **no external network calls**
and looks identical online or offline. They are declared in
[`../fonts.css`](../fonts.css) and referenced from `templates/base.html`.

| Font | Weights | Used for | Source |
|------|---------|----------|--------|
| IBM Plex Sans | 400, 500, 600 | UI text | https://github.com/IBM/plex (`plex-sans/fonts/complete/woff2`) |
| JetBrains Mono | 400, 500, 600, 700 | All numbers (tabular) | https://github.com/JetBrains/JetBrainsMono (`fonts/webfonts`) |

The **complete** (not language-subset) `.woff2` files are used on purpose: the
subsetted "latin" webfonts omit the Indian Rupee sign (`₹`, U+20B9), which the UI
uses everywhere.

## License

Both families are licensed under the **SIL Open Font License, Version 1.1**.
The full text and copyright notices are in [`OFL.txt`](OFL.txt). The fonts are
redistributed unmodified.

## Updating

Re-download the same weights from the sources above into this folder, keeping the
filenames referenced by `fonts.css`.
