# NFS to S3 migration tools compared: any2s3, rclone, AWS DataSync, Datadobi

🇬🇧 English | 🇫🇷 [Français](COMPARAISON.md)

*Snapshot: December 2026, compared with any2s3 0.11. Other tools evolve: check their documentation before deciding.*

any2s3 targets one need: **moving a file share (NFS, mounted SMB, local disk) or an S3 bucket to on-premises S3 storage** (Scality RING / ARTESCA, MinIO, Ceph…), with a web UI, no license, and an offline install on RHEL 9. This page places it among existing tools, with its strengths and limits.

## Tool families

### Open-source command-line tools

| Tool | Strengths | Limits for this need |
|---|---|---|
| **rclone** | The multi-backend reference; official web UI (`rclone gui` since v1.74, or `rclone rcd --rc-web-gui`) and many community UIs. | The UI is mainly for browsing and launching copies: no weekly bandwidth schedule, no detailed connection test, no role-based accounts. Throughput from an NFS mount needs tuning (concurrency, chunk size, RAM). |
| **MinIO `mc mirror`** | rsync-like sync from a filesystem or S3 to any S3-compatible target, `--watch` mode. | No GUI; an interrupted copy resumes by re-running the command (scripting is up to you). |
| **AWS File Mover Express** | Published by AWS in 2026 (Apache 2.0): desktop interface and command line, pause and resume, integrity checks, folder monitoring. | Announced for transfers from local systems to Amazon S3; check its documentation before using it with another S3 storage. |
| **s5cmd** | Very high raw throughput (Go, heavy parallelism), great for millions of small files. | Purely technical tool: no resume journal, no UI, no tracking. |

### Cloud services

| Tool | Strengths | Limits for this need |
|---|---|---|
| **AWS DataSync** | Console, scheduling, integrity checks, on-premises agent, very large scale. | Built to move data to or from AWS services: self-managed object storage is only usable with an AWS service on the other side. On-prem NFS → on-prem Scality without AWS is not its use case; requires an AWS account and per-GB billing. |

### Commercial migration software

| Tool | Strengths | Limits for this need |
|---|---|---|
| **Datadobi DobiMigrate** | Very large NAS and object migrations (billions of files), NFS v3/v4, SMB, S3 → S3, scheduling, throttling, per-file chain of custody. | Commercial license, often sold with services; oversized for a few tens of TB. |
| **Komprise Elastic Data Migration** | Parallelism spread across several appliances, pre-migration analytics, permission preservation, per-file MD5. | Same positioning: powerful, but licensed with dedicated infrastructure. |

## Comparison table

| | **any2s3 0.11** | rclone + web UI | mc / s5cmd | AWS DataSync | Datadobi / Komprise |
|---|---|---|---|---|---|
| On-prem NFS → S3 | ✅ | ✅ | ✅ | ❌ without AWS | ✅ |
| Full web UI (tracking, history) | ✅ | Partial | ❌ | ✅ (AWS console) | ✅ |
| Part-level resume after a crash | ✅ SQLite journal | ❌ (S3, to our knowledge) | Manual | ✅ | ✅ |
| Automatic wait if the NFS source or S3 goes down | ✅ | Retries | Retries | ✅ | ✅ |
| Weekly bandwidth schedule | ✅ | Timed `--bwlimit` | ❌ | ✅ | ✅ |
| Step-by-step connection test (DNS, TLS, internal CA, proxy, permissions) | ✅ | ❌ | ❌ | Partial | Partial |
| Printable end-of-migration report (PDF) | ✅ not signed | ❌ | ❌ | JSON task reports | Chain-of-custody report |
| Accounts, roles, audit log | ✅ | Basic | ❌ | IAM | ✅ |
| Integrity check | SHA-256 or full read-back | Optional hash | MD5 | ✅ | ✅ with chain of custody |
| Multi-node scale-out | ❌ | ❌ | ❌ | Several agents | ✅ |
| Native SMB and ACLs | ❌ (mounted SMB) | ❌ | ❌ | ✅ | ✅ |
| S3 → S3 | ✅ since 0.8 | ✅ | ✅ | ✅ | ✅ |
| Install | 1 offline RPM, ISO, OVA | 1 binary | 1 binary | Agent + AWS account | Appliance + license |
| Price | Free (MIT) | Free | Free | Per GB | License |

## When to use what

- **any2s3**: an infrastructure team migrating a NAS to on-premises S3, with no license budget, wanting a UI to track and resume the copy without watching a terminal, and an install with no internet access.
- **rclone / s5cmd / mc**: an admin comfortable with the command line, a one-off copy, or maximum throughput on millions of small files.
- **AWS DataSync**: the destination is AWS.
- **Datadobi / Komprise**: hundreds of TB or billions of files, SMB ACLs to preserve, contractual chain-of-custody requirements and vendor support.

## Known limits of any2s3 and roadmap ideas

| Limit | Idea |
|---|---|
| Single node: throughput and file count capped by one machine | Multi-worker mode (several VMs share the directories of one task) |
| No native SMB or ACLs | Native SMB reading, ACLs kept in metadata |
| The migration report is not signed and does not list every checksum | Signed report with checksums, for audits |
| No published measurements yet | Benchmarks against rclone and s5cmd on a real Scality RING |

## Sources

- rclone: [GUI](https://rclone.org/gui/), [`rclone gui`](https://rclone.org/commands/rclone_gui/)
- MinIO: [`mc mirror`](https://docs.min.io/aistor/reference/cli/mc-mirror/), [auto-resume discussion](https://github.com/minio/mc/issues/2046)
- AWS File Mover Express: [announcement (InfoQ)](https://infoq.com/news/2026/11/aws-s3-file-transfer)
- s5cmd: [comparison with the AWS CLI (DoiT)](https://www.doit.com/blog/save-time-and-money-on-s3-data-transfers-surpass-aws-cli-performance-by-up-to-80x)
- AWS DataSync: [supported locations](https://docs.aws.amazon.com/datasync/latest/userguide/working-with-locations.html), [self-managed object storage](https://docs.aws.amazon.com/datasync/latest/userguide/create-object-location.html)
- Datadobi: [DobiMigrate 5.9, S3 → S3 (TechTarget)](https://www.techtarget.com/searchstorage/news/252485966/Data-migration-specialist-Datadobi-adds-S3-to-S3-support), [NAS migration (Blocks & Files)](https://blocksandfiles.com/2020/01/21/datadobi-nas-to-nas-storage-migration/)
- Komprise: [Elastic Data Migration](https://www.komprise.com/glossary_terms/nfs-data-migration/), [NAS and object migration](https://www.komprise.com/use-cases/migrate-nas-and-s3-data/)
