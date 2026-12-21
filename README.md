# <img src="docs/images/logo.svg" alt="" width="44" align="absmiddle"> any2s3

[![Tests](https://github.com/Wajdiaoun/any2s3/actions/workflows/tests.yml/badge.svg)](https://github.com/Wajdiaoun/any2s3/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

🇬🇧 English | 🇫🇷 [Français](README.fr.md)

Migrates file data (NFS, mounted SMB, local disk) to S3 storage (Scality RING / ARTESCA, MinIO, AWS…) **without data loss and with no file size limit in the tool**: part-level resume after a crash, end-to-end integrity checks, time-based bandwidth scheduling, proxy support, exportable profiles.

> **any2s3 was called nfs2s3** up to 0.6; the new name anticipates other source types (SMB/CIFS, S3 to S3). Installing the any2s3 RPM on an nfs2s3 server replaces it and takes over its user (same UID/GID and groups), settings, accounts, encrypted secrets, copy journals and running jobs; the `nfs2s3` command, the `nfs2s3` service name, `NFS2S3_*` variables and old paths keep working.

> Version 0.8: **S3 source** (bucket to bucket, same or different storage): `source: {type: s3, s3: {endpoint, bucket, prefix, credentials}}`, or "Source type › Stockage S3" in the web UI. Ranged reads with `If-Match` on the source ETag (an object replaced while being copied is never committed), part-level resume, change detection on date and ETag, source metadata and content type kept, original date preserved from `x-amz-meta-mtime`, source outages handled like NFS outages.

> Version 0.7: the engine, the `any2s3` command and the **web UI** (`any2s3 serve`: dashboard with live phase and real throughput, job page with per-second throughput chart, per-file live activity, timestamped file list with CSV export, activity log with selectable verbosity, run history; step-by-step connection test with DNS/TCP/TLS/proxy/credentials/bucket checks and advice; drag-to-draw weekly schedule editable while copying; users, encrypted secrets, audit log). Source or S3 outages (NFS server down, share unmounted, frozen hard mount, S3 maintenance) never turn files into failures: per profile, the job waits and resumes on its own, or stops for a manual restart; after a reboot or crash of the any2s3 host, jobs resume automatically (or on demand) from the last confirmed part, by default without rescanning the source. Original file dates are kept in object metadata (`x-amz-meta-mtime`, rclone format; plus `btime`, `atime`, `ctime` when available). Upcoming features are described in the [design document](docs/CONCEPTION.md) (in French). The tool's messages are in French.

## Guarantees

- **Never deletes** anything, on the source or on S3.
- **Exact resume**: every part acknowledged by S3 is recorded in a SQLite journal. After `kill -9`, a network outage or a reboot, the next run resumes at the first missing part.
- **Integrity**: every upload carries `Content-MD5`; part ETags and the final multipart ETag are recomputed and compared. In `sha256` mode (default) the full SHA-256 is computed before upload and stored as `x-amz-meta-sha256`; `download` mode re-reads the whole object.
- **Files modified during the copy** are detected (size, mtime, and per-part MD5 on re-read) and never marked as copied.
- **Idempotent**: re-running only sends what is missing or changed.
- **Bounded memory** (`memory_budget`) whatever the file size; parts larger than the budget are streamed.
- **Circuit breaker**: if S3 becomes unreachable, the job stops cleanly.

File size: the part size grows automatically to stay under 10,000 parts (about 525 MiB for a 5 TiB file). The only limit is the target's maximum **object** size: 5 TiB on AWS (`copy.max_object_size`).

## Install (RHEL 9)

One self-contained RPM (all Python dependencies bundled, offline install):

```bash
sudo dnf install ./any2s3-0.7.0-1.el9.x86_64.rpm   # also upgrades an nfs2s3 install
sudo any2s3 user add admin --role admin
sudo systemctl enable --now any2s3        # web UI on http://127.0.0.1:8080
```

It creates the `any2s3` system user, a hardened systemd service, `/etc/any2s3/server.yaml` and `/var/lib/any2s3`. Built and tested in Rocky Linux 9 by GitHub Actions, or by hand with `packaging/rpm/build-rpm.sh`. See the [French README](README.fr.md) for the full reference.

## Turnkey ISO (Rocky Linux 9)

Releases from 0.3.0 to 0.4.0 also ship an ISO, still under the old name (`nfs2s3-<version>-rocky9-x86_64.iso`, root password `nfs2s3`; later `any2s3-<version>-rocky9-x86_64.iso` images are built on demand): a fully automatic, offline install of Rocky Linux 9 + any2s3 (about 3 minutes). It **wipes the first disk only**. Default root password `any2s3` (`nfs2s3` for 0.3.0 and 0.4.0), which must be changed at first login; the web UI `admin` password is generated at first boot in `/root/any2s3-admin.txt`; HTTPS with a per-machine certificate; SELinux enforcing.

## VMware OVA

Release 0.4.0 also ships `nfs2s3-0.4.0-x86_64.ova` (2 vCPU, 4 GB RAM, 20 GB thin disk, PVSCSI, VMXNET3, open-vm-tools). When deploying from vCenter, the "Customize template" step asks for hostname, IP/prefix, gateway, DNS, domain and NTP (empty IP = DHCP). Same credentials as the ISO; each deployed VM gets its own certificate, admin password, SSH host keys and machine-id.

## Compared with other tools

rclone, MinIO `mc`, s5cmd, AWS DataSync, Datadobi DobiMigrate, Komprise: what each does better, where any2s3 fits, its limits and roadmap ideas, in [docs/COMPARISON.md](docs/COMPARISON.md).

## Tests

```bash
pip install -e ".[test]" && pytest
ANY2S3_BIG_TEST=6 pytest tests/integration/test_big.py   # 6 GiB file
```

Each integration test runs against both moto and a disk-backed S3 test server; the suite covers `kill -9` resume, SIGINT, locking, lost uploads, random network cuts, authenticated proxy, rate limiting, scheduled pauses, files modified mid-upload, special files and non-UTF-8 names, on Python 3.9 to 3.13.

Every change is published as a new version on the [Releases](https://github.com/Wajdiaoun/any2s3/releases) page with its RPM; see the [CHANGELOG](CHANGELOG.md).

The original rclone-based Bash script is kept in [`legacy/any2s3.sh`](legacy/any2s3.sh).

## License

MIT — see [LICENSE](LICENSE).
