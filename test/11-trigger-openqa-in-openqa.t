#!/usr/bin/env bash

source test/init

plan tests 15
dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

source "$dir/../trigger-openqa_in_openqa"

tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT
cd "$tmpdir" || exit 1

# like 'try' but runs in the current shell so changes of global variables made
# by the tested function are visible
run() {
    local out=$tmpdir/output
    rc=0
    "$@" > "$out" 2>&1 || rc=$?
    got=$(cat "$out")
}

# avoid touching real checkouts and changelogs
last_revision() { echo 42; }
sync_changesrevision() { :; }
debug_osc() { :; }

# 'osc ls' failing must not be mistaken for an empty staging project: releasing
# in that case would override the snapshot another pipeline is still testing
mock_osc_ls_failure() { return 1; }
osc=mock_osc_ls_failure
run create_devel_openqa_snapshot
is "$rc" 0 "create_devel_openqa_snapshot does not fail when 'osc ls' fails"
has "$got" "cannot be listed to check whether it is still in use" "logs why nothing is released"
hasnt "$got" "RELEASE" "does not release anything"
is "$staging_project" "devel:openQA" "tests are triggered from the source project"
has "$(cat job_post_skip_submission)" "cannot be listed to check whether it is still in use" "writes the skip reason for the submission"

# tests must not be pointed at the staging project when a package is not ready
# because the packages released so far are deleted again
rm -f job_post_skip_submission
staging_project=devel:openQA:testing
released_file=$tmpdir/released
mock_osc_not_ready() {
    case "$1" in
        ls)
            case "$2" in
                devel:openQA:tested) printf '%s\n' openQA os-autoinst ;;
                devel:openQA:testing) if [[ -e $released_file ]]; then printf '%s\n' openQA; fi ;;
            esac
            ;;
        results)
            case "$8" in
                openQA) echo -e "openSUSE_Tumbleweed\tx86_64\tsucceeded" ;;
                *) echo -e "openSUSE_Tumbleweed\tx86_64\tbuilding" ;;
            esac
            ;;
        release)
            touch "$released_file"
            echo "RELEASE $*"
            ;;
        rdelete) echo "RDELETE $4 $5" ;;
        *) return 1 ;;
    esac
}
osc=mock_osc_not_ready
run create_devel_openqa_snapshot
is "$rc" 0 "create_devel_openqa_snapshot succeeds when a package is not ready"
has "$got" "RELEASE release --no-delay --target-project devel:openQA:testing" "releases packages which are ready"
hasnt "$got" "RELEASE release --no-delay --target-project devel:openQA:testing --target-repository=openSUSE_Tumbleweed -r openSUSE_Tumbleweed -a x86_64 devel:openQA os-autoinst" "does not release packages which are not ready"
has "$got" "RDELETE devel:openQA:testing openQA" "rolls back the packages released by this run"
is "$staging_project" "devel:openQA" "tests are triggered from the source project instead of the emptied staging project"
has "$(cat job_post_skip_submission)" "not yet ready for release" "writes the skip reason for the submission"

mock_osc_release_failure() {
    case "$1" in
        ls)
            case "$2" in
                devel:openQA:tested) printf '%s\n' openQA os-autoinst ;;
                devel:openQA:testing) ;;
            esac
            ;;
        results) echo -e "openSUSE_Tumbleweed\tx86_64\tsucceeded" ;;
        release)
            echo "RELEASE $*"
            return 1
            ;;
        prjresults) echo "PRJRESULTS $*" ;;
        *) return 1 ;;
    esac
}
rm -f job_post_skip_submission "$released_file"
staging_project=devel:openQA:testing
osc=mock_osc_release_failure
run create_devel_openqa_snapshot
is "$rc" 1 "create_devel_openqa_snapshot fails when 'osc release' fails"
has "$got" "Failed to release package 'openQA'" "logs the package which failed to release"
hasnt "$got" "RELEASE release --no-delay --target-project devel:openQA:testing --target-repository=openSUSE_Tumbleweed -r openSUSE_Tumbleweed -a x86_64 devel:openQA os-autoinst" "does not release further packages after a release failure"
hasnt "$got" "PRJRESULTS" "does not wait for results after a release failure"
