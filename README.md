# os-autoinst scripts ![](https://github.com/os-autoinst/os-autoinst-scripts/workflows/ci/badge.svg)


## Communication

If you have questions, visit us on IRC in
[#opensuse-factory](irc://chat.freenode.net/opensuse-factory)

## How to use

Checkout the individual scripts and either call them manually or automatically,
e.g. in CI jobs find all the dependencies which are required in
[dependencies.yaml](https://github.com/os-autoinst/os-autoinst-scripts/blob/master/dependencies.yaml).
You can install all dependencies by installing the `os-autoinst-scripts-deps`
package under openSUSE. You need to add the
[openQA development repository](https://open.qa/docs/#development-version-repository)
for this.

Some scripts import helper modules from `common/` or `openqa_llm_investigate/`,
so run them from a full checkout instead of copying a single file.

### auto-review - Automatically detect known issues in openQA jobs, label openQA jobs with ticket references and optionally retrigger

Based on simple regular expressions in the subject line of tickets on
progress.opensuse.org within https://progress.opensuse.org/projects/openqav3 or
any subproject of it, commonly
https://progress.opensuse.org/projects/openqatests/ , openQA jobs can be
automatically labeled with the corresponding ticket and optionally retriggered
where it makes sense.

For this the subject line of a ticket must include text following the format
`auto_review:"<search_term>"[:retry[:<limit>]][:force_result:<result>][:carry_over|:no_carry_over]`

Note that the `force_result` feature is disabled by default.

* `<search_term>`: the perl extended regex to search for
* `:retry`: (optional) boolean switch after the quoted search term to instruct
  for retriggering the according openQA job.
* `:retry:<limit>`: (optional) like `:retry`, but overrides the default limit of
  7 retries with a custom `<limit>` number of retries.
* `:force_result:<result>`: (optional) give the job a special label which
  forces the result to be the given string
* `:carry_over`: (optional) boolean switch to explicitly force carrying over of
  the bug reference on consecutive failures.
* `:no_carry_over`: (optional) boolean switch to explicitly prevent carrying
  over of the bug reference. Note that carry-over is disabled by default when
  `:retry` is specified, to ensure job completion hook scripts trigger reliably on
  consecutive failures.

Examples:
* `auto_review:"error 42 found"`.
* `auto_review:"error 42 found":retry`.
* `auto_review:"error 42 found":retry:3`.
* `auto_review:"error 42 found":force_result:softfailed`.
* `auto_review:"error 42 found":retry:force_result:softfailed`.
* `auto_review:"error 42 found":retry:3:force_result:softfailed`.
* `auto_review:"error 42 found":retry:carry_over`.
* `auto_review:"error 42 found":no_carry_over`.

The search terms are crosschecked against the logfiles and "reason" field of
the openQA jobs. A multi-line search is possible, for example using the
`<search_term>`

  `something to.*match earlier[\S\s]*something to match some lines further down`

Other double quotes in the subject line than around the search term should be
avoided. Also **avoid generic search terms** to prevent false matches of job
failures unrelated to the specified ticket.

* [openqa-monitor-incompletes](https://github.com/os-autoinst/os-autoinst-scripts/blob/master/openqa-monitor-incompletes)
  queries the database of an openQA instance (ssh access is necessary) and
  output the list of "interesting" incompletes, where "interesting" means not
  all incompletes but the ones likely needing actions by admins, e.g.
  unreviewed, no clones, no obvious "setup failure", etc.
* [openqa-label-known-issues-multi](https://github.com/os-autoinst/os-autoinst-scripts/blob/master/openqa-label-known-issues-multi)
  can take a list of openQA jobs, for example output from
  "openqa-monitor-incompletes" and look for matching "known issues", for
  example from progress.opensuse.org, label the job and retrigger if specified
  in the issue (see the source code for details how to mark tickets)

For tickets referencing "auto_review" it is suggested to add a text section
based on the following template:

```
## Steps to reproduce

Find jobs referencing this ticket with the help of
https://raw.githubusercontent.com/os-autoinst/os-autoinst-scripts/master/openqa-query-for-job-label ,
for example to look for ticket 12345 call `openqa-query-for-job-label poo#12345`
```

*Notes:* the regex used in `<search_term>` is very powerful but also can be
expensive when `(?s)line1.*line2.*line3` is used. Every `.*` can span over
multiple lines and that involves a lot of backtracking and might not be needed.
Use `[^\n]*` over `.*` where possible or use line spanning matches with
`[\S\s]*` instead of `(?s)`.

### Unreviewed issues

If none of your configured searches above are matching, you can configure a
notification for those failed jobs, for example to an email address or a
Slack channel. You can also configure a [fallback address](#Configuration).

Just put the following into the description of the Job Group:

    MAILTO: some-email@address.example,other@address.example

Each Slack channel has its own email address which you can find out by clicking
on the title and then on "Integrations".

The email will have the subject "Unreviewed issue (Group 123 Foobar)".
It will contain the link to the job and a small log excerpt, possibly
already pointing to the error. The sender email address can be
[configured](#Configuration).

### openqa-investigate - Automatic investigation jobs with failure analysis in openQA

openQA can be configured to automatically trigger investigation jobs whenever
there is no carry-over and no automatic ticket assignment by auto-review.

* [openqa-monitor-investigation-candidates](https://github.com/os-autoinst/os-autoinst-scripts/blob/master/openqa-monitor-investigation-candidates)
  queries the database of an openQA instance (ssh access is necessary) and
  output the list of failed jobs that are suitable for triggering
  investigation jobs on, compare to "openqa-monitor-incompletes"

* [openqa-investigate-multi](https://github.com/os-autoinst/os-autoinst-scripts/blob/master/openqa-investigate-multi)
  can take a list of openQA jobs, for example output of
  "openqa-monitor-investigation-candidates" and trigger "investigation jobs",
  e.g. a plain retrigger, using the "last good" tests as well as "last good"
  build and a combination of both. The results of all these four jobs should
  give a pretty good indication if something is a test regression, a product
  regression, an infrastructure problem or a sporadic issue.


### Combine auto-review and openqa-investigate

A possible approach to combine handling known issues and unreviewed issues is to
run "openqa-label-known-issues-multi" against all "investigation candidates" and
pass all unreviewed issues to "openqa-investigate-multi":

```
./openqa-review-failed
```

which does the equivalent of:

```
./openqa-monitor-investigation-candidates | ./openqa-label-known-issues-multi | ./openqa-investigate-multi
```

with minor changes to the input/output format used between the commands.

### openQA hook scripts - Call auto-review or investigation steps in openQA after every job is done

openQA supports custom job done hook scripts that can be called whenever a job
is done, see
http://open.qa/docs/#enable-custom-hook-scripts-on-job-done-based-on-result
for details. For the purpose of being called as these hook scripts here the
following scripts are provided:

* [openqa-label-known-issues-hook](https://github.com/os-autoinst/os-autoinst-scripts/blob/master/openqa-label-known-issues-hook)
  calls "openqa-label-known-issues" on the specified job
* [openqa-label-known-issues-and-investigate-hook](https://github.com/os-autoinst/os-autoinst-scripts/blob/master/openqa-label-known-issues-and-investigate-hook)
  calls "openqa-label-known-issues" on the specified job and if no label was
  found, "openqa-investigate". Compare to section
  "Combine auto-review and openqa-investigate"

### openqa-llm-investigate

`openqa-llm-investigate` asks an LLM to analyze a failed openQA job and posts the summary as a comment on that job.

It passes the optional openQA variable `LLM_PROMPT_EXTENSION` (per test suite or job group) to the LLM.

It skips jobs with the openQA variable `NO_LLM_INVESTIGATION=1`.

The first prompt is cut to fit a default input budget so it stays within the model context. Set `LLM_CONTEXT_TOKENS` to the model's context size to use that size instead (it is also sent as `num_ctx` to Ollama); the script keeps room for replies. Optional prompt sections are dropped before the failure analysis is cut, very long analysis lines are shortened, and the comment states what was omitted. If a server still rejects the prompt as too large, the script retries once with a smaller prompt.

In `openqa-label-known-issues-and-investigate-hook` its verdict decides what follows. On `BISECT: YES` it prints the job URL and `openqa-investigate` runs in full; the same happens when there is no verdict to go by (job opted out or already reviewed, no `BISECT` line, or the script failed). On `BISECT: NO` with `Restart: YES` it prints `retry:<job URL>` and the hook triggers only the retry job (`openqa-investigate --retry-only`), which reports a likely sporadic failure on the job if it passes. On `BISECT: NO` without `Restart: YES` nothing is triggered.

The comment ends with the verdict: the classification in the header and the `BISECT` and `Restart` recommendation as
a list, e.g.

```
**LLM Investigation summary:** Product bug

* isosize: the test died with boom
...
* **BISECT:** NO — widespread
* **Restart:** NO — needle mismatch

*BISECT gates an automatic bisect run, Restart recommends a rerun.*
```

The reply is free text and small models merge the three lines into one or echo the choice list of the prompt, so it
is normalized to one line per label first: a label counts at the start of a line or after another label's answer, its
answer ends at the next label or at the newline, and the last answer wins. Only `BISECT: YES` schedules a bisect run.

If `SMELT_GRAPHQL_URL` is set to a SMELT GraphQL endpoint, the submissions from the job's `*_TEST_ISSUES` settings and their packages are added to the prompt. If unset or unreachable, the section is omitted.
To check it by hand without calling the LLM: `SMELT_GRAPHQL_URL=<url> ./openqa-llm-investigate --print-prompt <job URL>`

To run it manually without posting a comment, with the dependencies from `pyproject.toml` installed:
`LLM_API_URL=<url> LLM_MODEL=<model> LLM_API_TOKEN=<token> ./openqa-llm-investigate --dry https://openqa.opensuse.org/tests/123`

Or with [uv](https://docs.astral.sh/uv/), which installs the dependencies for you:
`LLM_API_URL=<url> LLM_MODEL=<model> LLM_API_TOKEN=<token> uv run python ./openqa-llm-investigate --dry https://openqa.opensuse.org/tests/123`

Each LLM request names the job in the header `X-Openqa-Job`. With several LLM servers behind a load balancer, route by it so that all questions about one job, and their retries, reach the server that has the chat in its prompt cache, e.g. with `hash $http_x_openqa_job consistent;` in an nginx upstream. This replaces a method like `least_conn`: it trades load balancing for cache hits.

For Google Vertex AI, set `GOOGLE_APPLICATION_CREDENTIALS` and `GCLOUD_PROJECT` (optionally `VERTEX_LOCATION`, default `global`), then e.g.
`LLM_API=vertex LLM_MODEL=claude-sonnet-5-5@default ./openqa-llm-investigate https://openqa.opensuse.org/tests/123`.

Which model and harness to run is measured, not guessed: [openqa-llm-benchmarks](https://github.com/okurz/openqa-llm-benchmarks) holds the datasets, the scoring tools and the records for the CPU-only backend on o3, including the deployed model and every candidate that was measured and rejected. Start at [docs/deployment.md](https://github.com/okurz/openqa-llm-benchmarks/blob/main/docs/deployment.md).

### openqa-list-incidents

`openqa-list-incidents` lists the submissions tested by an openQA job, with their packages and bug references from SMELT. With `-v` it shows ticket URLs and titles, which needs `BUGZILLA_TOKEN` and `JIRA_TOKEN`.

`./openqa-list-incidents https://openqa.suse.de/tests/25077664`

```
S:M:46918:427970  aliyun-cli  bnc#1283596,bnc#1284203
S:M:47213:428682  ansible-core  bnc#1284847
S:M:46114:434772  bash,libxmlb,snowball  bnc#1268975,jsc#PED-16570
```

### obs-pr-repair

`obs-pr-repair` diagnoses the OBS SCM workflow PR projects that OBS creates from
`.obs/workflows.yml`, and repairs them. It reports a staging project that is empty, has unbranched
packages, is excluded or disabled, carries a stale commit SHA, or lacks repositories or checks from
the workflow. With `--auto-repair` it recreates the project, adds the workflow's repositories and
force-branches the package to the PR head, and with `--comment` it posts the diagnosis to the PR. A
PR whose head commit never got OBS status checks is cycled through close and reopen instead, because
OBS only reports them from a workflow run and a rebuild of the project posts nothing. Automatic
repair of an open PR passes the shared guards: a sweep cycles at most three PRs and the PR timeline
bounds the cycle to once a day and three cycles per head commit. Reopening a PR left closed skips the
cooldown but not the per-head cap, explicit `--recreate` and `--retrigger-workflow` bypass the guards,
and a failed reopen, blocked closed PR or failed open-PR listing exits the sweep non-zero citing the
PR or repository.

[.github/workflows/obs-pr-repair.yml](.github/workflows/obs-pr-repair.yml) sweeps
`--org os-autoinst` every 20 minutes and also runs on `repository_dispatch` for a single PR. Each
sweep covers the 100 oldest open PRs of a repository, so a PR that sat unrepaired does not age out of
the window. That workflow needs the secrets `OSC_USER`, `OSC_PASS` and `GH_TOKEN_FOR_ACTIONS` (a
token with pull-request write on every swept repository is required for repairs and comments; the
fallback `GITHUB_TOKEN` only reaches the repository the run belongs to), and it installs `osc` and
uses the `gh` CLI of the runner image.

Diagnose a single PR, changing nothing:
`uv run ./obs-pr-repair --repo os-autoinst/openQA --pr 7968 --auto-repair --comment --dry-run`

Sweep every repository of the organisation, only reporting:
`uv run ./obs-pr-repair --org os-autoinst --auto-repair --comment --dry-run`

### More details and examples about openqa-investigate comments

Let's say we have a failed test `openqa-Tumbleweed-dev-x86_64-Build:TW.315-vim`.
openqa-investigate will trigger several jobs and write a comment:

```
Automatic investigation jobs for job 123:
* vim:investigate:retry: https://openqa/t124
* vim:investigate:last_good_tests:abc123: https://openqa/t126
* vim:investigate:last_good_build:TW.314: https://openqa/t125
* vim:investigate:last_good_tests_and_build:abc123+TW.314: https://openqa/t127
```

The first job `vim:investigate:retry` is a simple retry with the same settings,
in order to find out if the failure is reproducible consistently.

The `vim:investigate:last_good_tests:abc123` is a retry which uses the last
good test code. It searches for the last good test, and if there were changes
in the test code, it will trigger the test using the git sha from that last good
test, e.g. `CASEDIR=orginal_git_url#abc123`.

The `vim:investigate:last_good_build:TW.314` is a retry using the last good
build. It searches for the last good test, and if it has a different build
than the current failing test, it triggers the original test with that build,
e.g. `BUILD=TW.314`.

The `vim:investigate:last_good_tests_and_build:abc123+TW.314` is a combination
of the other two, i.e. a retry of the last good build (`BUILD=TW.314`) with the
last good test code (`CASEDIR=orginal_git_url#abc123`).

With the results of all those tests it can be seen quickly whether something is
an issue with the new build or the changes in the test code or something else.

As an example, if the `retry` fails, `last_good_tests` fails, but
`last_good_build` and `last_good_tests_and_build` pass, it's likely an issue
with the product.

If the `retry` job passes or softfails, openqa-investigate comments on the
original job that the failure is likely sporadic. If the failed job has the
setting `_FORCE_STATUS_ON_RETRY=1`, which the `retry` job inherits as a clone,
that comment also carries `label:force_result:<result>:retry_job_<result>`, so
that openQA changes the result of the original job to the result of the `retry`
job, `passed` or `softfailed`. For this to work:
* `job_done_hook` of openQA must be set to a script that calls
  openqa-investigate, for example
  `openqa-label-known-issues-and-investigate-hook`. openQA runs it for
  investigation jobs whatever their result, while the hooks for failed and
  incomplete jobs do not run for a passed `retry` job.
* The API key the hook uses must belong to an operator.
* `force_result_regex` of openQA, if set, must accept the description
  `retry_job_<result>`.

If the key or the description is not accepted, openQA rejects the whole
comment.

### Configuration

`openqa-label-known-issues-and-investigate-hook` recognizes the following
environment variables:
* `notification_address` - If set, unreviewed issues will be sent to this address
   unless a job group has an address configured
* `from_email` - The From address for notification emails
* `force_result` - If set to `1` tickets in the [tracker openqa-force-result](https://progress.opensuse.org/projects/openqav3/issues?query_id=700) can override job results

## Update certificates from OBS
The script `openqa-update-cert-from-obs` allows downloading the certificate of
an OBS project. These certificates are so far used to run SecureBoot-enabled
tests with images that are signed with them. The directory `config/obs-certs`
contains configurations for this script.

There are also systemd units/timers provided which can be installed locally. Run
these commands with the user that should execute the updates regularly:

```
$ make install-systemd-local DESTDIR=/tmp/install
$ cp -vR /tmp/install/etc/systemd/user/ ~/.config/systemd/
$ systemctl --user daemon-reload
```

The user needs an osc configuration and write permissions under the openQA assets
directory.

The timer units can be enabled like that:
```
$ loginctl enable-linger
$ systemctl --user enable --now os-autoinst-scripts-update-factory-staging-cert.timer
```

The service units can be started out of schedule like that:
```
$ systemctl --user start os-autoinst-scripts-update-cert-from-obs@factory-staging.service
$ journalctl --user -u os-autoinst-scripts-update-cert-from-obs@factory-staging.service
Starting Update a certificate from OBS...
certificate from '…' written to '…/openqa/share/factory/other/fixed/openSUSE-Factory-Staging.crt'
Finished Update a certificate from OBS.
```

For more details on how to use, configure, and install systemd units/timers for it, run:
```bash
./openqa-update-cert-from-obs --help
```

In production you might want to use a distinct user, e.g.:
```
$ sudo useradd -mG users osc
$ sudo usermod -a -G nogroup osc
$ sudo chmod 775 /var/lib/openqa/factory/other/fixed
$ sudo chown geekotest:nogroup /var/lib/openqa/factory/other/fixed
```

When adding a user that way, you need to call `loginctl`, `systemctl` and
`journalctl` in a special way, e.g.:
```
$ sudo loginctl enable-linger osc
$ sudo systemctl --machine=osc@.host --user daemon-reload
$ sudo systemctl --machine=osc@.host --user enable --now os-autoinst-scripts-update-factory-staging-cert.timer
$ sudo systemctl --machine=osc@.host --user status os-autoinst-scripts-update-factory-staging-cert.timer
$ sudo systemctl --machine=osc@.host --user start os-autoinst-scripts-update-cert-from-obs@factory-staging.service
$ sudo journalctl _UID="$(id -u osc)" _SYSTEMD_USER_UNIT=os-autoinst-scripts-update-cert-from-obs@factory-staging.service
```

## Automatic openQA-in-openQA tests and package submissions
The sequence is as follows:

1. `trigger-openqa_in_openqa`: Triggers openQA-in-openQA tests:
    1. Sync changelog and revision baseline from `devel:openQA:tested` (the
       destination project) back to `devel:openQA` so OBS generates a
       consolidated changelog entry for new commits.
    2. Release packages from `devel:openQA` (the source project) to
       `devel:openQA:testing` (the staging project) so we have a frozen copy of
       packages to test and submit. (Skipped if `devel:openQA:testing` is not
       empty, indicating pending tests.)
    3. Schedule openQA jobs to test packages in `devel:openQA:testing` (or
       `devel:openQA` if the previous step was skipped).
2. `monitor-openqa_job`: Monitors tests triggered by `trigger-openqa_in_openqa`.
    1. Wait until tests have finished.
    2. Delete staged packages from `devel:openQA:testing` if tests failed and
       abort further steps.
3. `os-autoinst-obs-auto-submit`: Submits packages tested in previous steps to
   openSUSE Tumbleweed and Leap.
    1. Update packages in `devel:openQA:tested` based on `devel:openQA:testing`.
    2. Do further processing like changelog generation.
    3. Submit packages to each target (`openSUSE:Factory`, `openSUSE:Leap:…`).
        * Check out and update the corresponding Git repository if the target
          is managed in Git.

`trigger-openqa_in_openqa` requires an explicit `src_project` environment
variable; `os-autoinst-obs-auto-submit` requires it through `--src-project` or
the `src_project` environment variable. Both fail without one.

`cleanup-obs-project` deletes all packages of a project except `-test` ones and
requires `--force`; without it the script lists the packages it would delete and
exits. `--package` limits deletion to the named packages. Each delete comment
carries the Jenkins build tag, `manual` without one, or `cleanup-obs-project`
when the script itself deletes.

This is meant to provide an overview. Check out the help text of the individual
scripts for details.

### Testing os-autoinst-obs-auto-submit
Sometimes unit tests are not enough to verify a change. You can use `--no-push`
and `--work-dir` to test the submission preparation and whether the package can
be built from the prepared repository, e.g.:

```
$ ./os-autoinst-obs-auto-submit \
    --packages os-autoinst \
    --src-project devel:openQA \
    --submit-target none \
    --submit-target-extra openSUSE:Leap:16.0 \
    --staging-project none \
    --no-push \
    --force \
    --work-dir /tmp/test-autosubmit
…
INFO: [no-push] Skipping git push to origin leap-16.0
INFO: [no-push] Would execute: git-obs pr create …
$ cd /tmp/test-autosubmit/git-repos/os-autoinst
$ # check whether prepared checkout looks good and attempt to build it
$ obs build --alternative-project openSUSE:Leap:16.0 x86_64
…
[   72s]  8 packages and 0 specfiles checked; 9 errors, 1 warnings, …
…
…/home/abuild/rpmbuild/SRPMS/os-autoinst-5.1793797288.07b5ebe-0.src.rpm
```

### Creating a customized/manual Git-based submission
If a manual one-time change needs to be submitted, you can still use
`os-autoinst-obs-auto-submit` to prepare the Git check out for the submission as
usual and then do the manual changes on top of that.

To avoid submitting anything that has not been tested, you can use
`devel:openQA:tested` as *source* and *destination* project like this:

```
$ ./os-autoinst-obs-auto-submit \
    --packages openQA \
    --src-project devel:openQA:tested \
    --dst-project devel:openQA:tested \
    --submit-target none \
    --submit-target-extra openSUSE:Leap:16.1 \
    --staging-project none \
    --no-push \
    --force \
    --work-dir /tmp/manual-submission
```

Then you can do further changes to the prepared Git repository under e.g.
`/tmp/manual-submission/git-repos/…`. To do the submission, you'll need to add
your fork as remote and push changes (possibly requiring
`lfs.allowincompletepush=true`), e.g.:

```
$ user=… package=openQA target=leap-16.1
$ git -C "/tmp/manual-submission/git-repos/$package" remote add "$user" "gitea@src.opensuse.org:$user/$package.git"
$ git -c lfs.allowincompletepush=true -C "/tmp/manual-submission/git-repos/$package" push -u "$user" "$target"
```

Follow the link from the `git … push …` output to create the submission/PR.

## s390x qemu zombie reaper

`s390x-qemu-zombie-reaper.py` checks the s390x hypervisors listed in its
`HYPERVISORS` map for qemu processes in zombie (`Z`) or uninterruptible (`D`)
state. A process found twice with 10s between the checks means the hypervisor
is deadlocked, so the script reboots it and restarts the openQA jobs that ran
on it.

Jobs are restarted only if they finished with a failure result (`failed`,
`incomplete`, `parallel_failed`, `timeout_exceeded`) and have no clone yet. A
job a person is still holding is `running` and is left alone. Restarting one
job of a cluster aborts its parallel siblings; after a hypervisor reboot those
guests are gone anyway.

The restart request is where openQA computes the dependency tree of the cluster
and clones it, so `--restart-timeout` (default 180s) is longer than
`--cmd-timeout` (60s) used for the SSH and GET commands. If the request times
out, the reaper polls the job for a clone for up to a minute because openQA
keeps processing the request after the client disconnects. Every restart is
reported:

```
Retriggering job 25708960...
Command timed out after 180s: openqa-cli api --osd -X POST jobs/25708960/restart
Restart request for job 25708960 timed out, checking the job for a clone...
Job 25708960 restarted as 25726850.
Restarted 1 job(s), skipped 0, failed 0, deferred 0.
```

A restart sets `clone_id` on the original job, which keeps its failure result:
openQA sets `result=user_restarted` only on a job that was still running when
it was restarted, so `jobs?result=user_restarted` does not list the reaper's
restarts. The clone id the reaper prints is the reference, and `jobs/<id>`
reports the same `clone_id`.

`--restart-deadline-minutes` (default 15) stops starting new restarts; a restart
already in flight finishes first, up to seven minutes for a request that timed
out and was retried. Jobs left when the deadline passes are listed for a manual
retrigger.

Dry-run prints the exact commands without touching a host or a job:

```bash
./s390x-qemu-zombie-reaper.py --dry-run --no-lock --verbose
```

## Contribute

This project lives in https://github.com/os-autoinst/os-autoinst-scripts

Feel free to add issues in github or send pull requests.

### Rules for commits

* For git commit messages use the rules stated on
  [How to Write a Git Commit Message](http://chris.beams.io/posts/git-commit/) as
  a reference

If this is too much hassle for you feel free to provide incomplete pull
requests for consideration or create an issue with a code change proposal.

### Local testing

#### Functional testing

This is done with the [test-tap-bash
library](https://github.com/bpan-org/test-tap-bash).
It will be automatically cloned.


    # only a few functions from openqa-label-known-issues so far
    make test

#### Style checks

    make checkstyle

Run

    make shfmt

to automatically format shell files.

#### Dependencies and uv.lock
Python dependencies and dev tools are pinned in `uv.lock`, which is tracked. Set up the
environment with

    uv sync --locked --extra dev

`make checkstyle`, `make test-python` and the other Python targets run their python tools
through `uv run --locked`, so they fail rather than silently resolving other versions
when the lock is stale. After changing `pyproject.toml`, update the lock and verify it:

    uv lock
    make check-lock

`make update-deps` is unrelated to this: it regenerates `cpanfile` and
`dist/rpm/os-autoinst-scripts-deps.spec` from `dependencies.yaml`.

Dependabot updates the lock weekly (Monday, 7 day cooldown after a release, minor and
patch bumps grouped except for the 0.x tools `ruff`, `ty` and `typer`) and labels the PRs
`dependencies`; mergify merges them once the checks pass and one approval is given (only
workflow-only bumps auto-merge on checks alone).

#### openqa-label-known-issues
Generate a list of recent incomplete jobs of your local openQA instance. Here's an example using `psql`:

```
psql \
 --dbname=openqa-local \
 --command="select concat('http://localhost:9526/tests/', id, ' ', TEST) from jobs where result = 'incomplete' order by t_finished desc limit 10;" \
 --csv \
 | tail -n +2 > tests/local_incompletes
```

Perform a dry run on the local instance using the generated job list:
```
cat tests/local_incompletes | env scheme=http host=localhost:9526 dry_run=1 sh -ex ./openqa-label-known-issues-multi
```

## License

This project is licensed under the MIT license, see LICENSE file for details.
