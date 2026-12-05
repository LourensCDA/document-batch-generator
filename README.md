# document-batch-generator: attendance certificates

Turns a CSV of workshop attendees into one PDF certificate each. A small ledger gives every event and attendee pair its own certificate number once, so a re-run, a reordered file or a crash part-way through never makes a duplicate or quietly replaces a certificate.

## Install, run and test

You need Python 3.11 or newer. No other services are needed.

**Windows (PowerShell)**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1   # if scripts are blocked: Set-ExecutionPolicy -Scope Process RemoteSigned
python -m pip install -e ".[dev]"
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Then, on any system:

```text
certificates run samples/attendees.csv --dry-run   # what would happen; writes nothing
certificates run samples/attendees.csv             # issue certificates into out/
certificates run samples/attendees.csv             # run again: issues nothing new
certificates status                                # what the ledger holds

python -m pytest                                   # tests
python -m ruff check .                             # lint
python -m ruff format --check .
```

`python -m certificates <command>` works the same as `certificates <command>`. Use `--ledger` and `--out` to point at other places.

### Failure and recovery

```text
certificates run samples/attendees.csv --simulate-crash-after 3   # third PDF placed, ledger not updated (exit 1)
certificates status                                               # 2 written, 1 pending
certificates run samples/attendees.csv                            # recovers the third, issues the rest

certificates run samples/attendees_changed.csv                    # rows reordered, one name changed
```

The last command issues nothing: seven rows are unchanged and the changed name is reported as a conflict in `out/errors.csv`. Exit codes are listed in [SPEC.md](SPEC.md).

## Example

```text
> certificates run samples/attendees.csv
rows 12: issued 8, unchanged 0, duplicate rows 1, conflicts 0, errors 3
certificates: out\certificates
manifest: out\manifest.csv  errors: out\errors.csv
```

`out/errors.csv` (exit code 3, because some rows were refused):

```text
line,kind,event_id,attendee_id,message
10,error,WS-2611-21,A-0002,event_date is not a real date in the form YYYY-MM-DD
11,error,WS-2611-21,A-0008,attendee_name is missing
13,error,WS-2611-21,A-0009,"attendee_name may hold only letters, spaces, apostrophes, hyphens and full stops"
```

Sample output: [an accented name](docs/sample-accented-name.pdf) and [a long name wrapped onto two lines](docs/sample-long-name.pdf). The full expected results for the sample CSV are in [expected/](expected/).

## One design choice

**The certificate belongs to the event and attendee pair, and the pair's number is recorded before its PDF is written.** A crash can then only leave a pending ledger row, with or without its file. Because the same data always draws a byte-identical PDF, the next run can tell whether a file in place is the one it was writing (keep it) or something else (leave it alone and say so). A name is never used as the key, so two people called Thandi Mokoena get two certificates.

## What it does not do

No Word output, no emailing, no password-protected files, no signatures or logos, and no way to edit or cancel an issued certificate (a changed name is reported, not applied). Letters outside the bundled font, such as Chinese characters, are refused rather than printed as blanks.

All names, IDs and events in this repository are made up. The code is under the [MIT licence](LICENSE); the Bitstream Vera font is part of reportlab and keeps its own licence.
