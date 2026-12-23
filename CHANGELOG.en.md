# Changelog

🇬🇧 English | 🇫🇷 [Français](CHANGELOG.md)

Each version is published on the [Releases](https://github.com/Wajdiaoun/any2s3/releases) page with its RPM package for RHEL 9. Numbering: `MAJOR.MINOR.PATCH` (a fix increments the last number, a new feature the second one).

## [0.12.1] - 2026-12-22

### Changed
- Neutral examples (`10.10.10.x` addresses, profile names) in the documentation, the form and the OVA description. No functional change.

## [0.12.0] - 2026-12-22

Fast search and tracking with tens of millions of files. Measurements on 50 million files are in the README.

### Added
- **Files page**: search comes first; filters by directory and by copy period; a full path can be pasted as is; number of files found.
- **Search index** built in the background (`tracking.search_index` setting, on by default), in a separate file: the copy never waits. It is not built when disk space is short.
- **Logs**: a search over a period only reads the files concerned, results appear as they are found, and lines removed by the size limit are reported.
- API: `GET /api/jobs/<task>/files/search`.

### Changed
- The counters (copied, remaining, failed) are kept up to date during the copy instead of being recounted at every refresh.
- The file list opens and scrolls without sorting the whole list. The CSV export no longer slows down as it goes.
- Tracking databases from earlier versions are converted in the background, or when the task starts. Nothing is copied again.

### Fixed
- Report writing: excluded or failed files are read in batches, without loading the whole list into memory.

## [0.11.1] - 2026-12-22

### Fixed
- **Pause**: parts already started finish at the configured rate. They used to go at full speed, above the limit.
- **Remaining** (Progress tab): a file interrupted in the middle of its upload is now counted.
- **Analysis and report**: at the end of a copy, the figures are recomputed right away. With millions of files, those taken during the copy could stay on screen for several minutes.
- "Sign out" link stuck to the language selector in English; chart resolution shown as "0 s" for a very short copy.

### Added
- **Illustrated test cases**, in French and English: purpose, steps, verified result and screenshot taken during the automated test.
- **NFS to S3 migration guide**, step by step, in French and English.
- Public site ready for GitHub Pages (`docs/` directory), updated comparison, clearer repository home page.

## [0.11.0] - 2026-12-22

### Added
- **Activity dashboard**: volume or files per task over 6 h, 24 h, 7, 30 or 90 days, comparison with the previous period, average and peak rate, copy time, successful and failed runs, outages; latest runs of all tasks.
- **Long-term history**: volumes in 5-minute slices (kept for 400 days) and summary of each run (`activity.db`), kept after log rotation and after a task is reset. Runs from earlier versions that are still present are imported during the upgrade.
- **Server resources**: processor (including any2s3's share and disk wait), memory, network sent and received over 2 hours, space on the tracking disk with an alert. A bond or a VLAN is not counted twice.
- **Analysis tab** of a task: copied / failed / remaining scope, failure causes grouped with their explanation, progress by directory, distribution by size (time and rate per file), by type and by year, longest copies.
- **What limits the copy**, live and for each run: reading the source, sending to S3, S3 checks, rate limit or memory, based on the time actually spent by the threads, with the setting to look at.
- **Run comparison** in the history: volume, rate, duration, failures.
- **Migration report** per task, to print or save as PDF: verdict, scope, integrity, failures, curve, distributions, runs.
- API: `/api/overview`, `/api/system`, `/api/jobs/{name}/insights`.

### Changed
- **Rate chart**: zoom on a period with the mouse, files per second on the same time axis, average, median, minimum and maximum, round hours, values as a table, CSV and PNG export.
- Dashboard: the whole row of a task is clickable, long paths are shortened (full on hover), more readable mini-curve.
- The open tab is part of the page address: the link can be shared.
- Visible space between thousands; a number and its unit stay on the same line.

### Fixed
- The curve could contain a negative number of files per second at the start of the retry pass on failed files.

### Tests
- Every figure is compared with an independent reference: files on disk, bucket contents, run summary, CSV exports from the browser.
- 2 million files analyzed in about 12 s, at low priority, with the result kept in memory. No measurable slowdown of the copy compared with 0.10.

## [0.10.0] - 2026-12-22

### Added
- **English** in the interface, the server messages, the logs and the command:
  - the interface is in French or English, as each user chooses (selector at the bottom of the menu and on the sign-in page), and the choice is saved with the account; without a choice, the browser's language is used;
  - server messages (errors, step-by-step connection test, explanation of a failed file, read test) follow the language of the user who asks;
  - the language of the activity log and of the file history is set per profile (`logs.lang: en`, section 5 "Log language"); **French by default**, as before;
  - the `any2s3` command follows `ANY2S3_LANG`, otherwise the session language (`LANG`), otherwise French; the profile template (`any2s3 profile init`) is commented in that language;
  - technical codes (`EACCES`, `AccessDenied`, statuses, YAML values) stay the same in both languages; the explanation of an error recognizes a history written in either language.
- Complete English README (installation, upgrade from nfs2s3, languages, S3 source, outages, diagnosis of a file, logs, interface, commands).

### Changed
- **Consistent units and numbers** everywhere (interface, logs, command): a single rule, moving to the next unit from 1000 ("0.98 MiB" instead of "1000 KiB"), at most three significant digits, unnecessary zeros removed; `Kio/Mio` in French, `KiB/MiB` in English; decimal comma in French. Round ticks on the rate charts (0, 2, 4 MiB/s).
- **Correct plurals**: "1 file", "31 files", "4 files × 4 parts", "1 problem to fix"…
- **Phone**: compact top bar with a "Menu" button (the menu closes after a choice), tabs that scroll without overflowing, chart text at a true 11 px (the chart is drawn at the width of the screen).
- **Profile form**: Save and Test in a bar that is always visible at the bottom of the screen, with the state ("Unsaved changes"); for a new profile, the advanced sections (3. Network, 5. Log, 6. Outages) are folded with a summary of their settings, and open by themselves if one of their fields has an error.

### Good to know
- On a server whose session is in English (`LANG=en_US.UTF-8`, common on RHEL), the `any2s3` command now answers in English. To keep it in French: `export ANY2S3_LANG=fr` (for example in `/etc/profile.d/`). The service and the logs of existing profiles do not change.

### Tests
- Complete catalogs: every text in the code (server and interface) has its English translation with the same parameters, with no unused entry.
- API in English (sign-in refused, unknown profile, validation, connection test started in another thread), language saved per user and taking priority over the browser.
- Real copy with a profile in English (unreadable file, skipped link): log and history in English, explanation in the user's language, CSV export with translated headers; same copy without a language: everything in French as before.
- Command in English and in French depending on `LANG` and `ANY2S3_LANG`.
- Browser in English: no page keeps any French text (dashboard, profile, test, task, files, file sheet, log, history, schedule, administration); switching back to French from the menu, and finding it again from another browser.
- Phone (390 px): compact bar, menu, scrolling tabs, readable chart text, no horizontal overflow.

## [0.9.0] - 2026-12-22

### Added
- **Sheet for each file** (Files tab, click the name): what the scan saw (size, date, owner, permissions), S3 key, SHA-256, and **history of its incidents** (failures with system code EACCES / EIO / ESTALE / AccessDenied…, stage, run; retries; re-queuing during an outage; read tests; successful copy after a failure). Only incidents are recorded, and they are kept in the task's tracking: nothing is erased by log rotation, even with millions of files.
- **Explanation of the error and advice**: read denied (service account, owner and permissions of the file, ready-to-use setfacl command), input/output error, stale NFS handle, missing file, file modified during the copy, non-UTF-8 name (convmv), archived object, access denied by S3…
- **Test reading**: re-reads the file right away with the service account, without copying anything (parent directories, naming the one that blocks; opening; reading the beginning and the end); for an S3 source, re-reads the object. Then "Retry this file".
- **Search across all runs** of the activity log, with a date range, and export of every line found.

### Changed
- **Logs of large copies**: split into files of `logs.max_size` (50 MiB), previous files **compressed with gzip**, `logs.max_files` files kept per run (10); adjustable in the profile (section 5). Previously: 4 uncompressed files of 50 MiB, and the beginning of copies of more than about 1.3 million files was lost at the "Detailed" level. The `any2s3 run` command applies the same rules.
- Downloading a run decompresses its files and puts them together in order.
- Task tracking: schema v3 (incident history), upgraded automatically; tracking from 0.8 can still be read.

### Tests
- Unreadable file: sheet, history, explanation, read test, fix, retry; input/output error; closed parent directory; special file; deleted S3 object.
- 3000 files at the "Detailed" level with 64 KiB log files: rotation and compression, search for a line in a compressed file, search in two runs with a date range, export in order, full download, size limits.
- Browser journey: sheet of a failed file, read test, search across all runs.
- RPM test in Rocky Linux 9 with permissions really denied to the any2s3 account (root file in 0600, closed directory): EACCES code, `setfacl -m u:any2s3:r …` advice, blocking directory named, copy after the fix.

## [0.8.0] - 2026-12-22

### Added
- **S3 source: copy from one bucket to another**, on the same storage or from one provider to another (AWS, Scality, MinIO, Ceph, NetApp StorageGRID, Dell ECS…). Interface: "Source type › S3 storage"; profile: `source.type: s3` and `source.s3` (address, bucket, prefix, credentials, region, CA).
  - reads by byte range with `If-Match` on the ETag: an object replaced during its copy is never committed, and it is copied again on the next run;
  - resume at the exact part, never mixing the parts of two versions of an object;
  - re-runs: only new or modified objects are copied (date and ETag); an identical copy already present is recognized;
  - metadata and content type of the source object kept, original date preserved (`x-amz-meta-mtime` of the source, otherwise its date), source version recorded (`src-etag`, `src-lastmodified`);
  - an outage of the source S3 is handled like an NFS outage (wait then resume, or stop);
  - S3 console "folders" skipped, archived objects (GLACIER) reported, paginated listing with no limit on the number of objects;
  - Test button: source bucket reachable, listing and reading of an object, advice in case of error.
- Dashboard and progress: `s3://bucket/prefix (address)` label for an S3 source, "objects" and "folders" while the bucket is being listed.

### Fixed
- **Interface frozen (504 behind nginx) after a schedule change, a pause or a resume during a low-rate copy.** Real case: "20" entered without a unit as the rate, that is 20 bytes/s. The sending threads were looping in the rate limiter while holding its lock: the processor was saturated (especially on a VM with 1 vCPU), and schedule, pause and resume waited for that lock forever. The limiter now sleeps until it has enough to send each chunk, without blocking rate changes; an upload started before a pause finishes at the last rate.
- **Rate without a unit refused** in the interface and the API ("20" = 20 bytes/s: "forgotten unit?"); **French units accepted**: 20Mo/s, 500Ko/s, 1,5Go/s, 64Mio. An existing profile that contains such a rate can still be read and used, and its schedule can still be saved.
- **Rate outside the windows can be changed during the copy** from the profile page, and applies right away (like the schedule); the other settings stay locked during the copy, with a message that says so.
- End time of a schedule with windows: computed segment by segment instead of minute by minute over 60 days at every screen refresh (same result, about 5000 times faster).
- Diagnosis of a frozen service: `systemctl kill -s USR2 any2s3` (or `USR1`) writes the stack of each thread to the journal, without stopping the service (see "Troubleshooting" in the README).
- S3 source: during an outage that has already been detected, an object being read goes straight back to the queue instead of using up its retries.

### Changed
- The engine reads the source through a common interface (directory or S3 bucket): other sources can be added without touching resume, integrity or the interface. Behavior unchanged for directories.
- A profile exported without an S3 source can still be read by versions 0.7 and earlier.

### Tests
- 28 real tests of the S3 source (moto and a disk-backed S3 server): full copy with a large multipart object, re-run, object rewritten within the same second, object replaced during its copy, object deleted after the scan, resume of an interrupted large object, outage of the source S3 during the copy and at startup, more than 1000 objects, source credentials in the vault, two different storage systems, full re-read, connection test.
- Full journey in a browser: "S3 bucket" profile entered in the form, tested, started and followed.
- RPM test in Rocky Linux 9: bucket-to-bucket copy with the installed package.

## [0.7.0] - 2026-12-21

### Changed
- **nfs2s3 becomes any2s3**, to prepare for other types of sources (SMB/CIFS, S3 to S3). New name for the command, the RPM package (`any2s3-0.7.0-1.el9.x86_64.rpm`), the service, the system user, the directories (`/etc/any2s3`, `/var/lib/any2s3`), the variables (`ANY2S3_*`) and the GitHub repository (the old addresses redirect).
- **New logo** (several streams joining in an S3 bucket): menu, sign-in page, browser tab and home screen icon, README.

### Upgrading from nfs2s3
- Installing the any2s3 RPM on an nfs2s3 server is enough: it replaces the nfs2s3 package and takes over its user (renamed, same UID/GID and same groups: permissions on the sources remain valid), its settings (modified `server.yaml`, `env` file), its accounts, its encrypted secrets, its profiles, its copy journals and its history. The service is enabled and restarted again if it was before; a running copy resumes at the exact part. Links are left at `/var/lib/nfs2s3` and `/etc/nfs2s3`.
- Still valid: the `nfs2s3` command, `systemctl … nfs2s3` (alias of the service), the `NFS2S3_*` variables, the `X-Requested-With: nfs2s3` header of scripts that call the API, and an existing `nfs2s3` state directory for an installation made with pip.
- Only visible change: you have to sign in to the interface again once.

### Tests
- Real upgrade tested for each version in Rocky Linux 9 booted with systemd: nfs2s3 0.6.0 installed and running, source readable through a group, copy in progress, then installation of any2s3; check of the user, the settings, the account, the secret, the service, the resume of the copy and the S3 objects byte by byte, then reinstallation and removal.
- Real state written by nfs2s3 0.6.0 (account, encrypted secrets) read by any2s3; old variables, old command and old API header.

## [0.6.0] - 2026-12-21

### Added
- **Source outage** (NFS server stopped, share unmounted, network down, frozen mount) and **S3 outage** (maintenance, failure): no file is counted as failed, and files in progress go back to the queue (a large file keeps the parts already sent). Set per profile: wait for it to come back then resume automatically, or stop the task (manual resume); check every 30 s and give up after 24 h by default (`0`: no limit).
  - the source is watched during the scan and the copy, without ever blocking the task, even on a frozen `hard` mount;
  - an NFS share that is not remounted (an empty local directory in its place) is recognized;
  - at startup, a missing source makes the task wait instead of being taken for empty; an empty source no longer marks known files as gone;
  - an outage during the scan makes the scan start again when the source comes back;
  - interface: banner saying since when the source has not responded, with the reason, next check and give-up time; "Source unavailable" or "S3 unavailable" status; hatched period on the chart; outages listed in the summary of each run.
- **After a restart or a crash of the nfs2s3 server**: automatic resume at startup or waiting for a click, chosen per profile; a banner shows the interrupted task and what is left.
- **Quick resume**: a resume after an interruption starts from the list of the last full scan, without scanning the source again (on by default). "Resume with a full scan" button and `nfs2s3 run --full-scan` to force the scan.
- Number of retries of failed files at the end of the copy, adjustable (0 to 10).
- "6. Outages and resume" section in the profile form, `resilience:` block in the YAML.

### Changed
- S3 unreachable: the task waits for it to come back by default (before: stop); the "stop" setting keeps the previous behavior, without counting files as failed.

## [0.5.0] - 2026-12-21

### Added
- **Step-by-step connection test**, shown live: source (blocked NFS mount detected in 5 s, mount type), address, DNS, TCP port, TLS and certificate (expiry, internal CA, name), S3 service response and clock skew, proxy (tunnel, 407 authentication), credentials (masked key), bucket read, write with ETag and metadata check, multipart upload. Each step answers within a few seconds at most and gives precise advice in case of failure; the following steps are marked "not tested". Same sequence on the command line (`nfs2s3 test`).
- **Detailed tracking of each task**: stages (connection, scan, copy) with their duration; during the scan, files and volume found and current directory; current (5 s), average and peak rate, files per second; for each file in progress, what is happening (comparison with S3, SHA-256 hash in %, part-by-part upload, assembly, verification); "activity 2 s ago" indicator. Progress also counts the bytes being sent.
- **Charts**: second-by-second rate curve (resolution adapted to copies that last several days), throttling and schedule cap, stage markers, value on hover; small curve per task on the dashboard. The curve of each run can still be viewed afterwards.
- **Activity log** per run, at the level chosen in the profile (errors, normal, detailed with one timestamped line per file, debug): dedicated tab with filters, search, live follow and download. The logs of two simultaneous tasks no longer mix.
- **Files tab**: original date, copy time, duration and rate of each file; filters, search, sort, full CSV export.
- **Run history** with the duration, volumes, average rate and curve of each run.
- **Original dates**: in addition to `mtime` (rclone format), creation date (`btime`, if the file system provides it), `atime` and `ctime` in the S3 metadata ("Keep the original dates…" option).
- "Reset tracking" button (start from scratch) on the page of a task.

### Fixed
- The "Test" button could stay stuck for several minutes when S3 did not respond (timeouts and retries of the copy applied to the test): short timeouts, test in the background, result step by step.
- "The source or the destination of the profile has changed… --reset": the option only existed on the command line. If nothing has been copied yet (address corrected after a first try), the task starts again without asking; otherwise the interface shows before and after, and offers to start from scratch, or to keep the tracking if only the S3 address has changed (`--keep-journal` on the command line).
- An unchanged profile can be tested while its copy is running.

### Changed
- Releases now only contain the RPM; the ISO and the OVA will be rebuilt once the solution is validated. A machine installed with the 0.4.0 ISO or OVA is upgraded with the RPM.

## [0.4.0] - 2026-12-20

### Added
- OVA for VMware vCenter / ESXi, attached to each release: 2 vCPU, 4 GB, 20 GB thin disk, VMware Paravirtual controller, VMXNET3 card.
  - name, static IP address, gateway, DNS, domain and NTP entered at import (OVF properties); without an address: DHCP;
  - each deployed VM gets its own certificate, admin password, SSH keys and machine-id;
  - tested before publication: boot with a pvscsi controller and a vmxnet3 card, with DHCP then with a static address.
- open-vm-tools installed (ISO and OVA): IP address visible in vSphere, clean shutdown from vCenter.
- "Schedule" menu in the interface: the typical week of each profile at a glance, with direct access to its schedule. "Schedule" link in the profile list too.
- The schedule can be changed during a copy and applies immediately (the task previously had to be stopped).
- "Add a window" button in the schedule (in addition to dragging in the grid).
- Disk enlarged in the hypervisor: `/` is extended automatically at first boot, or later with `nfs2s3-agrandir-disque`.

### Fixed
- The schedule could only be reached from the page of an existing profile: it could not be found from the menu.
- Clearer "credentials: env" error message: it says how to save the S3 keys (Administration › Secrets, or /etc/nfs2s3/env).

## [0.3.0] - 2026-12-20

### Added
- Turnkey installation ISO: Rocky Linux 9 + nfs2s3, fully automatic and offline installation (about 3 minutes), attached to each release.
  - only the first disk is erased, the others are not touched;
  - default root password `nfs2s3`, which must be changed at first login;
  - at first boot: per-machine HTTPS certificate, nginx with HTTPS, interface `admin` account with a random password (`/root/nfs2s3-admin.txt`), address shown on the console;
  - SELinux enforcing, firewall limited to SSH, HTTP (redirected) and HTTPS.
- Each ISO is tested before publication: installation in a VM, boot, HTTPS interface reachable.

### Fixed
- Sample nginx configuration compatible with nginx 1.20 (the RHEL 9 version).

## [0.2.0] - 2026-12-20

### Added
- Web interface (`nfs2s3 serve`): dashboard, task details (progress, end time, rate, failures), profiles with directory browser and connection test, YAML import/export, schedule drawn with the mouse with a simulated end time, administration (accounts, encrypted secrets, audit log).
- REST API documented at `/api/docs`, read-only / operator / administrator roles.
- Automatic resume of tasks after a service stop or a reboot.
- Self-contained RPM package for RHEL 9 (bundled dependencies, offline installation), with a system user, a hardened systemd service and configuration in `/etc/nfs2s3`.
- `nfs2s3 serve` and `nfs2s3 user` commands.

### Security
- Hashed passwords (scrypt), lockout after 5 failures, `HttpOnly` and `SameSite=Strict` cookies, anti-CSRF header, CSP, browser limited to the allowed roots.

## [0.1.0] - 2026-12-20

### Added
- Python copy engine: multipart resume at the exact part after `kill -9` or an outage, Content-MD5 on every upload, ETag checks, SHA-256 as metadata, verification by re-reading.
- Detection of files modified during the copy.
- Automatic part size (up to 10,000 parts), bounded memory.
- Rate limit, time windows, simulated end time.
- Authenticated HTTP(S) proxy, `no_proxy`, internal CA.
- Circuit breaker if S3 becomes unreachable.
- Validated YAML profiles, encrypted secret vault (AES-256-GCM).
- `nfs2s3` command: `run`, `status`, `failed`, `test`, `abort-uploads`, `profile`, `secret`.
