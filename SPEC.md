# Spec: certificate batch (version 1)

One page. The README explains how to use it; this file states the rules the code and tests follow.

## Inputs and outputs

- **Input:** a UTF-8 CSV (a byte-order mark is fine) with the columns `event_id`, `event_title`, `event_date`, `attendee_id`, `attendee_name`. Other columns are ignored. At most 5,000 rows and 2 MB.
- **Output:** one PDF per certificate in `out/certificates/`, plus `out/manifest.csv` and `out/errors.csv`. The ledger is `data/ledger.db` (SQLite).

## What identifies a record

| Record | Identity | Unique |
|---|---|---|
| Certificate | the (`event_id`, `attendee_id`) pair, never the name or the row position | one ledger row per pair |
| Certificate number | `CERT-000001`, given once when the pair is first seen and never reused | |
| PDF file | `<number>_<event_id>_<attendee_id>.pdf`, with its SHA-256 kept in the ledger | |

New pairs are numbered in (`event_id`, `attendee_id`) order, so the same CSV in any row order gives the same numbers.

## Row rules

- `event_id`, `attendee_id`: 1-32 capital letters or digits, joined by single hyphens (`WS-2611-07`, `A-0001`). This keeps them safe in file names on every system.
- `event_date`: a real date written exactly `YYYY-MM-DD` (no week dates or other ISO forms).
- `attendee_name`, `event_title`: no control or invisible characters, including tabs and line breaks. Runs of spaces are tidied and the text is put in one Unicode form (NFC) before anything is compared. At most 80 characters; every character must be in the font. Names hold only letters, accents, spaces, apostrophes, hyphens and full stops.
- **Font:** Bitstream Vera Sans, which ships inside reportlab under a licence that allows embedding and sharing. It covers Western and Central European letters (é, ñ, ø, ł, š and others); a name with letters it lacks, such as Chinese characters, is an error rather than a certificate with blank boxes.
- **Fitting:** a name starts at 34 pt and shrinks to 18 pt, the smallest readable size; if it still does not fit, it wraps onto two lines at the largest size that fits. A title does the same between 20 pt and 12 pt. Text that does not fit on two lines at the smallest size is an error.
- The same pair twice in one CSV with identical details counts as one row plus a duplicate. With different details, every row for that pair is an error and nothing is issued for it.

## States of a certificate

```
not in ledger ──number given (committed)──▶ pending ──PDF in place, checksum saved──▶ written
```

| On a run, the pair is | What happens |
|---|---|
| Not in the ledger | Give the number and record it as pending, then draw the PDF to a temp file and link it to its final name, then mark it written. |
| Written, same details | Unchanged. Nothing is drawn. |
| Written, name, title or date changed | Conflict. Nothing is replaced; the row is in `errors.csv` with what changed. |

**Never overwrite:** the temp file is hard-linked to the final name, and a hard link fails if the name is taken. The `out` folder must be on a drive with hard links (NTFS, ext4, APFS; not FAT32 or exFAT).

**Recovery** runs first on every real run. The PDF for the same data is byte-for-byte the same each time it is drawn, so a run can tell its own file from someone else's:

- *Pending, no file* (crash before the move): draw it and mark it written.
- *Pending, file matches what would be drawn* (crash after the move): mark it written.
- *Written, file missing*: draw it again under the same number.
- *A file that differs* from what the ledger expects: left alone and reported; exit code 1. The run carries on with the other rows and still rewrites the reports. Move the file away and run again to finish that certificate.
- The bytes depend on the reportlab version, so upgrade reportlab only when no certificate is pending (`certificates status`). A missing file drawn again with a newer version gets its new checksum recorded.
- Leftover `.tmp-*` files are removed.

**Reports:** `manifest.csv` (written certificates) and `errors.csv` (this run's errors and conflicts) are rebuilt from the ledger at the end of each run, so a re-run never adds duplicate lines. Text that a spreadsheet would read as a formula is written with a leading `'`.

**Dry run** reads the CSV and, if there is one, the ledger (opened read-only), and makes the same recovery checks in memory. It gives out no numbers, writes no PDF and creates no file or folder.

**Line numbers** in `errors.csv` are the file line where the record ends (they differ from the start only when a quoted value spans lines).

**Concurrency:** a real run holds an exclusive SQLite lock on `<ledger>.lock`; a second run waits (`--wait`, default 30 s) and then gives up. The operating system releases the lock if the process dies.

## Errors

| Situation | Result | Exit code |
|---|---|---|
| All rows issued or unchanged | totals printed | 0 |
| A file in the way or a changed certificate | left alone and reported; other rows still processed | 1 |
| A busy ledger, a report file open in another program, a file or database failure | message; the next run recovers | 1 |
| Bad arguments, or the CSV cannot be used (missing, not UTF-8, a required column missing, too big) | message; nothing written | 2 |
| Run finished, but some rows were errors or conflicts | totals printed, rows in `errors.csv` | 3 |

## Leave out (version 1)

Word output, emailing certificates, password-protected files, signatures or logos, any real names, editing or cancelling an issued certificate.
