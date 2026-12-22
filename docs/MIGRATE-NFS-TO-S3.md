# How to migrate NFS files to S3 storage

🇬🇧 English | 🇫🇷 [Français](MIGRER-NFS-VERS-S3.md)

This guide moves an NFS share to an S3 bucket (Scality, MinIO, Ceph, AWS…) with any2s3, from a RHEL 9 or Rocky Linux 9 server that mounts the share. The same steps work for a mounted SMB/CIFS share or a local directory. For a bucket to bucket migration, only step 3 changes.

## 1. Mount the share read-only

```bash
sudo dnf install -y nfs-utils
sudo mkdir -p /mnt/projects
sudo mount -t nfs -o ro,hard nas.example.local:/projects /mnt/projects
```

any2s3 never deletes or changes the source. The read-only mount guarantees it at the system level too. Add the mount to `/etc/fstab` so that it comes back after a reboot: the copy then resumes by itself.

## 2. Install any2s3

Download the RPM of the [latest release](https://github.com/Wajdiaoun/any2s3/releases/latest), then:

```bash
sudo dnf install ./any2s3-*.el9.x86_64.rpm
sudo any2s3 user add admin --role admin
sudo systemctl enable --now any2s3
```

The interface listens on `http://127.0.0.1:8080`. The [README](https://github.com/Wajdiaoun/any2s3#web-interface) explains how to publish it over HTTPS with nginx.

The `any2s3` account must be able to read the files. With NFS, permissions are checked by the NFS server, so the simplest way is often a group that already has read access.

## 3. Create the profile and test the connection

In the interface, save the S3 keys under **Administration › Secrets**, then click **New task**: source directory, S3 endpoint, bucket, prefix. Behind a company proxy or with an internal certificate authority, fill in section 3 (network) and the CA certificate.

Click **Test**. Each step (DNS, TCP port, TLS, credentials, read, write, multipart) answers within seconds, with advice when it fails. The test writes a small object, checks it, then deletes it.

## 4. Do a dry run

**Dry run** scans the source without sending anything: number of files, volume, and items that cannot be stored on S3 (special files, invalid names).

## 5. Limit the rate during the day

In **Schedule**, draw the office hours and set a limit such as `20MB/s`, or a full pause. Outside these windows the copy runs at the rate of the profile. The schedule can be changed while the copy runs.

## 6. Run the first copy

Click **Start**. The task page shows the rate, the files in progress, the estimated end, and what limits the copy: source, network, S3 or rate limit. An NFS outage, an S3 outage or a server reboot does not require starting over: the copy resumes at the exact part.

## 7. Handle failures

The **Files** tab, filter **Failed**, lists the files that were not copied. Each one has a sheet with the cause and the command to run, often a missing read permission. Then use **Retry failures**.

## 8. Final pass and switch

1. Stop writes to the share (maintenance window, read-only export).
2. Start the task again: only new or modified files are sent.
3. Check that the task has 0 failures and 0 remaining files, then save the **Report** as PDF.
4. Point the applications to S3. Keep the NFS share read-only for a while before removing it.

## What S3 does not keep

- S3 sets the date of each object to the day it was sent. The original modification date is stored in the object metadata (`x-amz-meta-mtime`), in the format rclone uses.
- The owner and permissions are kept as metadata; S3 does not apply them. NFSv4 and SMB ACLs are not copied. Access rights must be set up again with bucket policies.
- Links and special files are not copied as such. They are reported.

## Choosing another tool

any2s3 runs on a single server. For billions of files, or SMB ACLs to preserve, a commercial product is a better fit: see the [comparison](COMPARISON.md).
