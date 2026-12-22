# any2s3 test cases

🇬🇧 English | 🇫🇷 [Français](CAS-DE-TEST.md)

Each of the 21 cases below is an automated test, run before every release in a real browser, with a real any2s3 server and two different test S3 servers. The screenshots are taken during these tests, on small sample data: the rates shown are not performance figures.

## Contents

1. [Sign-in refused with a wrong password](#connexion)
2. [Connection test: unreachable S3 address](#test-echec)
3. [Connection test: ready to copy](#test-ok)
4. [Full copy of a directory to S3](#copie)
5. [Copy time of every file](#fichiers)
6. [Live view of a rate-limited copy](#en-cours)
7. [Pause and resume](#pause)
8. [Clean stop, ready to resume](#arret)
9. [The source disappears during the copy](#coupure)
10. [The source comes back: automatic resume](#coupure-bilan)
11. [Copy from one S3 bucket to another](#s3-s3)
12. [Unreadable file: cause and fix](#fiche)
13. [Search the logs of all runs](#journaux)
14. [Destination changed after a copy](#destination)
15. [Lower rate during office hours](#planning)
16. [What limits the copy, live](#frein)
17. [Rate curve: zoom and export](#zoom)
18. [Migration analysis](#analyse)
19. [Migration report, printable or PDF](#rapport)
20. [Dashboard of all tasks](#tableau)
21. [Encrypted S3 keys and audit log](#audit)

<a id="connexion"></a>

## 1. Sign-in refused with a wrong password

**Goal:** Make sure the interface is only reachable with an account.

**Steps**

1. Open the interface
2. Enter an existing user and a wrong password
3. Sign in

**Checked automatically**

- Message "wrong user name or password"
- The right password then opens the dashboard

Test: [`test_full_journey`](../tests/e2e/test_ui.py)

![Sign-in refused with a wrong password](images/tests/connexion-en.png)

<a id="test-echec"></a>

## 2. Connection test: unreachable S3 address

**Goal:** Know within seconds why S3 does not answer, with no frozen button.

**Steps**

1. Create a profile with a closed S3 port
2. Click "Test"

**Checked automatically**

- Answer in less than 12 seconds
- The "TCP port" step fails, with advice
- The following steps are shown as not tested

Test: [`test_full_journey`](../tests/e2e/test_ui.py)

![Connection test: unreachable S3 address](images/tests/test-echec-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="test-ok"></a>

## 3. Connection test: ready to copy

**Goal:** Check the source, network, permissions and writes before starting a real copy.

**Steps**

1. Fix the S3 address
2. Run the test again

**Checked automatically**

- "All set"
- All 9 applicable checks pass, none fails

Test: [`test_full_journey`](../tests/e2e/test_ui.py)

![Connection test: ready to copy](images/tests/test-ok-en.png)

<a id="copie"></a>

## 4. Full copy of a directory to S3

**Goal:** Copy 31 files, including a 9 MiB one sent in several parts.

**Steps**

1. Open the task
2. Click "Start"

**Checked automatically**

- Status "Completed", no failure
- The bucket holds exactly 31 objects

Test: [`test_full_journey`](../tests/e2e/test_ui.py)

![Full copy of a directory to S3](images/tests/copie-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="fichiers"></a>

## 5. Copy time of every file

**Goal:** Find a file, even among millions, and know when it was copied.

**Steps**

1. "Files" tab
2. Search for "f1"
3. Paste a full path, then limit to a directory

**Checked automatically**

- 11 files found (f1, f10 to f19), and only those
- One file for the full path, 30 for the directory
- Size, dates, duration, rate and status of each one

Test: [`test_full_journey`](../tests/e2e/test_ui.py)

![Copy time of every file](images/tests/fichiers-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="en-cours"></a>

## 6. Live view of a rate-limited copy

**Goal:** See what happens during the copy: step, rate, files in progress, estimated end.

**Steps**

1. Limit the rate to 1 MiB/s
2. Start the copy

**Checked automatically**

- Status "Throttled", step "Copy"
- The file being sent and the current rate are shown

Test: [`test_pause_resume_stop_from_ui`](../tests/e2e/test_ui.py)

![Live view of a rate-limited copy](images/tests/en-cours-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="pause"></a>

## 7. Pause and resume

**Goal:** Free the network for a while without losing work.

**Steps**

1. Click "Pause" during the copy
2. Click "Resume"

**Checked automatically**

- Status "Paused", then "Throttled" again
- The part already started finishes without exceeding the rate set (test_pause_never_speeds_up_uploads_in_progress)

Test: [`test_pause_resume_stop_from_ui`](../tests/e2e/test_ui.py)

![Pause and resume](images/tests/pause-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="arret"></a>

## 8. Clean stop, ready to resume

**Goal:** Stop a copy without starting over later.

**Steps**

1. Click "Stop" while a large file is being sent

**Checked automatically**

- Status "Interrupted"
- The 32 remaining files are counted, including the one stopped mid-upload

Test: [`test_pause_resume_stop_from_ui`](../tests/e2e/test_ui.py)

![Clean stop, ready to resume](images/tests/arret-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="coupure"></a>

## 9. The source disappears during the copy

**Goal:** An NFS server that stops must neither mark files as failed nor stop the task.

**Steps**

1. Start the copy
2. Make the source directory unavailable

**Checked automatically**

- Banner saying that the source has not responded, announcing the automatic resume
- Status "Source unavailable"

Test: [`test_source_outage_from_ui`](../tests/e2e/test_ui.py)

![The source disappears during the copy](images/tests/coupure-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="coupure-bilan"></a>

## 10. The source comes back: automatic resume

**Goal:** The copy restarts by itself and keeps a record of the outage.

**Steps**

1. Put the source directory back
2. Do nothing else

**Checked automatically**

- The task finishes with no manual action
- The outage appears in the run summary

Test: [`test_source_outage_from_ui`](../tests/e2e/test_ui.py)

![The source comes back: automatic resume](images/tests/coupure-bilan-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="s3-s3"></a>

## 11. Copy from one S3 bucket to another

**Goal:** Migrate from one S3 storage to another with the same interface.

**Steps**

1. Choose "S3 storage" as the source
2. Test, then start

**Checked automatically**

- 21 objects copied
- Content type and original date kept

Test: [`test_s3_source_from_ui`](../tests/e2e/test_ui.py)

![Copy from one S3 bucket to another](images/tests/s3-s3-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="fiche"></a>

## 12. Unreadable file: cause and fix

**Goal:** Understand why a file was not copied.

**Steps**

1. Copy a directory where one file cannot be read
2. Open the file sheet
3. Click "Test reading"

**Checked automatically**

- Explanation "Read denied to the service account", with the command to run
- The test shows the failing step: opening the file

Test: [`test_failed_file_sheet_and_log_search`](../tests/e2e/test_ui.py)

![Unreadable file: cause and fix](images/tests/fiche-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="journaux"></a>

## 13. Search the logs of all runs

**Goal:** Find the traces of a file, even weeks later.

**Steps**

1. "Activity log" tab, all runs
2. Search for "secret.pdf"

**Checked automatically**

- Only the 2 lines about this file
- The same result in the export

Test: [`test_failed_file_sheet_and_log_search`](../tests/e2e/test_ui.py)

![Search the logs of all runs](images/tests/journaux-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="destination"></a>

## 14. Destination changed after a copy

**Goal:** Never treat files as copied when they are not in the new bucket.

**Steps**

1. Change the destination prefix
2. Click "Start / resume"

**Checked automatically**

- The question is asked, showing before and after
- Starting over copies the 31 files to the new destination

Test: [`test_full_journey`](../tests/e2e/test_ui.py)

![Destination changed after a copy](images/tests/destination-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="planning"></a>

## 15. Lower rate during office hours

**Goal:** Leave the network to users during the day.

**Steps**

1. Draw a window on Tuesday from 8:00 to 19:00
2. Set 20 MB/s and save

**Checked automatically**

- The profile holds exactly this window
- The estimated end is recomputed with the schedule

Test: [`test_full_journey`](../tests/e2e/test_ui.py)

![Lower rate during office hours](images/tests/planning-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="frein"></a>

## 16. What limits the copy, live

**Goal:** Know whether to look at the source, the network, S3 or the rate setting.

**Steps**

1. Limit the rate
2. Start the copy

**Checked automatically**

- The rate limit is named as the bottleneck while the copy runs

Test: [`test_supervision_screens`](../tests/e2e/test_ui.py)

![What limits the copy, live](images/tests/frein-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="zoom"></a>

## 17. Rate curve: zoom and export

**Goal:** Look at a precise period and reuse the figures.

**Steps**

1. Export the curve as CSV and PNG
2. Drag the mouse over a period

**Checked automatically**

- The volume recomputed from the CSV matches the copied volume, within 2%
- The zoomed period only shows its own measurements

Test: [`test_supervision_screens`](../tests/e2e/test_ui.py)

![Rate curve: zoom and export](images/tests/zoom-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

<a id="analyse"></a>

## 18. Migration analysis

**Goal:** See the progress of each directory, and which files take time.

**Steps**

1. "Analysis" tab of the task

**Checked automatically**

- Once the task is finished, 31 files and 9.06 MiB are shown as copied
- Selecting a file opens its sheet

Test: [`test_supervision_screens`](../tests/e2e/test_ui.py)

![Migration analysis](images/tests/analyse-en.png)

<a id="rapport"></a>

## 19. Migration report, printable or PDF

**Goal:** Hand over evidence that the migration is complete.

**Steps**

1. Click "Report"

**Checked automatically**

- Verdict "Migration complete", with the integrity check used
- Menu and buttons left out when printing

Test: [`test_supervision_screens`](../tests/e2e/test_ui.py)

![Migration report, printable or PDF](images/tests/rapport-en.png)

<a id="tableau"></a>

## 20. Dashboard of all tasks

**Goal:** Follow activity over 6 hours to 90 days, and the state of the server.

**Steps**

1. Open the dashboard
2. Change the period, export as CSV

**Checked automatically**

- The exported total equals the size of the objects in the bucket, to the byte

Test: [`test_supervision_screens`](../tests/e2e/test_ui.py)

![Dashboard of all tasks](images/tests/tableau-en.png)

<a id="audit"></a>

## 21. Encrypted S3 keys and audit log

**Goal:** Protect the keys, and know who did what.

**Steps**

1. Save an S3 key under "Secrets"
2. Open the audit log

**Checked automatically**

- The secret key is never displayed again
- The action appears in the audit log

Test: [`test_full_journey`](../tests/e2e/test_ui.py)

![Encrypted S3 keys and audit log](images/tests/audit-fr.png)

*Screen shown in French: this test runs in French. The interface also exists in English.*

## Tests without a screen

A selection of the engine and API tests. RPM installation, the upgrade from nfs2s3 0.6 and removal are tested in Rocky Linux 9 by [test-upgrade.sh](https://github.com/Wajdiaoun/any2s3/blob/main/packaging/rpm/test-upgrade.sh).

| Situation | Test |
|---|---|
| Copy killed with `kill -9`, then restarted: parts already sent are not sent again | [`test_kill9_then_resume_without_resending`](../tests/integration/test_crash.py) |
| Service restarted during a copy: the task resumes by itself | [`test_jobs_resume_after_service_restart`](../tests/integration/test_web.py) |
| File larger than 5 GiB, the S3 limit for a single upload | [`test_file_larger_than_5gib`](../tests/integration/test_big.py) |
| The destination S3 goes down, then comes back: wait, then resume | [`test_s3_outage_waits_then_resumes`](../tests/integration/test_reprise.py) |
| Unstable network: the copy still completes | [`test_flaky_network_still_completes`](../tests/integration/test_copy.py) |
| File modified while being copied: never marked as copied | [`test_source_modified_during_copy_is_not_validated`](../tests/integration/test_copy.py) |
| S3 behind a proxy with authentication | [`test_http_proxy_with_auth_and_no_proxy`](../tests/integration/test_copy.py) |
| Hung NFS mount: the tool does not hang with it | [`test_stuck_mount_never_blocks`](../tests/integration/test_reprise.py) |
| Rate limit respected | [`test_rate_limit_is_respected`](../tests/integration/test_copy.py) |
| Search index: built in the background, new files found even before they are indexed | [`test_background_conversion_and_index`](../tests/integration/test_recherche.py) |
| Log lines deleted by the size limit: announced | [`test_erased_log_lines_are_announced_and_search_comes_in_steps`](../tests/integration/test_recherche.py) |
| Roles and request protection of the web interface | [`test_auth_roles_and_csrf`](../tests/integration/test_web.py) |

## Run the tests yourself

```bash
pip install -e ".[web,test]"
(cd web && npm ci && npm run build)
python3 -m pytest
ANY2S3_UI_SHOTS=/tmp/captures python3 -m pytest tests/e2e
```
