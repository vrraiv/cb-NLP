# Mobile labelling page for the hand sample

`build.py` reads the three files in `data/labels/` and `segments.parquet`, and writes
`index.html` (the page, with the 143 sentences inside it) and `seeds.json` (labels already in
the CSV files) into the directory given as its argument, next to `template.html`:

    uv run python tools/label_app/build.py tools/label_app

The page is published as a private Claude artifact, "Hand labels v0.2". It stores one document
per item in the artifact's database, collection `labels` (fields: `item`, `subject`, `topic`,
`direction`, `risk`, `risk_to`, `unsure`, `comment`, `updated`). The CSV files are filled from
that collection once labelling is finished; `index.html` and `seeds.json` are build output and
are not kept in git.
