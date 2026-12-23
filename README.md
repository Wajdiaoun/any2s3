# <img src="docs/images/logo.svg" alt="" width="44" align="absmiddle"> any2s3: NFS, SMB and S3 to S3 migration tool

[![Tests](https://github.com/Wajdiaoun/any2s3/actions/workflows/tests.yml/badge.svg)](https://github.com/Wajdiaoun/any2s3/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

🇬🇧 English | 🇫🇷 [Français](README.fr.md)

**Migrate NFS, SMB and S3 data to S3 storage** (Scality RING / ARTESCA, MinIO, Ceph, AWS…) from a web interface or the command line, **without data loss and with no file size limit in the tool**: part-level resume after a crash, end-to-end integrity checks, bandwidth schedule, proxy support, activity dashboards and a PDF migration report. One offline RPM for RHEL 9 and Rocky Linux 9, in English and French.

![any2s3 dashboard: running tasks, activity over the last 24 hours, latest runs and server resources](docs/images/tests/tableau-en.png)

- [How to migrate NFS files to S3, step by step](docs/MIGRATE-NFS-TO-S3.md)
- [Test cases with screenshots](docs/TEST-CASES.md)
- [Comparison with rclone, AWS DataSync, Datadobi and others](docs/COMPARISON.md)
- [Download](https://github.com/Wajdiaoun/any2s3/releases/latest) · [Changelog](CHANGELOG.en.md)

> **any2s3 was called nfs2s3** up to 0.6. Installing the any2s3 RPM on an nfs2s3 server replaces it and takes over its user (same UID/GID and groups), settings, accounts, encrypted secrets, copy journals and running jobs; the `nfs2s3` command, the `nfs2s3` service name, `NFS2S3_*` variables and old paths keep working (see [Upgrading from nfs2s3](#upgrading-from-nfs2s3)).

## Guarantees

- **Never deletes** anything, on the source or on S3.
- **Exact resume**: every part acknowledged by S3 is recorded in a SQLite journal. After `kill -9`, a network outage or a reboot, the next run resumes at the first missing part.
- **Integrity**: every upload carries `Content-MD5`; part ETags and the final multipart ETag are recomputed and compared. In `sha256` mode (default) the full SHA-256 is computed before upload and stored as `x-amz-meta-sha256`; `download` mode re-reads the whole object.
- **Files modified during the copy** are detected (size, mtime, and per-part MD5 on re-read) and never marked as copied.
- **Idempotent**: re-running only sends what is missing or changed.
- **Bounded memory** (`memory_budget`) whatever the file size; parts larger than the budget are streamed.
- **Outages are not failures**: if the source or S3 stops responding, the job waits and resumes by itself (or stops, per profile) without counting any file as failed.

File size: the part size grows automatically to stay under 10,000 parts (about 525 MiB for a 5 TiB file). The only limit is the target's maximum **object** size: 5 TiB on AWS (`copy.max_object_size`).

## Install (RHEL 9)

One self-contained RPM: all Python dependencies are bundled, no internet access is needed.

```bash
sudo dnf install ./any2s3-0.12.1-1.el9.x86_64.rpm   # only pulls python3.11 from AppStream
sudo any2s3 user add admin --role admin            # web interface account
sudo systemctl enable --now any2s3                 # web interface on http://127.0.0.1:8080
```

The package creates the `any2s3` system user, the hardened `any2s3.service`, the configuration `/etc/any2s3/server.yaml` and the state in `/var/lib/any2s3`. The `any2s3` command, run as root, executes as the `any2s3` user so that the service can read what it creates. An upgrade (`dnf upgrade ./any2s3-*.rpm`) keeps the configuration and state; removing the package keeps the state. The `any2s3` user must be able to read the source directories (group or ACL).

Each version's RPM is on the [Releases](https://github.com/Wajdiaoun/any2s3/releases) page (built and tested in Rocky Linux 9 by GitHub Actions), or can be built by hand: `packaging/rpm/build-rpm.sh` (python3, pip and rpmbuild are enough, on any Linux).

Without an RPM: `pip install "any2s3[web] @ git+https://github.com/Wajdiaoun/any2s3"` in a Python 3.11 or 3.12 environment.

### Upgrading from nfs2s3

On a server where nfs2s3 (0.6 or earlier, RPM, ISO or OVA) is installed, just install the any2s3 RPM (`sudo dnf install ./any2s3-*.rpm`). It replaces nfs2s3 and takes everything over without any manual step:

- **user**: `nfs2s3` is renamed `any2s3` with the same UID/GID and groups, so the rights already granted on the sources (groups, ACLs, NFS exports) remain valid;
- **state** (`/var/lib/nfs2s3` → `/var/lib/any2s3`): accounts, profiles, encrypted secrets, copy journals and history;
- **settings** (`/etc/nfs2s3` → `/etc/any2s3`): modified `server.yaml` and `env` file. A link is left at each former location;
- **service**: if it was enabled or running, `any2s3.service` is too (`systemctl status nfs2s3` still answers). A running copy is stopped cleanly during the upgrade, then resumes at the exact part;
- **command**: `nfs2s3` is still available, and `NFS2S3_STATE_DIR`, `NFS2S3_PASSWORD`… are still read;
- **scripts calling the API** with the `X-Requested-With: nfs2s3` header: still accepted.

The only visible difference: the interface asks to sign in again once (renamed session cookie).

## Languages

any2s3 speaks **English and French**. Technical codes (`EACCES`, `AccessDenied`, statuses in the API and in the YAML) never change, so scripts and searches work in both languages.

| What | Language |
|---|---|
| Web interface | chosen by each user (selector at the bottom of the menu, or on the sign-in page), saved with the account; by default, the browser's language |
| Messages from the server (errors, connection test, file diagnosis) | the language of the user who asks |
| Activity log of a task and per-file incident history | set per profile: `logs.lang: en` (section 5 of the form, "Log language"); French by default |
| `any2s3` command | `ANY2S3_LANG` (`en` or `fr`), otherwise the session language (`LANG`, `LC_ALL`), otherwise French |

```bash
export ANY2S3_LANG=en            # command line in English, whatever the system language
```

The service itself does not follow the system language: on a server where `LANG=en_US.UTF-8`, the logs of existing profiles stay in French until `logs.lang: en` is set. `ANY2S3_LANG=en` in `/etc/any2s3/env` makes English the default for the service (profiles without `logs.lang`, users who have not chosen).

Sizes use binary units: `KiB`, `MiB`, `GiB` in English, `Kio`, `Mio`, `Gio` in French; rates are typed with their unit (`20MB/s`, `500MiB/s`, `20Mo/s` is also accepted).

## S3 source (bucket to bucket)

A source can be an S3 bucket instead of a directory: change provider (AWS to Scality, MinIO to Scality…), merge buckets, bring data back from the cloud. In the interface: **Source type › S3 storage**; in a profile:

```yaml
source:
  type: s3
  s3:
    endpoint: https://old-s3.example.local   # empty: AWS
    bucket: old-bucket
    prefix: projects/                        # what is under this prefix goes under the destination prefix
    credentials: ref:s3-old                  # read-only is enough: s3:ListBucket and s3:GetObject
  exclude: ["*.tmp", ".snapshot"]
```

The guarantees are the same as for files:

- **integrity**: each piece is read by byte range with `If-Match` on the source object's ETag, sent with its `Content-MD5`, and the full SHA-256 is checked on the destination. An object replaced during its copy is never committed (the upload is aborted) and it is copied again on the next run;
- **resume** at the exact part after a stop or a crash, never mixing parts of two versions of an object;
- **re-runs**: only new or modified objects are copied (date and ETag of the source object). An identical copy already present is recognized even without the tracking;
- **metadata**: the source object's metadata (`x-amz-meta-*`) and content type are kept. The original date remains the one the object carried (`x-amz-meta-mtime`, set by rclone or any2s3 during a first migration from files), otherwise its date on the source S3;
- **source S3 outage**: same behavior as for an NFS source (wait then resume, or stop), without counting failures;
- "folders" created by an S3 console (empty keys ending with `/`) are skipped. Archived objects (GLACIER, DEEP_ARCHIVE) are reported as to be restored before the copy.

Data goes through the any2s3 server (read from the source, sent to the destination), including when both buckets are on the same storage: this is what allows the integrity check, the schedule and the rate limit. **SMB/CIFS** shares are copied like a directory once mounted on the server (`mount -t cifs`).

## Outages and resume

Profile settings (section 6 of the form, or `resilience:` in the YAML):

| Setting | Values | Default |
|---|---|---|
| If the source stops responding | wait for it to come back then resume / stop the task | wait |
| If the S3 storage stops responding | wait for it to come back then resume / stop the task | wait |
| Check every | from 1s to 1h | 30s |
| Wait at most | duration, `0` = no limit; then stop (resumable) | 24h |
| After a restart or crash of the server | resume automatically / wait for a manual resume | automatic |
| Quick resume | resume with the list from the last full scan, without scanning the source again | yes |
| Retries of failed files | 0 to 10 passes at the end of the copy | 1 |

The source is watched during the scan and the copy (in a separate thread with a timeout: a frozen `hard` NFS mount never blocks the task). An NFS share that was not remounted after a reboot is recognized (the type and origin of the mount are recorded at the first scan); an empty source while files were known never marks those files as gone. During an outage, the interface shows since when, the reason, the next check and the give-up time; the chart hatches the period, and each run's summary lists its outages.

## A file was not copied: find out why

The tracking of each task keeps, for each file, its state, its copy time and the **history of its incidents** (failures with their system code, retries, re-queuing during an outage, read tests). Only incidents are recorded: this history stays small on millions of files and is never removed by log rotation.

In the task, **Files** tab: filter "Failed", search a name, then click the file to open its **sheet**: what the scan saw (size, date, owner, permissions), the S3 key, the SHA-256, the incident history (date, run, stage, code such as `EACCES`, `EIO`, `ESTALE`, `AccessDenied`), an **explanation** of the last error with the command to run (for a denied read: `setfacl -m u:any2s3:r <file>`), **Test reading** (re-reads the file right away with the service account, naming the parent directory that blocks), and **Retry this file**.

### With millions of files

The **Files** page searches all the files of the task: name, part of the path or full path pasted as is, with a directory, a status and a copy period. Measured on a tracking database of 50 million files (2 CPUs, 7 GiB of memory, virtual machine disk):

| Action | 0.11 | 0.12 |
|---|---|---|
| Open the Files page | 71 s | 2 ms |
| Counters of the live view | 18.6 s | under 1 ms |
| Search for a file name | 20 s | 0.2 to 1.3 s (up to 6 s the first time, empty disk cache) |

- **Search index**: built in the background after the scan, from 100,000 files up (about 10 min and 2.8 GiB for 50 million). Search works in the meantime, more slowly. It is not built when disk space is short. To do without it: `tracking: {search_index: false}` in the profile, or section 5 of the form.
- **Tracking database**: about 0.45 GiB per million files, in addition to the index.
- **Upgrading from an earlier version**: tracking databases are converted in the background, nothing is copied again (2 min for 50 million files).
- A search that takes more than 10 s stops and says so; the CSV export is always complete.

## Logs of large copies

The activity log of a run is split into files of `logs.max_size` (50 MiB by default); previous files are compressed with gzip and `logs.max_files` files are kept per run (10 by default). At the "Detailed" level (one line per file, about 150 bytes), 10 files of 50 MiB cover about 3 million files.

```yaml
logs:
  level: files        # errors | normal | files | debug
  max_size: 50MiB     # size of one log file (at least 64KiB)
  max_files: 10       # files kept per run
  compress: true      # previous files compressed (gzip)
  keep_runs: 30       # runs kept
  lang: en            # language of the log lines: en or fr (default)
```

**Activity log** tab: one run, or **All runs** to search everything that is kept, compressed files included, with a date range. **Export the result** gives every line found; **Download** gives a whole run, decompressed, in one file.

## Web interface

`any2s3 serve` starts the interface on the server that mounts the source: the copy runs on the server, the browser only drives it (closing the tab stops nothing). It works on a computer and on a phone (compact top bar with a menu button).

- **Dashboard**: running tasks with what they are doing right now (connection, scan with the number of files found, copy), real rate and a 2-minute curve, volume left, failures.
- **Task**, in four tabs: *Progress* (stages, percentage, end time including the schedule, current/average/peak rate, files per second, per-second rate chart with the schedule cap, what each file in progress is doing); *Files* (each file with its original date, copy time, duration and rate; filters, search, sort, full CSV export; per-file sheet); *Activity log* (timestamped messages, filters, live follow, search across runs, download); *History* (every run with its curve).
- **Profiles**: full form with a browser for the server's directories, YAML import and export, and a **step-by-step connection test**: source, address, DNS, TCP port, TLS and certificate, S3 service response and clock skew, proxy, credentials, bucket read, write with ETag and metadata check, multipart upload. Each step answers within seconds with precise advice when it fails. Advanced sections (network, log, outages) stay folded for a new profile; Save and Test stay at hand at the bottom of the screen.
- **Schedule**: a week grid where windows are drawn with the mouse, with a simulated end time.
- **Administration**: accounts (read-only, operator, administrator), encrypted secrets never shown again, audit log.

Security: hashed passwords (scrypt), lockout after 5 failures, `HttpOnly` + `SameSite=Strict` session cookie, anti-CSRF header, directory browser limited to the declared roots, CSP headers. The API is documented at `/api/docs`.

HTTPS with nginx and the internal CA certificate:

```bash
sudo cp /usr/share/doc/any2s3/nginx-any2s3.conf /etc/nginx/conf.d/any2s3.conf   # adapt name and certificates
sudo sed -i 's/^secure_cookies: false/secure_cookies: true/' /etc/any2s3/server.yaml && sudo systemctl restart any2s3
sudo setsebool -P httpd_can_network_connect 1 && sudo systemctl reload nginx
sudo firewall-cmd --permanent --add-service=https && sudo firewall-cmd --reload
```

## Monitoring

- **Activity** (dashboard): volume and files per task over 6 h to 90 days, compared with the previous period. History is kept for 400 days in `activity.db`, independently of logs and tracking.
- **Server**: processor, memory, network and disk over 2 hours, to see whether the machine itself slows the copy.
- **Analysis** (task tab): grouped failure causes, progress by directory, distribution by size, type and year, longest copies. It runs at low priority; with millions of files it is refreshed less often (time shown).
- **What limits the copy**: share of thread time spent reading the source, sending, checking, waiting for the rate limit or for memory. Waiting for a slow NFS share counts as "Reading the source".
- **Report**: the "Report" button of a task, then "Print or save as PDF".
- Every chart exports to CSV and PNG. API: `GET /api/overview?period=24h`, `/api/system`, `/api/jobs/<task>/insights`.

## Quick start (command line)

```bash
any2s3 profile init projects -o projects.yaml       # 1. a template profile, to adapt
any2s3 secret set s3-prod --s3 --access-key AKIA... # 2. S3 keys, encrypted locally
any2s3 test projects.yaml                           # 3. check source, connection, proxy, storage
any2s3 run projects.yaml --dry-run                  # 4. dry run, then copy
any2s3 run projects.yaml
```

For a long copy, run without a terminal: `systemd-run --unit any2s3-projects /usr/bin/any2s3 run /etc/any2s3/projects.yaml --no-progress` (log: `journalctl -u any2s3-projects`). `Ctrl-C` or `SIGTERM` stop cleanly after the parts in progress; the next run resumes.

| Command | Role |
|---|---|
| `any2s3 run PROFILE` | start or resume (`--dry-run`, `--retry-failed`, `--reset`, `--keep-journal`, `--full-scan`, `--no-progress`) |
| `any2s3 status PROFILE` | task status (`--json`) |
| `any2s3 failed PROFILE` | failed files and their cause |
| `any2s3 test PROFILE` | step-by-step test with advice |
| `any2s3 abort-uploads PROFILE` | abort open multipart uploads |
| `any2s3 profile init/validate/export` | profiles |
| `any2s3 secret set/list/delete` | encrypted secrets (AES-256-GCM, master key in 0600) |
| `any2s3 serve` | web interface (`--host`, `--port`, or `server.yaml`) |
| `any2s3 user add/passwd/list/delete` | web interface accounts |

Exit codes: `0` finished, `1` finished with failures, `3` interrupted (resumable), `64` usage error, `75` task already running. The settings of a profile are described in [Profile](#profile).

## Profile

`any2s3 profile init` writes a commented template in your language.

```yaml
version: 1
name: projects
source:
  path: /mnt/nfs/projects
  follow_symlinks: false          # links are skipped (and reported) by default
  min_age: 15m                    # skip files modified less than 15 min ago
  exclude: ["*.tmp", ".snapshot"]
destination:
  endpoint: https://s3.example.local
  bucket: archive-projects
  prefix: projects/
  credentials: ref:s3-prod        # or "env" (AWS_ACCESS_KEY_ID...) or absent (~/.aws)
  ca_bundle: /etc/pki/tls/certs/internal-ca.pem
network:
  proxy: http://proxy.example.local:8080
  proxy_credentials: ref:proxy-corp
  no_proxy: ["10.0.0.0/8", "*.example.local"]
copy:
  workers: 8                      # files in parallel
  part_concurrency: 4             # parts in parallel
  part_size: 64MiB
  memory_budget: 1GiB
  verify: sha256                  # none | size | sha256 | download
  overwrite: if-different         # never | if-different | always
  rate: 200MB/s                   # rate outside the windows (unlimited by default); always with the unit
  preserve_metadata: true         # creation and access dates, uid, gid, mode as metadata
logs:
  level: files                    # errors | normal | files (one line per file) | debug
  keep_runs: 30                   # runs kept (logs and reports)
  lang: en                        # language of the log: fr (default) or en
resilience:
  source_unavailable: wait        # wait (wait, then resume automatically) | stop
  s3_unavailable: wait
  check_every: 30s
  max_wait: 24h                   # 0: no limit
  after_restart: auto             # auto | manual
  quick_resume: true              # resume without a new scan
  retry_passes: 1
schedule:
  timezone: Europe/Paris
  windows:
    - { days: [mon-fri], from: "08:00", to: "19:00", rate: 20MB/s }
    - { days: [mon-fri], from: "19:00", to: "08:00", rate: unlimited }
    - { days: [sat],     from: "10:00", to: "14:00", rate: pause }
```

A profile contains no secret: it can be exported (`any2s3 profile export`) and reused as is on another server. Unknown fields and invalid values are refused with a precise message.

## Troubleshooting: interface not responding

If the interface no longer responds (504 behind nginx) while the service runs, these commands write to the journal what each thread of the program is doing at that moment, without stopping it:

```bash
sudo systemctl kill -s USR2 any2s3     # stack of each named thread
sudo systemctl kill -s USR1 any2s3     # same, even if Python itself is stuck
journalctl -u any2s3 --since "-5 min" --no-pager
```

## Turnkey ISO and VMware OVA (Rocky Linux 9)

Releases 0.3.0 to 0.4.0 also ship an ISO and an OVA, under the old name (`nfs2s3-…`): a fully automatic, offline install of Rocky Linux 9 + the tool (about 3 minutes, **wipes the first disk only**), default root password to change at first login, web `admin` password generated at first boot in `/root/any2s3-admin.txt`, HTTPS with a per-machine certificate, SELinux enforcing. The OVA (2 vCPU, 4 GB RAM, 20 GB thin disk) asks for hostname, IP, gateway, DNS and NTP at deployment from vCenter. Newer images are built on demand.

## Compared with other tools

rclone, MinIO `mc`, s5cmd, AWS DataSync, Datadobi DobiMigrate, Komprise: what each does better, where any2s3 fits, its limits and roadmap ideas, in [docs/COMPARISON.md](docs/COMPARISON.md).

## Tests

```bash
pip install -e ".[test]" && pytest
ANY2S3_BIG_TEST=6 pytest tests/integration/test_big.py   # 6 GiB file
```

Each integration test runs against both moto and a disk-backed S3 test server; the suite covers `kill -9` resume, SIGINT, locking, lost uploads, random network cuts, authenticated proxy, rate limiting, scheduled pauses, files modified mid-upload, special files and non-UTF-8 names, both languages, and full journeys in Chrome (computer and phone), on Python 3.9 to 3.13. Interface: `cd web && npm ci && npm run build`.

Every change is published as a new version on the [Releases](https://github.com/Wajdiaoun/any2s3/releases) page with its RPM; see the [changelog](CHANGELOG.en.md).

The original rclone-based Bash script is kept in [`legacy/any2s3.sh`](legacy/any2s3.sh).

## License

MIT — see [LICENSE](LICENSE).
