# nfs2s3

[![ShellCheck](https://github.com/Wajdiaoun/nfs2s3/actions/workflows/shellcheck.yml/badge.svg)](https://github.com/Wajdiaoun/nfs2s3/actions/workflows/shellcheck.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

🇬🇧 English | 🇫🇷 [Français](README.fr.md)

**Safely migrate an NFS directory to an S3 bucket** (Scality RING, MinIO, Ceph, AWS S3 or any S3-compatible storage) **with zero risk of data loss**: progress bar, ETA, automatic resume after failures and integrity verification. Built on top of [rclone](https://rclone.org).

Designed for sysadmins moving terabytes from NAS / NFS shares to object storage on RHEL and other Linux servers.

## Safety principles

- Uses `rclone copy` only: **nothing is ever deleted**, neither on the source nor on S3.
- Idempotent: re-running the same command resumes where the transfer stopped.
- Automatic resume after outages (network, S3, NFS) with increasing back-off.
- Post-copy verification: `size`, `checksum` (MD5) or `download` (full re-read).
- Timestamped log and per-file report in `nfs2s3_logs/`.

## Requirements

`rclone`, `jq`, `flock`, `numfmt` (coreutils), bash 5. On RHEL 9, `rclone` is available from EPEL or as the official binary.

## Usage

```bash
export AWS_ACCESS_KEY_ID='...'
export AWS_SECRET_ACCESS_KEY='...'

./nfs2s3.sh -s /mnt/nfs/projects -d my-bucket/prefix -e https://s3.example.local \
  -t 16 -b "08:00,100M 20:00,500M" -a 15m -V checksum -R 0 -w 30
```

`-d my-bucket/prefix`: the bucket (must already exist) followed by an optional prefix. `-d my-bucket` copies to the bucket root.
With a remote already defined in `rclone.conf`: `-d remote:my-bucket/prefix` (without `-e`).

## Options

| Option | Purpose |
|---|---|
| `-s DIR` | Source directory (NFS) |
| `-d DEST` | `bucket/prefix` (with `-e`) or `remote:bucket/prefix` |
| `-e URL` | S3 endpoint; keys via `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` |
| `-k` | Skip TLS certificate verification |
| `-t N` | Parallel transfers (default 8) |
| `-b RATE` | Bandwidth limit, e.g. `50M` or `"08:00,20M 20:00,off"` |
| `-V MODE` | `none`, `size`, `checksum` (default), `download` |
| `-a AGE` | Skip files modified less than AGE ago (e.g. `15m`) |
| `-x FILE` | File of exclude patterns |
| `-i` | Never overwrite an existing, different S3 object |
| `-L` | Follow symbolic links |
| `-P` | No pre-scan |
| `-r N` | rclone internal retries (default 3) |
| `-R N` | Automatic resume attempts, `0` = unlimited (default 10) |
| `-w SEC` | Wait before the 1st resume, doubled after each failure (max 15 min) |
| `-l DIR` | Log directory |
| `-n` | Dry run, nothing is written |
| `-v` | Verbose log |

## Exit codes

`0` OK, `1` copy error, `2` verification failed, `64` usage error.

## Limitations

- An interrupted file is re-copied from the start, not from the last byte.
- An outage can leave incomplete multipart uploads on S3: `rclone cleanup remote:bucket`.
- For long copies, run inside `tmux` or via `systemd-run`.

## Roadmap

A web application (Python engine, API, web UI, multiple movers, migration certificate) is being designed: see the [design document](docs/CONCEPTION.md) (in French).

## License

MIT — see [LICENSE](LICENSE).
